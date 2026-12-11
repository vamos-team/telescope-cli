// Package chat 은 stella 의 대화 화면이다. 질문을 받고, 에이전트가 하는 일을 한 줄씩 보여 주고, 답을 읽기 좋게 그린다.
package chat

import (
	"regexp"
	"strings"

	"stella/internal/prose"
)

// 색. 터미널이 아니면 모두 빈 글이다. warn 은 오류와 주의(주황)이고, 로고 별의 노랑은 장식에만 쓴다.
type style struct{ bold, dim, accent, ok, warn, mark, reset string }

func newStyle(color bool) style {
	if !color {
		return style{}
	}
	return style{bold: "\033[1m", dim: "\033[2m", accent: "\033[38;5;111m", ok: "\033[38;5;151m", warn: "\033[38;5;209m", mark: "\033[48;5;229m\033[38;5;16m", reset: "\033[0m"}
}

// width 는 화면에서 차지하는 칸 수다. 한글과 한자, 전각 문자는 두 칸.
func width(s string) int {
	n := 0
	for _, r := range s {
		switch {
		case r == 0x200d || (r >= 0x300 && r <= 0x36f):
		case r >= 0x1100 && (r <= 0x115f || (r >= 0x2e80 && r <= 0xa4cf) || (r >= 0xac00 && r <= 0xd7a3) ||
			(r >= 0xf900 && r <= 0xfaff) || (r >= 0xfe30 && r <= 0xfe4f) || (r >= 0xff00 && r <= 0xff60) || (r >= 0xffe0 && r <= 0xffe6) || r >= 0x1f300):
			n += 2
		default:
			n++
		}
	}
	return n
}

var (
	boldRe = regexp.MustCompile(`\*\*([^*\n]+)\*\*`)
	codeRe = regexp.MustCompile("`([^`\n]+)`")
	sepRe  = regexp.MustCompile(`^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$`)
	numRe  = regexp.MustCompile(`^[\s*]*[-−+△(]?[0-9][0-9,.\s]*`)
	olRe   = regexp.MustCompile(`^(\s*)([0-9]{1,3})\.\s+(.*)$`)
	quoRe  = regexp.MustCompile(`^(\s*)>\s?(.*)$`)
)

func plain(s string) string {
	s = boldRe.ReplaceAllString(s, "$1")
	s = markRe.ReplaceAllString(s, "$1")
	return codeRe.ReplaceAllString(s, "$1")
}

// inline 은 한 줄 안의 굵은 글, 코드, 칠한 구절(==구절==), 근거 번호([1])를 그린다.
func (st style) inline(s string) string {
	s = boldRe.ReplaceAllString(s, st.bold+"$1"+st.reset)
	s = codeRe.ReplaceAllString(s, st.accent+"$1"+st.reset)
	if st.reset == "" {
		return markRe.ReplaceAllString(s, "$1")
	}
	s = markRe.ReplaceAllString(s, st.mark+"$1"+st.reset)
	return refRe.ReplaceAllString(s, st.accent+"[$1]"+st.reset)
}

func cells(line string) []string {
	line = strings.TrimSpace(line)
	line = strings.TrimPrefix(line, "|")
	line = strings.TrimSuffix(line, "|")
	parts := strings.Split(line, "|")
	for i := range parts {
		parts[i] = strings.TrimSpace(parts[i])
	}
	return parts
}

// table 은 표를 그린다. limit 이 0 보다 크면 표의 전체 너비를 그 안에 맞춘다.
// 줄일 때는 글이 든 열 가운데 넓은 것부터 줄이고, 숫자 열은 자르지 않는다. 그래도 넘치면 줄마다 풀어 적는다.
func (st style) table(rows [][]string, limit int) []string {
	n := 0
	for _, r := range rows {
		if len(r) > n {
			n = len(r)
		}
	}
	w := make([]int, n)
	for _, r := range rows {
		for i, c := range r {
			if x := width(plain(c)); x > w[i] {
				w[i] = x
			}
		}
	}
	num := numericCols(rows, n)
	if !shrink(w, num, limit) {
		// 숫자를 자르지 않고는 창에 들어가지 않는다. 표 대신 줄마다 풀어 적는다.
		return st.stacked(rows, n)
	}
	line := func(l, m, r string) string {
		var b strings.Builder
		b.WriteString(st.dim + l)
		for i, x := range w {
			b.WriteString(strings.Repeat("─", x+2))
			if i < n-1 {
				b.WriteString(m)
			}
		}
		b.WriteString(r + st.reset)
		return b.String()
	}
	bar := st.dim + "│" + st.reset
	out := []string{line("┌", "┬", "┐")}
	for ri, r := range rows {
		var b strings.Builder
		b.WriteString(bar)
		for i := 0; i < n; i++ {
			c := ""
			if i < len(r) {
				c = r[i]
			}
			if width(plain(c)) > w[i] {
				c = fitWidth(plain(c), w[i])
			}
			pad := strings.Repeat(" ", max(0, w[i]-width(plain(c))))
			text := st.inline(c)
			if ri == 0 {
				text = st.bold + plain(c) + st.reset
			}
			if ri > 0 && i > 0 && (num[i] || numRe.MatchString(plain(c))) { // 숫자 열은 "-" 도 오른쪽에 붙인다
				b.WriteString(" " + pad + text + " ")
			} else {
				b.WriteString(" " + text + pad + " ")
			}
			b.WriteString(bar)
		}
		out = append(out, b.String())
		if ri == 0 {
			out = append(out, line("├", "┼", "┤"))
		}
	}
	return append(out, line("└", "┴", "┘"))
}

// blankCell 은 값이 없다는 표시만 든 칸이다. 숫자 열인지 가릴 때 세지 않는다.
func blankCell(c string) bool {
	switch strings.TrimSpace(plain(c)) {
	case "", "-", "–", "—", "−", "N/A", "n/a":
		return true
	}
	return false
}

// numericCols 는 본문 칸이 모두 숫자인 열이다. 빈 칸과 "-" 는 세지 않는다. 첫 열은 계정 이름이라 넣지 않는다.
func numericCols(rows [][]string, n int) []bool {
	num := make([]bool, n)
	for i := 1; i < n; i++ {
		seen := false
		num[i] = true
		for _, r := range rows[1:] {
			if i >= len(r) || blankCell(r[i]) {
				continue
			}
			seen = true
			if !numRe.MatchString(plain(r[i])) {
				num[i] = false
				break
			}
		}
		num[i] = num[i] && seen
	}
	return num
}

// shrink 는 표의 전체 너비가 limit 를 넘으면 글이 든 열을 넓은 것부터 줄인다. 숫자 열은 자르면 다른 숫자로 읽히므로 그대로 둔다.
// 첫 열(계정 이름)은 8칸, 그 밖의 글 열은 6칸 아래로 줄이지 않는다. 그래도 넘치면 false 를 돌려준다.
func shrink(w []int, num []bool, limit int) bool {
	if limit <= 0 {
		return true
	}
	total := 1
	for _, x := range w {
		total += x + 3 // 칸의 앞뒤 한 칸씩과 세로선
	}
	floor := func(i int) int {
		if i == 0 {
			return 8
		}
		return 6
	}
	for total > limit {
		widest := -1
		for i := range w {
			if num[i] || w[i] <= floor(i) {
				continue
			}
			if widest < 0 || w[i] > w[widest] {
				widest = i
			}
		}
		if widest < 0 {
			return false
		}
		w[widest]--
		total--
	}
	return true
}

// stacked 는 창에 들어가지 않는 표를 줄마다 풀어 적는다: 첫 칸을 제목으로, 나머지를 "머리글  값"으로.
func (st style) stacked(rows [][]string, n int) []string {
	if len(rows) == 0 {
		return nil
	}
	head := rows[0]
	hw := 0
	for i := 1; i < n && i < len(head); i++ {
		if x := width(plain(head[i])); x > hw {
			hw = x
		}
	}
	var out []string
	for _, r := range rows[1:] {
		if len(r) == 0 {
			continue
		}
		out = append(out, st.bold+plain(r[0])+st.reset)
		for i := 1; i < n; i++ {
			h, c := "", ""
			if i < len(head) {
				h = plain(head[i])
			}
			if i < len(r) {
				c = r[i]
			}
			if blankCell(c) && strings.TrimSpace(plain(c)) == "" {
				continue
			}
			out = append(out, "  "+st.dim+h+strings.Repeat(" ", max(0, hw-width(h)))+st.reset+"  "+st.inline(c))
		}
	}
	return out
}

// Render 는 에이전트의 답(가벼운 마크다운)을 터미널에 맞게 그린다.
func Render(md string, color bool) string { return RenderWidth(md, color, 0) }

// RenderWidth 는 Render 와 같되, 표의 너비를 limit 칸 안에 맞춘다. limit 이 0 이면 줄이지 않는다.
func RenderWidth(md string, color bool, limit int) string {
	st := newStyle(color)
	// 글자는 바꾸지 않고 모양만 고른다: 빈칸을 고르고, 긴 문단을 문장 경계에서 나누고, 숫자 묶음은 줄이 바뀌어도 떨어지지 않게 한다
	md = prose.Bind(prose.Split(prose.Tidy(md)))
	lines := strings.Split(strings.TrimRight(md, "\n"), "\n")
	var out []string
	// add 는 한 줄을 터미널 폭에 맞춰 낱말 단위로 나눠 넣는다. hang 은 둘째 줄부터 앞에 붙일 들여쓰기다
	add := func(line, hang string) {
		for _, w := range prose.Wrap(line, limit, hang) {
			out = append(out, strings.ReplaceAll(w, prose.NBSP, " ")) // 나눈 뒤에는 보통 빈칸으로 돌려 복사해도 깨지지 않게 한다
		}
	}
	for i := 0; i < len(lines); i++ {
		l := lines[i]
		t := strings.TrimSpace(l)
		if strings.HasPrefix(t, "|") && i+1 < len(lines) && sepRe.MatchString(lines[i+1]) {
			rows := [][]string{cells(l)}
			i += 2
			for ; i < len(lines) && strings.HasPrefix(strings.TrimSpace(lines[i]), "|"); i++ {
				rows = append(rows, cells(lines[i]))
			}
			i--
			out = append(out, st.table(rows, limit)...)
			continue
		}
		switch {
		case strings.HasPrefix(t, "#"):
			add(st.bold+st.accent+strings.TrimSpace(strings.TrimLeft(t, "#"))+st.reset, "")
		case t == "---" || t == "***":
			out = append(out, st.dim+strings.Repeat("─", 40)+st.reset)
		case strings.HasPrefix(t, "- ") || strings.HasPrefix(t, "* "):
			indent := l[:len(l)-len(strings.TrimLeft(l, " \t"))]
			add(indent+st.dim+"•"+st.reset+" "+st.inline(t[2:]), indent+"  ")
		case olRe.MatchString(l):
			m := olRe.FindStringSubmatch(l)
			add(m[1]+st.dim+m[2]+"."+st.reset+" "+st.inline(m[3]), m[1]+strings.Repeat(" ", len(m[2])+2))
		case quoRe.MatchString(l):
			m := quoRe.FindStringSubmatch(l)
			add(m[1]+st.dim+"│ "+st.reset+st.inline(m[2]), m[1]+st.dim+"│ "+st.reset)
		default:
			indent := l[:len(l)-len(strings.TrimLeft(l, " \t"))]
			add(st.inline(l), indent)
		}
	}
	return strings.Join(out, "\n")
}
