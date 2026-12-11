package canvas

import (
	"strings"
	"testing"
)

// agentEnv 는 에이전트에게 주는 묶음(작업 중인 페이지 규칙이 걸린 것)이다.
func agentEnv(t *testing.T) *env {
	t.Helper()
	e := setup(t)
	e.agent = true
	e.reload()
	return e
}

func TestOpenDoesNotSwitchWorkingPage(t *testing.T) {
	e := setup(t)
	local := e.run(t, "create_canvas", `{"name":"사내 검토","where":"local"}`)["canvas_id"].(string)

	e.agent = true
	e.reload()
	e.current, e.name = "7", "검토 판"
	out := e.run(t, "open_canvas", `{"canvas_id":"`+local+`"}`)
	if e.current != "7" {
		t.Fatalf("다른 페이지를 열었더니 작업 중인 페이지가 바뀌었습니다: %q", e.current)
	}
	if note, _ := out["note"].(string); !strings.Contains(note, "읽기만") || !strings.Contains(note, "/page") {
		t.Errorf("읽기만 했다는 안내가 없습니다: %v", out["note"])
	}
	if out["working_page"] != "7 「검토 판」(telescope 페이지)" {
		t.Errorf("working_page = %v", out["working_page"])
	}

	// 작업 중인 페이지가 없으면 연 페이지가 작업 중인 페이지가 된다
	e.current, e.name = "", ""
	out = e.run(t, "open_canvas", `{"canvas_id":7}`)
	if e.current != "7" || e.name != "검토 판" {
		t.Fatalf("작업 중인 페이지가 정해지지 않았습니다: %q %q", e.current, e.name)
	}
	if note, _ := out["note"].(string); !strings.Contains(note, "작업 중인 페이지로 정했습니다") {
		t.Errorf("정했다는 안내가 없습니다: %v", out["note"])
	}
}

func TestWriteToOtherPageRefused(t *testing.T) {
	e := agentEnv(t)
	e.current, e.name = "7", "검토 판"
	for _, args := range []string{`{"text":"메모","canvas_id":"8"}`, `{"text":"메모","canvas_id":8}`, `{"text":"메모","canvas_id":"L0123abcd"}`} {
		_, err := e.call("add_memo", args)
		if err == nil || !strings.Contains(err.Error(), "/page") || !strings.Contains(err.Error(), "7 「검토 판」") {
			t.Errorf("%s: 다른 페이지에 쓰기를 막지 않았습니다: %v", args, err)
		}
	}
	if len(e.f.posts) != 0 {
		t.Fatalf("막은 쓰기가 서버로 갔습니다: %v", e.f.posts)
	}
	for _, args := range []string{`{"text":"메모"}`, `{"text":"메모","canvas_id":"7"}`, `{"text":"메모","canvas_id":7}`} {
		out := e.run(t, "add_memo", args)
		if out["page"] != "7 「검토 판」(telescope 페이지)" {
			t.Errorf("%s: 쓴 페이지가 결과에 없습니다: %v", args, out["page"])
		}
	}

	e.current, e.name = "", ""
	if _, err := e.call("add_memo", `{"text":"메모","canvas_id":"7"}`); err == nil || !strings.Contains(err.Error(), "작업 중인 페이지가 없습니다") {
		t.Errorf("작업 중인 페이지가 없는데 썼습니다: %v", err)
	}
}

// 읽기 도구 말고는 모두 작업 중인 페이지 밖에 쓰지 못한다(새 도구를 더해도 빠지지 않게).
func TestEveryWriteToolIsGuarded(t *testing.T) {
	e := agentEnv(t)
	e.current = "7"
	for name := range e.tools {
		if readOnly[name] {
			continue
		}
		_, err := e.call(name, `{"canvas_id":"999"}`)
		if err == nil || !strings.Contains(err.Error(), "/page") {
			t.Errorf("%s: 다른 페이지에 쓰기를 막지 않았습니다: %v", name, err)
		}
	}
	if len(e.f.posts) != 0 || len(e.f.analystStarts) != 0 {
		t.Fatal("막은 쓰기가 서버로 갔습니다")
	}
	// 읽기 도구는 다른 페이지도 읽는다
	if _, err := e.call("canvas_changes", `{"canvas_id":"7"}`); err != nil {
		t.Errorf("canvas_changes: %v", err)
	}
}

func TestCreateCanvasRules(t *testing.T) {
	e := agentEnv(t)
	e.current, e.name = "7", "검토 판"
	_, err := e.call("create_canvas", `{"name":"새 판","quarter":"2026년 1분기","where":"telescope"}`)
	if err == nil || !strings.Contains(err.Error(), "/new") {
		t.Fatalf("작업 중인 페이지가 있는데 만들었습니다: %v", err)
	}
	if e.f.created != nil || e.current != "7" {
		t.Fatal("거절했는데 서버에 만들었거나 페이지가 바뀌었습니다")
	}

	e.current, e.name = "", ""
	if _, err := e.call("create_canvas", `{"name":"새 판","quarter":"2026년 1분기"}`); err == nil || !strings.Contains(err.Error(), "where") {
		t.Fatalf("where 없이 만들었습니다: %v", err)
	}
	if e.f.created != nil {
		t.Fatal("where 없이 서버에 만들었습니다")
	}
	e.run(t, "create_canvas", `{"name":"새 판","quarter":"2026년 1분기","where":"telescope"}`)
	if e.f.created == nil || e.current != "7" || e.name != "검토 판" {
		t.Fatalf("만들지 않았거나 작업 중인 페이지로 정하지 않았습니다: %v %q", e.f.created, e.current)
	}

	// 사용자가 /new 로 만드는 길(에이전트 묶음이 아님)은 작업 중인 페이지가 있어도 만든다
	u := setup(t)
	u.current = "L0123abcd"
	u.run(t, "create_canvas", `{"name":"새 판","quarter":"2026년 1분기"}`)
	if u.current != "7" {
		t.Fatalf("사용자가 만든 페이지로 바뀌지 않았습니다: %q", u.current)
	}
}

func TestWorkingPageGone(t *testing.T) {
	e := agentEnv(t)
	e.current, e.name = "8", "지운 판" // 가짜 서버에 없는 페이지
	_, err := e.call("add_memo", `{"text":"메모"}`)
	if err == nil || !strings.Contains(err.Error(), "작업 중이던 페이지가 지워졌습니다") {
		t.Fatalf("지워진 페이지를 알리지 않았습니다: %v", err)
	}
	if e.current != "" {
		t.Fatalf("지워진 페이지를 비우지 않았습니다: %q", e.current)
	}

	// 같은 C002 라도 페이지가 있으면(카드를 찾지 못한 것 등) 비우지 않는다
	e.current, e.name = "7", "검토 판"
	e.f.failCode = "C002"
	if _, err := e.call("add_memo", `{"text":"메모"}`); err == nil || strings.Contains(err.Error(), "지워졌습니다") {
		t.Fatalf("페이지가 있는데 지워졌다고 했습니다: %v", err)
	}
	if e.current != "7" {
		t.Fatalf("있는 페이지를 비웠습니다")
	}

	// 내 컴퓨터 페이지 파일이 없으면 지워진 것이다
	e.current, e.name = "L0123abcd", "사내"
	if _, err := e.call("open_canvas", `{}`); err == nil || !strings.Contains(err.Error(), "지워졌습니다") || e.current != "" {
		t.Fatalf("지워진 내 컴퓨터 페이지: %v (current %q)", err, e.current)
	}
}

func TestLabel(t *testing.T) {
	for _, c := range [][3]string{
		{"321", "테스트", "321 「테스트」(telescope 페이지)"},
		{"L7f3a9c12", "사내", "L7f3a9c12 「사내」(내 컴퓨터 페이지)"},
		{"5", "", "5(telescope 페이지)"},
		{"", "x", ""},
	} {
		if got := Label(c[0], c[1]); got != c[2] {
			t.Errorf("Label(%q,%q) = %q", c[0], c[1], got)
		}
	}
}

// 키 이름의 닮은 글자(ſ, 대문자)로 확인을 비켜 가지 못한다. 도구가 입력을 다시 읽을 때 그런 키도 canvas_id 로 맞춰 읽기 때문이다.
func TestCanvasIDLookalikeKeyRefused(t *testing.T) {
	e := agentEnv(t)
	e.current, e.name = "7", "검토 판"
	for _, args := range []string{`{"text":"메모","canvaſ_id":"8"}`, `{"text":"메모","CANVAS_ID":"8"}`, `{"text":"메모","canvas_id":"7","Canvas_Id":"8"}`, `{"text":"메모","canvas_id":"7","canvaſ_id":"L0123abcd"}`} {
		if _, err := e.call("add_memo", args); err == nil || !strings.Contains(err.Error(), "canvas_id") {
			t.Errorf("%s: 닮은 키를 막지 않았습니다: %v", args, err)
		}
	}
	if _, err := e.call("open_canvas", `{"canvaſ_id":"8"}`); err == nil {
		t.Error("읽는 도구에서도 닮은 키를 막아야 합니다")
	}
	if len(e.f.posts) != 0 {
		t.Fatalf("막은 쓰기가 서버로 갔습니다: %v", e.f.posts)
	}
}
