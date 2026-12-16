package chat

import (
	"bufio"
	"bytes"
	"strings"
	"testing"
)

// liveEditor 는 터미널 없이 글자 하나씩 받는 입력 칸이다. keys 를 차례로 친 것처럼 읽는다.
func liveEditor(t *testing.T, out *bytes.Buffer, keys string) *lineEditor {
	old := stty
	stty = func(...string) (string, error) { return "saved", nil }
	t.Cleanup(func() { stty = old })
	return &lineEditor{in: bufio.NewReader(strings.NewReader(keys)), out: out}
}

// /model 에 서버에 없는 이름을 넣으면 비슷한 이름을 고르게 하고, 고른 이름으로 다시 정한다.
func TestModelPickUnknownChoosesSimilar(t *testing.T) {
	var out bytes.Buffer
	var set []string
	s := &Session{Out: &out, Explain: func(err error) string { return err.Error() },
		SetModel: func(id string) (string, error) {
			set = append(set, id)
			if id == "gpt5" {
				return "", &UnknownModel{Name: id, Host: "h", Similar: []string{"gpt-5.2", "gpt-5.2-mini"}, Keep: func() (string, error) { return "✓ 그대로", nil }}
			}
			return "✓ 이제 " + id, nil
		}}
	// 아래로 한 칸 내려 둘째 이름을 고른다
	if !s.modelPick(liveEditor(t, &out, "j\r"), newStyle(false), true, "gpt5") || strings.Join(set, ",") != "gpt5,gpt-5.2-mini" {
		t.Errorf("고른 이름으로 다시 정하지 않았습니다: %v\n%s", set, out.String())
	}
	if !strings.Contains(out.String(), "h 에는 gpt5 모델이 없습니다") || !strings.Contains(out.String(), "넣은 이름 그대로 쓰기") {
		t.Errorf("화면:\n%s", out.String())
	}
}

// 목록에 나오지 않는 별칭이면 "넣은 이름 그대로 쓰기"를 골라 그대로 정할 수 있다.
func TestModelPickUnknownKeepsTypedName(t *testing.T) {
	var out bytes.Buffer
	kept := false
	s := &Session{Out: &out, Explain: func(err error) string { return err.Error() },
		SetModel: func(id string) (string, error) {
			return "", &UnknownModel{Name: id, Host: "h", Known: []string{"a", "b"}, Keep: func() (string, error) { kept = true; return "✓ 이제 " + id, nil }}
		}}
	// 목록: a, b, 넣은 이름 그대로 쓰기 → 두 칸 내려 고른다
	if !s.modelPick(liveEditor(t, &out, "jj\r"), newStyle(false), true, "my-alias") || !kept {
		t.Errorf("그대로 쓰지 않았습니다:\n%s", out.String())
	}
	if !strings.Contains(out.String(), "h 의 모델 가운데 고릅니다") {
		t.Errorf("비슷한 이름이 없으면 쓸 수 있는 모델을 보여야 합니다:\n%s", out.String())
	}
}

// apiSession 은 /api 를 시험하는 대화다. 키를 키체인에 넣은 기록과 UseAPI 가 받은 키를 적는다.
func apiSession(out *bytes.Buffer, saved *[]string, used *[]string, known bool) *Session {
	return &Session{Out: out, Explain: func(err error) string { return err.Error() },
		Agent: &AgentSetup{
			State: func() AgentState {
				return AgentState{Kind: "api", Base: "https://a.example/v1", Model: "m", HasKey: true, ClaudeOK: true}
			},
			UseAPI: func(base, model, key string) (string, error) {
				*used = append(*used, model+"|"+key)
				if model == "gpt5" && !known {
					return "", &UnknownModel{Name: model, Host: "b.example", Similar: []string{"gpt-5.2"}}
				}
				return "✓ 이제 " + model, nil
			},
			SetKey: func(k string) (string, error) { *saved = append(*saved, k); return "✓ 키를 넣었습니다", nil },
		}}
}

// /api 에서 새 키를 넣었어도, 모델을 정하지 못하고 그만두면 키도 바꾸지 않는다.
func TestAPISetupKeepsKeyWhenCancelled(t *testing.T) {
	var out bytes.Buffer
	var saved, used []string
	s := apiSession(&out, &saved, &used, false)
	// API 고르기, 주소, 모델 gpt5, 새 키, 비슷한 이름 고르기에서 q
	keys := "\r" + "https://b.example/v1\r" + "gpt5\r" + "sk-B\r" + "q"
	if s.agentSetup(liveEditor(t, &out, keys), newStyle(false), true) {
		t.Error("바뀌었다고 합니다")
	}
	if len(saved) != 0 {
		t.Errorf("그만두었는데 키를 넣었습니다: %v", saved)
	}
	if len(used) != 1 || used[0] != "gpt5|sk-B" {
		t.Errorf("방금 넣은 키로 목록을 받아야 합니다: %v", used)
	}
}

// 모델을 정한 뒤에야 새 키를 키체인에 넣는다. 비슷한 이름을 고르면 같은 키로 다시 정한다.
func TestAPISetupSavesKeyAfterSuccess(t *testing.T) {
	var out bytes.Buffer
	var saved, used []string
	s := apiSession(&out, &saved, &used, false)
	keys := "\r" + "https://b.example/v1\r" + "gpt5\r" + "sk-B\r" + "\r"
	if !s.agentSetup(liveEditor(t, &out, keys), newStyle(false), true) {
		t.Fatalf("바뀌지 않았습니다:\n%s", out.String())
	}
	if strings.Join(used, ",") != "gpt5|sk-B,gpt-5.2|sk-B" || strings.Join(saved, ",") != "sk-B" {
		t.Errorf("다시 정하기 %v, 넣은 키 %v", used, saved)
	}
	if strings.Index(out.String(), "✓ 이제 gpt-5.2") > strings.Index(out.String(), "✓ 키를 넣었습니다") {
		t.Errorf("모델을 정한 뒤에 키를 넣어야 합니다:\n%s", out.String())
	}
}

// http 주소면 키를 묻기 전에 알린다. 주소 모양이 틀리면 키를 묻지 않는다.
func TestAPISetupWarnsBeforeKey(t *testing.T) {
	var out bytes.Buffer
	var saved, used []string
	s := apiSession(&out, &saved, &used, true)
	keys := "\r" + "http://10.0.0.5:8000/v1\r" + "gpt5\r" + "\r"
	if !s.agentSetup(liveEditor(t, &out, keys), newStyle(false), true) {
		t.Fatalf("바뀌지 않았습니다:\n%s", out.String())
	}
	got := out.String()
	warn, ask := strings.Index(got, "http 주소라 API 키"), strings.Index(got, "API 키 (화면에")
	if warn < 0 || ask < 0 || warn > ask {
		t.Errorf("키를 묻기 전에 알려야 합니다:\n%s", got)
	}
	if len(used) != 1 || used[0] != "gpt5|" || len(saved) != 0 {
		t.Errorf("Enter 는 넣어 둔 키를 그대로 쓰는 것입니다: %v, %v", used, saved)
	}
	out.Reset()
	if s.agentSetup(liveEditor(t, &out, "\r"+"gpt5\r"), newStyle(false), true) || strings.Contains(out.String(), "API 키 (") || !strings.Contains(out.String(), "https://host/v1") {
		t.Errorf("틀린 주소:\n%s", out.String())
	}
}

// /api reset 은 y 를 받아야 지우고, API 로 답하던 중이었으면 바뀐 것으로 본다. /api key delete 는 키만 지운다.
func TestAPISetupResetAndDeleteKey(t *testing.T) {
	var out bytes.Buffer
	var saved, used []string
	reset, deleted := 0, 0
	s := apiSession(&out, &saved, &used, true)
	s.Agent.Reset = func() (string, error) { reset++; return "✓ 모두 지웠습니다", nil }
	s.Agent.DeleteKey = func() (string, error) { deleted++; return "✓ 키를 지웠습니다", nil }

	if s.agentSetup(liveEditor(t, &out, "n\r"), newStyle(false), true, "reset") || reset != 0 {
		t.Errorf("n 이면 지우지 않아야 합니다: %d\n%s", reset, out.String())
	}
	if !s.agentSetup(liveEditor(t, &out, "y\r"), newStyle(false), true, "reset") || reset != 1 {
		t.Errorf("y 면 지우고 바뀐 것으로 봐야 합니다: %d\n%s", reset, out.String())
	}
	if s.agentSetup(liveEditor(t, &out, ""), newStyle(false), true, "key", "delete") || deleted != 1 {
		t.Errorf("키를 지우지 않았습니다: %d\n%s", deleted, out.String())
	}
	if s.agentSetup(liveEditor(t, &out, ""), newStyle(false), true, "nonsense") || !strings.Contains(out.String(), "off, key, key delete, reset") {
		t.Errorf("모르는 말에 안내가 없습니다:\n%s", out.String())
	}
	// /api key 는 목록 없이 바로 키를 묻는다
	if s.agentSetup(liveEditor(t, &out, "sk-N\r"), newStyle(false), true, "key"); strings.Join(saved, ",") != "sk-N" {
		t.Errorf("넣은 키 %v", saved)
	}
}

// 목록에도 키 지우기와 초기화가 보인다. 넣은 것이 없으면 보이지 않는다.
func TestAPISetupListsResetOnlyWhenSet(t *testing.T) {
	var out bytes.Buffer
	s := &Session{Out: &out, Explain: func(err error) string { return err.Error() },
		Agent: &AgentSetup{
			State:     func() AgentState { return AgentState{Kind: "claude", ClaudeOK: true} },
			UseClaude: func() (string, error) { return "✓ Claude", nil },
			DeleteKey: func() (string, error) { return "", nil },
			Reset:     func() (string, error) { return "", nil },
		}}
	s.agentSetup(liveEditor(t, &out, "q"), newStyle(false), true)
	if strings.Contains(out.String(), "API 설정 초기화") || strings.Contains(out.String(), "API 키 지우기") {
		t.Errorf("지울 것이 없는데 보입니다:\n%s", out.String())
	}
	out.Reset()
	if s.agentSetup(liveEditor(t, &out, ""), newStyle(false), true, "reset") || !strings.Contains(out.String(), "할 일이 없습니다") {
		t.Errorf("화면:\n%s", out.String())
	}
}

// /effort 는 목록에서 고르거나 이름을 붙여 바로 바꾸고, "기본값"을 고르면 빈 값으로 정한다.
func TestEffortPick(t *testing.T) {
	var out bytes.Buffer
	var set []string
	s := &Session{Out: &out, Explain: func(err error) string { return err.Error() },
		Efforts: func() ([]string, string, string) {
			return []string{"low", "high", "max"}, "high", "api.exaone.ai · k-exaone"
		},
		SetEffort: func(l string) (string, error) { set = append(set, l); return "✓ " + l, nil },
	}
	// 지금 값(high)에서 한 칸 내려 max
	if !s.effortPick(liveEditor(t, &out, "j\r"), newStyle(false), true, "") {
		t.Fatalf("화면:\n%s", out.String())
	}
	// 바로 바꾸기
	s.effortPick(liveEditor(t, &out, ""), newStyle(false), true, "low")
	// 기본값: high 에서 두 칸 내리면 기본값
	s.effortPick(liveEditor(t, &out, "jj\r"), newStyle(false), true, "")
	if strings.Join(set, ",") != "max,low," {
		t.Errorf("정한 값 %q", set)
	}
	if !strings.Contains(out.String(), "지금: high · api.exaone.ai · k-exaone") {
		t.Errorf("화면:\n%s", out.String())
	}
}

// 주소 칸에 "주소 모델"을 한 줄로 넣으면 나눠 받고, 모델 칸에는 그 이름을 미리 채운다(Enter 로 그대로 쓴다).
func TestAPISetupSplitsAddressAndModel(t *testing.T) {
	var out bytes.Buffer
	var saved, used []string
	s := apiSession(&out, &saved, &used, true)
	var bases []string
	use := s.Agent.UseAPI
	s.Agent.UseAPI = func(base, model, key string) (string, error) {
		bases = append(bases, base)
		return use(base, model, key)
	}
	keys := "\r" + "https://api.exaone.ai/v1 k-exaone\r" + "\r" + "\r"
	if !s.agentSetup(liveEditor(t, &out, keys), newStyle(false), true) {
		t.Fatalf("바뀌지 않았습니다:\n%s", out.String())
	}
	if strings.Join(bases, ",") != "https://api.exaone.ai/v1" || strings.Join(used, ",") != "k-exaone|" {
		t.Errorf("주소 %v, 모델 %v", bases, used)
	}
	if !strings.Contains(out.String(), "주소와 모델 이름을 나눠 받았습니다") {
		t.Errorf("화면:\n%s", out.String())
	}
}
