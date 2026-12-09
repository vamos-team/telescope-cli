package chat

import (
	"fmt"
	"strings"
)

// Home 은 첫 화면에 보일 것들이다. 모르는 값은 비워 둔다.
type Home struct {
	Keep   string      // 로그인이 유지되는 기한을 알리는 말(예: "12월 22일까지 로그인 유지")
	Canvas *CanvasInfo // 작업 중인 페이지. 없으면 nil
}

// CanvasInfo 는 작업 중인 페이지를 한눈에 보여 줄 정보다.
type CanvasInfo struct {
	ID, Name string
	Kinds    map[string]int // 카드 종류별 수 (memo, table, doc, compare, chart, dash)
	With     int            // 함께 쓰는 사람 수(나를 빼고). 모르면 -1
	Updated  string         // 마지막으로 고친 때를 알리는 말. 모르면 빈 글
}

// 카드 종류의 이름과 색(옅은 보라, 청록, 살구). 페이지 화면에서도 같은 색을 쓴다.
var kinds = []struct{ key, name, color string }{
	{"memo", "메모", "\033[38;5;183m"}, {"table", "표", "\033[38;5;116m"}, {"doc", "문서", "\033[38;5;216m"},
	{"compare", "비교", ""}, {"chart", "시각화", ""}, {"dash", "지표", ""}, {"file", "사내 자료", "\033[38;5;151m"},
	{"summary", "웹 AI 정리", ""}, {"analyst_view", "애널리스트 의견(모델)", ""},
}

// 별은 옅은 노랑이다.
const star = "\033[38;5;222m"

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
	logo := []string{"✦ ╭─╮╶┬╴╭─╴╷  ╷  ╭─╮", "  ╰─╮ │ ├╴ │  │  ├─┤", "  ╰─╯ ╵ ╰─╴╰─╴╰─╴╵ ╵"} // s t e l l a
	y := func(t string) string { return s.paint(star, t) }
	d := func(t string) string { return st.dim + t + st.reset }
	// 로고 옆의 작은 별. 블록 글자만 써서 색이 없어도 같은 모양이다. 눈은 뚫린 자리에 든 작은 별 둘이고, 두 다리는 세 조각씩으로 뭉툭하다.
	mascot := []string{
		"   " + y("  ▄█▄  ") + " " + d("·"),
		"   " + y("▀█✦█✦█▀") + "   " + d("telescope-cli "+s.Version),
		" " + d("˙") + " " + y("▄█▀ ▀█▄"),
	}
	for i := range logo {
		line("  %s%s%s%s %s", st.bold, st.accent, logo[i], st.reset, mascot[i])
	}
	line("")
	acct := s.account()
	if !acct.LoggedIn {
		line("  %s○%s 로그인이 필요합니다  %s", st.warn, st.reset, d("· 사번과 비밀번호로 로그인하면 14일 동안 유지됩니다"))
		if acct.Dir != "" {
			line("  %s", d("사내 자료: "+short(acct.Dir)))
		}
		line("")
		line("  %s", d("먼저 할 일"))
		for i, c := range choices(acct, false) {
			line("  %s  %d%s  %s%s%s", st.accent, i+1, st.reset, c.label, strings.Repeat(" ", max(2, 28-width(c.label))), d(c.cmd))
		}
		line("")
		line("  %s", d("번호를 누르거나 명령을 입력하세요.  /help"))
		line("")
		return b.String()
	}
	status := "· telescope 연결됨"
	if h.Keep != "" {
		status += " · " + h.Keep
	}
	if s.Model != nil && s.Model() != "" {
		status += " · 모델 " + s.Model()
	}
	line("  %s●%s %s 님  %s", st.ok, st.reset, acct.User, d(status))
	if acct.Dir != "" {
		line("  %s", d("사내 자료: "+short(acct.Dir)+" (telescope 서버로는 보내지 않습니다. 읽은 내용은 에이전트 모델로 전달됩니다)"))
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
		title := c.ID + "  " + c.Name
		if localID(c.ID) {
			title = c.Name + " (내 컴퓨터)"
		}
		name := st.bold + fitWidth(title, inner) + st.reset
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
		case localID(c.ID):
			add("· 이 컴퓨터에만 저장", "\033[2m")
		case c.With == 0:
			add("· 혼자 씀", "\033[2m")
		case c.With > 0:
			add(fmt.Sprintf("· %d명과 함께 씀", c.With), "\033[2m")
		}
		if c.Updated != "" {
			add("· "+c.Updated, "\033[2m")
		}
		box("작업 중인 페이지", name, strings.Join(parts, "  "))
	} else {
		box("작업 중인 페이지", "아직 정하지 않았습니다")
	}
	line("")
	if h.Canvas != nil {
		line("  %s", d("이어서 할 수 있는 일"))
	} else {
		line("  %s", d("먼저 할 수 있는 일"))
	}
	for i, c := range choices(acct, h.Canvas != nil) {
		line("  %s  %d%s  %s%s%s", st.accent, i+1, st.reset, c.label, strings.Repeat(" ", max(2, 28-width(c.label))), d(c.cmd))
	}
	line("")
	line("  %s", d("번호를 누르거나, 궁금한 것을 평소 말하듯 물어보세요.  /help"))
	line("")
	return b.String()
}
