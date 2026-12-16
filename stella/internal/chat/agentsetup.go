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
	// key 는 목록을 받을 때 쓸, 방금 넣은 키다(아직 키체인에 넣지 않은 것). 비면 넣어 둔 키를 쓴다.
	UseAPI func(base, model, key string) (string, error)
	SetKey func(key string) (string, error)
	// DeleteKey 는 키체인의 API 키를 지운다. Reset 은 API 주소, 모델, 더하는 값과 키를 모두 지우고 Claude Code 로 돌린다.
	DeleteKey func() (string, error)
	Reset     func() (string, error)
	// Check 는 지금 설정으로 모델 서버에 닿는지 본다. 돌려주는 글을 그대로 보이고, ok 가 거짓이면 주의로 보인다.
	Check func() (text string, ok bool)
}

// apiBaseExamples 는 주소를 처음 넣을 때 보이는 예시다. 미리 채우지는 않는다.
var apiBaseExamples = []string{"https://api.openai.com/v1", "https://api.exaone.ai/v1", "http://사내서버:8000/v1"}

// UnknownModel 은 모델 서버의 목록에 넣은 이름이 없을 때의 오류다. 이 오류가 오면 설정은 바뀌지 않은 것이다.
// Similar 는 비슷한 이름(가까운 것부터), Known 은 서버에서 쓸 수 있는 대화용 모델 이름이다.
// Keep 은 목록과 맞춰 보지 않고 넣은 이름 그대로 정하는 함수다. 목록에 나오지 않는 별칭이나 배포 이름을 쓸 때 고른다.
type UnknownModel struct {
	Name, Host     string
	Similar, Known []string
	Keep           func() (string, error)
}

func (e *UnknownModel) Error() string {
	text := fmt.Sprintf("%s 에는 %s 모델이 없어 바꾸지 않았습니다.", e.Host, e.Name)
	if n := e.Names(); n != "" {
		text += " " + n
	}
	return text
}

// Names 는 대신 고를 만한 이름을 한 줄로 알린다. 비슷한 이름이 있으면 그것을, 없으면 쓸 수 있는 모델을 보인다.
func (e *UnknownModel) Names() string {
	switch {
	case len(e.Similar) > 0:
		return "비슷한 이름: " + listNames(e.Similar, 5)
	case len(e.Known) > 0:
		return "쓸 수 있는 모델: " + listNames(e.Known, 8)
	}
	return ""
}

// listNames 는 이름을 n 개까지 쉼표로 잇고, 남은 수를 붙인다.
func listNames(names []string, n int) string {
	if len(names) <= n {
		return strings.Join(names, ", ")
	}
	return strings.Join(names[:n], ", ") + fmt.Sprintf(" 외 %d개", len(names)-n)
}

// keepID 는 고르는 목록에서 "넣은 이름 그대로 쓰기"를 가리킨다. 모델 이름과 겹치지 않는 값이다.
const keepID = "\x00keep"

// resolveUnknown 은 서버 목록에 없는 이름이라 정하지 못했을 때, 비슷한 이름(없으면 쓸 수 있는 이름)이나
// 넣은 이름 그대로 쓰기를 고르게 하고 고른 대로 정한다. retry 는 고른 이름으로 다시 정하는 함수다.
// 정했으면 그 결과 글과 함께 ok 가 참이다. 터미널이 아니거나 고르지 않았으면 ok 가 거짓이고 설정은 그대로다.
func (s *Session) resolveUnknown(ed *lineEditor, st style, live bool, e *UnknownModel, retry func(string) (string, error)) (string, bool, error) {
	names, title := e.Similar, "비슷한 이름 가운데 고릅니다"
	if len(names) == 0 {
		names, title = e.Known, e.Host+" 의 모델 가운데 고릅니다"
	}
	if !live || (len(names) == 0 && e.Keep == nil) {
		s.note(st, noteErr, e.Error())
		return "", false, nil
	}
	s.note(st, noteErr, fmt.Sprintf("%s 에는 %s 모델이 없습니다.", e.Host, e.Name))
	items := make([]Page, 0, len(names)+1)
	for _, n := range names {
		items = append(items, Page{ID: n, Name: n})
	}
	if e.Keep != nil {
		items = append(items, Page{ID: keepID, Name: "넣은 이름 그대로 쓰기", Info: e.Name + " · 목록에 나오지 않는 별칭이나 배포 이름일 때"})
	}
	i := ed.pickWith(title, items, "", "↑↓ 고르기 · Enter 정하기 · q 그만두기")
	if i < 0 {
		s.note(st, noteInfo, "바꾸지 않았습니다.")
		return "", false, nil
	}
	if items[i].ID == keepID {
		text, err := e.Keep()
		return text, err == nil, err
	}
	text, err := retry(items[i].ID)
	return text, err == nil, err
}

// listWait 는 모델 서버에서 목록을 받는 동안 보이는 글이다.
const listWait = "모델 서버의 목록과 이름을 맞춰 봅니다"

// agentSetup 은 답하는 모델을 고르게 한다. 바꿨으면 true 를 돌려준다.
// sub 를 붙이면 목록 없이 그 일로 바로 간다: claude(off), api, key, "key delete", reset.
func (s *Session) agentSetup(ed *lineEditor, st style, live bool, sub ...string) bool {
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
	if a.Base != "" || a.HasKey {
		items = append(items, Page{ID: "key", Name: "API 키 바꾸기", Info: map[bool]string{true: "키체인에 있음", false: "아직 없음"}[a.HasKey]})
	}
	if a.HasKey && s.Agent.DeleteKey != nil {
		items = append(items, Page{ID: "keydel", Name: "API 키 지우기", Info: "키체인에서 지웁니다. 주소와 모델은 남깁니다"})
	}
	if (a.Base != "" || a.HasKey) && s.Agent.Reset != nil {
		items = append(items, Page{ID: "reset", Name: "API 설정 초기화", Info: "주소, 모델, 더하는 값과 키를 모두 지우고 Claude Code 로 돌립니다"})
	}
	cur := a.Kind
	if cur == "" {
		cur = "claude"
	}
	pick := ""
	switch strings.Join(sub, " ") {
	case "":
	case "off", "claude", "끄기":
		pick = "claude"
	case "api", "on", "주소":
		pick = "api"
	case "key", "키":
		pick = "key"
	case "key delete", "키 지우기", "key 지우기":
		pick = "keydel"
	case "reset", "초기화":
		pick = "reset"
	default:
		s.note(st, noteErr, "/api 뒤에는 off, key, key delete, reset 가운데 하나를 붙입니다. 붙이지 않으면 목록에서 고릅니다.")
		return false
	}
	i := -1
	for j, it := range items {
		if it.ID == pick {
			i = j
		}
	}
	if pick != "" && i < 0 {
		s.note(st, noteInfo, "API 설정이나 키가 없어 할 일이 없습니다.")
		return false
	}
	if pick == "" {
		i = ed.pickWith("무엇으로 답할까요? (지금: "+now+")", items, cur, "↑↓ 고르기 · Enter 정하기 · q 그만두기 (* 는 지금 쓰는 것)")
	}
	if i < 0 {
		s.note(st, noteInfo, "바꾸지 않았습니다.")
		return false
	}
	fail := func(err error) bool {
		s.note(st, noteErr, s.Explain(err))
		return false
	}
	// askKey 는 API 키를 받는다. 키체인에는 넣지 않는다(설정이 바뀐 뒤에 넣어, 그만두었을 때 키만 바뀌지 않게).
	askKey := func(must bool) string {
		label := "  API 키 (화면에 보이지 않습니다): "
		if !must {
			label = "  API 키 (화면에 보이지 않습니다. 넣어 둔 키를 그대로 쓰려면 Enter): "
		}
		k, ok := ed.secret(label)
		k = strings.TrimSpace(k)
		if (!ok || k == "") && must {
			s.note(st, noteInfo, "키를 넣지 않았습니다. 키가 필요한 서버면 /api 에서 다시 넣어 주세요.")
		}
		if !ok {
			return ""
		}
		return k
	}
	saveKey := func(k string) bool {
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
		if k := askKey(true); k != "" && saveKey(k) {
			check()
		}
		return false
	case "keydel":
		text, err := s.Agent.DeleteKey()
		if err != nil {
			return fail(err)
		}
		s.show(st, text)
		return false
	case "reset":
		yes, ok := s.ask(ed, live, "API 주소, 모델, 더하는 값과 키를 모두 지웁니다. 지우려면 y", "")
		if !ok || (yes != "y" && yes != "Y" && yes != "예") {
			s.note(st, noteInfo, "지우지 않았습니다.")
			return false
		}
		text, err := s.Agent.Reset()
		if err != nil {
			return fail(err)
		}
		s.show(st, text)
		return a.Kind == "api" // API 로 답하던 중이었으면 답하는 쪽이 바뀌었다
	}
	// 정한 주소가 없으면 미리 채우지 않는다(어느 서버를 쓸지는 사용자가 정한다). 예시만 보인다
	label := "주소"
	if a.Base == "" {
		label = "주소 (예: " + strings.Join(apiBaseExamples, ", ") + ")"
	}
	base, ok := s.ask(ed, live, label, a.Base)
	if !ok || base == "" {
		s.note(st, noteInfo, "바꾸지 않았습니다.")
		return false
	}
	modelDef := a.Model
	if f := strings.Fields(base); len(f) == 2 {
		// "주소 모델" 처럼 한 줄에 넣었으면 나눠 받는다. 모델 이름은 다음 칸에 미리 채워 확인받는다
		if _, err := llm.CheckBase(f[0]); err == nil {
			base, modelDef = f[0], f[1]
			s.note(st, noteInfo, "주소와 모델 이름을 나눠 받았습니다. 주소: "+base)
		}
	}
	u, err := llm.CheckBase(base) // 키를 묻기 전에 주소부터 본다
	if err != nil {
		return fail(err)
	}
	if llm.PlainHTTP(u) { // 키를 넣기 전에 알린다. 모델 목록을 받을 때 키가 함께 나간다
		s.note(st, noteErr, "http 주소라 API 키와 질문, 자료가 암호화되지 않고 전송됩니다. 사내망이 아니면 https 를 써 주세요.")
	}
	model, ok := s.ask(ed, live, "모델 이름", modelDef)
	if !ok || model == "" {
		s.note(st, noteInfo, "모델 이름이 없어 바꾸지 않았습니다.")
		return false
	}
	// 모델 이름을 서버 목록과 맞춰 보는데, 목록도 키를 요구하는 서버가 있어 키를 먼저 받는다
	k := askKey(!a.HasKey)
	p := s.spin(st, live, listWait, false)
	text, err := s.Agent.UseAPI(base, model, k)
	p.quit()
	var unknown *UnknownModel
	if errors.As(err, &unknown) {
		var done bool
		text, done, err = s.resolveUnknown(ed, st, live, unknown, func(name string) (string, error) { return s.Agent.UseAPI(base, name, k) })
		if !done && err == nil {
			return false
		}
	}
	if err != nil {
		return fail(err)
	}
	s.show(st, text) // 이름을 맞춰 본 결과(고친 이름, 확인하지 못한 이유)도 이 글에 들어 있다
	if k != "" {
		saveKey(k)
	}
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
		var p *progress
		if s.Agent != nil && s.Agent.State().Kind == "api" { // API 면 서버 목록과 맞춰 보느라 기다릴 수 있다
			p = s.spin(st, live, listWait, false)
		}
		text, err := s.SetModel(id)
		if p != nil {
			p.quit()
		}
		var unknown *UnknownModel
		if errors.As(err, &unknown) {
			var done bool
			text, done, err = s.resolveUnknown(ed, st, live, unknown, s.SetModel)
			if !done && err == nil {
				return false
			}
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

// effortPick 은 추론 강도를 바꾼다. 이름을 붙였으면 바로 바꾸고, 아니면 목록에서 고른다.
// 목록은 지금 답하는 쪽에 맞춰 온다: Claude Code 면 그 값들, API 면 그 서버가 받는 값들.
func (s *Session) effortPick(ed *lineEditor, st style, live bool, name string) bool {
	set := func(level string) bool {
		text, err := s.SetEffort(level)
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
	levels, cur, where := s.Efforts()
	now := cur
	if now == "" {
		now = "기본값"
	}
	if !live {
		s.show(st, fmt.Sprintf("추론 강도: %s (%s)\n바꾸려면: /effort %s | default", now, where, strings.Join(levels, " | ")))
		return false
	}
	const def, typed = "\x00default", "\x00typed"
	items := make([]Page, 0, len(levels)+2)
	for _, l := range levels {
		items = append(items, Page{ID: l, Name: l, Info: effortInfo(l)})
	}
	items = append(items, Page{ID: def, Name: "기본값", Info: "정하지 않고 " + where + " 의 기본값을 씁니다"})
	items = append(items, Page{ID: typed, Name: "직접 입력", Info: "목록에 없는 값을 씁니다"})
	mark := cur
	if mark == "" {
		mark = def
	}
	i := ed.pickWith("추론 강도 (지금: "+now+" · "+where+")", items, mark, "↑↓ 고르기 · Enter 정하기 · q 그만두기 (* 는 지금 값)")
	if i < 0 {
		s.note(st, noteInfo, "바꾸지 않았습니다.")
		return false
	}
	switch items[i].ID {
	case def:
		return set("")
	case typed:
		v, ok := s.ask(ed, live, "추론 강도", "")
		if !ok || v == "" {
			s.note(st, noteInfo, "바꾸지 않았습니다.")
			return false
		}
		return set(v)
	}
	if items[i].ID == cur {
		s.note(st, noteInfo, "이미 그 값입니다.")
		return false
	}
	return set(items[i].ID)
}

// effortInfo 는 추론 강도 값 옆에 보일 짧은 설명이다.
func effortInfo(level string) string {
	switch level {
	case "none", "minimal":
		return "추론을 거의 하지 않습니다. 가장 빠릅니다"
	case "low":
		return "간단한 질문에 빠르게 답합니다"
	case "medium":
		return "속도와 꼼꼼함을 함께 챙깁니다"
	case "high":
		return "여러 자료를 맞춰 보는 질문에 맞습니다"
	case "xhigh":
		return "high 보다 더 오래 생각합니다"
	case "max":
		return "가장 꼼꼼하지만 가장 느립니다"
	}
	return ""
}
