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
	pw := width(visible(prompt))
	var buf []rune
	pos, rows := 0, 0 // rows: 지난번에 그린 뒤 커서가 첫 줄에서 몇 줄 아래에 있었는가
	hist := len(e.history)
	draft := ""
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
		draw()
		fmt.Fprint(e.out, "\n")
	}
	set := func(s string) { buf = []rune(s); pos = len(buf) }
	draw()
	for {
		r, _, err := e.in.ReadRune()
		if err != nil {
			finish()
			return string(buf), err
		}
		switch r {
		case '\r', '\n':
			finish()
			line := strings.TrimSpace(string(buf))
			if line != "" && (len(e.history) == 0 || e.history[len(e.history)-1] != line) {
				e.history = append(e.history, line)
			}
			return line, nil
		case 0x7f, 0x08: // 지우기
			if pos > 0 {
				buf = append(buf[:pos-1], buf[pos:]...)
				pos--
			}
		case 0x04: // Ctrl-D
			if len(buf) == 0 {
				finish()
				return "", io.EOF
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
			seq := e.escape()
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
				if hist > 0 {
					if hist == len(e.history) {
						draft = string(buf)
					}
					hist--
					set(e.history[hist])
				}
			case "[B":
				if hist < len(e.history) {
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
				continue
			}
			buf = append(buf[:pos], append([]rune{r}, buf[pos:]...)...)
			pos++
		}
		draw()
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
