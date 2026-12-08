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

	"stela/internal/agent"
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

func (s *Session) prompt(st style) string {
	id, name := s.Canvas()
	tag := "캔버스 없음"
	if id != "" {
		tag = id + "번"
		if name != "" {
			r := []rune(name)
			if len(r) > 24 {
				name = string(r[:24]) + "…"
			}
			tag += " " + name
		}
	}
	return fmt.Sprintf("%s[%s]%s %s›%s ", st.dim, tag, st.reset, st.accent, st.reset)
}

func (s *Session) banner(st style) {
	fmt.Fprintf(s.Out, "%s%sstela%s %s%s · telescope-cli%s\n", st.bold, st.accent, st.reset, st.dim, s.Version, st.reset)
	fmt.Fprintf(s.Out, "%s 님, 안녕하세요. telescope 에 연결되어 있습니다.\n", s.User)
	if s.Dir != "" {
		fmt.Fprintf(s.Out, "%s사내 자료: %s (이 폴더의 내용은 밖으로 보내지 않습니다)%s\n", st.dim, s.Dir, st.reset)
	}
	if id, name := s.Canvas(); id != "" {
		fmt.Fprintf(s.Out, "%s작업 중인 캔버스: %s번 %s%s\n", st.dim, id, name, st.reset)
	} else {
		fmt.Fprintf(s.Out, "%s작업 중인 캔버스가 없습니다. /canvas 로 고르거나, 질문하면서 새로 만들어 달라고 하세요.%s\n", st.dim, st.reset)
	}
	model := "Claude Code 기본값"
	if s.Model != nil && s.Model() != "" {
		model = s.Model()
	}
	fmt.Fprintf(s.Out, "%s모델: %s (/model 로 바꿀 수 있습니다)%s\n", st.dim, model, st.reset)
	fmt.Fprintf(s.Out, "%s궁금한 것을 평소 말하듯 물어보세요. /help 는 도움말, exit 는 끝내기입니다.%s\n\n", st.dim, st.reset)
}

const help = `  그냥 질문을 쓰면 됩니다. 예:
    SKT 2025년 분기별 영업이익을 표로 보여 줘
    방금 내용을 캔버스에 정리해 줘
    지금 캔버스 기준으로 다시 분석해 줘

  /view            캔버스 화면 열기 (카드 보기, 찾아서 올리기, 지우기)
  /canvas          내 캔버스 목록
  /canvas 177      작업할 캔버스 정하기
  /canvas none     작업 중인 캔버스 비우기
  /share           이 캔버스를 함께 쓰는 사람 (초대는 "홍길동 님 초대해 줘"처럼 말로)
  /model           지금 모델 보기
  /model sonnet    모델 바꾸기 (opus, sonnet, haiku. default 는 Claude Code 기본값)
  /new             새 대화 시작 (앞의 대화를 잊습니다)
  /status          로그인과 연결 상태
  exit             끝내기`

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
	s.banner(st)
	ed := &lineEditor{in: bufio.NewReader(s.In), out: s.Out}
	defer ed.restore()
	resume := ""
	sig := make(chan os.Signal, 1)
	signal.Notify(sig, os.Interrupt)
	defer signal.Stop(sig)
	for {
		prompt := s.prompt(st)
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
