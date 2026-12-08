// Package chat 은 stella 의 대화 화면이다. 질문을 받고, 에이전트가 하는 일을 한 줄씩 보여 주고, 답을 읽기 좋게 그린다.
package chat

import (
	"regexp"
	"strings"
)

// 색. 터미널이 아니면 모두 빈 글이다.
type style struct{ bold, dim, accent, ok, warn, mark, reset string }

func newStyle(color bool) style {
	if !color {
		return style{}
	}
	return style{bold: "\033[1m", dim: "\033[2m", accent: "\033[38;5;111m", ok: "\033[38;5;151m", warn: "\033[38;5;222m", mark: "\033[48;5;229m\033[38;5;16m", reset: "\033[0m"}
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

func (st style) table(rows [][]string) []string {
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
			pad := strings.Repeat(" ", w[i]-width(plain(c)))
			text := st.inline(c)
			if ri == 0 {
				text = st.bold + plain(c) + st.reset
			}
			if ri > 0 && i > 0 && numRe.MatchString(plain(c)) {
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

// Render 는 에이전트의 답(가벼운 마크다운)을 터미널에 맞게 그린다.
func Render(md string, color bool) string {
	st := newStyle(color)
	lines := strings.Split(strings.TrimRight(md, "\n"), "\n")
	var out []string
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
			out = append(out, st.table(rows)...)
			continue
		}
		switch {
		case strings.HasPrefix(t, "#"):
			out = append(out, st.bold+st.accent+strings.TrimSpace(strings.TrimLeft(t, "#"))+st.reset)
		case t == "---" || t == "***":
			out = append(out, st.dim+strings.Repeat("─", 40)+st.reset)
		case strings.HasPrefix(t, "- ") || strings.HasPrefix(t, "* "):
			indent := l[:len(l)-len(strings.TrimLeft(l, " \t"))]
			out = append(out, indent+st.dim+"•"+st.reset+" "+st.inline(t[2:]))
		default:
			out = append(out, st.inline(l))
		}
	}
	return strings.Join(out, "\n")
}
