package calc

import (
	"fmt"
	"math"
	"sort"
	"strings"
)

// key 는 계열의 칸 하나(회사, 기간)다.
type key struct{ company, label string }

// num 은 칸 하나의 값과, 그 값을 계산하는 데 쓴 입력의 번호다.
type num struct {
	v  *float64
	in []int
}

// val 은 식의 값이다. series 가 거짓이면 one 하나(스칼라)이고, 참이면 칸마다 값이 있다.
type val struct {
	dim    int
	series bool
	one    num
	cells  map[key]num
	// pct 는 단위가 %인 값(퍼센트 포인트, 5% 는 5)의 이름이다. 100으로 나누면 지운다.
	pct string
	// pctMul 은 금액에 % 값을 곱한 뒤 아직 100으로 나누지 않은 값에 쓰인 % 값의 이름이다.
	pctMul string
}

func fp(f float64) *float64 { return &f }

// merge 는 정렬된 번호 목록 둘을 합친다.
func merge(a, b []int) []int {
	if len(a) == 0 {
		return b
	}
	if len(b) == 0 {
		return a
	}
	out := make([]int, 0, len(a)+len(b))
	i, j := 0, 0
	for i < len(a) || j < len(b) {
		var x int
		switch {
		case j >= len(b) || (i < len(a) && a[i] < b[j]):
			x = a[i]
			i++
		case i >= len(a) || b[j] < a[i]:
			x = b[j]
			j++
		default:
			x = a[i]
			i++
			j++
		}
		if len(out) == 0 || out[len(out)-1] != x {
			out = append(out, x)
		}
	}
	return out
}

// evaluator 는 줄 하나를 계산한다.
type evaluator struct {
	vars map[string]val
	row  string
	warn func(string)
}

func dimName(d int) string {
	switch d {
	case 0:
		return "비율·수"
	case 1:
		return "금액"
	}
	if d > 1 {
		return "금액을 곱한 값"
	}
	return "금액으로 나눈 값"
}

func (e *evaluator) eval(n node) (val, error) {
	switch t := n.(type) {
	case numNode:
		return val{one: num{v: fp(t.v)}}, nil
	case refNode:
		v, ok := e.vars[t.name]
		if !ok {
			return val{}, fmt.Errorf("%s 라는 값이 vars 에 없습니다", t.name)
		}
		return v, nil
	case negNode:
		x, err := e.eval(t.x)
		if err != nil {
			return val{}, err
		}
		out := mapVal(x, x.dim, func(_ key, a num) num {
			if a.v == nil {
				return a
			}
			return num{v: fp(-*a.v), in: a.in}
		})
		out.pct, out.pctMul = x.pct, x.pctMul
		return out, nil
	case binNode:
		l, err := e.eval(t.l)
		if err != nil {
			return val{}, err
		}
		r, err := e.eval(t.r)
		if err != nil {
			return val{}, err
		}
		lit := math.NaN()
		if n, ok := t.r.(numNode); ok {
			lit = n.v
		}
		return e.bin(t.op, l, r, lit)
	case callNode:
		return e.call(t)
	}
	return val{}, fmt.Errorf("식을 계산하지 못했습니다")
}

func mapVal(x val, dim int, f func(key, num) num) val {
	out := val{dim: dim, series: x.series}
	if !x.series {
		out.one = f(key{}, x.one)
		return out
	}
	out.cells = make(map[key]num, len(x.cells))
	for k, c := range x.cells {
		out.cells[k] = f(k, c)
	}
	return out
}

// pctWarn 은 % 값을 비율처럼 쓴 것 같을 때 알린다.
func (e *evaluator) pctWarn(name, how string) {
	e.warn(fmt.Sprintf("%q 줄의 %s 는 %% 값(퍼센트 포인트, 5%% 는 5)인데 %s. 비율로 쓰려면 100으로 나눠 주세요(예: rev * (1 + g / 100)). 퍼센트 포인트 그대로 쓰려던 것이면 이 알림은 넘겨도 됩니다", e.row, name, how))
}

// bin 은 두 값을 셈한다. lit 은 오른쪽이 숫자 글이면 그 값, 아니면 NaN 이다.
func (e *evaluator) bin(op byte, l, r val, lit float64) (val, error) {
	dim := l.dim
	pct, pctMul := "", ""
	switch op {
	case '+', '-':
		if l.dim != r.dim {
			if (l.dim == 1 && r.dim == 0) || (l.dim == 0 && r.dim == 1) {
				return val{}, fmt.Errorf("금액과 비율을 더하거나 뺄 수 없습니다. 같은 종류끼리만 더하고 뺍니다(숫자를 금액에 더하려면 unit 이 있는 number 값을 씁니다)")
			}
			return val{}, fmt.Errorf("%s 과 %s 을 더하거나 뺄 수 없습니다", dimName(l.dim), dimName(r.dim))
		}
		switch {
		case l.pct != "" && r.pct != "":
			pct = l.pct
		case l.pct != "" && r.dim == 0:
			e.pctWarn(l.pct, "% 가 아닌 수와 더하거나 뺐습니다")
		case r.pct != "" && l.dim == 0:
			e.pctWarn(r.pct, "% 가 아닌 수와 더하거나 뺐습니다")
		}
		pctMul = l.pctMul
		if pctMul == "" {
			pctMul = r.pctMul
		}
	case '*':
		dim = l.dim + r.dim
		switch {
		case l.pctMul != "":
			pctMul = l.pctMul
		case r.pctMul != "":
			pctMul = r.pctMul
		case l.pct != "" && r.dim == 1:
			pctMul = l.pct
		case r.pct != "" && l.dim == 1:
			pctMul = r.pct
		}
		switch {
		case lit == 0.01:
			pctMul = ""
		case pctMul == "" && r.dim == 0 && l.dim == 0:
			switch {
			case l.pct != "" && r.pct == "":
				pct = l.pct
			case r.pct != "" && l.pct == "":
				pct = r.pct
			case l.pct == "" && r.pct == "" && lit == 100:
				pct = "100을 곱한 값"
			}
		}
	case '/':
		dim = l.dim - r.dim
		if lit != 100 {
			pctMul = l.pctMul
			if r.dim == 0 && r.pct == "" {
				pct = l.pct
			}
		}
	}
	f := func(k key, a, b num) num {
		in := merge(a.in, b.in)
		if a.v == nil || b.v == nil {
			return num{in: in}
		}
		x, y := *a.v, *b.v
		var z float64
		switch op {
		case '+':
			z = x + y
		case '-':
			z = x - y
		case '*':
			z = x * y
		case '/':
			if y == 0 {
				e.zero(k)
				return num{in: in}
			}
			z = x / y
		}
		return num{v: fp(z), in: in}
	}
	out := combine(l, r, dim, f)
	out.pct, out.pctMul = pct, pctMul
	return out, nil
}

// combine 은 두 값을 칸마다 맞춰 계산한다. 스칼라는 모든 칸에 퍼지고, 한쪽에 없는 칸은 값 없음이다.
func combine(l, r val, dim int, f func(key, num, num) num) val {
	if !l.series && !r.series {
		return val{dim: dim, one: f(key{}, l.one, r.one)}
	}
	out := val{dim: dim, series: true, cells: map[key]num{}}
	get := func(x val, k key) num {
		if !x.series {
			return x.one
		}
		return x.cells[k]
	}
	for _, x := range []val{l, r} {
		if !x.series {
			continue
		}
		for k := range x.cells {
			if _, done := out.cells[k]; !done {
				out.cells[k] = f(k, get(l, k), get(r, k))
			}
		}
	}
	return out
}

func (e *evaluator) zero(k key) {
	where := ""
	if k.company != "" || k.label != "" {
		where = fmt.Sprintf(" %s %s 칸에서", k.company, k.label)
	}
	e.warn(fmt.Sprintf("%q 줄의%s 0으로 나누게 되어 값을 비웠습니다", e.row, where))
}

// byCompany 는 계열의 칸을 회사마다 기간 순으로 모은다. 기간이 아닌 이름(합계 등)이 있으면 거짓이다.
func byCompany(x val) (map[string][]string, bool) {
	out := map[string][]string{}
	for k := range x.cells {
		if _, ok := parsePeriod(k.label); !ok {
			return nil, false
		}
		out[k.company] = append(out[k.company], k.label)
	}
	for _, ls := range out {
		sortLabels(ls)
	}
	return out, true
}

func (e *evaluator) call(t callNode) (val, error) {
	args := make([]val, len(t.args))
	for i, a := range t.args {
		if t.fn == "lag" && i == 1 {
			continue
		}
		v, err := e.eval(a)
		if err != nil {
			return val{}, err
		}
		args[i] = v
	}
	if t.fn == "share" {
		a, b := args[0], args[1]
		if a.dim != b.dim {
			return val{}, fmt.Errorf("share(a, b) 의 두 값은 같은 종류여야 합니다(지금 %s 과 %s)", dimName(a.dim), dimName(b.dim))
		}
		out := combine(a, b, 0, func(k key, x, y num) num {
			in := merge(x.in, y.in)
			if x.v == nil || y.v == nil {
				return num{in: in}
			}
			if *y.v == 0 {
				e.zero(k)
				return num{in: in}
			}
			return num{v: fp(*x.v / *y.v * 100), in: in}
		})
		out.pct = "share(…)"
		return out, nil
	}
	x := args[0]
	if !x.series {
		return val{}, fmt.Errorf("%s 에는 기간이 있는 값(metric)을 넣어 주세요. 값 하나에는 기간의 앞뒤가 없습니다", t.fn)
	}
	per, ok := byCompany(x)
	if !ok {
		return val{}, fmt.Errorf("%s 안에 cagr·sum·avg 의 결과를 넣을 수 없습니다", t.fn)
	}
	out := val{dim: x.dim, series: true, cells: map[key]num{}}
	if t.fn == "diff" || t.fn == "lag" || t.fn == "sum" || t.fn == "avg" {
		out.pct, out.pctMul = x.pct, x.pctMul
	}
	switch t.fn {
	case "growth", "yoy", "diff", "lag":
		back := 1
		if t.fn == "lag" {
			back = int(t.args[1].(numNode).v)
		}
		if t.fn == "growth" || t.fn == "yoy" {
			out.dim = 0
			out.pct, out.pctMul = t.fn+"(…)", ""
		}
		for k, cur := range x.cells {
			p, _ := parsePeriod(k.label)
			n := back
			if t.fn == "yoy" && p.Q != 0 {
				n = 4
			}
			pk := key{k.company, p.shift(-n).String()}
			prev := x.cells[pk]
			if t.fn == "lag" {
				out.cells[k] = prev
				continue
			}
			in := merge(cur.in, prev.in)
			if cur.v == nil || prev.v == nil {
				out.cells[k] = num{in: in}
				continue
			}
			switch t.fn {
			case "diff":
				out.cells[k] = num{v: fp(*cur.v - *prev.v), in: in}
			default:
				if *prev.v == 0 {
					e.zero(k)
					out.cells[k] = num{in: in}
					continue
				}
				if *prev.v < 0 {
					e.warn(fmt.Sprintf("%q 줄의 %s %s 는 비교하는 앞 기간(%s) 값이 음수라 증감률을 낼 수 없어 비웠습니다. 흑자 전환이나 적자 폭은 diff 로 보십시오", e.row, k.company, k.label, pk.label))
					out.cells[k] = num{in: in}
					continue
				}
				out.cells[k] = num{v: fp((*cur.v / *prev.v - 1) * 100), in: in}
			}
		}
	case "cagr", "sum", "avg":
		var all []string
		for k := range x.cells {
			all = append(all, k.label)
		}
		sortLabels(all)
		span := all[0] + "~" + all[len(all)-1]
		expect := spanPeriods(all)
		cos := make([]string, 0, len(per))
		for c := range per {
			cos = append(cos, c)
		}
		sort.Strings(cos)
		for _, co := range cos {
			ls := per[co]
			var have []string
			for _, l := range ls {
				if x.cells[key{co, l}].v != nil {
					have = append(have, l)
				}
			}
			if t.fn == "cagr" {
				out.dim = 0
				out.pct, out.pctMul = "cagr(…)", ""
				label := span
				if len(have) > 0 {
					label = have[0] + "~" + have[len(have)-1]
				}
				k := key{co, label}
				if len(have) < 2 {
					out.cells[k] = num{}
					continue
				}
				f, l := x.cells[key{co, have[0]}], x.cells[key{co, have[len(have)-1]}]
				pf, _ := parsePeriod(have[0])
				pl, _ := parsePeriod(have[len(have)-1])
				in := merge(f.in, l.in)
				n := years(pf, pl)
				if *f.v <= 0 || *l.v < 0 || n <= 0 {
					if *f.v <= 0 || *l.v < 0 {
						e.warn(fmt.Sprintf("%q 줄의 %s 는 처음 값이 0 이하이거나 마지막 값이 음수라 연평균 성장률을 낼 수 없어 비웠습니다", e.row, co))
					}
					out.cells[k] = num{in: in}
					continue
				}
				out.cells[k] = num{v: fp((math.Pow(*l.v / *f.v, 1/n) - 1) * 100), in: in}
				continue
			}
			suffix := " 합계"
			if t.fn == "avg" {
				suffix = " 평균"
			}
			k := key{co, span + suffix}
			if len(have) > 0 {
				haveSet := map[string]bool{}
				for _, l := range have {
					haveSet[l] = true
				}
				var miss []string
				for _, l := range expect {
					if !haveSet[l] {
						miss = append(miss, l)
					}
				}
				if len(miss) > 0 {
					e.warn(fmt.Sprintf("%q 줄의 %s 는 %s 에 값이 없어 그 %d개 기간을 빼고 %d개 기간(%s)으로 %s 를 냈습니다. 다른 회사와 기간 수가 달라 그대로 견줄 수 없습니다",
						e.row, co, strings.Join(miss, ", "), len(miss), len(have), strings.Join(have, ", "), map[string]string{"sum": "합계", "avg": "평균"}[t.fn]))
				}
			}
			if len(have) == 0 {
				out.cells[k] = num{}
				continue
			}
			s := 0.0
			var in []int
			for _, l := range have {
				c := x.cells[key{co, l}]
				s += *c.v
				in = merge(in, c.in)
			}
			if t.fn == "avg" {
				s /= float64(len(have))
			}
			out.cells[k] = num{v: fp(s), in: in}
		}
	}
	return out, nil
}

// spanPeriods 는 정렬된 기간 이름의 처음부터 끝까지 빠짐없는 기간 목록이다.
// 연간과 분기가 섞여 있으면 나온 이름만 겹치지 않게 돌려준다.
func spanPeriods(sorted []string) []string {
	var uniq []string
	for _, l := range sorted {
		if len(uniq) == 0 || uniq[len(uniq)-1] != l {
			uniq = append(uniq, l)
		}
	}
	if len(uniq) == 0 {
		return nil
	}
	a, _ := parsePeriod(uniq[0])
	b, _ := parsePeriod(uniq[len(uniq)-1])
	if (a.Q == 0) != (b.Q == 0) {
		return uniq
	}
	for _, l := range uniq {
		if p, _ := parsePeriod(l); (p.Q == 0) != (a.Q == 0) {
			return uniq
		}
	}
	var out []string
	for p := a; len(out) <= 4*MaxPeriods; p = p.shift(1) {
		out = append(out, p.String())
		if p == b {
			break
		}
	}
	return out
}

// finish 는 줄 하나의 결과를 마지막으로 살핀다. 금액에 % 값을 곱하고 100으로 나누지 않았으면 알린다.
func (e *evaluator) finish(v val) {
	if v.pctMul != "" {
		e.pctWarn(v.pctMul, "금액에 곱한 뒤 100으로 나누지 않아 결과가 100배 클 수 있습니다")
	}
}
