package chat

import (
	"fmt"
	"strings"
)

// Home 은 첫 화면에 보일 것들이다. 모르는 값은 비워 둔다.
type Home struct {
	Keep   string      // 로그인이 유지되는 기한을 알리는 말(예: "12월 22일까지 로그인 유지")
	Canvas *CanvasInfo // 작업 중인 캔버스. 없으면 nil
}

// CanvasInfo 는 작업 중인 캔버스를 한눈에 보여 줄 정보다.
type CanvasInfo struct {
	ID, Name string
	Kinds    map[string]int // 카드 종류별 수 (memo, table, doc, compare, chart, dash)
	With     int            // 함께 쓰는 사람 수(나를 빼고). 모르면 -1
	Updated  string         // 마지막으로 고친 때를 알리는 말. 모르면 빈 글
}

// 카드 종류의 이름과 색(옅은 보라, 청록, 살구). 캔버스 화면에서도 같은 색을 쓴다.
var kinds = []struct{ key, name, color string }{
	{"memo", "메모", "\033[38;5;183m"}, {"table", "표", "\033[38;5;116m"}, {"doc", "문서", "\033[38;5;216m"},
	{"compare", "비교", ""}, {"chart", "시각화", ""}, {"dash", "지표", ""},
}

// 별의 모양. 가로는 한 칸, 세로는 반 칸이 점 하나다. 위가 뾰족하고 아래가 둥근 뭉툭한 오각형이다.
var starShape = []string{
	".....YY.....",
	"....YYYY....",
	"...YYYYYY...",
	"..YYYYYYYY..",
	".YYYYYYYYYY.",
	".YYYYYYYYYY.",
	".YYYYYYYYYY.",
	"..YYYYYYYY..",
	"..YYYYYYYY..",
	"...YYYYYY...",
}

// 얼굴은 몸 위에 어두운 색 글자로 올린다: 줄, 칸 → 글자.
var starFace = map[[2]int]string{{2, 4}: "•", {2, 7}: "•", {3, 5}: "‿", {3, 6}: "‿"}

// mascot 은 속을 채운 별을 줄마다 색 코드와 함께 돌려준다.
// 꽉 찬 칸은 배경색으로 칠하고, 반만 찬 칸은 반 칸 블록(▀ ▄)을 쓴다. 네 조각 블록은 글꼴마다 어긋나 쓰지 않는다.
func mascot() []string {
	const fg, bg, ink, off = "\033[38;5;222m", "\033[48;5;222m", "\033[48;5;222;38;5;236;1m", "\033[0m"
	var out []string
	for r := 0; r+1 < len(starShape); r += 2 {
		var b strings.Builder
		for c := range starShape[r] {
			top, bottom := starShape[r][c] == 'Y', starShape[r+1][c] == 'Y'
			switch {
			case top && bottom:
				if ch, ok := starFace[[2]int{r / 2, c}]; ok {
					b.WriteString(ink + ch + off)
				} else {
					b.WriteString(bg + " " + off)
				}
			case top:
				b.WriteString(fg + "▀" + off)
			case bottom:
				b.WriteString(fg + "▄" + off)
			default:
				b.WriteString(" ")
			}
		}
		out = append(out, b.String())
	}
	return out
}

func (s *Session) paint(code, text string) string {
	if !s.Color || code == "" {
		return text
	}
	return code + text + "\033[0m"
}

// fitWidth 는 s 를 w 칸 안에 들어가게 자른다.
func fitWidth(s string, w int) string {
	if width(s) <= w {
		return s
	}
	n := 0
	var b strings.Builder
	for _, r := range s {
		rw := width(string(r))
		if n+rw > w-1 {
			break
		}
		n += rw
		b.WriteRune(r)
	}
	return b.String() + "…"
}

// home 은 첫 화면을 그린다. w 는 터미널의 가로 칸 수다.
func (s *Session) home(st style, h Home, w int) string {
	var b strings.Builder
	line := func(format string, a ...any) { fmt.Fprintf(&b, format+"\n", a...) }
	d := func(t string) string { return st.dim + t + st.reset }
	logo := []string{"✦ ╭─╮╶┬╴╭─╴╷  ╭─╮", "  ╰─╮ │ ├╴ │  ├─┤", "  ╰─╯ ╵ ╰─╴╰─╴╵ ╵"}
	version := d("telescope-cli " + s.Version)
	if s.Color {
		// 색을 쓸 수 있으면 속을 채운 별을 그린다. 별이 로고보다 위아래로 한 줄씩 크다.
		body := mascot()
		rows := append(append([]string{""}, logo...), "")
		for i := range body {
			pad := strings.Repeat(" ", 19-width(rows[i]))
			side := ""
			if i == 2 {
				side = "   " + version
			}
			line("  %s%s%s%s%s    %s%s", st.bold, st.accent, rows[i], st.reset, pad, body[i], side)
		}
	} else {
		// 색이 없으면 채운 별은 속이 비어 보이므로 선으로 그린 별을 쓴다.
		plain := []string{"   ╭──▴──╮ ·", "   │ •‿• │   " + version, " ˙ ╰─────╯"}
		for i := range logo {
			line("  %s %s", logo[i], plain[i])
		}
	}
	line("")
	status := "· telescope 연결됨"
	if h.Keep != "" {
		status += " · " + h.Keep
	}
	if s.Model != nil && s.Model() != "" {
		status += " · 모델 " + s.Model()
	}
	line("  %s●%s %s 님  %s", st.ok, st.reset, s.User, d(status))
	if s.Dir != "" {
		line("  %s", d("사내 자료: "+s.Dir+" (이 폴더의 내용은 밖으로 보내지 않습니다)"))
	}
	line("")

	inner := w - 6 // 상자 안쪽 너비
	if inner > 66 {
		inner = 66
	}
	if inner < 24 {
		inner = 24
	}
	box := func(title string, rows ...string) {
		line("  %s", d("╭ "+title+" "+strings.Repeat("─", max(0, inner-width(title)))+"╮"))
		for _, r := range rows {
			pad := strings.Repeat(" ", max(0, inner-width(visible(r))))
			line("  %s %s%s %s", d("│"), r, pad, d("│"))
		}
		line("  %s", d("╰"+strings.Repeat("─", inner+2)+"╯"))
	}
	if c := h.Canvas; c != nil {
		name := st.bold + fitWidth(c.ID+"  "+c.Name, inner) + st.reset
		var parts []string
		used := 0
		add := func(text, color string) {
			if used+width(text)+2 > inner {
				return
			}
			used += width(text) + 2
			parts = append(parts, s.paint(color, text))
		}
		for _, k := range kinds {
			if n := c.Kinds[k.key]; n > 0 {
				add(fmt.Sprintf("%s %d", k.name, n), k.color)
			}
		}
		if len(parts) == 0 {
			add("아직 카드가 없습니다", "\033[2m")
		}
		switch {
		case c.With == 0:
			add("· 혼자 씀", "\033[2m")
		case c.With > 0:
			add(fmt.Sprintf("· %d명과 함께 씀", c.With), "\033[2m")
		}
		if c.Updated != "" {
			add("· "+c.Updated, "\033[2m")
		}
		box("작업 중인 캔버스", name, strings.Join(parts, "  "))
		line("")
		line("  %s", d("이어서 할 수 있는 일"))
		line("  %s  1%s  캔버스 화면 열기            %s", st.accent, st.reset, d("/view"))
		line("  %s  2%s  다른 캔버스로 바꾸기        %s", st.accent, st.reset, d("/canvas"))
	} else {
		box("작업 중인 캔버스", "아직 정하지 않았습니다")
		line("")
		line("  %s", d("먼저 할 수 있는 일"))
		line("  %s  1%s  내 캔버스에서 고르기        %s", st.accent, st.reset, d("/canvas"))
	}
	line("")
	line("  %s", d("번호를 누르거나, 궁금한 것을 평소 말하듯 물어보세요.  /help"))
	line("")
	return b.String()
}

// shortcut 은 첫 화면의 번호를 명령으로 바꾼다. 번호가 아니면 빈 글이다.
func shortcut(line string, hasCanvas bool) string {
	switch {
	case line == "1" && hasCanvas:
		return "/view"
	case line == "2" && hasCanvas, line == "1":
		return "/canvas"
	}
	return ""
}
