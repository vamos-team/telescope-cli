package chat

import (
	"fmt"
	"strings"

	"stella/internal/view"
)

// Home 은 첫 화면에 보일 것들이다. 모르는 값은 비워 둔다.
type Home struct {
	Keep   string      // 로그인이 유지되는 기한을 알리는 말(예: "12월 22일까지 로그인 유지")
	Canvas *CanvasInfo // 작업 중인 페이지. 없으면 nil
	Online bool        // telescope 에 실제로 물어 답을 받았는가. 받았을 때만 "연결됨"을 보인다
	// Err 는 telescope 에 물었으나 답을 받지 못했을 때 보일 한 줄이다(예: "telescope 에 연결하지 못했습니다 · /status 로 확인합니다").
	// " · " 앞은 오류 색으로, 뒤는 흐리게 보인다.
	Err string
}

// CanvasInfo 는 작업 중인 페이지를 한눈에 보여 줄 정보다.
type CanvasInfo struct {
	ID, Name string
	Kinds    map[string]int // 카드 종류별 수 (memo, table, doc, compare, chart, dash)
	With     int            // 함께 쓰는 사람 수(나를 빼고). 모르면 -1
	Updated  string         // 마지막으로 고친 때를 알리는 말. 모르면 빈 글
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
		line("  %s○%s 로그인이 필요합니다  %s", st.warn, st.reset, d("· 사번과 비밀번호로 한 번 로그인하면 한동안 유지되고, 기한은 로그인한 뒤 여기에 보입니다"))
		if dirGone(acct.Dir) {
			line("  %s! 사내 자료 폴더를 찾지 못해 읽지 않습니다: %s%s", st.warn, short(acct.Dir), st.reset)
		} else if acct.Dir != "" {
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
	if h.Err != "" {
		head, tail, _ := strings.Cut(h.Err, " · ")
		room := max(10, w-8-width(acct.User))
		head = fitWidth(head, room)
		if tail != "" && width(head)+3+width(tail) <= room {
			tail = " · " + tail
		} else {
			tail = ""
		}
		line("  %s○%s %s 님  %s%s%s%s", st.warn, st.reset, acct.User, st.warn, head, st.reset, d(tail))
	} else {
		var status []string
		if h.Online {
			status = append(status, "telescope 연결됨")
		}
		if h.Keep != "" {
			status = append(status, h.Keep)
		}
		// 무엇으로 답하는지는 켤 때마다 설정에서 읽는다. 답하는 쪽(Claude Code, API 서버)을 함께 적어 어느 모델인지 헷갈리지 않게 한다.
		if s.Engine != nil && s.Engine() != "" {
			status = append(status, s.Engine())
		} else if s.Model != nil && s.Model() != "" {
			status = append(status, "모델 "+s.Model())
		}
		tail := ""
		if len(status) > 0 {
			tail = "· " + strings.Join(status, " · ")
		}
		line("  %s●%s %s 님  %s", st.ok, st.reset, acct.User, d(tail))
	}
	if dirGone(acct.Dir) {
		line("  %s! 사내 자료 폴더를 찾지 못해 이번에는 읽지 않습니다: %s%s %s", st.warn, short(acct.Dir), st.reset, d("(/folder 로 다시 정합니다)"))
	} else if acct.Dir != "" {
		line("  %s", d("사내 자료: "+short(acct.Dir)+" (telescope 서버로는 보내지 않습니다. 읽은 내용은 에이전트 모델로 전달됩니다)"))
	}
	line("")
	b.WriteString(s.pageBox(st, h, w))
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

// pageBox 는 작업 중인 페이지를 담은 상자다. 첫 화면과, 페이지를 바꾼 뒤에 함께 쓴다.
func (s *Session) pageBox(st style, h Home, w int) string {
	var b strings.Builder
	line := func(format string, a ...any) { fmt.Fprintf(&b, format+"\n", a...) }
	d := func(t string) string { return st.dim + t + st.reset }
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
	c := h.Canvas
	if c == nil {
		box("작업 중인 페이지", "아직 정하지 않았습니다")
		return b.String()
	}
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
	if h.Err != "" && c.Kinds == nil {
		// 페이지를 읽지 못했으면 "카드가 없다"고 하지 않는다. 읽은 페이지(telescope 에 닿지 않아도 읽히는
		// 내 컴퓨터 페이지)는 카드를 그대로 보인다.
		add("카드 수를 읽지 못했습니다", "\033[2m")
		box("작업 중인 페이지", name, strings.Join(parts, "  "))
		return b.String()
	}
	for _, k := range view.Kinds { // 페이지 화면, 브라우저 화면과 같은 이름과 색
		if n := c.Kinds[k.Key]; n > 0 {
			add(fmt.Sprintf("%s %d", k.Short, n), k.Color)
		}
	}
	if len(parts) == 0 {
		if c.Kinds == nil {
			add("카드 수는 아직 모릅니다", "\033[2m")
		} else {
			add("아직 카드가 없습니다", "\033[2m")
		}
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
	return b.String()
}
