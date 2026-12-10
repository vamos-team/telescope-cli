// Package calc 는 에이전트가 머릿속으로 계산하지 않게 하는 계산 규격(spec)과 계산기다.
// 에이전트는 값의 출처(vars)와 식(rows)만 주고, 값은 도구가 telescope 에서 직접 읽어 계산한다.
// 결과에는 식, 쓴 값과 근거, 읽기 좋은 단위가 붙는다. 계산 도구, 보고서 칸, 내 컴퓨터 페이지의 계산 카드가 함께 쓴다.
//
// 이 패키지는 report 를 import 하지 않는다(report 가 calc 를 import 한다).
package calc

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"regexp"
	"sort"
	"strings"
)

// 한도.
const (
	MaxVars      = 8
	MaxRows      = 6
	MaxCompanies = 4
	MaxPeriods   = 24
	maxRowName   = 40
	maxExpr      = 200
	maxTitle     = 80
	maxNote      = 100
	maxText      = 60
)

// DefaultCompanies 는 metric 의 회사를 비웠을 때 쓰는 세 회사다.
var DefaultCompanies = []string{"SKT", "KT", "LGU+"}

// Spec 은 계산 하나의 규격이다. 카드와 보고서는 결과가 아니라 이것을 저장하고, 볼 때마다 다시 계산한다.
type Spec struct {
	Title string             `json:"title,omitempty"`
	Vars  map[string]VarSpec `json:"vars"`
	Rows  []RowSpec          `json:"rows"`
	Chart *ChartSpec         `json:"chart,omitempty"`
}

// VarSpec 은 값의 출처 하나다. metric, cell, doc_cell, number, internal 가운데 꼭 하나를 쓴다.
type VarSpec struct {
	// metric: telescope 주요 지표
	Metric    string   `json:"metric,omitempty"`
	Companies []string `json:"companies,omitempty"`
	From      string   `json:"from,omitempty"`
	To        string   `json:"to,omitempty"`
	Freq      string   `json:"freq,omitempty"`  // year(기본) | quarter
	Basis     string   `json:"basis,omitempty"` // consolidated(기본) | separate
	// cell: 공시 표 칸 하나
	Cell *CellRef `json:"cell,omitempty"`
	// doc_cell: 원문 표(공시 원문·IR 자료 안의 표) 칸 하나
	DocCell *DocCellRef `json:"doc_cell,omitempty"`
	// number: 사용자가 말한 숫자
	Number *float64 `json:"number,omitempty"`
	// internal: 사내 자료 파일의 한 줄
	Internal *InternalRef `json:"internal,omitempty"`
	// number·internal 의 단위와 설명
	Unit string `json:"unit,omitempty"`
	Note string `json:"note,omitempty"`
}

// CellRef 는 공시 표 칸 하나다. Row 는 표의 행 번호 r, Col 은 값 열의 순서(0부터)다.
type CellRef struct {
	TableID string `json:"tableId"`
	Row     int    `json:"row"`
	Col     int    `json:"col"`
}

// DocCellRef 는 원문 표(번호에 # 이 든 표) 칸 하나다. Row 는 get_document_table 결과 행의 r(표 전체에서의 행 번호, 0 은 머리 행),
// Col 은 그 행의 칸 순번(0부터, 첫 칸은 보통 이름)이다. Text 는 그 칸의 글이고, 도구가 다시 읽은 칸과 맞는지 확인한다.
// table_id 로 와도 받는다(tableId 로 옮겨 둔다).
type DocCellRef struct {
	TableID  string `json:"tableId"`
	TableID2 string `json:"table_id,omitempty"`
	Row      int    `json:"row"`
	Col      int    `json:"col"`
	Text     string `json:"text,omitempty"`
}

// InternalRef 는 사내 자료 폴더 안 파일의 한 줄이다. Text 는 그 줄에 실제로 있는 숫자 글이다.
type InternalRef struct {
	Path string `json:"path"`
	Line int    `json:"line"`
	Text string `json:"text"`
}

// RowSpec 은 계산할 줄 하나다. Format 은 amount, percent, number, times 가운데 하나다.
type RowSpec struct {
	Name   string `json:"name"`
	Expr   string `json:"expr"`
	Format string `json:"format,omitempty"`
}

// ChartSpec 은 그림 정보다. Type 은 lines, bars, combo, none 가운데 하나다.
type ChartSpec struct {
	Type  string `json:"type,omitempty"`
	Title string `json:"title,omitempty"`
}

// 값의 종류.
const (
	KindMetric   = "metric"
	KindCell     = "cell"
	KindDocCell  = "doc_cell"
	KindNumber   = "number"
	KindInternal = "internal"
)

// 줄의 형식.
const (
	FormatAmount  = "amount"
	FormatPercent = "percent"
	FormatNumber  = "number"
	FormatTimes   = "times"
)

// Kind 는 출처의 종류다.
func (v VarSpec) Kind() string {
	switch {
	case v.Metric != "":
		return KindMetric
	case v.Cell != nil:
		return KindCell
	case v.DocCell != nil:
		return KindDocCell
	case v.Number != nil:
		return KindNumber
	case v.Internal != nil:
		return KindInternal
	}
	return ""
}

var (
	reVarName = regexp.MustCompile(`^[A-Za-z][A-Za-z0-9_]{0,19}$`)
	rePeriod  = regexp.MustCompile(`^[0-9]{4}(Q[1-4])?$`)
)

// Parse 는 JSON 을 읽어 모양·한도·이름·식의 문법을 검사한다. 서버를 부르지 않는다.
// {"spec": {...}} 처럼 한 겹 감싼 모양도 받는다.
func Parse(raw json.RawMessage) (*Spec, error) {
	raw = bytes.TrimSpace(raw)
	if len(raw) == 0 || raw[0] != '{' {
		return nil, errors.New("계산 규격은 {\"vars\": {...}, \"rows\": [...]} 모양의 JSON 이어야 합니다")
	}
	var wrap struct {
		Spec json.RawMessage `json:"spec"`
	}
	if json.Unmarshal(raw, &wrap) == nil && len(bytes.TrimSpace(wrap.Spec)) > 0 && string(bytes.TrimSpace(wrap.Spec)) != "null" {
		var probe map[string]json.RawMessage
		_ = json.Unmarshal(raw, &probe)
		if _, has := probe["vars"]; !has {
			raw = wrap.Spec
		}
	}
	d := json.NewDecoder(bytes.NewReader(raw))
	d.DisallowUnknownFields()
	var sp Spec
	if err := d.Decode(&sp); err != nil {
		return nil, jsonErr(err)
	}
	if err := sp.Validate(); err != nil {
		return nil, err
	}
	return &sp, nil
}

// jsonErr 는 JSON 해석 오류를 한국어로 옮긴다.
func jsonErr(err error) error {
	msg := err.Error()
	if f, ok := strings.CutPrefix(msg, "json: unknown field "); ok {
		return fmt.Errorf("계산 규격에 모르는 항목 %s 이 있습니다. 쓸 수 있는 항목은 도구 설명을 봐 주세요", f)
	}
	var te *json.UnmarshalTypeError
	if errors.As(err, &te) {
		return fmt.Errorf("계산 규격의 %s 항목의 모양이 맞지 않습니다(%s 가 와야 합니다)", te.Field, kindName(te.Type.Kind().String()))
	}
	return errors.New("계산 규격의 JSON 을 읽지 못했습니다: " + msg)
}

func kindName(k string) string {
	switch k {
	case "string":
		return "글"
	case "int", "int64", "float64":
		return "숫자"
	case "slice":
		return "목록"
	case "map", "struct", "ptr":
		return "객체"
	}
	return k
}

// Validate 는 규격을 검사하고 기본값을 채운다. 식을 해석해 모르는 이름이나 함수를 찾는다.
func (sp *Spec) Validate() error {
	_, err := sp.compile()
	return err
}

// compile 은 검사하고 줄마다 식의 나무를 돌려준다.
func (sp *Spec) compile() ([]node, error) {
	sp.Title = strings.TrimSpace(sp.Title)
	if n := len([]rune(sp.Title)); n > maxTitle {
		return nil, fmt.Errorf("title 은 %d자 안으로 넣어 주세요", maxTitle)
	}
	if len(sp.Vars) == 0 {
		return nil, errors.New("vars 에 값의 출처를 하나 이상 넣어 주세요")
	}
	if len(sp.Vars) > MaxVars {
		return nil, fmt.Errorf("vars 는 %d개까지입니다. 지금 %d개입니다", MaxVars, len(sp.Vars))
	}
	for _, name := range sp.varNames() {
		if !reVarName.MatchString(name) {
			return nil, fmt.Errorf("값 이름 %q 는 영문자로 시작하는 영문자·숫자·_ 20자 이내여야 합니다", name)
		}
		if _, fn := funcs[strings.ToLower(name)]; fn {
			return nil, fmt.Errorf("값 이름 %q 는 함수 이름과 같아 쓸 수 없습니다", name)
		}
		v := sp.Vars[name]
		if err := v.normalize(name); err != nil {
			return nil, err
		}
		sp.Vars[name] = v
	}
	if len(sp.Rows) == 0 {
		return nil, errors.New("rows 에 계산할 줄을 하나 이상 넣어 주세요")
	}
	if len(sp.Rows) > MaxRows {
		return nil, fmt.Errorf("rows 는 %d줄까지입니다. 지금 %d줄입니다", MaxRows, len(sp.Rows))
	}
	trees := make([]node, len(sp.Rows))
	for i := range sp.Rows {
		r := &sp.Rows[i]
		r.Name, r.Expr, r.Format = strings.TrimSpace(r.Name), strings.TrimSpace(r.Expr), strings.ToLower(strings.TrimSpace(r.Format))
		if r.Name == "" {
			return nil, fmt.Errorf("rows 의 %d번째 줄에 name 을 넣어 주세요", i+1)
		}
		if len([]rune(r.Name)) > maxRowName {
			return nil, fmt.Errorf("줄 이름 %q 는 %d자 안으로 넣어 주세요", r.Name, maxRowName)
		}
		if r.Expr == "" {
			return nil, fmt.Errorf("%q 줄에 expr(식)을 넣어 주세요", r.Name)
		}
		if len([]rune(r.Expr)) > maxExpr {
			return nil, fmt.Errorf("%q 줄의 식은 %d자 안으로 넣어 주세요", r.Name, maxExpr)
		}
		switch r.Format {
		case "", FormatAmount, FormatPercent, FormatNumber, FormatTimes:
		default:
			return nil, fmt.Errorf("%q 줄의 format 은 amount, percent, number, times 가운데 하나여야 합니다", r.Name)
		}
		t, err := parseExpr(r.Expr)
		if err != nil {
			return nil, fmt.Errorf("%q 줄의 식을 읽지 못했습니다: %w", r.Name, err)
		}
		for _, name := range refs(t) {
			if _, ok := sp.Vars[name]; !ok {
				return nil, fmt.Errorf("%q 줄의 식에 쓴 %s 라는 값이 vars 에 없습니다", r.Name, name)
			}
		}
		trees[i] = t
	}
	if sp.Chart != nil {
		sp.Chart.Type = strings.ToLower(strings.TrimSpace(sp.Chart.Type))
		sp.Chart.Title = strings.TrimSpace(sp.Chart.Title)
		switch sp.Chart.Type {
		case "", "lines", "bars", "combo", "none":
		default:
			return nil, errors.New("chart.type 은 lines, bars, combo, none 가운데 하나여야 합니다")
		}
		if len([]rune(sp.Chart.Title)) > maxTitle {
			return nil, fmt.Errorf("chart.title 은 %d자 안으로 넣어 주세요", maxTitle)
		}
	}
	return trees, nil
}

func (sp *Spec) varNames() []string {
	names := make([]string, 0, len(sp.Vars))
	for k := range sp.Vars {
		names = append(names, k)
	}
	sort.Strings(names)
	return names
}

// normalize 는 출처 하나를 검사하고 기본값을 채운다.
func (v *VarSpec) normalize(name string) error {
	n := 0
	for _, has := range []bool{v.Metric != "", v.Cell != nil, v.DocCell != nil, v.Number != nil, v.Internal != nil} {
		if has {
			n++
		}
	}
	if n != 1 {
		return fmt.Errorf("값 %s 에는 metric, cell, doc_cell, number, internal 가운데 꼭 하나만 넣어 주세요", name)
	}
	v.Unit = strings.TrimSpace(v.Unit)
	v.Note = strings.TrimSpace(v.Note)
	switch v.Kind() {
	case KindMetric:
		v.Metric = strings.TrimSpace(v.Metric)
		if v.Cell != nil || v.Unit != "" || v.Note != "" {
			return fmt.Errorf("값 %s 는 metric 이라 unit, note 를 넣지 않습니다(단위는 telescope 가 줍니다)", name)
		}
		var cs []string
		seen := map[string]bool{}
		for _, c := range v.Companies {
			c = company(c)
			if c != "" && !seen[c] {
				seen[c] = true
				cs = append(cs, c)
			}
		}
		if len(cs) == 0 {
			cs = append([]string(nil), DefaultCompanies...)
		}
		if len(cs) > MaxCompanies {
			return fmt.Errorf("값 %s 의 회사는 %d곳까지입니다", name, MaxCompanies)
		}
		v.Companies = cs
		switch f := strings.ToLower(strings.TrimSpace(v.Freq)); f {
		case "", "year", "annual", "연간":
			v.Freq = "year"
		case "quarter", "분기":
			v.Freq = "quarter"
		default:
			return fmt.Errorf("값 %s 의 freq 는 year 또는 quarter 여야 합니다", name)
		}
		switch b := strings.ToLower(strings.TrimSpace(v.Basis)); b {
		case "", "consolidated", "연결":
			v.Basis = "consolidated"
		case "separate", "별도":
			v.Basis = "separate"
		default:
			return fmt.Errorf("값 %s 의 basis 는 consolidated(연결) 또는 separate(별도)여야 합니다", name)
		}
		v.From, v.To = strings.ToUpper(strings.TrimSpace(v.From)), strings.ToUpper(strings.TrimSpace(v.To))
		for _, p := range [][2]string{{"from", v.From}, {"to", v.To}} {
			if p[1] == "" {
				continue
			}
			if !rePeriod.MatchString(p[1]) {
				return fmt.Errorf("값 %s 의 %s 는 \"2025\" 또는 \"2025Q1\" 모양으로 넣어 주세요", name, p[0])
			}
			if v.Freq == "year" && len(p[1]) != 4 {
				return fmt.Errorf("값 %s 는 연간(freq year)이라 %s 를 \"2025\"처럼 연도로 넣어 주세요", name, p[0])
			}
		}
		if v.From != "" && v.To != "" {
			lo, hi := bound(v.From, true), bound(v.To, false)
			if lo > hi {
				return fmt.Errorf("값 %s 의 from 이 to 보다 뒤입니다", name)
			}
			if cnt := spanCount(v.From, v.To, v.Freq); cnt > MaxPeriods {
				return fmt.Errorf("값 %s 의 기간이 %d개로 %d개를 넘습니다. from·to 로 좁혀 주세요", name, cnt, MaxPeriods)
			}
		}
	case KindCell:
		c := v.Cell
		c.TableID = strings.TrimSpace(c.TableID)
		if c.TableID == "" {
			return fmt.Errorf("값 %s 의 cell.tableId 를 넣어 주세요", name)
		}
		if strings.Contains(c.TableID, "#") {
			return fmt.Errorf("값 %s 의 표 번호에 \"#\"이 있습니다. 원문 표의 칸은 cell 이 아니라 doc_cell 로 넣어 주세요", name)
		}
		if c.Row < 0 || c.Col < 0 {
			return fmt.Errorf("값 %s 의 cell.row 와 cell.col 은 0 이상이어야 합니다", name)
		}
		if v.Unit != "" || v.Note != "" || len(v.Companies) > 0 || v.From != "" || v.To != "" || v.Freq != "" || v.Basis != "" {
			return fmt.Errorf("값 %s 는 cell 이라 tableId, row, col 만 넣습니다(단위는 표에서 읽습니다)", name)
		}
	case KindDocCell:
		c := v.DocCell
		if c.TableID == "" {
			c.TableID = c.TableID2
		}
		c.TableID2 = ""
		c.TableID, c.Text = strings.TrimSpace(c.TableID), strings.TrimSpace(c.Text)
		if c.TableID == "" {
			return fmt.Errorf("값 %s 의 doc_cell.tableId 를 넣어 주세요", name)
		}
		if !strings.Contains(c.TableID, "#") {
			return fmt.Errorf("값 %s 의 표 번호에 \"#\"이 없습니다. 공시 표의 칸은 doc_cell 이 아니라 cell 로 넣어 주세요", name)
		}
		if c.Row < 1 || c.Col < 0 {
			return fmt.Errorf("값 %s 의 doc_cell.row 는 1 이상(0 은 머리 행), col 은 0 이상이어야 합니다", name)
		}
		if c.Text == "" {
			// 행 번호를 잘못 옮기면 다른 행의 값을 읽으므로, 그 칸의 글을 함께 받아 맞춰 본다.
			return fmt.Errorf("값 %s 의 doc_cell.text 에 그 칸의 글(get_document_table 에서 읽은 숫자 글 그대로)을 넣어 주세요. 도구가 그 칸을 다시 읽어 맞는지 확인합니다", name)
		}
		if len([]rune(c.Text)) > maxText {
			return fmt.Errorf("값 %s 의 doc_cell.text 는 그 칸의 숫자 글만 넣어 주세요", name)
		}
		if v.Unit != "" || v.Note != "" || len(v.Companies) > 0 || v.From != "" || v.To != "" || v.Freq != "" || v.Basis != "" {
			return fmt.Errorf("값 %s 는 doc_cell 이라 tableId, row, col, text 만 넣습니다(단위는 표에서 읽습니다)", name)
		}
	case KindNumber, KindInternal:
		if len(v.Companies) > 0 || v.From != "" || v.To != "" || v.Freq != "" || v.Basis != "" {
			return fmt.Errorf("값 %s 에는 companies, from, to, freq, basis 를 넣지 않습니다", name)
		}
		if _, ok := units[v.Unit]; !ok && v.Unit != "" {
			return fmt.Errorf("값 %s 의 unit %q 는 쓸 수 없습니다. 원, 천원, 백만원, 억원, 십억원, 조원, %%, 배 가운데 하나이거나 비워 주세요", name, v.Unit)
		}
		if len([]rune(v.Note)) > maxNote {
			return fmt.Errorf("값 %s 의 note 는 %d자 안으로 넣어 주세요", name, maxNote)
		}
		if v.Kind() == KindNumber {
			if v.Note == "" {
				return fmt.Errorf("값 %s 는 직접 넣은 숫자라 note 에 어디서 온 값인지 적어 주세요", name)
			}
			break
		}
		in := v.Internal
		in.Path, in.Text = strings.TrimSpace(in.Path), strings.TrimSpace(in.Text)
		if in.Path == "" || in.Line < 1 || in.Text == "" {
			return fmt.Errorf("값 %s 의 internal 에 path, line(1부터), text 를 모두 넣어 주세요", name)
		}
		if len([]rune(in.Text)) > maxText {
			return fmt.Errorf("값 %s 의 internal.text 는 그 줄의 숫자 부분만 넣어 주세요", name)
		}
		if _, err := parseNumber(in.Text); err != nil {
			return fmt.Errorf("값 %s 의 internal.text %q 를 숫자로 읽지 못했습니다", name, in.Text)
		}
	}
	return nil
}

// company 는 회사 표기를 telescope 의 표기로 맞춘다. 모르는 표기는 그대로 둔다(검증은 서버가 한다).
func company(s string) string {
	t := strings.TrimSpace(s)
	switch strings.ToUpper(strings.Join(strings.Fields(t), "")) {
	case "SKT", "SK텔레콤", "SKTELECOM":
		return "SKT"
	case "KT", "케이티":
		return "KT"
	case "LGU+", "LGU", "LG유플러스", "LGUPLUS", "엘지유플러스":
		return "LGU+"
	case "SK브로드밴드", "SKB":
		return "SK브로드밴드"
	}
	return t
}
