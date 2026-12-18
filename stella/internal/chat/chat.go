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
	"unicode"

	"stella/internal/agent"
	"stella/internal/credits"
	"stella/internal/view"

	"stella/internal/prose"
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
	// PageFacts 는 이름을 바꾸거나 지우기 전에 보일 페이지 정보다. nil 이면 /page 목록에서 이름을 바꾸거나 지우지 않는다.
	PageFacts func(id string) (PageFacts, error)
	// RenamePage 는 페이지 이름을 바꾸고 알릴 글을 돌려준다.
	RenamePage func(id, name string) (string, error)
	// DeletePage 는 페이지를 지우고(내 컴퓨터 페이지는 휴지통 폴더로 옮기고) 알릴 글을 돌려준다. 확인은 대화 화면이 먼저 받는다.
	DeletePage func(id string) (string, error)
	// Reports 는 보고서 폴더의 지난 보고서를 새것부터 돌려준다(ID 는 파일 경로). dir 은 그 폴더다. nil 이면 /reports 를 쓰지 않는다.
	Reports func() (list []Page, dir string, err error)
	// OpenFile 은 파일이나 폴더를 기본 프로그램으로 띄운다.
	OpenFile func(path string) error
	// Home 은 첫 화면에 보일 정보를 모아 준다. nil 이면 페이지 이름만 보인다.
	Home func() Home
	// View 는 페이지 화면을 띄운다. 사용자가 카드를 골라 질문을 적고 나오면 그 질문을 돌려준다. nil 이면 쓰지 않는다.
	View func() (ask string, err error)
	// Account 는 지금의 로그인과 폴더 설정을 돌려준다. nil 이면 User 와 Dir 로 로그인된 것으로 본다.
	Account func() Account
	// Login 은 사번과 비밀번호로 로그인하고 알릴 글을 돌려준다. nil 이면 대화 안에서 로그인할 수 없다.
	Login func(employee, password string) (string, error)
	// LoginIssue 는 로그인 오류를 가른다. 비밀번호가 틀렸으면 bad, 서버에 닿지 못했으면 offline 이다. nil 이면 다시 묻지 않는다.
	LoginIssue func(error) (bad, offline bool)
	// SetFolder 는 폴더를 정하고 알릴 글을 돌려준다. kind 는 internal(사내 자료) 또는 report(보고서 저장), dir 이 none 이면 지운다.
	SetFolder func(kind, dir string) (string, error)
	// NewPage 는 새 페이지를 만들어 작업 중인 페이지로 정하고 알릴 글을 돌려준다.
	// local 이면 내 컴퓨터 페이지를 만들고, from 이 있으면 그 페이지의 카드와 연결을 복사해 온다.
	NewPage func(name string, local bool, from string) (string, error)
	// Engine 은 지금 무엇으로 답하는지를 첫 화면에 보일 말로 돌려준다(예: "Claude Code · sonnet", "gpt-6.1-terra · api.openai.com").
	Engine func() string
	// Models 는 지금 고를 수 있는 모델 목록과 지금 모델, 목록 위에 보일 한 줄을 돌려준다. nil 이면 /model 은 글로만 알린다.
	Models func() (items []Page, current, title string, err error)
	// SetModel 은 모델을 바꾸고 알릴 글을 돌려준다.
	SetModel func(id string) (string, error)
	// Efforts 는 지금 답하는 쪽에서 고를 만한 추론 강도와 지금 값(비면 기본값), 적용되는 곳을 돌려준다.
	// SetEffort 는 추론 강도를 정한다. 비우면 기본값으로 돌린다.
	Efforts   func() (levels []string, current, where string)
	SetEffort func(level string) (string, error)
	// Agent 는 답하는 모델(Claude Code 또는 OpenAI 호환 API)을 고르는 일들이다. nil 이면 대화 안에서 바꿀 수 없다.
	Agent *AgentSetup
	// Cites 는 답에 붙은 근거를 계정 이름과 값, 문서 이름과 쪽으로 푼다. nil 이면 번호만 보인다.
	Cites func(ctx context.Context, cites []Cite) []Evidence

	shown string // 화면에 마지막으로 알린 모델
	wg    writeGuard
}

var frames = []string{"⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"}

// progress 는 지금 하는 일 한 줄을 제자리에서 돌리며 보여 준다.
type progress struct {
	mu        sync.Mutex
	out       io.Writer
	st        style
	live      bool // 제자리에서 도는 표시를 쓰는가(터미널)
	still     bool // 돌리지 않고 시작한 일을 한 줄로만 알리는가(움직임을 끈 터미널)
	stoppable bool // Ctrl-C 로 멈출 수 있는가
	w         int  // 터미널의 가로 칸 수
	cur       string
	sub       string // 회전 줄 아래에 흐리게 덮어쓰는 에이전트의 말
	n         int
	t0        time.Time
	stop      chan struct{}
	done      chan struct{}
	ended     bool // end 가 불렸다. 그 뒤에는 다시 돌리지 않는다
}

func (p *progress) start(text string) {
	p.cur, p.t0 = text, time.Now()
	if p.w <= 0 {
		p.w = 80
	}
	if p.still {
		fmt.Fprintf(p.out, "  %s· %s%s\n", p.st.dim, text, p.st.reset)
	}
	if !p.live {
		return
	}
	p.loop()
}

// loop 는 커서를 숨기고 표시를 돌리기 시작한다.
func (p *progress) loop() {
	fmt.Fprint(p.out, "\033[?25l") // 도는 동안 커서를 숨긴다
	p.stop, p.done = make(chan struct{}), make(chan struct{})
	go func() {
		defer close(p.done)
		t := time.NewTicker(90 * time.Millisecond)
		defer t.Stop()
		i := 0
		for {
			p.mu.Lock()
			p.drawLocked(frames[i%len(frames)])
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

// drawLocked 는 회전 줄을 그리고, 에이전트의 말이 있으면 그 아래 한 줄에 흐리게 보인다. 커서는 회전 줄 맨 앞에 둔다.
func (p *progress) drawLocked(frame string) {
	if p.live {
		p.w = cols() // 창 크기가 바뀌어도 한 줄에 들게 그때마다 폭을 다시 읽는다
	}
	var b strings.Builder
	b.WriteString("\r\033[J  " + p.st.accent + frame + p.st.reset + " " + p.label(time.Since(p.t0)))
	if p.sub != "" {
		b.WriteString("\r\n    " + p.st.dim + fitWidth(p.sub, max(10, p.w-8)) + p.st.reset + "\033[1A")
	}
	// 커서는 늘 회전 줄 맨 앞에 둔다. 창이 좁아져 터미널이 줄을 다시 접어도 다음 그림이 그 줄 처음부터 지운다
	b.WriteString("\r")
	fmt.Fprint(p.out, b.String())
}

// label 은 회전 표시 옆의 글이다. 3초가 지나면 걸린 시간을, 10초가 넘으면 멈추는 법을 붙인다.
func (p *progress) label(el time.Duration) string {
	var extra []string
	if p.n > 1 {
		extra = append(extra, fmt.Sprintf("(%d번째)", p.n))
	}
	if el >= 3*time.Second {
		extra = append(extra, fmt.Sprintf("· %d초", int(el/time.Second)))
	}
	if el >= 10*time.Second && p.stoppable {
		extra = append(extra, "· Ctrl-C 로 멈춥니다")
	}
	room := p.w - 5 // "  ⠋ " 과 끝의 한 칸
	// 좁은 창에서는 하던 일의 이름을 남기고 덧붙인 말부터 뺀다.
	for len(extra) > 0 && width(strings.Join(extra, " "))+1+min(width(p.cur), 12) > room {
		extra = extra[:len(extra)-1]
	}
	tail := strings.Join(extra, " ")
	if tail != "" {
		room -= width(tail) + 1
	}
	text := fitWidth(p.cur, max(8, room))
	if tail == "" {
		return text
	}
	return text + " " + p.st.dim + tail + p.st.reset
}

// say 는 도구를 부르는 사이에 에이전트가 한 말의 첫 줄을 회전 줄 아래에 덮어쓴다. 끝나면 남기지 않는다.
func (p *progress) say(text string) {
	text = strings.TrimSpace(text)
	if i := strings.IndexByte(text, '\n'); i >= 0 {
		text = strings.TrimSpace(text[:i])
	}
	// 모델이 도구 사이에 혼잣말을 영어로 남기는 때가 있다. 한글이 없는 말은 사용자에게 보이지 않는다.
	if text == "" || !hasHangul(text) {
		return
	}
	p.mu.Lock()
	p.sub = plain(text)
	p.mu.Unlock()
}

// hasHangul 은 글에 한글이 한 자라도 있는지다.
func hasHangul(s string) bool {
	for _, r := range s {
		if unicode.Is(unicode.Hangul, r) {
			return true
		}
	}
	return false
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
		// 끝난 줄은 자르지 않고, 창이 좁으면 낱말 단위로 접어 글 첫머리에 맞춰 들인다
		p.w = cols()
		done := fmt.Sprintf("  %s✓%s %s", p.st.ok, p.st.reset, line)
		fmt.Fprint(p.out, "\r\033[J"+strings.Join(prose.Wrap(done, p.w-1, "    "), "\r\n")+"\n")
	} else {
		fmt.Fprintf(p.out, "  ✓ %s\n", line)
	}
}

// pause 는 사용자에게 무언가를 묻는 동안 표시를 잠시 멈추고 줄을 비운다. resume 이 다시 돌린다.
func (p *progress) pause() {
	if p.live && p.stop != nil {
		close(p.stop)
		<-p.done
		p.stop = nil
	}
	p.mu.Lock()
	if p.live {
		fmt.Fprint(p.out, "\r\033[J\033[?25h")
	}
	p.mu.Unlock()
}

func (p *progress) resume() {
	p.mu.Lock()
	again := p.live && p.stop == nil && !p.ended
	p.mu.Unlock()
	if again {
		p.loop()
	}
}

// end 는 표시를 멈추고, 하던 일을 끝난 줄로 남긴다.
func (p *progress) end() {
	p.mu.Lock()
	p.ended = true
	p.mu.Unlock()
	if p.live && p.stop != nil {
		close(p.stop)
		<-p.done
		p.stop = nil
	}
	p.mu.Lock()
	p.finishLocked()
	p.sub = ""
	if p.live {
		fmt.Fprint(p.out, "\r\033[J\033[?25h")
	}
	p.mu.Unlock()
}

// quit 는 표시를 멈추고 아무것도 남기지 않는다. 기다린 일의 결과는 부른 쪽이 따로 그린다.
func (p *progress) quit() {
	p.mu.Lock()
	p.cur = ""
	p.mu.Unlock()
	p.end()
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
// hint 는 오른쪽 끝에 보일 안내다. 비면 "/ 명령"이다.
func (s *Session) footer(st style, w int, hint string) string {
	if hint == "" {
		hint = "/ 명령"
	}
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

// firstHint 는 첫 입력 전에만 보이는 번호 안내다. 예: "1–4 · / 명령"
func firstHint(a Account, hasCanvas bool) string {
	n := len(choices(a, hasCanvas))
	switch {
	case n <= 0:
		return ""
	case n == 1:
		return "1 · / 명령"
	}
	return fmt.Sprintf("1–%d · / 명령", n)
}

// loadHome 은 첫 화면과 페이지 상자에 쓸 정보를 모은다. 받는 동안 기다림을 보인다.
func (s *Session) loadHome(st style, live bool, wait string) Home {
	h := Home{}
	if s.Home != nil {
		p := s.spin(st, live, wait, false)
		h = s.Home()
		p.quit()
	}
	if h.Canvas == nil {
		if id, name := s.Canvas(); id != "" {
			h.Canvas = &CanvasInfo{ID: id, Name: name, With: -1}
		}
	}
	return h
}

func (s *Session) banner(st style, live bool) (hasCanvas bool) {
	h := s.loadHome(st, live, "telescope 에 연결하고 있습니다")
	fmt.Fprint(s.Out, s.home(st, h, s.width(live)))
	return h.Canvas != nil
}

// refreshBox 는 페이지를 바꾼 뒤 작업 중인 페이지의 상자만 다시 그린다.
func (s *Session) refreshBox(st style, live bool) (hasCanvas bool) {
	h := s.loadHome(st, live, "페이지를 읽고 있습니다")
	fmt.Fprint(s.Out, s.pageBox(st, h, s.width(live)))
	return h.Canvas != nil
}

func (s *Session) width(live bool) int {
	if live {
		return cols()
	}
	return 80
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
    /open 통신      이름의 일부나 번호로 그 페이지로 바꾼 뒤 엽니다
                    내 컴퓨터 페이지는 카드 옮기기·잇기·정리, 재무제표 조회, 강조 표시를 브라우저에서 합니다
    /page           내 페이지 목록에서 ↑↓ 로 고릅니다
    /page 통신      이름의 일부나 번호로 바로 바꿉니다 (none 을 넣으면 비웁니다)
                    목록에서 r 은 이름 바꾸기, d 는 지우기입니다
    /page rename    페이지를 골라 이름을 바꿉니다 (/page rename 통신 처럼 바로 정할 수도 있습니다)
    /page quarter 통신 2026년 3분기
                    페이지의 기준 분기를 바꿉니다 (만든 사람만)
    /page delete    페이지를 골라 지웁니다 (만든 사람만. 이름을 그대로 입력해 확인합니다.
                    telescope 페이지는 되돌릴 수 없고, 내 컴퓨터 페이지는 휴지통 폴더로 옮깁니다)
    /new            새 페이지를 만듭니다 (telescope 페이지나 내 컴퓨터 페이지를 고릅니다.
                    telescope 페이지를 보던 중이면 그 페이지를 내 컴퓨터로 복사할 수도 있습니다)
    /new 이름       이름을 정한 채로 만듭니다
    /share          이 페이지를 함께 쓰는 사람을 봅니다 (telescope 페이지만)
    /report         페이지 내용으로 보고서를 만들어 브라우저에 띄웁니다
    /report 요청    원하는 방향을 붙입니다 (예: /report 3사 수익성 비교 중심으로)
    /reports        지난 보고서를 목록에서 골라 브라우저로 엽니다 (/reports 폴더 는 보고서 폴더를 엽니다)

  대화
    /refresh        대화를 새로 시작합니다 (앞의 대화를 잊습니다. 페이지는 그대로입니다)
    /model          모델을 목록에서 고릅니다 (API 로 답할 때는 그 서버의 모델 목록이 뜹니다)
    /model 이름     그 모델로 바로 바꿉니다

  계정과 폴더
    /effort         추론 강도를 고릅니다 (높을수록 꼼꼼하지만 느립니다. 이름을 붙이면 바로 바꿉니다)
    /api            무엇으로 답할지 고릅니다 (Claude Code 또는 OpenAI 호환 API. 주소, 모델, 키)
    /api key        API 키를 바꿉니다 (/api key delete 는 지웁니다)
    /api reset      API 주소, 모델, 키를 모두 지우고 Claude Code 로 돌립니다
    /login          로그인합니다 (다른 사번으로 바꿀 때도 씁니다)
    /folder         사내 자료 폴더와 보고서 저장 폴더를 목록에서 펼쳐 가며 고릅니다
    /folder 경로    사내 자료 폴더를 바로 정합니다 (none 을 넣으면 쓰지 않습니다)
    /status         로그인, 연결, 폴더 상태를 봅니다
    /logout         로그아웃하고 끝냅니다
    /exit           끝냅니다 (exit 만 쳐도 됩니다)
    /about          stella 를 만든 팀을 봅니다

  페이지 화면(/view)에서는 ↑↓ 로 카드를 고르고, / 로 표와 문서를 찾아 올리고,
  a 로 고른 카드에 대해 질문하고, t 로 표 전체에서 고른 행을 보고, d 로 지우고,
  o 로 브라우저에서 열고, q 로 돌아옵니다.

  "근거가 되는 곳을 칠해 줘"라고 하면 stella 가 내 컴퓨터 페이지의 카드에 강조를 남깁니다.
  브라우저 화면에서 펼친 카드의 강조 펜으로 직접 칠할 수도 있고, stella 는 그것도 읽습니다.

  답의 [1], [2] 는 근거 번호입니다. 답 아래 "근거"에 어느 표의 어느 계정, 어느 문서의 몇 쪽인지 나옵니다.

  답을 기다리는 중에 Ctrl-C 를 누르면 멈춥니다.
  입력 칸에서 Ctrl-C 를 누르면 친 글을 지웁니다. 빈 칸에서 2초 안에 두 번 누르면 끝냅니다.`

// citeWait 는 근거를 확인하는 데 기다리는 시간이다.
var citeWait = 15 * time.Second

// turn 은 질문 하나를 보내고 답을 그린다. 돌려주는 값은 이어 갈 대화 번호.
func (s *Session) turn(ctx context.Context, st style, text, resume string, live bool) (string, error) {
	p := s.spin(st, live, thinking, true)
	if resume == "" { // 새 대화는 앞에서 읽은 사내 자료를 모른다
		s.wg.mu.Lock()
		s.wg.internal = false
		s.wg.mu.Unlock()
	}
	s.wg.mu.Lock()
	s.wg.p = p
	s.wg.mu.Unlock()
	res, err := s.Ask(ctx, text, resume, func(ev agent.Event) {
		if ev.Tool != "" && s.readsInternal(ev.Tool, ev.Input) {
			s.wg.mu.Lock()
			s.wg.internal = true
			s.wg.mu.Unlock()
		}
		if ev.Tool != "" {
			p.step(Activity(ev.Tool, ev.Input))
		} else if ev.Text != "" {
			p.say(ev.Text)
		}
	})
	s.wg.mu.Lock() // 사용자에게 묻는 중이면 그 답을 받을 때까지 기다린다
	s.wg.p = nil
	s.wg.mu.Unlock()
	p.end()
	if err != nil {
		return res.SessionID, err
	}
	fmt.Fprintln(s.Out)
	text, cites := number(res.Text)
	fmt.Fprintf(s.Out, "  %s✦ 답%s\n", st.accent, st.reset)
	limit := 0 // 표가 터미널 폭을 넘지 않게 한다. 터미널이 아니면 줄이지 않는다
	if live {
		limit = cols() - 4
	}
	fmt.Fprintln(s.Out, indent(RenderWidth(text, s.Color, limit), "  "))
	if len(cites) > 0 {
		// 근거 번호를 계정 이름과 값, 문서와 쪽으로 풀어 답 아래에 붙인다. 풀지 못해도 번호는 그대로 보인다.
		var found []Evidence
		var late error
		if s.Cites != nil {
			cp := s.spin(st, live, "근거를 확인하고 있습니다", true)
			cctx, cancel := context.WithTimeout(ctx, citeWait)
			found = s.Cites(cctx, cites)
			late = cctx.Err()
			cancel()
			cp.quit()
		}
		fmt.Fprintln(s.Out)
		switch {
		case late == nil:
		case ctx.Err() != nil:
			s.note(st, noteInfo, "근거 확인을 멈췄습니다. 확인하지 못한 근거는 번호로만 보입니다.")
		default:
			s.note(st, noteErr, "시간 안에 근거를 다 확인하지 못했습니다. 확인하지 못한 근거는 번호로만 보입니다.")
		}
		ev := evidenceLines(st, cites, found)
		if limit > 0 { // 긴 근거는 번호 뒤에 맞춰 낱말 단위로 줄을 바꾼다
			var wrapped []string
			for _, l := range ev {
				wrapped = append(wrapped, prose.Wrap(l, limit+2, "        ")...)
			}
			ev = wrapped
		}
		fmt.Fprintln(s.Out, strings.Join(ev, "\n"))
	}
	if res.Model != "" && res.Model != s.shown {
		s.shown = res.Model
		fmt.Fprintf(s.Out, "  %s· %s 모델이 답했습니다%s\n", st.dim, res.Model, st.reset)
	}
	fmt.Fprintln(s.Out)
	return res.SessionID, nil
}

// indent 는 줄마다 앞에 pre 를 붙인다. 빈 줄은 그대로 둔다.
func indent(text, pre string) string {
	lines := strings.Split(text, "\n")
	for i, l := range lines {
		if l != "" {
			lines[i] = pre + l
		}
	}
	return strings.Join(lines, "\n")
}

// Once 는 질문 하나에 답하고 끝낸다.
func (s *Session) Once(ctx context.Context, text string, live bool) error {
	st := newStyle(s.Color)
	if id, name := s.Canvas(); id != "" {
		fmt.Fprintf(s.Out, "%s[%s]%s\n", st.dim, pageLabel(id, name), st.reset)
	}
	_, err := s.turn(agent.WithQuestions(ctx, []string{view.Question(text)}), st, text, "", live)
	return err
}

// keepQuestions 는 질문 메모가 고를 수 있게 기억해 두는 최근 차례의 수다.
const keepQuestions = 6

// pushQuestion 은 이번 차례에 사용자가 친 글을 맨 앞에 넣고 최근 keepQuestions 개만 남긴다.
// 에이전트가 세는 차례와 맞도록 질문이 아닌 차례(/report)도 빈 글로 한 칸을 차지한다.
func pushQuestion(asked []string, q string) []string {
	out := make([]string, 0, keepQuestions)
	out = append(out, strings.TrimSpace(q))
	for _, a := range asked {
		if len(out) == keepQuestions {
			break
		}
		out = append(out, a)
	}
	return out
}

// quitWindow 는 Ctrl-C 를 두 번 눌러 끝낼 때, 두 번째를 기다리는 시간이다.
const quitWindow = 2 * time.Second

// interrupted 는 입력 칸에서 Ctrl-C 를 받았을 때 할 일을 정한다. 끝내야 하면 true 다.
// 친 글이 있으면 지우고, 없으면 안내를 보이고 2초 안에 한 번 더 눌러야 끝낸다.
func (s *Session) interrupted(ed *lineEditor, armed *time.Time, now time.Time) bool {
	cleared, open, shown, seq := ed.interrupt("한 번 더 누르면 끝냅니다")
	if !open {
		return true // 입력 칸을 다시 그릴 수 없으면 예전처럼 바로 끝낸다
	}
	if cleared {
		*armed = time.Time{}
		return false
	}
	// 안내가 화면에 남아 있을 때만 끝낸다. 그 사이 글쇠를 눌러 안내가 걷혔으면 처음부터 다시 묻는다.
	if shown && !armed.IsZero() && now.Sub(*armed) <= quitWindow {
		return true
	}
	*armed = now
	time.AfterFunc(quitWindow, func() { ed.clearNotice(seq) })
	return false
}

// Run 은 대화 화면을 돈다.
func (s *Session) Run(live bool) error {
	st := newStyle(s.Color)
	// 첫 화면을 그리는 동안(연결을 확인하는 표시가 커서를 감춘 동안)에도 Ctrl-C 를 받아야 한다.
	// 기본 처리에 맡기면 프로그램이 바로 끝나 커서가 감춰진 채 남는다.
	sig := make(chan os.Signal, 1)
	signal.Notify(sig, os.Interrupt)
	defer signal.Stop(sig)
	// 화면에 찍는 글을 적어 둔다. 창 크기가 바뀌면 화면을 비우고 이 기록을 새 폭으로 다시 찍는다
	// (입력 칸과 고르기 목록은 적지 않고 그때 새로 그린다).
	screen := s.Out
	var rec *tape
	if live {
		rec = &tape{w: screen}
		s.Out = rec
		defer func() { s.Out = screen }()
	}
	hasCanvas := s.banner(st, live)
	select {
	case <-sig:
		// 첫 화면을 기다리다 누른 Ctrl-C 는 끝내려는 뜻으로 본다. 돌던 표시는 이미 커서를 되돌려 놓았다.
		fmt.Fprintf(s.Out, "\n  %s다음에 또 만나요.%s\n", st.dim, st.reset)
		return nil
	default:
	}
	first := true // 첫 화면의 번호는 첫 입력에서만 듣는다. 그 뒤의 "1" 은 에이전트에게 하는 대답일 수 있다
	ed := &lineEditor{in: bufio.NewReader(s.In), out: screen, color: s.Color, tape: rec}
	defer ed.restore()
	s.wg.mu.Lock()
	s.wg.ed, s.wg.live = ed, live
	s.wg.mu.Unlock()
	resume := ""
	var asked []string // 이 대화에서 에이전트에게 보낸 차례마다 사용자가 친 글(0 번이 가장 최근). 질문이 아닌 차례는 빈 글
	s.firstAgent(ed, st, live)
	for {
		prompt := s.prompt(st, live)
		hint := ""
		if first && s.account().LoggedIn {
			hint = firstHint(s.account(), hasCanvas)
		}
		ed.frame = func(w int) string { return s.footer(st, w, hint) }
		type lineRes struct {
			text string
			err  error
		}
		// 입력 칸을 열기 전에 눌린 Ctrl-C(로그인을 기다리는 중 등)는 버린다.
		select {
		case <-sig:
		default:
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
		var armed time.Time
	wait:
		for {
			select {
			case <-sig:
				if live && !s.interrupted(ed, &armed, time.Now()) {
					continue
				}
				ed.restore()
				fmt.Fprintf(s.Out, "\n  %s다음에 또 만나요.%s\n", st.dim, st.reset)
				return nil
			case r := <-ch:
				if r.err != nil && strings.TrimSpace(r.text) == "" {
					fmt.Fprintln(s.Out)
					return nil
				}
				line = strings.TrimSpace(r.text)
				break wait
			}
		}
		if line == "" {
			continue
		}
		if a := openAlias(line); a != line {
			fmt.Fprintf(s.Out, "  %s→ %s%s\n", st.dim, a, st.reset)
			line = a
		}
		if cmd := shortcut(line, s.account(), hasCanvas); cmd != "" && first {
			fmt.Fprintf(s.Out, "  %s→ %s%s\n", st.dim, cmd, st.reset)
			line = cmd
		} else {
			first = false
		}
		switch strings.ToLower(line) {
		case "exit", "quit", "/exit", "/quit", "/q", "종료", "끝":
			fmt.Fprintf(s.Out, "  %s다음에 또 만나요.%s\n", st.dim, st.reset)
			return nil
		case "/about", "/만든이":
			fmt.Fprintln(s.Out, indent(strings.TrimRight(credits.Text(), "\n"), "  "))
			continue
		case "/help", "/?", "?":
			fmt.Fprintln(s.Out, help)
			fmt.Fprintln(s.Out)
			continue
		case "/refresh", "/clear", "/새로":
			resume, asked = "", nil
			fmt.Fprintf(s.Out, "  %s── 새 대화 · 페이지는 그대로입니다 ──%s\n", st.dim, st.reset)
			fmt.Fprintln(s.Out)
			continue
		}
		// 로그인과 폴더는 로그인하지 않은 상태에서도 정할 수 있다.
		if f := strings.Fields(line); len(f) > 0 {
			switch strings.ToLower(f[0]) {
			case "/login":
				if s.login(ed, st, live) {
					// 사람이 바뀌었을 수 있으니 대화를 새로 시작하고 첫 화면을 다시 보인다.
					resume, asked = "", nil
					fmt.Fprintln(s.Out)
					hasCanvas = s.banner(st, live)
					first = true
				} else {
					fmt.Fprintln(s.Out)
				}
				continue
			case "/model", "/모델":
				if s.Models != nil && s.SetModel != nil {
					s.modelPick(ed, st, live, strings.TrimSpace(strings.TrimPrefix(line, f[0])))
					fmt.Fprintln(s.Out)
					continue
				}
			case "/effort", "/추론":
				if s.Efforts != nil && s.SetEffort != nil {
					s.effortPick(ed, st, live, strings.TrimSpace(strings.TrimPrefix(line, f[0])))
					fmt.Fprintln(s.Out)
					continue
				}
			case "/api", "/agent", "/모델서버":
				if s.agentSetup(ed, st, live, f[1:]...) {
					// 답하는 모델이 바뀌었으니 대화를 새로 시작한다(앞의 대화는 이전 모델 쪽에 있다).
					resume, asked = "", nil
					s.note(st, noteInfo, "대화를 새로 시작합니다.")
				}
				fmt.Fprintln(s.Out)
				continue
			case "/folder", "/폴더":
				s.folder(ed, st, live, strings.TrimSpace(strings.TrimPrefix(line, f[0])))
				fmt.Fprintln(s.Out)
				continue
			}
			if !s.account().LoggedIn && strings.ToLower(f[0]) != "/status" {
				s.note(st, noteInfo, "먼저 로그인이 필요합니다. /login 을 입력해 주세요.")
				fmt.Fprintln(s.Out)
				continue
			}
			if strings.ToLower(f[0]) == "/new" {
				if s.newPage(ed, st, live, strings.TrimSpace(strings.TrimPrefix(line, f[0]))) {
					hasCanvas = s.refreshBox(st, live)
				}
				fmt.Fprintln(s.Out)
				continue
			}
		}
		// /page rename, /page delete 는 대화 화면에서 확인을 받으며 한다(이름을 바꾸거나 지울 페이지를 고르고, 지울 때는 이름을 그대로 입력받는다).
		if f := strings.Fields(line); len(f) >= 2 && s.managed() {
			if c := strings.ToLower(f[0]); (c == "/page" || c == "/canvas") && pageAction(f[1]) != "" {
				if s.pageCommand(ed, st, live, pageAction(f[1]), f[2:]) {
					hasCanvas = s.refreshBox(st, live)
				}
				fmt.Fprintln(s.Out)
				continue
			}
		}
		// /page 만 치면 목록에서 방향키로 고른다. 번호나 이름을 붙이면 바로 바꾼다.
		if l := strings.ToLower(line); (l == "/page" || l == "/canvas") && live && s.Pages != nil && s.SetPage != nil {
			pages, cur, err := s.Pages()
			if err != nil {
				s.note(st, noteErr, s.Explain(err))
				fmt.Fprintln(s.Out)
				continue
			}
			if len(pages) == 0 {
				s.note(st, noteInfo, "아직 페이지가 없습니다. /new 로 만들 수 있습니다.")
				fmt.Fprintln(s.Out)
				continue
			}
			i, act := ed.pickPage("작업할 페이지를 고릅니다", pages, cur, s.managed())
			if i < 0 {
				s.note(st, noteInfo, "바꾸지 않았습니다.")
				fmt.Fprintln(s.Out)
				continue
			}
			if act != "" {
				if s.managePage(ed, st, live, act, pages[i].ID, "") {
					hasCanvas = s.refreshBox(st, live)
				}
				fmt.Fprintln(s.Out)
				continue
			}
			text, err := s.SetPage(pages[i].ID)
			if err != nil {
				s.note(st, noteErr, s.Explain(err))
			} else {
				s.show(st, text)
				if strings.HasPrefix(text, "✓ ") {
					hasCanvas = s.refreshBox(st, live)
				}
			}
			fmt.Fprintln(s.Out)
			continue
		}
		if f := strings.Fields(strings.ToLower(line)); len(f) > 0 && (f[0] == "/reports" || f[0] == "/보고서목록") {
			s.reports(ed, st, live, f[1:])
			fmt.Fprintln(s.Out)
			continue
		}
		if strings.ToLower(line) == "/logout" {
			if s.Logout == nil {
				s.note(st, noteInfo, "여기서는 로그아웃할 수 없습니다. 대화 밖에서 stella logout 을 실행해 주세요.")
				fmt.Fprintln(s.Out)
				continue
			}
			// 잘못 고른 것일 수 있으니 한 번 묻는다. 로그아웃하면 다시 쓸 때 비밀번호가 필요하다.
			if !ed.confirm(live, "  로그아웃할까요? 다시 쓰려면 사번과 비밀번호로 로그인해야 합니다. [y/N] ") {
				s.note(st, noteInfo, "로그아웃하지 않았습니다.")
				fmt.Fprintln(s.Out)
				continue
			}
			if err := s.Logout(); err != nil {
				s.note(st, noteErr, s.Explain(err))
				fmt.Fprintln(s.Out)
				continue
			}
			s.note(st, noteOK, "로그아웃했습니다. 다시 쓰려면 stella login 을 실행해 주세요.")
			return nil
		}
		if l := strings.ToLower(line); l == "/view" || l == "/v" || l == "/보기" {
			if s.View == nil || !live {
				s.note(st, noteInfo, "페이지 화면은 터미널에서 직접 실행했을 때만 열 수 있습니다.")
				fmt.Fprintln(s.Out)
				continue
			}
			ask, err := s.View()
			if err != nil {
				s.note(st, noteErr, s.Explain(err))
				fmt.Fprintln(s.Out)
				continue
			}
			// 페이지 화면에서 카드를 올리거나 지웠을 수 있으니 다시 읽어 알린다.
			h := s.loadHome(st, live, "페이지를 다시 읽고 있습니다")
			hasCanvas = h.Canvas != nil
			s.note(st, noteInfo, backText(h))
			if ask == "" {
				fmt.Fprintln(s.Out)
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
				s.show(st, text)
				// /page 통신 처럼 바로 바꿨으면 상자를 다시 보인다.
				if c := strings.ToLower(parts[0]); (c == "page" || c == "canvas" || c == "open" || c == "열기") && len(parts) > 1 && strings.HasPrefix(text, "✓ ") {
					hasCanvas = s.refreshBox(st, live)
				}
			} else {
				s.note(st, noteErr, fmt.Sprintf("모르는 명령입니다: /%s  (/help 로 쓸 수 있는 명령을 봅니다)", parts[0]))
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
		if resume == "" {
			asked = nil // 새 대화는 앞의 질문을 모른다
		}
		before := asked
		asked = pushQuestion(asked, question)
		id, err := s.turn(agent.WithQuestions(ctx, asked), st, line, resume, live)
		// 사용자가 멈췄는지는 아래 cancel() 전에 본다. cancel() 뒤에는 ctx.Err() 가 늘 차 있어서,
		// 모델 서버나 폴더의 오류까지 "멈췄습니다"로만 보이게 된다.
		byUser := ctx.Err() != nil
		close(stopped)
		cancel()
		if id != "" {
			resume = id
		} else if err != nil {
			// 대화 번호를 받기 전에 실패했으면 에이전트가 이 메시지를 기록하지 못했으니, 차례 목록에서도 뺀다(question_turn 이 밀리지 않게)
			asked = before
		}
		if err != nil {
			if byUser {
				s.note(st, noteInfo, "멈췄습니다.")
			} else {
				s.note(st, noteErr, s.Explain(err))
			}
			fmt.Fprintln(s.Out)
		}
	}
}

// backText 는 페이지 화면에서 돌아왔을 때 보일 한 줄이다.
func backText(h Home) string {
	text := "페이지 화면에서 돌아왔습니다"
	if c := h.Canvas; c != nil && h.Err == "" && c.Kinds != nil {
		n := 0
		for _, v := range c.Kinds {
			n += v
		}
		text += fmt.Sprintf(" · 카드 %d장", n)
	}
	return text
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

// reports 는 지난 보고서를 목록에서 골라 브라우저로 연다. "/reports 폴더" 는 보고서 폴더를 연다.
// 파일을 띄우기만 하고 내용을 다시 읽어 작업하지 않는다.
func (s *Session) reports(ed *lineEditor, st style, live bool, args []string) {
	if s.Reports == nil || s.OpenFile == nil {
		s.note(st, noteInfo, "여기서는 지난 보고서를 열 수 없습니다.")
		return
	}
	list, dir, err := s.Reports()
	if len(args) > 0 && (args[0] == "폴더" || args[0] == "folder") {
		if dir == "" || s.OpenFile(dir) != nil {
			s.note(st, noteErr, "보고서 폴더를 열지 못했습니다: "+dir)
			return
		}
		s.note(st, noteOK, "보고서 폴더를 열었습니다: "+dir)
		return
	}
	if err != nil {
		s.note(st, noteErr, s.Explain(err))
		return
	}
	if len(list) == 0 {
		s.note(st, noteInfo, "아직 만든 보고서가 없습니다. /report 로 지금 페이지의 보고서를 만듭니다.")
		return
	}
	if !live {
		var b strings.Builder
		b.WriteString("지난 보고서 (새것부터):")
		for _, r := range list {
			b.WriteString("\n  " + r.Name)
			if r.Info != "" {
				b.WriteString("  · " + r.Info)
			}
		}
		s.note(st, noteInfo, b.String())
		return
	}
	i := ed.pickWith("지난 보고서를 고릅니다 (새것부터)", list, "", "↑↓ 고르기 · Enter 열기 · q 그만두기")
	if i < 0 {
		s.note(st, noteInfo, "열지 않았습니다.")
		return
	}
	if err := s.OpenFile(list[i].ID); err != nil {
		s.note(st, noteErr, "보고서를 열지 못했습니다. 파일 위치: "+list[i].ID)
		return
	}
	s.note(st, noteOK, "「"+list[i].Name+"」 보고서를 브라우저에서 열었습니다.")
}
