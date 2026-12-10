package view

import (
	"strconv"
	"strings"
)

// calcBadge 는 계산에 쓴 값의 출처 종류를 사람이 읽는 말로 바꾼다.
var calcBadge = map[string]string{"metric": "주요 지표", "cell": "공시 표 칸", "number": "직접 넣은 값", "internal": "사내 자료"}

// calcLines 는 계산 카드의 내용이다: 식, 표(줄 × 기간, 회사별), 계산에 쓴 값, 주의할 점.
// res 는 calculate 도구의 결과 모양(title, rows, inputs, periods, warnings)이다. 숫자는 결과의 display 를 그대로 쓴다.
func calcLines(res map[string]any, w int, color bool) []string {
	if res == nil {
		return []string{"계산하는 중입니다…"}
	}
	if e := str(res, "error"); e != "" {
		return wrap("계산하지 못했습니다: "+e, w)
	}
	head := func(s string) string {
		if color {
			return bold + s + reset
		}
		return s
	}
	var out []string
	rows := list(res["rows"])

	out = append(out, head("식"))
	for _, r := range rows {
		out = append(out, wrapIndent("  "+str(r, "name")+" = "+str(r, "expr"), w, 4)...)
	}

	// 표의 열: 결과에 나온 기간. 값 하나뿐인 계산은 "값"이다.
	var periods []string
	if ps, ok := res["periods"].([]any); ok {
		for _, p := range ps {
			if s, ok := p.(string); ok {
				periods = append(periods, s)
			}
		}
	}
	if len(periods) == 0 {
		periods = []string{""}
	}
	type line struct {
		name  string
		cells map[string]string
	}
	var lines []line
	for _, r := range rows {
		var order []string
		by := map[string]map[string]string{}
		for _, c := range list(r["cells"]) {
			co := str(c, "company")
			if by[co] == nil {
				by[co] = map[string]string{}
				order = append(order, co)
			}
			by[co][str(c, "period")] = str(c, "display")
		}
		for _, co := range order {
			name := str(r, "name")
			if co != "" {
				name = co + " " + name
			}
			lines = append(lines, line{name, by[co]})
		}
	}
	nameW := 4
	for _, l := range lines {
		nameW = max(nameW, width(l.name))
	}
	nameW = min(nameW, max(10, w/3))
	colW := 4
	for _, p := range periods {
		colW = max(colW, width(p))
		for _, l := range lines {
			colW = max(colW, width(l.cells[p]))
		}
	}
	colW += 2
	// 칸이 모자라면 뒤쪽(최근) 기간부터 보인다.
	fitN := max(1, (w-2-nameW)/colW)
	shown := periods
	if len(shown) > fitN {
		shown = shown[len(shown)-fitN:]
	}
	out = append(out, "", head("표"))
	hd := "  " + fit("", nameW)
	for _, p := range shown {
		if p == "" {
			p = "값"
		}
		hd += pad(p, colW)
	}
	out = append(out, hd)
	for _, l := range lines {
		s := "  " + fit(l.name, nameW)
		for _, p := range shown {
			v := l.cells[p]
			if v == "" {
				v = "—"
			}
			s += pad(v, colW)
		}
		out = append(out, s)
	}
	if len(shown) < len(periods) {
		out = append(out, "  (칸이 좁아 앞의 기간 "+strconv.Itoa(len(periods)-len(shown))+"개는 뺐습니다. 화면을 넓히면 보입니다.)")
	}

	if ins := list(res["inputs"]); len(ins) > 0 {
		out = append(out, "", head("계산에 쓴 값"))
		for _, in := range ins {
			badge := calcBadge[str(in, "kind")]
			if badge == "" {
				badge = str(in, "kind")
			}
			where := strings.TrimSpace(str(in, "company") + " " + str(in, "period"))
			s := "  · [" + badge + "] " + str(in, "var")
			if where != "" {
				s += " " + where
			}
			s += ": " + str(in, "display")
			src := str(in, "source")
			if c := str(in, "cite"); c != "" {
				src += " " + c
			} else if t := str(in, "tableId"); t != "" {
				src += " (표 " + t + ")"
			}
			if src != "" {
				s += " — " + src
			}
			out = append(out, wrapIndent(s, w, 4)...)
		}
	}
	if ws, ok := res["warnings"].([]any); ok && len(ws) > 0 {
		out = append(out, "", head("주의할 점"))
		for _, x := range ws {
			if s, ok := x.(string); ok {
				out = append(out, wrapIndent("  · "+s, w, 4)...)
			}
		}
	}
	if str(res, "internal") != "" {
		out = append(out, "", "사내 자료 값이 들어 있어 이 컴퓨터에서만 계산합니다.")
	}
	return out
}

// pad 는 s 를 오른쪽에 붙여 w 칸으로 만든다(숫자 열을 맞추려고).
func pad(s string, w int) string {
	s = clip(s, w)
	if d := w - width(s); d > 0 {
		return strings.Repeat(" ", d) + s
	}
	return s
}

// wrapIndent 는 첫 줄 뒤의 줄을 n 칸 들여 쓴다.
func wrapIndent(s string, w, n int) []string {
	ls := wrap(s, w)
	if len(ls) <= 1 {
		return ls
	}
	out := []string{ls[0]}
	for _, l := range wrap(strings.Join(ls[1:], ""), w-n) {
		out = append(out, strings.Repeat(" ", n)+l)
	}
	return out
}
