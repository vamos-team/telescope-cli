package chat

import (
	"bufio"
	"fmt"
	"io"
	"os"
	"os/exec"
	"strconv"
	"strings"
	"sync"
	"unicode/utf8"
)

// lineEditor 는 터미널에서 한 줄을 받는다. 한글을 포함해 지우기, 좌우 이동, 지난 입력 불러오기가 된다.
type lineEditor struct {
	in      *bufio.Reader
	out     io.Writer
	history []string
	mu      sync.Mutex
	saved   string // 바꾸기 전 터미널 설정. 비어 있으면 바꾸지 않은 상태
	color   bool
	// frame 이 있으면 입력 줄을 위아래 선으로 감싸고, 아래 선 밑에 frame 이 돌려준 한 줄을 보인다.
	frame func(w int) string
	hint  string // 고르는 목록 아래에 보일 안내. 비면 페이지 목록의 안내를 쓴다

	// 아래는 입력 칸이 열려 있는 동안 다른 고루틴(Ctrl-C 를 받는 쪽)이 건드린다. lmu 로 지킨다.
	lmu       sync.Mutex
	onInt     func() bool // 친 글이 있으면 지우고 true. 입력 칸이 닫혀 있으면 nil
	repaint   func()      // 입력 칸을 다시 그린다. 입력 칸이 닫혀 있으면 nil
	notice    string      // 아래 선 밑에 잠시 보일 안내. 비면 frame 을 보인다
	noticeSeq int
}

// interrupt 는 입력 칸에서 Ctrl-C 를 받았을 때 부른다. 친 글이 있으면 지우고 cleared 를,
// 없으면 notice 를 아래 줄에 보인다. 입력 칸이 열려 있지 않으면 open 이 false 다. seq 는 clearNotice 에 넘긴다.
// shown 은 누르기 전에 안내가 아직 화면에 있었는가다. 글쇠를 누르거나 시간이 지나 안내가 걷혔으면 false 다.
func (e *lineEditor) interrupt(notice string) (cleared, open, shown bool, seq int) {
	e.lmu.Lock()
	defer e.lmu.Unlock()
	if e.onInt == nil {
		return false, false, false, 0
	}
	shown = e.notice != ""
	if e.onInt() {
		e.notice = "" // 글을 지운 것으로 끝낸다. 남은 안내가 다음 Ctrl-C 를 끝내기로 만들지 않게 한다
		return true, true, false, e.noticeSeq
	}
	e.noticeSeq++
	e.notice = notice
	if e.repaint != nil {
		e.repaint()
	}
	return false, true, shown, e.noticeSeq
}

// clearNotice 는 interrupt 가 띄운 안내를 지운다. 그 뒤에 다시 띄운 안내는 건드리지 않는다.
func (e *lineEditor) clearNotice(seq int) {
	e.lmu.Lock()
	defer e.lmu.Unlock()
	if e.notice == "" || seq != e.noticeSeq {
		return
	}
	e.notice = ""
	if e.repaint != nil {
		e.repaint()
	}
}

// confirm 은 [y/N] 물음에 답을 받는다. 터미널이면 Enter 없이 한 글자로 정한다.
func (e *lineEditor) confirm(live bool, question string) bool {
	yes := func(a string) bool {
		a = strings.ToLower(strings.TrimSpace(a))
		return a == "y" || a == "yes" || a == "ㅛ" || a == "네" || a == "예"
	}
	fmt.Fprint(e.out, question)
	if !live || !e.raw() {
		line, _ := e.in.ReadString('\n')
		return yes(line)
	}
	r, _, err := e.in.ReadRune()
	if err == nil && r == 0x1b {
		_ = e.escape() // 방향키 같은 글쇠는 "아니요"로 본다
	}
	e.restore()
	ans := "n"
	if err == nil && yes(string(r)) {
		ans = "y"
	}
	fmt.Fprintln(e.out, ans)
	return ans == "y"
}

// command 는 / 로 시작하는 명령 하나다. args 는 뒤에 붙일 수 있는 값의 보기다.
type command struct{ name, args, desc string }

// commands 는 / 를 치면 보여 줄 명령들이다.
var commands = []command{
	{"/view", "", "터미널에서 페이지 보기 (카드 보기, 표·문서 찾아 올리기, 지우기)"},
	{"/open", "통신", "작업 중인 페이지를 브라우저에서 열기. 이름의 일부나 번호를 붙이면 그 페이지로 바꾼 뒤 엽니다"},
	{"/page", "통신", "작업할 페이지 고르기. 이름의 일부나 번호를 붙이면 바로 바꿉니다. 목록에서 r 은 이름 바꾸기, d 는 지우기"},
	{"/new", "3분기 실적 검토", "새 페이지 만들기 (telescope 페이지나 내 컴퓨터 페이지. telescope 페이지를 보던 중이면 내 컴퓨터로 복사도 됩니다)"},
	{"/report", "3사 수익성 비교", "페이지 내용으로 보고서 만들기 (그림과 표가 든 파일을 브라우저에 띄웁니다)"},
	{"/reports", "", "지난 보고서를 목록에서 골라 브라우저로 열기 (\"/reports 폴더\"는 보고서 폴더를 엽니다)"},
	{"/share", "", "이 페이지를 함께 쓰는 사람 보기 (telescope 페이지만)"},
	{"/model", "sonnet", "지금 모델 보기. 이름을 붙이면 바꿉니다 (opus, sonnet, haiku, default)"},
	{"/refresh", "", "대화 새로 시작 (앞의 대화를 잊습니다. 페이지는 그대로입니다)"},
	{"/folder", "", "사내 자료 폴더와 보고서 저장 폴더를 목록에서 골라 정하기"},
	{"/login", "", "로그인 (다른 사번으로 바꿀 때도 씁니다)"},
	{"/status", "", "로그인, 연결, 폴더 상태 보기"},
	{"/help", "", "도움말"},
	{"/logout", "", "로그아웃하고 끝내기"},
	{"/exit", "", "끝내기"},
}

// suggest 는 지금까지 친 글에 맞는 명령을 고른다. 명령을 고르는 중이 아니면 nil 이다.
// 명령 뒤에 빈칸을 치고 값을 넣는 중이면 그 명령 하나만 돌려주고 picking 은 false 다.
func suggest(text string) (found []command, picking bool) {
	text = strings.TrimLeft(text, " ") // 앞에 빈칸이 들어가도 명령으로 본다
	if !strings.HasPrefix(text, "/") {
		return nil, false
	}
	if i := strings.Index(text, " "); i >= 0 {
		for _, c := range commands {
			if c.name == text[:i] && c.args != "" {
				return []command{c}, false
			}
		}
		return nil, false
	}
	for _, c := range commands {
		if strings.HasPrefix(c.name, strings.ToLower(text)) {
			found = append(found, c)
		}
	}
	return found, len(found) > 0
}

// rule 은 입력 줄을 감싸는 가로선이다.
func (e *lineEditor) rule(w int) string {
	line := " " + strings.Repeat("─", max(1, w-2))
	if !e.color {
		return line
	}
	return "\033[2m" + line + "\033[0m"
}

// menu 는 명령 목록을 화면에 그릴 줄들로 만든다. w 는 터미널의 가로 칸 수다.
func (e *lineEditor) menu(found []command, picking bool, sel, w int) []string {
	paint := func(code, t string) string {
		if !e.color {
			return t
		}
		return code + t + "\033[0m"
	}
	var out []string
	for i, c := range found {
		name := c.name
		if !picking {
			name += " " + c.args // 값을 넣는 중에는 보기와 함께 쓰는 법을 알려 준다
		}
		pad := strings.Repeat(" ", max(1, 16-width(name)))
		line := fitWidth(name+pad+c.desc, w-5)
		switch {
		case picking && i == sel:
			out = append(out, paint("\033[1;38;5;111m", "  ▸ "+line))
		default:
			out = append(out, paint("\033[2m", "    "+line))
		}
	}
	if picking {
		out = append(out, paint("\033[2m", "    ↑↓ 고르기 · Tab 채우기 · Enter 실행"))
	}
	return out
}

func stty(args ...string) (string, error) {
	c := exec.Command("stty", args...)
	c.Stdin = os.Stdin
	out, err := c.Output()
	return strings.TrimSpace(string(out)), err
}

// raw 는 글자를 하나씩 받도록 터미널을 바꾼다. Ctrl-C 는 그대로 신호로 온다.
func (e *lineEditor) raw() bool {
	e.mu.Lock()
	defer e.mu.Unlock()
	saved, err := stty("-g")
	if err != nil || saved == "" {
		return false
	}
	if _, err := stty("-icanon", "-echo", "min", "1", "time", "0"); err != nil {
		return false
	}
	e.saved = saved
	return true
}

// restore 는 터미널을 원래대로 돌린다. 여러 번 불러도 된다.
func (e *lineEditor) restore() {
	e.mu.Lock()
	defer e.mu.Unlock()
	if e.saved != "" {
		_, _ = stty(e.saved)
		e.saved = ""
	}
}

func cols() int {
	if out, err := stty("size"); err == nil {
		if f := strings.Fields(out); len(f) == 2 {
			if n, err := strconv.Atoi(f[1]); err == nil && n > 10 {
				return n
			}
		}
	}
	return 80
}

// visible 은 색 코드를 뺀 글이다.
func visible(s string) string {
	var b strings.Builder
	for i := 0; i < len(s); i++ {
		if s[i] == 0x1b && i+1 < len(s) && s[i+1] == '[' {
			i += 2
			for i < len(s) && (s[i] < '@' || s[i] > '~') {
				i++
			}
			continue
		}
		b.WriteByte(s[i])
	}
	return b.String()
}

// read 는 prompt 를 보이고 한 줄을 받는다. 터미널을 바꾸지 못하면 평범하게 읽는다.
func (e *lineEditor) read(prompt string) (string, error) {
	if !e.raw() {
		fmt.Fprint(e.out, prompt)
		l, err := e.in.ReadString('\n')
		return strings.TrimRight(l, "\r\n"), err
	}
	defer e.restore()
	w := cols()
	if e.frame != nil {
		fmt.Fprint(e.out, e.rule(w)+"\r\n")
	}
	pw := width(visible(prompt))
	var buf []rune
	pos, rows := 0, 0 // rows: 지난번에 그린 뒤 커서가 첫 줄에서 몇 줄 아래에 있었는가
	hist := len(e.history)
	draft := ""
	msel := 0        // 명령 목록에서 고른 줄
	closing := false // 입력을 끝내는 중이면 목록을 그리지 않는다
	current := func() ([]command, bool) {
		if closing {
			return nil, false
		}
		found, picking := suggest(string(buf))
		if msel >= len(found) {
			msel = max(0, len(found)-1)
		}
		return found, picking
	}
	draw := func() {
		var b strings.Builder
		if rows > 0 {
			fmt.Fprintf(&b, "\033[%dA", rows)
		}
		b.WriteString("\r\033[J" + prompt + string(buf))
		total := pw + width(string(buf))
		cur := pw + width(string(buf[:pos]))
		endRow, curRow, curCol := total/w, cur/w, cur%w
		if total > 0 && total%w == 0 {
			b.WriteString(" \b") // 줄 끝에 딱 맞으면 다음 줄로 넘긴다
		}
		// 입력 줄 아래에 그릴 것들: 감싸는 선, 그 밑의 안내 한 줄 또는 명령 목록.
		// 커서는 다시 입력 줄로 올린다. 다음에 그릴 때 \033[J 가 지운다.
		var below []string
		if e.frame != nil && !closing {
			below = append(below, e.rule(w))
		}
		if found, picking := current(); len(found) > 0 {
			below = append(below, e.menu(found, picking, msel, w)...)
		} else if e.notice != "" && !closing {
			if e.color {
				below = append(below, "  \033[2m"+e.notice+"\033[0m")
			} else {
				below = append(below, "  "+e.notice)
			}
		} else if e.frame != nil && !closing {
			below = append(below, e.frame(w))
		}
		if len(below) > 0 {
			for _, l := range below {
				b.WriteString("\r\n" + l)
			}
			fmt.Fprintf(&b, "\033[%dA", len(below))
		}
		if endRow > curRow {
			fmt.Fprintf(&b, "\033[%dA", endRow-curRow)
		}
		b.WriteString("\r")
		if curCol > 0 {
			fmt.Fprintf(&b, "\033[%dC", curCol)
		}
		rows = curRow
		fmt.Fprint(e.out, b.String())
	}
	finish := func() {
		pos = len(buf)
		closing = true
		draw()
		fmt.Fprint(e.out, "\n")
	}
	set := func(s string) { buf = []rune(s); pos = len(buf) }
	// 입력 칸이 열린 동안 Ctrl-C 를 받는 쪽이 친 글을 지우거나 안내를 띄울 수 있게 한다.
	e.lmu.Lock()
	e.onInt = func() bool {
		if len(buf) == 0 {
			return false
		}
		buf, pos, hist = nil, 0, len(e.history)
		draw()
		return true
	}
	e.repaint = draw
	draw()
	e.lmu.Unlock()
	defer func() {
		e.lmu.Lock()
		e.onInt, e.repaint, e.notice = nil, nil, ""
		e.lmu.Unlock()
	}()
	// handle 은 글쇠 하나를 처리한다. 입력이 끝났으면 done 이 true 다. lmu 를 쥔 채로 부른다.
	handle := func(r rune, seq string, err error) (line string, done bool, rerr error) {
		if err != nil {
			finish()
			return string(buf), true, err
		}
		if e.notice != "" { // 다른 글쇠를 누르면 Ctrl-C 안내를 거둔다
			e.notice = ""
		}
		found, picking := current()
		switch r {
		case '\t': // 고른 명령으로 채운다
			if picking {
				name := found[msel].name
				if found[msel].args != "" {
					name += " "
				}
				set(name)
			}
		case '\r', '\n':
			if picking { // 다 치지 않아도 고른 명령을 실행한다
				set(found[msel].name)
			}
			finish()
			line := strings.TrimSpace(string(buf))
			if line != "" && (len(e.history) == 0 || e.history[len(e.history)-1] != line) {
				e.history = append(e.history, line)
			}
			return line, true, nil
		case 0x7f, 0x08: // 지우기
			if pos > 0 {
				buf = append(buf[:pos-1], buf[pos:]...)
				pos--
			}
		case 0x04: // Ctrl-D
			if len(buf) == 0 {
				finish()
				return "", true, io.EOF
			}
			if pos < len(buf) {
				buf = append(buf[:pos], buf[pos+1:]...)
			}
		case 0x01:
			pos = 0
		case 0x05:
			pos = len(buf)
		case 0x15: // Ctrl-U: 커서 앞을 모두 지운다
			buf, pos = buf[pos:], 0
		case 0x0b: // Ctrl-K: 커서 뒤를 모두 지운다
			buf = buf[:pos]
		case 0x17: // Ctrl-W: 앞 낱말을 지운다
			i := pos
			for i > 0 && buf[i-1] == ' ' {
				i--
			}
			for i > 0 && buf[i-1] != ' ' {
				i--
			}
			buf = append(buf[:i], buf[pos:]...)
			pos = i
		case 0x1b: // 화살표 등
			switch seq {
			case "[D":
				if pos > 0 {
					pos--
				}
			case "[C":
				if pos < len(buf) {
					pos++
				}
			case "[H", "[1~":
				pos = 0
			case "[F", "[4~":
				pos = len(buf)
			case "[3~":
				if pos < len(buf) {
					buf = append(buf[:pos], buf[pos+1:]...)
				}
			case "[A":
				if picking {
					if msel > 0 {
						msel--
					}
				} else if hist > 0 {
					if hist == len(e.history) {
						draft = string(buf)
					}
					hist--
					set(e.history[hist])
				}
			case "[B":
				if picking {
					if msel < len(found)-1 {
						msel++
					}
				} else if hist < len(e.history) {
					hist++
					if hist == len(e.history) {
						set(draft)
					} else {
						set(e.history[hist])
					}
				}
			}
		default:
			if r == utf8.RuneError || r < 0x20 {
				return "", false, nil
			}
			buf = append(buf[:pos], append([]rune{r}, buf[pos:]...)...)
			pos++
		}
		draw()
		return "", false, nil
	}
	for {
		r, _, err := e.in.ReadRune()
		seq := ""
		if err == nil && r == 0x1b {
			seq = e.escape() // 이어지는 글자는 잠그기 전에 읽는다. 기다리는 동안 Ctrl-C 를 막지 않게 한다
		}
		e.lmu.Lock()
		line, done, rerr := handle(r, seq, err)
		e.lmu.Unlock()
		if done {
			return line, rerr
		}
	}
}

// escape 는 ESC 뒤에 오는 글자들을 읽는다(예: "[A").
func (e *lineEditor) escape() string {
	b, err := e.in.ReadByte()
	if err != nil {
		return ""
	}
	if b != '[' && b != 'O' {
		return string(b)
	}
	seq := "["
	for {
		c, err := e.in.ReadByte()
		if err != nil {
			return seq
		}
		seq += string(c)
		if c >= '@' && c <= '~' {
			return seq
		}
	}
}

// Page 는 고를 수 있는 페이지 하나다.
type Page struct{ ID, Name, Info string }

// pick 은 목록을 보여 주고 방향키로 하나를 고르게 한다. 고르지 않았으면 -1 이다. current 는 지금 작업 중인 페이지의 번호다.
func (e *lineEditor) pick(title string, pages []Page, current string) int {
	return e.pickWith(title, pages, current, "")
}

// pickWith 는 pick 과 같고, 아래 안내 줄만 hint 로 바꾼다(빈 글이면 페이지 고르기 안내).
func (e *lineEditor) pickWith(title string, pages []Page, current, hint string) int {
	old := e.hint
	if hint != "" {
		e.hint = hint
	}
	defer func() { e.hint = old }()
	return e.pickRaw(title, pages, current)
}

// pageKeys 는 페이지 목록에서 고른 페이지에 바로 할 일을 정하는 글쇠다(한글 자판에서 같은 자리의 글자도 받는다).
var pageKeys = map[rune]string{'r': "rename", 'R': "rename", 'ㄱ': "rename", 'd': "delete", 'D': "delete", 'ㅇ': "delete"}

// manageHint 는 이름 바꾸기와 지우기를 할 수 있는 페이지 목록 아래의 안내다.
const manageHint = "↑↓ 고르기 · Enter 정하기 · r 이름 바꾸기 · d 지우기 · q 그만두기"

// pickPage 는 페이지 목록에서 하나를 고른다. manage 가 참이면 r(이름 바꾸기), d(지우기)로도 고르고 그 일을 act 로 돌려준다.
// Enter 로 고르면 act 는 빈 글이다.
func (e *lineEditor) pickPage(title string, pages []Page, current string, manage bool) (int, string) {
	if !manage {
		return e.pick(title, pages, current), ""
	}
	old := e.hint
	e.hint = manageHint
	defer func() { e.hint = old }()
	return e.pickKeys(title, pages, current, pageKeys)
}

func (e *lineEditor) pickRaw(title string, pages []Page, current string) int {
	i, _ := e.pickKeys(title, pages, current, nil)
	return i
}

// pickKeys 는 목록을 보여 주고 방향키로 하나를 고르게 한다. keys 의 글쇠를 누르면 그 줄을 고르고 그 글쇠의 일을 돌려준다.
func (e *lineEditor) pickKeys(title string, pages []Page, current string, keys map[rune]string) (int, string) {
	if !e.raw() {
		return -1, ""
	}
	defer e.restore()
	sel := 0
	for i, p := range pages {
		if p.ID == current {
			sel = i
		}
	}
	w := cols()
	drawn := 0
	draw := func() {
		var b strings.Builder
		if drawn > 0 {
			fmt.Fprintf(&b, "\033[%dA", drawn)
		}
		b.WriteString("\r\033[J")
		lines := e.pickLines(title, pages, current, sel, w)
		b.WriteString(strings.Join(lines, "\r\n") + "\r\n")
		drawn = len(lines)
		fmt.Fprint(e.out, b.String())
	}
	// erase 는 그린 목록을 지운다. 고른 뒤에는 부른 쪽이 결과를 한 줄로 남긴다.
	erase := func() {
		if drawn > 0 {
			fmt.Fprintf(e.out, "\033[%dA\r\033[J", drawn)
		}
	}
	draw()
	for {
		r, _, err := e.in.ReadRune()
		if err != nil {
			erase()
			return -1, ""
		}
		if act, ok := keys[r]; ok {
			erase()
			return sel, act
		}
		switch r {
		case '\r', '\n':
			erase()
			return sel, ""
		case 'q', 'Q', 'ㅂ', 0x04:
			erase()
			return -1, ""
		case 'k':
			sel = max(0, sel-1)
		case 'j':
			sel = min(len(pages)-1, sel+1)
		case 0x1b:
			switch e.escape() {
			case "[A":
				sel = max(0, sel-1)
			case "[B":
				sel = min(len(pages)-1, sel+1)
			}
		}
		draw()
	}
}

// pickWindow 는 고르는 목록에서 한 번에 보이는 줄 수다.
const pickWindow = 10

// pickLines 는 고르는 목록을 화면에 그릴 줄들로 만든다. w 는 터미널의 가로 칸 수다.
// 제목과 안내가 터미널 폭을 넘어 두 줄이 되면 지우고 다시 그릴 때 올라가는 줄 수가 모자라 윗줄이 남는다.
// 그래서 모든 줄을 한 줄에 들게 잘라, 그린 줄 수와 화면의 줄 수를 맞춘다.
func (e *lineEditor) pickLines(title string, pages []Page, current string, sel, w int) []string {
	paint := func(code, t string) string {
		if !e.color {
			return t
		}
		return code + t + "\033[0m"
	}
	lines := []string{paint("\033[2m", "  "+fitWidth(title, w-3))}
	top := 0
	if sel >= pickWindow {
		top = sel - pickWindow + 1
	}
	for i := top; i < len(pages) && i < top+pickWindow; i++ {
		p := pages[i]
		mark := "  "
		if p.ID == current {
			mark = "* "
		}
		text := fitWidth(mark+p.Name, w-6)
		if room := w - 6 - width(text) - 2; room > 10 && p.Info != "" {
			text += "  " + fitWidth(p.Info, room)
		}
		if i == sel {
			lines = append(lines, paint("\033[1;38;5;111m", "  ▸ "+text))
		} else {
			lines = append(lines, "    "+text)
		}
	}
	if len(pages) > pickWindow {
		lines = append(lines, paint("\033[2m", fmt.Sprintf("    %d개 가운데 %d번째", len(pages), sel+1)))
	}
	hint := "↑↓ 고르기 · Enter 정하기 · q 그만두기 (* 는 지금 페이지)"
	if e.hint != "" {
		hint = e.hint
	}
	return append(lines, paint("\033[2m", "    "+fitWidth(hint, w-5)))
}
