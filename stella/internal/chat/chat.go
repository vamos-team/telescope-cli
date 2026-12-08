package chat

import (
	"bufio"
	"context"
	"fmt"
	"io"
	"os"
	"os/signal"
	"strings"
	"sync"
	"time"

	"stella/internal/agent"
)

// Session 은 대화 화면이 바깥에서 받아 쓰는 것들이다.
type Session struct {
	Version string
	User    string
	Server  string
	Dir     string        // 사내 자료 폴더(없으면 빈 글)
	Model   func() string // 고른 모델. 비면 Claude Code 의 기본값
	Color   bool
	In      io.Reader
	Out     io.Writer

	// Canvas 는 지금 작업 중인 캔버스를 돌려준다: 번호, 이름. 없으면 빈 글.
	Canvas func() (id, name string)
	// Ask 는 질문 하나를 에이전트에게 보낸다.
	Ask func(ctx context.Context, prompt, resume string, on func(agent.Event)) (agent.Result, error)
	// Command 는 /canvas 같은 명령을 실행하고 보여 줄 글을 돌려준다. 모르는 명령이면 ok 가 false.
	Command func(name string, args []string) (text string, ok bool)
	// Explain 은 오류를 사용자에게 보일 한 줄로 바꾼다.
	Explain func(error) string
	// Logout 은 로그인 정보를 지운다. nil 이면 대화 안에서 로그아웃할 수 없다.
	Logout func() error
	// Home 은 첫 화면에 보일 정보를 모아 준다. nil 이면 캔버스 이름만 보인다.
	Home func() Home
	// View 는 캔버스 화면을 띄운다. 사용자가 카드를 골라 질문을 적고 나오면 그 질문을 돌려준다. nil 이면 쓰지 않는다.
	View func() (ask string, err error)

	shown string // 화면에 마지막으로 알린 모델
}

var frames = []string{"⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"}

// progress 는 지금 하는 일 한 줄을 제자리에서 돌리며 보여 준다.
type progress struct {
	mu   sync.Mutex
	out  io.Writer
	st   style
	live bool // 제자리 갱신을 쓸 수 있는가(터미널)
	cur  string
	n    int
	stop chan struct{}
	done chan struct{}
}

func (p *progress) start(text string) {
	p.cur = text
	if !p.live {
		return
	}
	p.stop, p.done = make(chan struct{}), make(chan struct{})
	go func() {
		defer close(p.done)
		t := time.NewTicker(90 * time.Millisecond)
		defer t.Stop()
		i := 0
		for {
			p.mu.Lock()
			fmt.Fprintf(p.out, "\r\033[K  %s%s%s %s", p.st.accent, frames[i%len(frames)], p.st.reset, p.label())
			p.mu.Unlock()
			i++
			select {
			case <-p.stop:
				return
			case <-t.C:
			}
		}
	}()
}

func (p *progress) label() string {
	if p.n > 1 {
		return fmt.Sprintf("%s %s(%d번째)%s", p.cur, p.st.dim, p.n, p.st.reset)
	}
	return p.cur
}

// step 은 새 일을 알린다. 앞의 일은 끝난 줄로 남긴다. 같은 일이 이어지면 횟수만 올린다.
func (p *progress) step(text string) {
	p.mu.Lock()
	defer p.mu.Unlock()
	if text == p.cur {
		p.n++
		return
	}
	p.finishLocked()
	p.cur, p.n = text, 1
}

func (p *progress) finishLocked() {
	if p.cur == "" || p.cur == thinking {
		return
	}
	line := p.cur
	if p.n > 1 {
		line = fmt.Sprintf("%s %s× %d%s", p.cur, p.st.dim, p.n, p.st.reset)
	}
	if p.live {
		fmt.Fprintf(p.out, "\r\033[K  %s✓%s %s\n", p.st.ok, p.st.reset, line)
	} else {
		fmt.Fprintf(p.out, "  ✓ %s\n", line)
	}
}

func (p *progress) end() {
	if p.live && p.stop != nil {
		close(p.stop)
		<-p.done
	}
	p.mu.Lock()
	p.finishLocked()
	if p.live {
		fmt.Fprint(p.out, "\r\033[K")
	}
	p.mu.Unlock()
}

const thinking = "생각하고 있습니다"

// prompt 는 입력 칸 앞의 표시다. 터미널에서는 캔버스 이름을 입력 칸 아래 줄에 따로 보이므로 표시만 둔다.
func (s *Session) prompt(st style, live bool) string {
	if live {
		return fmt.Sprintf("  %s%s›%s ", st.bold, st.accent, st.reset)
	}
	id, name := s.Canvas()
	if id == "" {
		return "  캔버스 없음 › "
	}
	return fmt.Sprintf("  %s번 %s › ", id, name)
}

// footer 는 입력 칸 아래에 보이는 한 줄이다. 지금 어느 캔버스에서 일하는지를 이름으로 알려 준다.
func (s *Session) footer(st style, w int) string {
	hint := "/ 명령"
	id, name := s.Canvas()
	if id == "" {
		return fmt.Sprintf("  %s캔버스 없음 · /canvas 로 고릅니다%s", st.dim, st.reset)
	}
	if name == "" {
		name = "이름 없는 캔버스"
	}
	tail := fmt.Sprintf(" · %s번", id)
	room := w - 4 - width(tail) - width(hint) - 3
	if room < 8 {
		room = 8
	}
	left := "✦ " + fitWidth(name, room)
	gap := w - 2 - width(left) - width(tail) - width(hint) - 1
	if gap < 2 {
		gap = 2
	}
	return fmt.Sprintf("  %s%s%s%s%s%s%s%s%s", st.accent, left, st.reset, st.dim, tail, strings.Repeat(" ", gap), hint, st.reset, "")
}

func (s *Session) banner(st style, live bool) (hasCanvas bool) {
	h := Home{}
	if s.Home != nil {
		h = s.Home()
	}
	if h.Canvas == nil {
		if id, name := s.Canvas(); id != "" {
			h.Canvas = &CanvasInfo{ID: id, Name: name, With: -1}
		}
	}
	w := 80
	if live {
		w = cols()
	}
	fmt.Fprint(s.Out, s.home(st, h, w))
	return h.Canvas != nil
}

const help = `  궁금한 것을 평소 말하듯 쓰면 됩니다. 예:
    SKT 2025년 분기별 영업이익을 표로 보여 줘
    사업보고서에서 사고 관련 비용이 얼마인지 찾아 줘
    방금 내용을 캔버스에 정리해 줘
    지금 캔버스 기준으로 다시 분석해 줘
    홍길동 님을 이 캔버스에 초대해 줘

  / 를 치면 명령 목록이 뜹니다. ↑↓ 로 고르고 Enter 로 실행합니다.

  캔버스
    /view           캔버스 화면을 엽니다 (카드 보기, 찾아서 올리기, 지우기)
    /canvas         내 캔버스 목록을 봅니다
    /canvas 177     작업할 캔버스를 바꿉니다 (none 을 넣으면 비웁니다)
    /share          이 캔버스를 함께 쓰는 사람을 봅니다

  대화
    /new            새 대화를 시작합니다 (앞의 대화를 잊습니다)
    /model          지금 모델을 봅니다
    /model sonnet   모델을 바꿉니다 (opus, sonnet, haiku, default)

  계정
    /status         로그인과 연결 상태를 봅니다
    /logout         로그아웃하고 끝냅니다
    /exit           끝냅니다 (exit 만 쳐도 됩니다)

  캔버스 화면에서는 ↑↓ 로 카드를 고르고, / 로 표와 문서를 찾아 올리고,
  a 로 고른 카드에 대해 질문하고, d 로 지우고, q 로 돌아옵니다.

  답을 기다리는 중에 Ctrl-C 를 누르면 멈춥니다.`

// turn 은 질문 하나를 보내고 답을 그린다. 돌려주는 값은 이어 갈 대화 번호.
func (s *Session) turn(ctx context.Context, st style, text, resume string, live bool) (string, error) {
	p := &progress{out: s.Out, st: st, live: live}
	p.start(thinking)
	res, err := s.Ask(ctx, text, resume, func(ev agent.Event) {
		if ev.Tool != "" {
			p.step(Activity(ev.Tool, ev.Input))
		}
	})
	p.end()
	if err != nil {
		return res.SessionID, err
	}
	fmt.Fprintln(s.Out)
	fmt.Fprintln(s.Out, Render(res.Text, s.Color))
	if res.Model != "" && res.Model != s.shown {
		s.shown = res.Model
		fmt.Fprintf(s.Out, "%s답한 모델: %s%s\n", st.dim, res.Model, st.reset)
	}
	fmt.Fprintln(s.Out)
	return res.SessionID, nil
}

// Once 는 질문 하나에 답하고 끝낸다.
func (s *Session) Once(ctx context.Context, text string, live bool) error {
	st := newStyle(s.Color)
	if id, name := s.Canvas(); id != "" {
		fmt.Fprintf(s.Out, "%s[%s번 %s]%s\n", st.dim, id, name, st.reset)
	}
	_, err := s.turn(ctx, st, text, "", live)
	return err
}

// Run 은 대화 화면을 돈다.
func (s *Session) Run(live bool) error {
	st := newStyle(s.Color)
	hasCanvas := s.banner(st, live)
	first := true // 첫 화면의 번호는 첫 입력에서만 듣는다. 그 뒤의 "1" 은 에이전트에게 하는 대답일 수 있다
	ed := &lineEditor{in: bufio.NewReader(s.In), out: s.Out, color: s.Color}
	defer ed.restore()
	resume := ""
	sig := make(chan os.Signal, 1)
	signal.Notify(sig, os.Interrupt)
	defer signal.Stop(sig)
	for {
		prompt := s.prompt(st, live)
		ed.frame = func(w int) string { return s.footer(st, w) }
		type lineRes struct {
			text string
			err  error
		}
		ch := make(chan lineRes, 1)
		go func() {
			var l string
			var err error
			if live {
				l, err = ed.read(prompt)
			} else {
				fmt.Fprint(s.Out, prompt)
				l, err = ed.in.ReadString('\n')
			}
			ch <- lineRes{l, err}
		}()
		var line string
		select {
		case <-sig:
			ed.restore()
			fmt.Fprintln(s.Out, "\n다음에 또 만나요.")
			return nil
		case r := <-ch:
			if r.err != nil && strings.TrimSpace(r.text) == "" {
				fmt.Fprintln(s.Out)
				return nil
			}
			line = strings.TrimSpace(r.text)
		}
		if line == "" {
			continue
		}
		if cmd := shortcut(line, hasCanvas); cmd != "" && first {
			line = cmd
		} else {
			first = false
		}
		switch strings.ToLower(line) {
		case "exit", "quit", "/exit", "/quit", "/q", "종료", "끝":
			fmt.Fprintln(s.Out, "다음에 또 만나요.")
			return nil
		case "/help", "/?", "?":
			fmt.Fprintln(s.Out, help)
			fmt.Fprintln(s.Out)
			continue
		case "/new":
			resume = ""
			fmt.Fprintln(s.Out, "새 대화를 시작합니다.")
			fmt.Fprintln(s.Out)
			continue
		}
		if strings.ToLower(line) == "/logout" {
			if s.Logout == nil {
				fmt.Fprintln(s.Out, "여기서는 로그아웃할 수 없습니다. 대화 밖에서 stella logout 을 실행해 주세요.")
				fmt.Fprintln(s.Out)
				continue
			}
			// 잘못 고른 것일 수 있으니 한 번 묻는다. 로그아웃하면 다시 쓸 때 비밀번호가 필요하다.
			question := "  로그아웃할까요? 다시 쓰려면 사번과 비밀번호로 로그인해야 합니다. [y/N] "
			var answer string
			if live {
				ed.frame = nil // 확인 질문은 감싸지 않는다
				answer, _ = ed.read(question)
			} else {
				fmt.Fprint(s.Out, question)
				answer, _ = ed.in.ReadString('\n')
			}
			if a := strings.ToLower(strings.TrimSpace(answer)); a != "y" && a != "yes" && a != "ㅛ" && a != "네" && a != "예" {
				fmt.Fprintln(s.Out, "로그아웃하지 않았습니다.")
				fmt.Fprintln(s.Out)
				continue
			}
			if err := s.Logout(); err != nil {
				fmt.Fprintf(s.Out, "%s%s%s\n\n", st.warn, s.Explain(err), st.reset)
				continue
			}
			fmt.Fprintln(s.Out, "로그아웃했습니다. 다시 쓰려면 stella login 을 실행해 주세요.")
			return nil
		}
		if l := strings.ToLower(line); l == "/view" || l == "/v" || l == "/보기" {
			if s.View == nil || !live {
				fmt.Fprintln(s.Out, "캔버스 화면은 터미널에서 직접 실행했을 때만 열 수 있습니다.")
				fmt.Fprintln(s.Out)
				continue
			}
			ask, err := s.View()
			if err != nil {
				fmt.Fprintf(s.Out, "%s%s%s\n\n", st.warn, s.Explain(err), st.reset)
				continue
			}
			if ask == "" {
				continue
			}
			// 화면에서 카드를 골라 적은 질문을 그대로 이어서 묻는다.
			fmt.Fprintln(s.Out, prompt+ask)
			line = ask
		}
		if strings.HasPrefix(line, "/") {
			parts := strings.Fields(line[1:])
			if len(parts) == 0 {
				continue
			}
			if text, ok := s.Command(parts[0], parts[1:]); ok {
				fmt.Fprintln(s.Out, text)
			} else {
				fmt.Fprintf(s.Out, "모르는 명령입니다: /%s  (/help 로 쓸 수 있는 명령을 볼 수 있습니다)\n", parts[0])
			}
			fmt.Fprintln(s.Out)
			continue
		}
		ctx, cancel := context.WithCancel(context.Background())
		stopped := make(chan struct{})
		go func() {
			select {
			case <-sig:
				cancel()
			case <-stopped:
			}
		}()
		id, err := s.turn(ctx, st, line, resume, live)
		close(stopped)
		cancel()
		if id != "" {
			resume = id
		}
		if err != nil {
			if ctx.Err() != nil {
				fmt.Fprintf(s.Out, "%s멈췄습니다.%s\n\n", st.warn, st.reset)
				continue
			}
			fmt.Fprintf(s.Out, "%s%s%s\n\n", st.warn, s.Explain(err), st.reset)
		}
	}
}
