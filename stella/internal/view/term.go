package view

import (
	"errors"
	"io"
	"os"
	"os/exec"
	"os/signal"
	"strconv"
	"strings"
	"sync/atomic"
	"syscall"
	"time"
	"unicode/utf8"
)

var errNoTerminal = errors.New("페이지 화면은 터미널에서 직접 실행했을 때만 열 수 있습니다")

// Options 는 화면을 띄울 때 정하는 것들이다.
type Options struct {
	Src   Source
	In    *os.File
	Out   io.Writer
	Color bool
	// Open 은 이 페이지를 브라우저에서 연다. nil 이면 o 글쇠가 듣지 않는다.
	Open func() error
}

// parse 는 터미널에서 온 글자들을 글쇠로 나눈다. 아직 다 오지 않은 조각은 rest 로 돌려준다.
func parse(b []byte) (keys []Key, rest []byte) {
	for len(b) > 0 {
		c := b[0]
		switch {
		case c == 0x1b:
			if len(b) == 1 {
				keys = append(keys, Key{Name: "esc"})
				return keys, nil
			}
			if b[1] != '[' && b[1] != 'O' {
				keys = append(keys, Key{Name: "esc"})
				b = b[1:]
				continue
			}
			end := -1
			for i := 2; i < len(b); i++ {
				if b[i] >= '@' && b[i] <= '~' {
					end = i
					break
				}
			}
			if end < 0 {
				return keys, b
			}
			names := map[string]string{"A": "up", "B": "down", "C": "right", "D": "left", "H": "home", "F": "end",
				"1~": "home", "4~": "end", "5~": "pgup", "6~": "pgdn", "Z": "tab"}
			if n := names[string(b[2:end+1])]; n != "" {
				keys = append(keys, Key{Name: n})
			}
			b = b[end+1:]
		case c == '\r' || c == '\n':
			keys = append(keys, Key{Name: "enter"})
			b = b[1:]
		case c == '\t':
			keys = append(keys, Key{Name: "tab"})
			b = b[1:]
		case c == 0x7f || c == 0x08:
			keys = append(keys, Key{Name: "backspace"})
			b = b[1:]
		case c == 0x03:
			keys = append(keys, Key{Name: "ctrl-c"})
			b = b[1:]
		case c == 0x15:
			keys = append(keys, Key{Name: "ctrl-u"})
			b = b[1:]
		case c < 0x20:
			b = b[1:]
		default:
			if !utf8.FullRune(b) {
				return keys, b
			}
			r, n := utf8.DecodeRune(b)
			if r != utf8.RuneError {
				keys = append(keys, Key{R: r})
			}
			b = b[n:]
		}
	}
	return keys, nil
}

func stty(in *os.File, args ...string) (string, error) {
	c := exec.Command("stty", args...)
	c.Stdin = in
	out, err := c.Output()
	return strings.TrimSpace(string(out)), err
}

func size(in *os.File) (w, h int) {
	w, h = 80, 24
	if out, err := stty(in, "size"); err == nil {
		if f := strings.Fields(out); len(f) == 2 {
			if n, err := strconv.Atoi(f[0]); err == nil && n > 0 {
				h = n
			}
			if n, err := strconv.Atoi(f[1]); err == nil && n > 0 {
				w = n
			}
		}
	}
	return w, h
}

// Run 은 페이지 화면을 띄운다. 사용자가 카드를 골라 질문을 적고 나가면 그 질문을 돌려준다.
func Run(opt Options) (ask string, err error) {
	saved, err := stty(opt.In, "-g")
	if err != nil || saved == "" {
		return "", errNoTerminal
	}
	// 글쇠를 하나씩 받고, Ctrl-C 도 글쇠로 받는다. 0.1초마다 읽기를 풀어 주어 화면을 닫을 때 바로 멈출 수 있게 한다.
	if _, err := stty(opt.In, "-icanon", "-echo", "-isig", "min", "0", "time", "1"); err != nil {
		return "", errNoTerminal
	}
	io.WriteString(opt.Out, "\033[?1049h\033[?25l")
	var stop atomic.Bool
	readerDone := make(chan struct{})
	defer func() {
		stop.Store(true)
		<-readerDone
		io.WriteString(opt.Out, "\033[?25h\033[?1049l")
		_, _ = stty(opt.In, saved)
	}()

	keys := make(chan Key, 64)
	go func() {
		defer close(readerDone)
		buf := make([]byte, 256)
		var pending []byte
		for !stop.Load() {
			t := time.Now()
			n, rerr := opt.In.Read(buf)
			if n > 0 {
				var ks []Key
				ks, pending = parse(append(pending, buf[:n]...))
				for _, k := range ks {
					select {
					case keys <- k:
					default: // 밀린 글쇠가 너무 많으면 버린다
					}
				}
				continue
			}
			if len(pending) > 0 { // 뒤따르는 글자가 없으면 혼자 눌린 Esc 다
				pending = nil
				keys <- Key{Name: "esc"}
			}
			if rerr != nil && rerr != io.EOF {
				keys <- Key{Name: "ctrl-c"}
				return
			}
			if time.Since(t) < 20*time.Millisecond { // 입력이 닫혀 읽기가 바로 돌아오면 쉬었다 본다
				time.Sleep(50 * time.Millisecond)
			}
		}
	}()

	m := newModel(opt.Src, opt.Color)
	apply := make(chan func(), 64)
	m.run = func(job func() func()) { go func() { apply <- job() }() }
	m.later = func(d time.Duration, f func()) { time.AfterFunc(d, func() { apply <- f }) }
	m.after = m.later
	// 회전 표시는 색을 쓰고 움직임을 끄지 않았을 때만 돌린다.
	m.anim = opt.Color && os.Getenv("STELLA_NO_ANIM") == "" && os.Getenv("NO_COLOR") == "" && os.Getenv("TERM") != "dumb"
	tick := time.NewTicker(120 * time.Millisecond)
	defer tick.Stop()
	lastSec := -1
	winch := make(chan os.Signal, 1)
	signal.Notify(winch, syscall.SIGWINCH)
	defer signal.Stop(winch)

	m.reload("")
	w, h := size(opt.In)
	for !m.done {
		if m.dirty {
			m.dirty = false
			var b strings.Builder
			b.WriteString("\033[H")
			for i, l := range m.frame(w, h) {
				if i > 0 {
					b.WriteString("\r\n")
				}
				// 창 끝까지 찬 줄 뒤에 줄 끝 지우기를 보내면 터미널이 마지막 글자를 지운다("143,726"이 "143,72"로 보인다).
				// 그런 줄은 지울 것이 없으니 보내지 않는다.
				b.WriteString(l)
				if width(plain(l)) < w {
					b.WriteString("\033[K")
				}
			}
			b.WriteString("\033[J")
			io.WriteString(opt.Out, b.String())
		}
		select {
		case k := <-keys:
			m.key(k)
		case f := <-apply:
			f()
		case <-winch:
			w, h = size(opt.In)
			m.dirty = true
		case <-tick.C:
			// 기다리는 동안 회전 표시를 돌리고, 움직임이 꺼져 있으면 걸린 시간만 초마다 고친다.
			if m.waiting() {
				if m.anim {
					m.spin++
					m.dirty = true
				} else if sec := int(time.Since(m.busySince).Seconds()); m.busy > 0 && sec != lastSec {
					lastSec = sec
					m.dirty = true
				}
			}
		}
		if m.open {
			m.open = false
			switch {
			case opt.Open == nil:
				m.setStatus(stErr, "브라우저를 열 수 없습니다.")
			case opt.Open() != nil:
				m.setStatus(stErr, "브라우저를 열지 못했습니다.")
			case m.local:
				m.setStatus(stOK, "브라우저에서 열었습니다. 이 컴퓨터 안에서만 열리고, stella 를 끄면 닫힙니다.")
			default:
				m.setStatus(stOK, "브라우저에서 열었습니다.")
			}
			m.dirty = true
		}
	}
	return m.ask, nil
}
