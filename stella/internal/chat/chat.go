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
	"stella/internal/view"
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

	// Canvas 는 지금 작업 중인 페이지를 돌려준다: 번호, 이름. 없으면 빈 글.
	Canvas func() (id, name string)
	// Ask 는 질문 하나를 에이전트에게 보낸다.
	Ask func(ctx context.Context, prompt, resume string, on func(agent.Event)) (agent.Result, error)
	// Command 는 /page 같은 명령을 실행하고 보여 줄 글을 돌려준다. 모르는 명령이면 ok 가 false.
	Command func(name string, args []string) (text string, ok bool)
	// Explain 은 오류를 사용자에게 보일 한 줄로 바꾼다.
	Explain func(error) string
	// Logout 은 로그인 정보를 지운다. nil 이면 대화 안에서 로그아웃할 수 없다.
	Logout func() error
	// Pages 는 내 페이지 목록과 지금 작업 중인 페이지의 번호를 돌려준다. nil 이면 /page 는 목록만 보여 준다.
	Pages func() (pages []Page, current string, err error)
	// SetPage 는 작업할 페이지를 바꾸고 알릴 글을 돌려준다.
	SetPage func(id string) (string, error)
	// Home 은 첫 화면에 보일 정보를 모아 준다. nil 이면 페이지 이름만 보인다.
	Home func() Home
	// View 는 페이지 화면을 띄운다. 사용자가 카드를 골라 질문을 적고 나오면 그 질문을 돌려준다. nil 이면 쓰지 않는다.
	View func() (ask string, err error)
	// Account 는 지금의 로그인과 폴더 설정을 돌려준다. nil 이면 User 와 Dir 로 로그인된 것으로 본다.
	Account func() Account
	// Login 은 사번과 비밀번호로 로그인하고 알릴 글을 돌려준다. nil 이면 대화 안에서 로그인할 수 없다.
	Login func(employee, password string) (string, error)
	// SetFolder 는 폴더를 정하고 알릴 글을 돌려준다. kind 는 internal(사내 자료) 또는 report(보고서 저장), dir 이 none 이면 지운다.
	SetFolder func(kind, dir string) (string, error)
	// NewPage 는 새 페이지를 만들어 작업 중인 페이지로 정하고 알릴 글을 돌려준다.
	// local 이면 내 컴퓨터 페이지를 만들고, from 이 있으면 그 페이지의 카드와 연결을 복사해 온다.
	NewPage func(name string, local bool, from string) (string, error)
	// Cites 는 답에 붙은 근거를 계정 이름과 값, 문서 이름과 쪽으로 푼다. nil 이면 번호만 보인다.
	Cites func(ctx context.Context, cites []Cite) []Evidence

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

// prompt 는 입력 칸 앞의 표시다. 터미널에서는 페이지 이름을 입력 칸 아래 줄에 따로 보이므로 표시만 둔다.
func (s *Session) prompt(st style, live bool) string {
	if live {
		return fmt.Sprintf("  %s%s›%s ", st.bold, st.accent, st.reset)
	}
	id, name := s.Canvas()
	if id == "" {
		return "  페이지 없음 › "
	}
	return fmt.Sprintf("  %s › ", name)
}

// footer 는 입력 칸 아래에 보이는 한 줄이다. 지금 어느 페이지에서 일하는지를 이름으로 알려 준다.
func (s *Session) footer(st style, w int) string {
	hint := "/ 명령"
	if !s.account().LoggedIn {
		return fmt.Sprintf("  %s로그인 전 · /login 으로 로그인합니다%s", st.dim, st.reset)
	}
	id, name := s.Canvas()
	if id == "" {
		return fmt.Sprintf("  %s페이지 없음 · /page 로 고릅니다%s", st.dim, st.reset)
	}
	if name == "" {
		name = id + "번 페이지" // 이름을 아직 받지 못했을 때만 번호를 보인다
	}
	if localID(id) {
		name += " (내 컴퓨터)"
	}
	left := "✦ " + fitWidth(name, max(8, w-6-width(hint)))
	gap := max(2, w-3-width(left)-width(hint))
	return fmt.Sprintf("  %s%s%s%s%s%s%s", st.accent, left, st.reset, st.dim, strings.Repeat(" ", gap), hint, st.reset)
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
    방금 내용을 페이지에 정리해 줘
    지금 페이지 기준으로 다시 분석해 줘
    홍길동 님을 이 페이지에 초대해 줘

  / 를 치면 명령 목록이 뜹니다. ↑↓ 로 고르고 Enter 로 실행합니다.

  페이지
    /view           터미널에서 페이지를 봅니다 (카드 보기, 표·문서 찾아 올리기, 지우기)
    /open           작업 중인 페이지를 브라우저에서 엽니다
                    내 컴퓨터 페이지는 카드 옮기기·잇기·정리, 재무제표 조회, 강조 표시를 브라우저에서 합니다
    /page           내 페이지 목록에서 ↑↓ 로 고릅니다
    /page 통신      이름의 일부나 번호로 바로 바꿉니다 (none 을 넣으면 비웁니다)
    /new            새 페이지를 만듭니다 (telescope 페이지나 내 컴퓨터 페이지를 고릅니다.
                    telescope 페이지를 보던 중이면 그 페이지를 내 컴퓨터로 복사할 수도 있습니다)
    /new 이름       이름을 정한 채로 만듭니다
    /share          이 페이지를 함께 쓰는 사람을 봅니다 (telescope 페이지만)
    /report         페이지 내용으로 보고서를 만들어 브라우저에 띄웁니다
    /report 요청    원하는 방향을 붙입니다 (예: /report 3사 수익성 비교 중심으로)

  대화
    /refresh        대화를 새로 시작합니다 (앞의 대화를 잊습니다. 페이지는 그대로입니다)
    /model          지금 모델을 봅니다
    /model sonnet   모델을 바꿉니다 (opus, sonnet, haiku, default)

  계정과 폴더
    /login          로그인합니다 (다른 사번으로 바꿀 때도 씁니다)
    /folder         사내 자료 폴더와 보고서 저장 폴더를 목록에서 펼쳐 가며 고릅니다
    /folder 경로    사내 자료 폴더를 바로 정합니다 (none 을 넣으면 쓰지 않습니다)
    /status         로그인, 연결, 폴더 상태를 봅니다
    /logout         로그아웃하고 끝냅니다
    /exit           끝냅니다 (exit 만 쳐도 됩니다)

  페이지 화면(/view)에서는 ↑↓ 로 카드를 고르고, / 로 표와 문서를 찾아 올리고,
  a 로 고른 카드에 대해 질문하고, t 로 표 전체에서 고른 행을 보고, d 로 지우고,
  o 로 브라우저에서 열고, q 로 돌아옵니다.

  "근거가 되는 곳을 칠해 줘"라고 하면 stella 가 내 컴퓨터 페이지의 카드에 강조를 남깁니다.
  브라우저 화면에서 펼친 카드의 강조 펜으로 직접 칠할 수도 있고, stella 는 그것도 읽습니다.

  답의 [1], [2] 는 근거 번호입니다. 답 아래 "근거"에 어느 표의 어느 계정, 어느 문서의 몇 쪽인지 나옵니다.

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
	text, cites := number(res.Text)
	fmt.Fprintln(s.Out, Render(text, s.Color))
	if len(cites) > 0 {
		// 근거 번호를 계정 이름과 값, 문서와 쪽으로 풀어 답 아래에 붙인다. 풀지 못해도 번호는 그대로 보인다.
		var found []Evidence
		if s.Cites != nil {
			found = s.Cites(ctx, cites)
		}
		fmt.Fprintln(s.Out)
		fmt.Fprintln(s.Out, strings.Join(evidenceLines(st, cites, found), "\n"))
	}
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
		fmt.Fprintf(s.Out, "%s[%s]%s\n", st.dim, pageLabel(id, name), st.reset)
	}
	_, err := s.turn(agent.WithQuestion(ctx, view.Question(text)), st, text, "", live)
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
		if cmd := shortcut(line, s.account(), hasCanvas); cmd != "" && first {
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
		case "/refresh", "/clear", "/새로":
			resume = ""
			fmt.Fprintln(s.Out, "대화를 새로 시작합니다. 앞의 대화는 잊었고, 작업 중인 페이지는 그대로입니다.")
			fmt.Fprintln(s.Out)
			continue
		}
		// 로그인과 폴더는 로그인하지 않은 상태에서도 정할 수 있다.
		if f := strings.Fields(line); len(f) > 0 {
			switch strings.ToLower(f[0]) {
			case "/login":
				if s.login(ed, st, live) {
					// 사람이 바뀌었을 수 있으니 대화를 새로 시작하고 첫 화면을 다시 보인다.
					resume = ""
					fmt.Fprintln(s.Out)
					hasCanvas = s.banner(st, live)
					first = true
				} else {
					fmt.Fprintln(s.Out)
				}
				continue
			case "/folder", "/폴더":
				s.folder(ed, st, live, strings.TrimSpace(strings.TrimPrefix(line, f[0])))
				fmt.Fprintln(s.Out)
				continue
			}
			if !s.account().LoggedIn && strings.ToLower(f[0]) != "/status" {
				fmt.Fprintln(s.Out, "먼저 로그인이 필요합니다. /login 을 입력해 주세요.")
				fmt.Fprintln(s.Out)
				continue
			}
			if strings.ToLower(f[0]) == "/new" {
				s.newPage(ed, st, live, strings.TrimSpace(strings.TrimPrefix(line, f[0])))
				fmt.Fprintln(s.Out)
				continue
			}
		}
		// /page 만 치면 목록에서 방향키로 고른다. 번호나 이름을 붙이면 바로 바꾼다.
		if l := strings.ToLower(line); (l == "/page" || l == "/canvas") && live && s.Pages != nil && s.SetPage != nil {
			pages, cur, err := s.Pages()
			if err != nil {
				fmt.Fprintf(s.Out, "%s%s%s\n\n", st.warn, s.Explain(err), st.reset)
				continue
			}
			if len(pages) == 0 {
				fmt.Fprintln(s.Out, "아직 페이지가 없습니다. \"새 페이지를 만들어 줘\"라고 하면 만들어 줍니다.")
				fmt.Fprintln(s.Out)
				continue
			}
			i := ed.pick("작업할 페이지를 고릅니다", pages, cur)
			if i < 0 {
				fmt.Fprintln(s.Out, "바꾸지 않았습니다.")
				fmt.Fprintln(s.Out)
				continue
			}
			text, err := s.SetPage(pages[i].ID)
			if err != nil {
				text = s.Explain(err)
			}
			fmt.Fprintln(s.Out, text)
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
				fmt.Fprintln(s.Out, "페이지 화면은 터미널에서 직접 실행했을 때만 열 수 있습니다.")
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
		question := view.Question(line) // 질문 메모에는 사용자가 친 글만 적는다
		// /report 는 에이전트에게 보고서를 부탁하는 말로 바꿔 보낸다.
		if ask, ok := reportAsk(line); ok {
			line, question = ask, ""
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
		id, err := s.turn(agent.WithQuestion(ctx, question), st, line, resume, live)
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

// reportAsk 는 "/report 요청"을 에이전트에게 보낼 말로 바꾼다.
func reportAsk(line string) (string, bool) {
	f := strings.Fields(line)
	if len(f) == 0 {
		return "", false
	}
	if c := strings.ToLower(f[0]); c != "/report" && c != "/보고서" {
		return "", false
	}
	want := strings.TrimSpace(strings.Join(f[1:], " "))
	ask := "지금 작업 중인 페이지의 카드와 메모를 읽고, 그 내용을 바탕으로 보고서를 만들어 주세요(write_report). 페이지는 고치지 않습니다."
	if want != "" {
		ask += " 요청: " + want
	}
	return ask, true
}

// localID 는 내 컴퓨터 페이지의 번호(L 과 16진수 8자리)인지 본다. canvas.IsLocal 과 같다.
func localID(id string) bool {
	if len(id) != 9 || id[0] != 'L' {
		return false
	}
	for _, r := range id[1:] {
		if !strings.ContainsRune("0123456789abcdef", r) {
			return false
		}
	}
	return true
}

// pageLabel 은 페이지를 한 줄로 이른다. telescope 페이지는 번호와 이름, 내 컴퓨터 페이지는 있는 곳과 이름이다.
func pageLabel(id, name string) string {
	if localID(id) {
		return name + " (내 컴퓨터)"
	}
	return id + "번 " + name
}
