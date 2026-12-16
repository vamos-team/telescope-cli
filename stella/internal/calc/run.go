package calc

import (
	"context"
	"encoding/csv"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"net/http"
	"net/url"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
	"sync"

	"stella/internal/api"
	co "stella/internal/company"
)

// Options 는 계산에 필요한 바깥 기능이다.
// Internal 은 사내 자료 폴더 안 파일 path 의 line 번째 줄(1부터)을 읽는다. 폴더가 정해지지 않았으면 nil 이다.
type Options struct {
	Internal func(path string, line int) (string, error)
}

// Result 는 계산 결과다.
type Result struct {
	Title    string
	Labels   []string // 결과에 나온 기간 이름(정렬됨)
	Rows     []RowResult
	Inputs   []Input
	Warnings []string
	Chart    *ChartSpec // nil 이면 그림 없음
}

// RowResult 는 줄 하나의 결과다.
type RowResult struct {
	Name, Expr, Format string
	Cells              []Cell
}

// Cell 은 결과 칸 하나다. Value 는 amount 면 원, percent 면 % 값이다. Inputs 는 Result.Inputs 의 번호다.
type Cell struct {
	Company, Label string
	Value          *float64
	Display        string
	Cites          []string
	Inputs         []int
}

// Input 은 계산에 쓴 값 하나다. Value 는 금액이면 원으로 바꾼 값이다.
type Input struct {
	Var     string
	Company string
	Label   string
	Value   float64
	Unit    string // 원래 단위
	Format  string // 보이기 형식(amount, percent, times, number)
	Display string
	Source  string // 출처 글
	Cite    string // cell 이면 "[tableId#r{row}c{col}]"
	TableID string // 이 값이 든 표. telescope 가 계산한 지표 값이면 비어 있다
	Kind    string // metric | cell | number | internal
	// Derived 는 telescope 가 다른 값으로 계산한 지표 값인지다. 이 값이 든 표 칸이 없어 근거 칸을 달 수 없다.
	Derived bool
	// DerivedFrom 은 Derived 값의 계산에 쓰인 표 번호다. 근거 칸이 아니라 말로 출처를 적을 때만 쓴다.
	DerivedFrom []string
}

// HasInternal 은 사내 자료 값이 쓰였는지 본다.
func (r *Result) HasInternal() bool {
	for _, in := range r.Inputs {
		if in.Kind == KindInternal {
			return true
		}
	}
	return false
}

// Companies 는 결과에 나온 회사를 나온 순서대로 돌려준다(빈 회사는 뺀다).
func (r *Result) Companies() []string {
	var out []string
	seen := map[string]bool{}
	for _, row := range r.Rows {
		for _, c := range row.Cells {
			if c.Company != "" && !seen[c.Company] {
				seen[c.Company] = true
				out = append(out, c.Company)
			}
		}
	}
	return out
}

// Cite 는 공시 표 칸의 근거 표시다.
func Cite(tableID string, row, col int) string {
	return fmt.Sprintf("[%s#r%dc%d]", tableID, row, col)
}

const maxMissingWarn = 6

// loaded 는 읽어 온 값 하나다(번호를 매기기 전).
type loaded struct {
	in   Input
	dim  int
	cell key
}

type runner struct {
	c        *api.Client
	o        Options
	mu       sync.Mutex
	warnings []string
	tables   map[string]*tableOnce
	docs     map[string]*docTableOnce

	namesOnce sync.Once
	names     map[string]string // 지표 번호 → 사람이 읽는 이름
}

// metricName 은 지표 번호의 이름(예: op → 영업이익)이다. 계산 한 번에 이름 목록을 한 번만 읽고, 못 읽으면 번호를 그대로 쓴다.
func (r *runner) metricName(ctx context.Context, id string) string {
	r.namesOnce.Do(func() {
		if r.c == nil {
			return
		}
		var keys []struct {
			ID   string `json:"id"`
			Name string `json:"name"`
		}
		if err := r.c.Do(ctx, http.MethodGet, "/api/v1/financials/metrics/keys", nil, nil, &keys); err != nil {
			return
		}
		m := make(map[string]string, len(keys))
		for _, k := range keys {
			if k.ID != "" && strings.TrimSpace(k.Name) != "" {
				m[k.ID] = strings.TrimSpace(k.Name)
			}
		}
		r.names = m
	})
	if n := r.names[id]; n != "" {
		return n
	}
	return id
}

// unitWarn 은 금액 단위로 보이는데 풀지 못한 단위를 알린다. 그런 값은 환산하지 않고 적힌 수 그대로 셈한다.
func (r *runner) unitWarn(name, unit string) {
	if unknownMoney(unit) {
		r.warn(fmt.Sprintf("값 %s 의 단위 %q 는 모르는 금액 단위라 원으로 바꾸지 않고 적힌 수 그대로 셈했습니다. 다른 금액과 섞으면 자릿수가 틀립니다. 원, 천원, 만원, 백만원, 억원, 십억원, 조원 가운데 하나로 바꿔 넣어 주세요", name, strings.TrimSpace(unit)))
	}
}

func (r *runner) warn(s string) {
	r.mu.Lock()
	defer r.mu.Unlock()
	for _, w := range r.warnings {
		if w == s {
			return
		}
	}
	r.warnings = append(r.warnings, s)
}

// Run 은 규격을 검사하고 값을 읽어 계산한다. 서버 요청에는 metric 이름·회사·기간과 표 번호만 들어가고,
// 사내 자료와 직접 넣은 값은 서버로 보내지 않는다.
func Run(ctx context.Context, c *api.Client, sp *Spec, o Options) (*Result, error) {
	if sp == nil {
		return nil, errors.New("계산 규격이 없습니다")
	}
	// 같은 규격을 여러 곳에서 함께 계산해도 서로 건드리지 않게 복사해서 쓴다.
	sp, err := sp.clone()
	if err != nil {
		return nil, err
	}
	trees, err := sp.compile()
	if err != nil {
		return nil, err
	}
	r := &runner{c: c, o: o, tables: map[string]*tableOnce{}, docs: map[string]*docTableOnce{}}
	if err := r.fillCompanies(ctx, sp); err != nil {
		return nil, err
	}

	// 식에 쓰인 값만 읽는다.
	used := map[string]bool{}
	for _, t := range trees {
		for _, n := range refs(t) {
			used[n] = true
		}
	}
	names := sp.varNames()
	var unused []string
	for _, n := range names {
		if !used[n] {
			unused = append(unused, n)
		}
	}
	if len(unused) > 0 {
		r.warn(fmt.Sprintf("%s 는 식에 쓰이지 않아 읽지 않았습니다", strings.Join(unused, ", ")))
	}

	got := make([][]loaded, len(names))
	errs := make([]error, len(names))
	var wg sync.WaitGroup
	for i, n := range names {
		if !used[n] {
			continue
		}
		wg.Add(1)
		go func() {
			defer wg.Done()
			got[i], errs[i] = r.load(ctx, n, sp.Vars[n])
		}()
	}
	wg.Wait()
	for _, err := range errs {
		if err != nil {
			return nil, err
		}
	}

	res := &Result{Title: sp.Title}
	if res.Title == "" {
		res.Title = "계산"
	}
	vars := map[string]val{}
	var order []string // 회사 순서
	seenCo := map[string]bool{}
	for i, n := range names {
		if !used[n] {
			continue
		}
		v := sp.Vars[n]
		ls := got[i]
		if v.Kind() == KindMetric {
			for _, co := range v.Companies {
				if !seenCo[co] {
					seenCo[co] = true
					order = append(order, co)
				}
			}
			x := val{series: true, cells: map[key]num{}}
			for j, l := range ls {
				idx := len(res.Inputs)
				res.Inputs = append(res.Inputs, l.in)
				x.cells[l.cell] = num{v: fp(l.in.Value), in: []int{idx}}
				if j == 0 {
					x.dim = l.dim
					if l.in.Format == FormatPercent {
						x.pct = n
					}
				}
			}
			vars[n] = x
			continue
		}
		l := ls[0]
		idx := len(res.Inputs)
		res.Inputs = append(res.Inputs, l.in)
		x := val{dim: l.dim, one: num{v: fp(l.in.Value), in: []int{idx}}}
		if l.in.Format == FormatPercent {
			x.pct = n
		}
		vars[n] = x
	}

	labelSet := map[string]bool{}
	for i, tree := range trees {
		row := sp.Rows[i]
		e := &evaluator{vars: vars, row: row.Name, warn: r.warn}
		v, err := e.eval(tree)
		if err != nil {
			return nil, fmt.Errorf("%q 줄을 계산하지 못했습니다: %w", row.Name, err)
		}
		e.finish(v)
		format := row.Format
		if format == "" {
			format = FormatNumber
			if v.dim == 1 {
				format = FormatAmount
			}
		}
		if err := checkFormat(row.Name, format, v.dim); err != nil {
			return nil, err
		}
		// percent 는 값을 그대로 % 로 적는다(6.3 이 6.3%). 식의 결과가 % 값이 아니면 100배 작게 보인다.
		if format == FormatPercent && v.pct == "" {
			r.warn(fmt.Sprintf("%q 줄은 format 이 percent 인데 식의 결과가 %% 값이 아닙니다. 0.063 은 6.3%% 가 아니라 0.1%% 로 보입니다. 비율이면 식에 * 100 을 넣어 주세요(예: op / rev * 100)", row.Name))
		}
		rr := RowResult{Name: row.Name, Expr: row.Expr, Format: format}
		add := func(k key, n num) {
			if n.v != nil && (math.IsNaN(*n.v) || math.IsInf(*n.v, 0)) {
				n.v = nil
			}
			cell := Cell{Company: k.company, Label: k.label, Value: n.v, Display: Display(n.v, format), Inputs: n.in}
			for _, idx := range n.in {
				if c := res.Inputs[idx].Cite; c != "" && !contains(cell.Cites, c) {
					cell.Cites = append(cell.Cites, c)
				}
			}
			rr.Cells = append(rr.Cells, cell)
			labelSet[k.label] = true
		}
		if !v.series {
			add(key{}, v.one)
		} else {
			keys := make([]key, 0, len(v.cells))
			for k := range v.cells {
				keys = append(keys, k)
			}
			rank := func(co string) int {
				for i, c := range order {
					if c == co {
						return i
					}
				}
				return len(order)
			}
			sort.Slice(keys, func(i, j int) bool {
				a, b := keys[i], keys[j]
				if ra, rb := rank(a.company), rank(b.company); ra != rb {
					return ra < rb
				}
				if a.company != b.company {
					return a.company < b.company
				}
				return labelLess(a.label, b.label)
			})
			for _, k := range keys {
				add(k, v.cells[k])
			}
		}
		res.Rows = append(res.Rows, rr)
	}
	for l := range labelSet {
		res.Labels = append(res.Labels, l)
	}
	sortLabels(res.Labels)
	res.Chart = chartOf(sp, res)
	res.Warnings = r.warnings
	return res, nil
}

func (sp *Spec) clone() (*Spec, error) {
	b, err := json.Marshal(sp)
	if err != nil {
		return nil, errors.New("계산 규격을 읽지 못했습니다: " + err.Error())
	}
	var out Spec
	if err := json.Unmarshal(b, &out); err != nil {
		return nil, errors.New("계산 규격을 읽지 못했습니다: " + err.Error())
	}
	return &out, nil
}

func contains(xs []string, s string) bool {
	for _, x := range xs {
		if x == s {
			return true
		}
	}
	return false
}

// checkFormat 은 줄의 형식과 식의 결과 종류가 맞는지 본다.
func checkFormat(name, format string, dim int) error {
	switch {
	case format == FormatAmount && dim != 1:
		return fmt.Errorf("%q 줄은 format 이 amount(금액)인데 식의 결과가 %s 입니다. format 을 percent·number·times 로 바꾸거나 식을 고쳐 주세요", name, dimName(dim))
	case format != FormatAmount && dim == 1:
		return fmt.Errorf("%q 줄은 format 이 %s 인데 식의 결과가 금액입니다. 비율을 내려면 금액을 금액으로 나누고, 금액이면 format 을 amount 로 바꿔 주세요", name, format)
	case dim != 0 && dim != 1:
		return fmt.Errorf("%q 줄의 식의 결과가 %s 이라 보일 수 없습니다. 금액끼리 곱하거나 금액이 아닌 값을 금액으로 나누지 않았는지 확인해 주세요", name, dimName(dim))
	}
	return nil
}

// chartOf 는 그림 정보를 정한다. 지정이 없으면 모두 percent 면 lines, 모두 amount 면 bars, 섞이면 combo 다.
func chartOf(sp *Spec, res *Result) *ChartSpec {
	ch := ChartSpec{}
	if sp.Chart != nil {
		ch = *sp.Chart
	}
	if ch.Type == "none" {
		return nil
	}
	if ch.Type == "" {
		amount, other := false, false
		for _, row := range res.Rows {
			if row.Format == FormatAmount {
				amount = true
			} else {
				other = true
			}
		}
		switch {
		case amount && other:
			ch.Type = "combo"
		case amount:
			ch.Type = "bars"
		default:
			ch.Type = "lines"
		}
	}
	if ch.Title == "" {
		ch.Title = res.Title
	}
	return &ch
}

func formatOfUnit(u unitInfo) string {
	switch u.kind {
	case "money":
		return FormatAmount
	case "percent":
		return FormatPercent
	case "times":
		return FormatTimes
	}
	return FormatNumber
}

func inputDisplay(v float64, u unitInfo, unit string) string {
	s := Display(&v, formatOfUnit(u))
	if u.kind == "count" && unit != "" {
		s += unit
	}
	return s
}

// load 는 값 하나의 출처를 읽는다.
func (r *runner) load(ctx context.Context, name string, v VarSpec) ([]loaded, error) {
	switch v.Kind() {
	case KindMetric:
		return r.loadMetric(ctx, name, v)
	case KindCell:
		return r.loadCell(ctx, name, v)
	case KindDocCell:
		return r.loadDocCell(ctx, name, v)
	case KindNumber:
		u := unitOf(v.Unit)
		r.unitWarn(name, v.Unit)
		x := *v.Number * u.mult
		if math.IsNaN(x) || math.IsInf(x, 0) {
			return nil, fmt.Errorf("값 %s 의 숫자가 올바르지 않습니다", name)
		}
		return []loaded{{dim: u.dim, in: Input{Var: name, Value: x, Unit: v.Unit, Format: formatOfUnit(u),
			Display: inputDisplay(x, u, v.Unit), Source: "직접 넣은 값 · " + v.Note, Kind: KindNumber}}}, nil
	case KindInternal:
		in := v.Internal
		if r.o.Internal == nil {
			return nil, fmt.Errorf("값 %s 는 사내 자료인데 사내 자료 폴더가 정해지지 않았습니다. /folder 로 폴더를 정한 뒤 다시 계산해 주세요", name)
		}
		line, err := r.o.Internal(in.Path, in.Line)
		if err != nil {
			return nil, fmt.Errorf("값 %s 의 사내 자료 %s %d번째 줄을 읽지 못했습니다: %w", name, in.Path, in.Line, err)
		}
		text := strings.TrimSpace(in.Text)
		if !numberAt(line, text) && !delimitedCellAt(in.Path, line, text) {
			return nil, fmt.Errorf("값 %s 의 숫자 %q 를 사내 자료 %s %d번째 줄에서 온전한 숫자로 찾지 못했습니다(지금 그 줄: %q). 계산을 정한 뒤 파일이 바뀌었거나 숫자의 일부만 적혔습니다. 그 줄의 숫자 전체(쉼표·괄호·빼기 표시 포함)로 다시 계산해야 합니다", name, in.Text, in.Path, in.Line, clip(strings.TrimSpace(line), 80))
		}
		n, pct, err := docNumber(text) // 괄호, △, − 로 적은 음수를 읽는다
		if err != nil || pct {
			return nil, fmt.Errorf("값 %s 의 글 %q 를 숫자로 읽지 못했습니다", name, in.Text)
		}
		r.unitWarn(name, v.Unit)
		u := unitOf(v.Unit)
		x := n * u.mult
		src := fmt.Sprintf("사내 자료 · %s %d번째 줄", in.Path, in.Line)
		if v.Note != "" {
			src += " · " + v.Note
		}
		return []loaded{{dim: u.dim, in: Input{Var: name, Value: x, Unit: v.Unit, Format: formatOfUnit(u),
			Display: inputDisplay(x, u, v.Unit), Source: src, Kind: KindInternal}}}, nil
	}
	return nil, fmt.Errorf("값 %s 의 출처를 알 수 없습니다", name)
}

func (r *runner) client() (*api.Client, error) {
	if r.c == nil {
		return nil, errors.New("telescope 에 연결되어 있지 않아 값을 읽을 수 없습니다. stella login 으로 로그인해 주세요")
	}
	return r.c, nil
}

var reYear, reQuarter = regexp.MustCompile(`^[0-9]{4}$`), regexp.MustCompile(`^[0-9]{4}Q[1-4]$`)

func otherBasis(b string) string {
	if b == "separate" {
		return "consolidated"
	}
	return "separate"
}

func basisName(b string) string {
	switch b {
	case "consolidated":
		return "연결"
	case "separate":
		return "별도"
	}
	return b
}

// fillCompanies 는 metric 값의 회사를 telescope 의 회사 키로 맞추고("SK텔레콤" → "SKT"),
// 비어 있으면 telescope 의 상장사 전부로 채운다. 회사 목록은 telescope 에서 받는다.
func (r *runner) fillCompanies(ctx context.Context, sp *Spec) error {
	var l co.List
	loaded := false
	for n, v := range sp.Vars {
		if v.Kind() != KindMetric {
			continue
		}
		if !loaded {
			loaded = true
			if c, err := r.client(); err == nil {
				l, _ = co.Load(ctx, c) // 받지 못하면 적은 그대로 두고 telescope 가 가리게 한다
			}
		}
		if len(v.Companies) == 0 {
			v.Companies = l.Shorts(true)
			if len(v.Companies) == 0 {
				return fmt.Errorf("값 %s 의 회사를 정하지 못했습니다. telescope 의 회사 목록을 받지 못했으니 companies 에 회사를 넣어 주세요", n)
			}
			if len(v.Companies) > MaxCompanies {
				return fmt.Errorf("값 %s 의 회사를 넣어 주세요. 한 번에 %d곳까지 계산하는데 telescope 의 상장사는 %d곳입니다(%s)", n, MaxCompanies, len(v.Companies), l.Names(true))
			}
		} else {
			cs := make([]string, len(v.Companies))
			for i, c := range v.Companies {
				cs[i] = c
				if found, ok := l.Find(c); ok {
					cs[i] = found.Short
				}
			}
			v.Companies = cs
		}
		sp.Vars[n] = v
	}
	return nil
}

func (r *runner) loadMetric(ctx context.Context, name string, v VarSpec) ([]loaded, error) {
	c, err := r.client()
	if err != nil {
		return nil, err
	}
	q := url.Values{"companies": {strings.Join(v.Companies, ",")}, "metrics": {v.Metric}}
	if v.From != "" {
		q.Set("from", v.From)
	}
	if v.To != "" {
		q.Set("to", v.To)
	}
	type derived struct {
		Op     string `json:"op,omitempty"`
		Expr   string `json:"expr,omitempty"`
		Inputs []struct {
			TableID string `json:"tableId,omitempty"`
		} `json:"inputs,omitempty"`
	}
	var d struct {
		Values []struct {
			Metric  string       `json:"metric"`
			Company string       `json:"company"`
			Basis   string       `json:"basis"`
			Period  string       `json:"period"`
			Value   *json.Number `json:"value"`
			Unit    string       `json:"unit"`
			TableID string       `json:"tableId"`
			Member  string       `json:"member"`
			Derived *derived     `json:"derived"`
		} `json:"values"`
		Missing []struct {
			Company string `json:"company"`
			Basis   string `json:"basis"`
			Period  string `json:"period"`
			Reason  string `json:"reason"`
		} `json:"missing"`
	}
	if err := c.Do(ctx, http.MethodGet, "/api/v1/financials/metrics", q, nil, &d); err != nil {
		if api.IsCode(err, "C001") {
			return nil, fmt.Errorf("값 %s 를 읽지 못했습니다. 회사(list_coverage 의 catalog 에 있는 상장사)와 지표 이름 %q 가 telescope 에 있는 것인지 확인해 주세요. 지표 이름은 list_metric_keys 로 확인합니다 (C001)", name, v.Metric)
		}
		return nil, fmt.Errorf("값 %s(지표 %s)를 telescope 에서 읽지 못했습니다: %w", name, v.Metric, err)
	}
	re := reYear
	if v.Freq == "quarter" {
		re = reQuarter
	}
	type pick struct {
		i     int
		exact bool
	}
	chosen := map[key]pick{}
	member := 0
	for i, x := range d.Values {
		if x.Metric != "" && x.Metric != v.Metric {
			continue
		}
		if !re.MatchString(x.Period) || x.Value == nil {
			continue
		}
		if x.Member != "" {
			member++
			continue
		}
		k := key{x.Company, x.Period}
		exact := x.Basis == "" || x.Basis == v.Basis
		if p, ok := chosen[k]; ok && (p.exact || !exact) {
			continue
		}
		chosen[k] = pick{i, exact}
	}
	// 기준(연결·별도)은 회사마다 하나로 맞춘다. 고른 기준의 값이 한 칸이라도 있는 회사는 그 기준만 쓰고,
	// 그 기준의 값이 없는 기간은 다른 기준 값으로 채우지 않고 비운다. 고른 기준의 값이 하나도 없는 회사만 다른 기준을 통째로 쓴다.
	hasExact := map[string]bool{}
	for k, p := range chosen {
		if p.exact {
			hasExact[k.company] = true
		}
	}
	dropped := map[string][]string{}
	for k, p := range chosen {
		if !p.exact && hasExact[k.company] {
			delete(chosen, k)
			dropped[k.company] = append(dropped[k.company], k.label)
		}
	}
	if len(chosen) == 0 {
		if member > 0 {
			return nil, fmt.Errorf("값 %s 의 지표 %s 는 계정별로 나뉜 값이라 계산에 쓸 수 없습니다. get_dashboard 로 보고 필요한 표의 칸을 cell 로 넣어 주세요", name, v.Metric)
		}
		freq := "연간"
		if v.Freq == "quarter" {
			freq = "분기"
		}
		return nil, fmt.Errorf("값 %s 의 지표 %s 에 %s 값이 없습니다. 회사, 기간, freq 를 확인해 주세요", name, v.Metric, freq)
	}
	periods := map[string]bool{}
	for k := range chosen {
		periods[k.label] = true
	}
	if len(periods) > MaxPeriods {
		return nil, fmt.Errorf("값 %s 의 기간이 %d개로 %d개를 넘습니다. from·to 로 좁혀 주세요", name, len(periods), MaxPeriods)
	}
	keys := make([]key, 0, len(chosen))
	for k := range chosen {
		keys = append(keys, k)
	}
	sort.Slice(keys, func(i, j int) bool {
		if keys[i].company != keys[j].company {
			return keys[i].company < keys[j].company
		}
		return labelLess(keys[i].label, keys[j].label)
	})
	mname := r.metricName(ctx, v.Metric)
	if len(dropped) > 0 {
		cos := make([]string, 0, len(dropped))
		for co := range dropped {
			cos = append(cos, co)
		}
		sort.Strings(cos)
		for _, co := range cos {
			ls := dropped[co]
			sortLabels(ls)
			r.warn(fmt.Sprintf("%s 의 %s 는 %s 에 %s 값이 없어 그 기간을 비웠습니다(%s 값과 섞지 않습니다)", co, mname, strings.Join(ls, ", "), basisName(v.Basis), basisName(otherBasis(v.Basis))))
		}
	}
	var out []loaded
	dim := -1
	fallback := map[string]bool{}
	for _, k := range keys {
		p := chosen[k]
		x := d.Values[p.i]
		f, err := x.Value.Float64()
		if err != nil {
			continue
		}
		u := unitOf(x.Unit)
		if dim >= 0 && u.dim != dim {
			return nil, fmt.Errorf("값 %s 의 지표 %s 가 칸마다 단위가 달라 계산할 수 없습니다", name, v.Metric)
		}
		dim = u.dim
		if !p.exact && !fallback[k.company] {
			fallback[k.company] = true
			r.warn(fmt.Sprintf("%s 의 %s 는 %s 값이 하나도 없어 모든 기간에 %s 값을 썼습니다", k.company, mname, basisName(v.Basis), basisName(x.Basis)))
		}
		src := "telescope 주요 지표 " + mname
		if b := basisName(x.Basis); b != "" {
			src += " · " + b
		}
		in := Input{Var: name, Company: k.company, Label: k.label, Unit: x.Unit, Format: formatOfUnit(u), TableID: x.TableID, Kind: KindMetric}
		if x.Derived != nil {
			// telescope 가 계산한 값은 그 값이 든 표 칸이 없다. 계산에 쓰인 표를 근거 칸처럼 내주지 않는다.
			src += " · telescope 가 계산한 값"
			if x.Derived.Expr != "" {
				src += "(" + x.Derived.Expr + ")"
			}
			src += " · 근거 칸 없음"
			in.Derived, in.TableID = true, ""
			for _, di := range x.Derived.Inputs {
				if di.TableID != "" && !contains(in.DerivedFrom, di.TableID) {
					in.DerivedFrom = append(in.DerivedFrom, di.TableID)
				}
			}
		}
		in.Value = f * u.mult
		in.Display = inputDisplay(in.Value, u, x.Unit)
		in.Source = src
		out = append(out, loaded{dim: u.dim, cell: k, in: in})
	}
	if len(out) == 0 {
		return nil, fmt.Errorf("값 %s 의 지표 %s 값을 숫자로 읽지 못했습니다", name, v.Metric)
	}
	// 범위 안인데 값이 없는 칸을 알린다.
	var miss []string
	for _, m := range d.Missing {
		if !re.MatchString(m.Period) || (m.Basis != "" && m.Basis != v.Basis) {
			continue
		}
		if _, ok := chosen[key{m.Company, m.Period}]; ok {
			continue
		}
		s := m.Company + " " + m.Period
		if m.Reason != "" {
			s += "(" + m.Reason + ")"
		}
		miss = append(miss, s)
	}
	if len(miss) > 0 {
		more := ""
		if len(miss) > maxMissingWarn {
			more = fmt.Sprintf(" 외 %d칸", len(miss)-maxMissingWarn)
			miss = miss[:maxMissingWarn]
		}
		r.warn(fmt.Sprintf("값 %s(%s)는 telescope 에 값이 없는 칸이 있어 비워 두었습니다: %s%s", name, mname, strings.Join(miss, ", "), more))
	}
	return out, nil
}

// tableOnce 는 같은 표를 한 번만 읽게 한다.
type tableOnce struct {
	once sync.Once
	t    filingTable
	err  error
}

type filingTable struct {
	TableID string   `json:"tableId"`
	Company string   `json:"company"`
	Title   string   `json:"title"`
	Basis   string   `json:"basis"`
	Period  string   `json:"period"`
	Unit    string   `json:"unit"`
	Cols    []string `json:"cols"`
	Rows    []struct {
		R      *int              `json:"r"`
		Label  string            `json:"label"`
		Values []json.RawMessage `json:"values"`
	} `json:"rows"`
}

func (r *runner) table(ctx context.Context, c *api.Client, id string) (*filingTable, error) {
	r.mu.Lock()
	t, ok := r.tables[id]
	if !ok {
		t = &tableOnce{}
		r.tables[id] = t
	}
	r.mu.Unlock()
	t.once.Do(func() {
		t.err = c.Do(ctx, http.MethodGet, "/api/v1/filings/tables/"+url.PathEscape(id), nil, nil, &t.t)
	})
	return &t.t, t.err
}

func (r *runner) loadCell(ctx context.Context, name string, v VarSpec) ([]loaded, error) {
	c, err := r.client()
	if err != nil {
		return nil, err
	}
	ref := v.Cell
	t, err := r.table(ctx, c, ref.TableID)
	if err != nil {
		return nil, fmt.Errorf("값 %s 의 공시 표 %s 를 telescope 에서 읽지 못했습니다: %w", name, ref.TableID, err)
	}
	ri := -1
	for i, row := range t.Rows {
		if row.R != nil && *row.R == ref.Row {
			ri = i
			break
		}
	}
	if ri < 0 {
		hasR := false
		for _, row := range t.Rows {
			hasR = hasR || row.R != nil
		}
		if !hasR && ref.Row < len(t.Rows) {
			ri = ref.Row
		}
	}
	if ri < 0 {
		return nil, fmt.Errorf("값 %s 의 표 %s 에 행 번호 r=%d 이 없습니다. get_filing_table 로 행 번호 r 을 확인해 주세요", name, ref.TableID, ref.Row)
	}
	row := t.Rows[ri]
	if ref.Col >= len(t.Cols) && ref.Col >= len(row.Values) {
		return nil, fmt.Errorf("값 %s 의 표 %s 에는 %d번째 열(col=%d)이 없습니다. 열은 cols 순서로 0부터 셉니다", name, ref.TableID, ref.Col+1, ref.Col)
	}
	colName := ""
	if ref.Col < len(t.Cols) {
		colName = t.Cols[ref.Col]
	}
	var f float64
	ok := false
	if ref.Col < len(row.Values) {
		f, ok = cellNumber(row.Values[ref.Col])
	}
	if !ok {
		return nil, fmt.Errorf("값 %s 의 표 %s 의 %q 행 %q 열은 비었거나 숫자가 아닙니다", name, ref.TableID, row.Label, colName)
	}
	unit := t.Unit
	u := unitOf(unit)
	r.unitWarn(name, unit)
	if ru, rname, ok := rowUnit(row.Label, u); ok {
		u, unit = ru, rname
	}
	x := f * u.mult
	tid := t.TableID
	if tid == "" {
		tid = ref.TableID
	}
	parts := []string{"공시 표"}
	if s := strings.TrimSpace(t.Company + " " + t.Title); s != "" {
		parts = append(parts, s)
	}
	if t.Basis != "" {
		parts = append(parts, t.Basis)
	}
	parts = append(parts, strings.TrimSpace(row.Label))
	if colName != "" {
		parts = append(parts, colName)
	}
	if unit != "" {
		parts = append(parts, "단위 "+unit)
	}
	return []loaded{{dim: u.dim, in: Input{Var: name, Company: t.Company, Label: colName, Value: x, Unit: unit, Format: formatOfUnit(u),
		Display: inputDisplay(x, u, unit), Source: strings.Join(parts, " · "), Cite: Cite(tid, ref.Row, ref.Col), TableID: tid, Kind: KindCell}}}, nil
}

// docTable 은 원문 표(get_document_table 과 같은 경로)다. 칸은 글자 그대로다.
type docTable struct {
	TableID string     `json:"tableId"`
	Title   string     `json:"title"`
	Unit    string     `json:"unit"`
	Origin  string     `json:"origin"`
	Rows    [][]string `json:"rows"`
}

type docTableOnce struct {
	once sync.Once
	t    docTable
	err  error
}

func (r *runner) docTable(ctx context.Context, c *api.Client, id string) (*docTable, error) {
	r.mu.Lock()
	t, ok := r.docs[id]
	if !ok {
		t = &docTableOnce{}
		r.docs[id] = t
	}
	r.mu.Unlock()
	t.once.Do(func() {
		// 번호의 # 은 %23 으로 보낸다(telescope FilingController 의 document-tables 경로).
		t.err = c.Do(ctx, http.MethodGet, "/api/v1/filings/document-tables/"+url.PathEscape(id), nil, nil, &t.t)
	})
	return &t.t, t.err
}

// docNumber 는 원문 표의 칸 글을 숫자로 읽는다. 쉼표, 괄호 음수, 앞의 - 와 △·−·–·—(음수)를 받고, 끝의 % 는 비율로 본다.
// 그 밖의 글이 섞이면(단위, 날짜, 낱말) 읽지 않는다.
func docNumber(cell string) (v float64, percent bool, err error) {
	t := strings.TrimSpace(cell)
	if p, ok := strings.CutSuffix(t, "%"); ok {
		t, percent = strings.TrimSpace(p), true
	}
	neg := false
	for _, m := range []string{"△", "−", "–", "—"} { // 원문 표의 음수 표시(△ 와 적재 쪽 _DASH_TEXT 의 대시들)
		if p, ok := strings.CutPrefix(t, m); ok {
			t, neg = strings.TrimSpace(p), true
			break
		}
	}
	// "△(879)", "△-879" 처럼 음수 표시가 겹치면 뒤집어 양수로 읽지 않고 받지 않는다.
	if neg && (strings.HasPrefix(t, "(") || strings.HasPrefix(t, "-") || strings.HasPrefix(t, "+")) {
		return 0, false, errors.New("음수 표시가 겹침")
	}
	v, err = parseNumber(t)
	if err != nil {
		return 0, false, err
	}
	if neg {
		v = -v
	}
	return v, percent, nil
}

func (r *runner) loadDocCell(ctx context.Context, name string, v VarSpec) ([]loaded, error) {
	c, err := r.client()
	if err != nil {
		return nil, err
	}
	ref := v.DocCell
	t, err := r.docTable(ctx, c, ref.TableID)
	if err != nil {
		return nil, fmt.Errorf("값 %s 의 원문 표 %s 를 telescope 에서 읽지 못했습니다: %w", name, ref.TableID, err)
	}
	if ref.Row >= len(t.Rows) {
		return nil, fmt.Errorf("값 %s 의 원문 표 %s 에는 %d번째 행이 없습니다(행은 0~%d). get_document_table 결과 행의 r 을 넣어 주세요", name, ref.TableID, ref.Row, len(t.Rows)-1)
	}
	row := t.Rows[ref.Row]
	if ref.Col >= len(row) {
		return nil, fmt.Errorf("값 %s 의 원문 표 %s %d번째 행에는 %d번째 칸이 없습니다(칸은 0~%d)", name, ref.TableID, ref.Row, ref.Col, len(row)-1)
	}
	cell := strings.TrimSpace(row[ref.Col])
	var header []string
	if len(t.Rows) > 0 {
		header = t.Rows[0]
	}
	label := DocRowLabel(header, row, ref.Col)
	colName := ""
	if len(t.Rows) > 0 && ref.Col < len(t.Rows[0]) {
		colName = strings.TrimSpace(t.Rows[0][ref.Col])
	}
	if ref.Text != "" && ref.Text != cell && squashSpace(ref.Text) != squashSpace(cell) && !numberAt(cell, ref.Text) {
		return nil, fmt.Errorf("값 %s 의 text %q 가 원문 표 %s %d번째 행 %d번째 칸의 글 %q 와 다릅니다. get_document_table 로 그 칸을 다시 확인해 주세요", name, ref.Text, ref.TableID, ref.Row, ref.Col, clip(cell, 60))
	}
	f, pct, err := docNumber(cell)
	if err != nil {
		return nil, fmt.Errorf("값 %s 의 원문 표 %s %q 행 %q 칸의 글 %q 는 숫자 하나로 읽을 수 없습니다(단위나 낱말이 섞였거나 비었습니다)", name, ref.TableID, clip(label, 40), colName, clip(cell, 40))
	}
	unit := strings.TrimSpace(t.Unit)
	u := unitOf(unit)
	if pct {
		u, unit = units["%"], "%"
	} else if ru, rname, ok := rowUnit(label, u); ok {
		u, unit = ru, rname
	} else if !knownUnit(unit) {
		// 단위를 모르면 배수 1의 개수로 셈하므로, 금액과 섞였을 때 틀린 결과가 조용히 나오지 않게 알린다.
		what := "단위가 적혀 있지 않아"
		if unit != "" {
			what = "단위 " + unit + " 를 몰라"
		}
		r.warn(fmt.Sprintf("%s 는 원문 표에 %s 단위 없는 수로 셈했습니다. 금액이라면 단위를 원문에서 확인해 주세요", name, what))
	}
	// telescope 는 원문 표의 숫자를 검산하지 않는다(FilingDocumentTable). 결과에 늘 그렇다고 남긴다.
	r.warn("원문 표(doc_cell)의 값은 telescope 가 검산하지 않은 글자 그대로의 값입니다. 같은 숫자가 공시 표에 있으면 cell 로 확인하는 편이 안전합니다")
	x := f * u.mult
	parts := []string{"원문 표"}
	if s := strings.TrimSpace(t.Title); s != "" {
		parts = append(parts, s)
	}
	if label != "" && ref.Col != 0 {
		parts = append(parts, label)
	}
	if colName != "" {
		parts = append(parts, colName)
	}
	if unit != "" {
		parts = append(parts, "단위 "+unit)
	}
	if t.Origin == "vlm" {
		parts = append(parts, "그림을 모델이 읽은 표")
		r.warn(fmt.Sprintf("%s 는 그림을 모델이 읽은 원문 표의 값이라 원문과 맞춰 볼 필요가 있습니다", name))
	}
	tid := t.TableID
	if tid == "" {
		tid = ref.TableID
	}
	// 열 이름은 기간이 아니라 출처 글에만 적는다(결과의 기간 칸에 섞이지 않게).
	return []loaded{{dim: u.dim, in: Input{Var: name, Value: x, Unit: unit, Format: formatOfUnit(u),
		Display: inputDisplay(x, u, unit), Source: strings.Join(parts, " · "), TableID: tid, Kind: KindDocCell}}}, nil
}

func squashSpace(s string) string { return strings.Join(strings.Fields(s), " ") }

// knownUnit 은 계산이 아는 단위인지 본다(비었으면 모른다).
func knownUnit(u string) bool {
	k := strings.ReplaceAll(strings.TrimSpace(u), " ", "")
	if k == "" {
		return false
	}
	_, ok := units[k]
	return ok || strings.EqualFold(k, "krw")
}

// DocRowLabel 은 원문 표 한 행의 이름이다. 머리 행에서 첫 칸과 같은 이름(합쳐진 칸)이거나 빈 칸인 앞쪽 열을 이름 열로 보고,
// 그 열들의 글을 col 앞까지 " · "로 잇는다(같은 글이 이어지면 한 번만). col 이 0 이하이면 이름 열을 모두 본다.
// 예: 머리 "잔여만기 | 잔여만기 | 1년 이하", 행 "미상환 잔액 | 공모 | 1,173,360" → "미상환 잔액 · 공모".
// 페이지의 원문 표 카드 안내도 같은 규칙을 쓴다.
func DocRowLabel(header, row []string, col int) string {
	n := 1
	if len(header) > 0 {
		h0 := strings.TrimSpace(header[0])
		for n < len(header) {
			h := strings.TrimSpace(header[n])
			if h != "" && h != h0 {
				break
			}
			n++
		}
	}
	if col > 0 && col < n {
		n = col
	}
	n = min(n, len(row))
	var parts []string
	for _, c := range row[:n] {
		c = strings.TrimSpace(c)
		if c == "" || (len(parts) > 0 && parts[len(parts)-1] == c) {
			continue
		}
		parts = append(parts, c)
	}
	return strings.Join(parts, " · ")
}

// 금액 표 안에서도 표의 단위를 따르지 않는 행이다. 보고서(report.KeepUnit)와 같은 규칙이다.
// report 가 calc 를 쓰므로 가져오지 않고 같은 식을 둔다.
var (
	rowPerShareRe = regexp.MustCompile(`(?i)주당|\b(EPS|BPS|DPS)\b`)
	// "(주)"는 "…수(주)"처럼 수를 세는 이름 끝에 붙었을 때만 단위다("SK브로드밴드(주)"는 회사 이름이다).
	// "%"는 이름 끝이거나 "(%)"일 때만 단위다("무보증사채(3.20%)", "지분 20% 이상 …"은 금액 행이다).
	rowSharesRe  = regexp.MustCompile(`주식\s*수|주식의\s*수|발행주식|수\s*\(주\)\s*$`)
	rowPercentRe = regexp.MustCompile(`\(%\)\s*$|%\s*$|(율|비율)\s*(\([^)]*\))?\s*$`)
	rowTimesRe   = regexp.MustCompile(`배수\s*(\([^)]*\))?\s*$`)
	rowNotPerRe  = regexp.MustCompile(`주\s*당기`) // "보통주 당기순이익"의 "주 당기"는 주당이 아니다
)

// rowUnit 은 금액 표의 행 가운데 주당 금액, 주식 수, 비율, 배수 행의 단위를 돌려준다.
// 주당 금액은 표 단위와 상관없이 원 그대로, 주식 수는 주, 비율은 %, 배수는 배다. 그 밖의 행은 ok 가 거짓이다.
func rowUnit(label string, table unitInfo) (unitInfo, string, bool) {
	if table.dim != 1 {
		return unitInfo{}, "", false
	}
	l := rowNotPerRe.ReplaceAllString(label, "")
	switch {
	case rowPerShareRe.MatchString(l):
		return units["원"], "원", true
	case rowSharesRe.MatchString(l):
		return unitInfo{1, 0, "count"}, "주", true
	case rowPercentRe.MatchString(l):
		return units["%"], "%", true
	case rowTimesRe.MatchString(l):
		return units["배"], "배", true
	}
	return unitInfo{}, "", false
}

// cellNumber 는 표 칸의 값을 숫자로 읽는다. 숫자나 숫자 글을 받는다.
func cellNumber(raw json.RawMessage) (float64, bool) {
	var f *float64
	if json.Unmarshal(raw, &f) == nil {
		if f == nil {
			return 0, false
		}
		return *f, true
	}
	var s string
	if json.Unmarshal(raw, &s) == nil {
		v, err := parseNumber(s)
		return v, err == nil
	}
	return 0, false
}

// delimitedCellAt 은 CSV·TSV 파일의 한 줄을 칸으로 나눠, text 와 같은 칸이 있는지 본다.
// CSV 는 칸을 쉼표로 나누므로 "4.146,40" 의 40 처럼 앞 칸 숫자와 쉼표로 붙은 값을 numberAt 은 천 단위 쉼표로 보고
// 받지 않는다. 칸으로 나눠 보면 온전한 값이다. 따옴표로 감싼 "1,234" 같은 칸도 그대로 맞춘다.
func delimitedCellAt(path, line, text string) bool {
	var sep rune
	switch strings.ToLower(filepath.Ext(path)) {
	case ".csv":
		sep = ','
	case ".tsv":
		sep = '\t'
	default:
		return false
	}
	rd := csv.NewReader(strings.NewReader(line))
	rd.Comma, rd.LazyQuotes, rd.FieldsPerRecord = sep, true, -1
	cells, err := rd.Read()
	if err != nil {
		return false
	}
	for _, c := range cells {
		if strings.TrimSpace(c) == text {
			return true
		}
	}
	return false
}

// numberAt 은 text 가 line 안에 숫자 하나로 온전히 있는지 본다. 더 큰 숫자의 일부(예: "12,345" 의 "2,345",
// "(1,234)" 의 "1,234", "-500" 의 "500", "1.5" 의 "1")는 받지 않는다.
func numberAt(line, text string) bool {
	if text == "" {
		return false
	}
	isD := func(b byte) bool { return b >= '0' && b <= '9' }
	for off := 0; off <= len(line); {
		i := strings.Index(line[off:], text)
		if i < 0 {
			return false
		}
		s, e := off+i, off+i+len(text)
		okL := s == 0
		if !okL {
			b := line[s-1]
			okL = !(isD(b) || b == '.' || b == '-' || b == '(' || (b == ',' && s >= 2 && isD(line[s-2])))
			// 음수 표시(△ ▲ − – —)가 바로 앞이나 빈칸 하나 건너 앞에 있으면 그 표시까지가 숫자다.
			if prev := strings.TrimRight(line[:s], " "); okL && len(line[:s])-len(prev) <= 1 {
				for _, m := range []string{"△", "▲", "▽", "▼", "−", "–", "—"} {
					if strings.HasSuffix(prev, m) {
						okL = false
					}
				}
			}
		}
		okR := e == len(line)
		if !okR {
			b := line[e]
			okR = !(isD(b) || (b == '.' && e+1 < len(line) && isD(line[e+1])) || (b == ',' && e+1 < len(line) && isD(line[e+1])))
		}
		if okL && okR {
			return true
		}
		off = s + 1
	}
	return false
}

// clip 은 글을 n 글자 안으로 줄인다.
func clip(s string, n int) string {
	r := []rune(s)
	if len(r) <= n {
		return s
	}
	return string(r[:n]) + "…"
}
