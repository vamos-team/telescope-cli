package chat

import (
	"errors"
	"fmt"
	"strings"

	"stella/internal/llm"
)

// AgentState 는 지금 무엇으로 답하는지다.
type AgentState struct {
	Kind     string // "claude", "api". 아직 고른 적이 없으면 빈 글
	Base     string // API 주소(저장된 값. 꺼 두었어도 남아 있다)
	Model    string // API 모델 이름
	HasKey   bool   // 키체인에 API 키가 있다
	ClaudeOK bool   // Claude Code 가 설치되어 있다
}

// AgentSetup 은 답하는 모델을 고르는 일들이다. 대화 화면이 묻고, 실제로 바꾸는 일은 여기 함수들이 한다.
type AgentSetup struct {
	State     func() AgentState
	UseClaude func() (string, error)
	// UseAPI 는 모델 이름을 서버 목록과 맞춘 뒤에 정한다. 목록에 맞는 이름이 없으면 *UnknownModel 을 돌려주고 바꾸지 않는다.
	UseAPI func(base, model string) (string, error)
	SetKey func(key string) (string, error)
	// Check 는 지금 설정으로 모델 서버에 닿는지 본다. 돌려주는 글을 그대로 보이고, ok 가 거짓이면 주의로 보인다.
	Check func() (text string, ok bool)
}

const defaultAPIBase = "https://api.openai.com/v1"

// UnknownModel 은 모델 서버의 목록에 넣은 이름이 없을 때의 오류다. 이 오류가 오면 설정은 바뀌지 않은 것이다.
// Similar 는 비슷한 이름(가까운 것부터), Known 은 서버에서 쓸 수 있는 대화용 모델 이름이다.
type UnknownModel struct {
	Name, Host     string
	Similar, Known []string
}

func (e *UnknownModel) Error() string {
	text := fmt.Sprintf("%s 에는 %s 모델이 없어 바꾸지 않았습니다.", e.Host, e.Name)
	switch {
	case len(e.Similar) > 0:
		text += " 비슷한 이름: " + listNames(e.Similar, 5)
	case len(e.Known) > 0:
		text += " 쓸 수 있는 모델: " + listNames(e.Known, 8)
	}
	return text
}

// listNames 는 이름을 n 개까지 쉼표로 잇고, 남은 수를 붙인다.
func listNames(names []string, n int) string {
	if len(names) <= n {
		return strings.Join(names, ", ")
	}
	return strings.Join(names[:n], ", ") + fmt.Sprintf(" 외 %d개", len(names)-n)
}

// pickKnown 은 서버 목록에 없는 이름을 넣었을 때 비슷한 이름(없으면 쓸 수 있는 이름)을 보여 고르게 한다.
// 고른 이름을 돌려준다. 터미널이 아니거나, 고를 이름이 없거나, 그만두면 빈 글이다.
func (s *Session) pickKnown(ed *lineEditor, st style, live bool, e *UnknownModel) string {
	names, title := e.Similar, "비슷한 이름 가운데 고릅니다"
	if len(names) == 0 {
		names, title = e.Known, e.Host+" 의 모델 가운데 고릅니다"
	}
	if !live || len(names) == 0 {
		s.note(st, noteErr, e.Error())
		return ""
	}
	s.note(st, noteErr, fmt.Sprintf("%s 에는 %s 모델이 없습니다.", e.Host, e.Name))
	items := make([]Page, len(names))
	for i, n := range names {
		items[i] = Page{ID: n, Name: n}
	}
	i := ed.pickWith(title, items, "", "↑↓ 고르기 · Enter 정하기 · q 그만두기")
	if i < 0 {
		s.note(st, noteInfo, "바꾸지 않았습니다.")
		return ""
	}
	return names[i]
}

// agentSetup 은 답하는 모델을 고르게 한다. 바꿨으면 true 를 돌려준다.
func (s *Session) agentSetup(ed *lineEditor, st style, live bool) bool {
	if s.Agent == nil {
		s.note(st, noteInfo, "여기서는 바꿀 수 없습니다. 대화 밖에서 stella api 를 실행해 주세요.")
		return false
	}
	a := s.Agent.State()
	now := "Claude Code"
	if a.Kind == "api" {
		now = "OpenAI 호환 API · " + a.Model
	}
	if !live {
		s.show(st, "지금 답하는 모델: "+now+"\n바꾸려면 터미널에서 직접 /api 를 실행하거나, 대화 밖에서 stella api 를 씁니다.")
		return false
	}
	claudeInfo := "이 컴퓨터에 설치된 Claude Code 로 답합니다"
	if !a.ClaudeOK {
		claudeInfo = "Claude Code 가 설치되어 있지 않습니다"
	}
	apiInfo := "주소, 모델 이름, 키를 정합니다 (OpenAI, 사내 모델 서버 등)"
	if a.Base != "" {
		apiInfo = a.Model + " · " + a.Base
	}
	items := []Page{
		{ID: "claude", Name: "Claude Code", Info: claudeInfo},
		{ID: "api", Name: "OpenAI 호환 API", Info: apiInfo},
	}
	if a.Base != "" {
		items = append(items, Page{ID: "key", Name: "API 키 다시 넣기", Info: map[bool]string{true: "키체인에 있음", false: "아직 없음"}[a.HasKey]})
	}
	cur := a.Kind
	if cur == "" {
		cur = "claude"
	}
	i := ed.pickWith("무엇으로 답할까요? (지금: "+now+")", items, cur, "↑↓ 고르기 · Enter 정하기 · q 그만두기 (* 는 지금 쓰는 것)")
	if i < 0 {
		s.note(st, noteInfo, "바꾸지 않았습니다.")
		return false
	}
	fail := func(err error) bool {
		s.note(st, noteErr, s.Explain(err))
		return false
	}
	key := func(must bool) bool {
		label := "  API 키 (화면에 보이지 않습니다): "
		if !must {
			label = "  API 키 (화면에 보이지 않습니다. 넣어 둔 키를 그대로 쓰려면 Enter): "
		}
		k, ok := ed.secret(label)
		k = strings.TrimSpace(k)
		if !ok || k == "" {
			if must {
				s.note(st, noteInfo, "키를 넣지 않았습니다. 키가 필요한 서버면 /api 에서 다시 넣어 주세요.")
			}
			return false
		}
		text, err := s.Agent.SetKey(k)
		if err != nil {
			return fail(err)
		}
		s.show(st, text)
		return true
	}
	check := func() {
		if s.Agent.Check == nil {
			return
		}
		p := s.spin(st, live, "모델 서버에 연결해 봅니다", false)
		text, ok := s.Agent.Check()
		p.quit()
		if ok {
			s.note(st, noteOK, text)
		} else {
			s.note(st, noteErr, text)
		}
	}
	switch items[i].ID {
	case "claude":
		text, err := s.Agent.UseClaude()
		if err != nil {
			return fail(err)
		}
		s.show(st, text)
		return true
	case "key":
		if key(true) {
			check()
		}
		return false
	}
	def := a.Base
	if def == "" {
		def = defaultAPIBase
	}
	base, ok := s.ask(ed, live, "주소", def)
	if !ok || base == "" {
		s.note(st, noteInfo, "바꾸지 않았습니다.")
		return false
	}
	if _, err := llm.CheckBase(base); err != nil { // 키를 묻기 전에 주소부터 본다
		return fail(err)
	}
	model, ok := s.ask(ed, live, "모델 이름", a.Model)
	if !ok || model == "" {
		s.note(st, noteInfo, "모델 이름이 없어 바꾸지 않았습니다.")
		return false
	}
	// 모델 이름을 서버 목록과 맞춰 보는데, 목록도 키를 요구하는 서버가 있어 키를 먼저 받는다
	key(!a.HasKey)
	text, err := s.Agent.UseAPI(base, model)
	var unknown *UnknownModel
	if errors.As(err, &unknown) {
		pick := s.pickKnown(ed, st, live, unknown)
		if pick == "" {
			return false
		}
		text, err = s.Agent.UseAPI(base, pick)
	}
	if err != nil {
		return fail(err)
	}
	s.show(st, text) // 이름을 맞춰 본 결과(고친 이름, 확인하지 못한 이유)도 이 글에 들어 있다
	return true
}

// firstAgent 는 아직 무엇으로 답할지 고른 적이 없을 때 한 번 묻는다.
func (s *Session) firstAgent(ed *lineEditor, st style, live bool) {
	if !live || s.Agent == nil || s.Agent.State().Kind != "" {
		return
	}
	fmt.Fprintf(s.Out, "  %s처음이라 무엇으로 답할지 먼저 정합니다. 나중에 /api 로 바꿀 수 있습니다.%s\n", st.dim, st.reset)
	if !s.agentSetup(ed, st, live) {
		// 고르지 않았으면 Claude Code 로 두고 다시 묻지 않는다
		if text, err := s.Agent.UseClaude(); err == nil {
			s.show(st, text)
		}
	}
	fmt.Fprintln(s.Out)
}

// modelPick 은 모델을 바꾼다. 이름을 붙였으면 바로 바꾸고, 아니면 목록에서 고른다.
// 목록은 지금 답하는 방식에 맞춰 온다: Claude Code 면 그 모델들, API 면 서버가 주는 모델들.
func (s *Session) modelPick(ed *lineEditor, st style, live bool, name string) bool {
	set := func(id string) bool {
		text, err := s.SetModel(id)
		var unknown *UnknownModel
		if errors.As(err, &unknown) {
			pick := s.pickKnown(ed, st, live, unknown)
			if pick == "" {
				return false
			}
			text, err = s.SetModel(pick)
		}
		if err != nil {
			s.note(st, noteErr, s.Explain(err))
			return false
		}
		s.show(st, text)
		return true
	}
	if name != "" {
		return set(name)
	}
	p := s.spin(st, live, "모델 목록을 받습니다", false)
	items, cur, title, err := s.Models()
	p.quit()
	if err != nil {
		// 목록을 주지 않는 서버에서는 이름을 직접 받는다
		s.note(st, noteInfo, s.Explain(err))
		items = nil
	}
	if !live {
		if title != "" {
			s.show(st, title)
		}
		s.show(st, "바꾸려면: /model <이름>")
		return false
	}
	const typed, other = "\x00typed", "\x00api"
	items = append(items, Page{ID: typed, Name: "이름을 직접 입력", Info: "목록에 없는 모델을 씁니다"})
	if s.Agent != nil {
		items = append(items, Page{ID: other, Name: "답하는 방식 바꾸기", Info: "Claude Code 와 OpenAI 호환 API 사이에서 고릅니다 (/api)"})
	}
	i := ed.pickWith(title, items, cur, "↑↓ 고르기 · Enter 정하기 · q 그만두기 (* 는 지금 모델)")
	if i < 0 {
		s.note(st, noteInfo, "바꾸지 않았습니다.")
		return false
	}
	switch items[i].ID {
	case typed:
		id, ok := s.ask(ed, live, "모델 이름", "")
		if !ok || id == "" {
			s.note(st, noteInfo, "바꾸지 않았습니다.")
			return false
		}
		return set(id)
	case other:
		return s.agentSetup(ed, st, live)
	}
	if items[i].ID == cur {
		s.note(st, noteInfo, "이미 그 모델입니다.")
		return false
	}
	return set(items[i].ID)
}
