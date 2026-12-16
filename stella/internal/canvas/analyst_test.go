package canvas

import (
	"strings"
	"testing"
	"time"
)

const docN = "55555555-5555-4555-8555-555555555555"

func analystResult() map[string]any {
	return map[string]any{
		"schemaVersion": 1, "company": "SKT",
		"opinion":         map[string]any{"label": "BUY", "probs": map[string]any{"BUY": 0.82, "HOLD": 0.17, "SELL": 0.01}},
		"targetDirection": map[string]any{"label": "KEEP", "probs": map[string]any{"UP": 0.21, "KEEP": 0.74, "DOWN": 0.05}},
		"currentPrice":    map[string]any{"value": 52300, "unit": "원", "date": "2026-03-31"},
		"agenda":          []any{map[string]any{"keyword": "감가상각비", "weight": 0.155}, map[string]any{"keyword": "B2B"}},
		"evidenceTypes":   []any{map[string]any{"type": "segment", "name": "사업부", "prob": 0.69}},
		"summary":         map[string]any{"title": "B2B 성장 속 비용 관리 주목", "body": "B2B 매출이 늘었습니다 [doc:41]. 비용이 관건입니다."},
		"evidenceCardIds": []any{docN, cardA, cardB},
		"meta":            map[string]any{"missingInputs": []any{"직전 리포트"}, "skippedCards": []any{map[string]any{"cardId": cardB}}},
	}
}

func analystSetup(t *testing.T) *env {
	e := setup(t)
	e.current = "7"
	oldW, oldE := analystWait, analystEvery
	analystWait, analystEvery = 2*time.Second, time.Millisecond
	t.Cleanup(func() { analystWait, analystEvery = oldW, oldE })
	e.f.cards = []map[string]any{
		{"id": docN, "kind": "doc", "docId": "news:89e27b93c07f603a", "x": 40, "y": 40},
		{"id": cardA, "kind": "table", "x": 480, "y": 40},
		{"id": cardB, "kind": "table", "x": 480, "y": 380},
	}
	e.f.analystResult = analystResult()
	return e
}

func TestStartAnalystView(t *testing.T) {
	e := analystSetup(t)
	e.f.jobStatus = []string{"QUEUED", "RUNNING", "SUCCEEDED"}
	out := e.run(t, "start_analyst_view", `{"card_ids":["`+docN+`","`+cardA+`"],"company":"sk텔레콤"}`)

	if len(e.f.analystStarts) != 1 {
		t.Fatalf("시작 요청 %v", e.f.analystStarts)
	}
	st := e.f.analystStarts[0]
	if st["canvasId"] != float64(7) || st["company"] != "SKT" || len(st["selectedCardIds"].([]any)) != 2 {
		t.Errorf("시작 요청 %v", st)
	}
	evs := e.lastEvents(t)
	if len(evs) != 3 {
		t.Fatalf("이벤트 %v", evs)
	}
	c := evs[0]
	if c["type"] != "add_analyst_view" || c["analystViewRunId"] != float64(21) || c["text"] != "B2B 성장 속 비용 관리 주목" || c["cardId"] != out["card_id"] {
		t.Errorf("카드 %v", c)
	}
	// 인용된 카드 가운데 쓰지 못한 카드(cardB)는 잇지 않는다. 근거 → 의견 방향
	if evs[1]["source"] != docN || evs[2]["source"] != cardA || evs[1]["target"] != c["cardId"] {
		t.Errorf("선 %v", evs[1:])
	}
	// 근거 카드들의 오른쪽에 놓인다
	if x := c["x"].(float64); x <= 480 {
		t.Errorf("자리 %v", c["x"])
	}
	if out["opinion"].(map[string]any)["label"] != "매수" || out["target_direction"].(map[string]any)["label"] != "유지" ||
		!strings.Contains(out["note"].(string), "참고 의견") {
		t.Errorf("결과 %v", out)
	}
	web := out["web_ai_text"].(map[string]any)
	if strings.Contains(web["body"].(string), "[doc:41]") {
		t.Errorf("근거 표시가 남았습니다: %v", web)
	}

	// 같은 결과를 가리키는 카드가 이미 있으면 다시 올리지 않는다
	e.f.cards = append(e.f.cards, map[string]any{"id": c["cardId"], "kind": "analyst_view", "analystViewRunId": 21, "x": 920, "y": 40})
	posts := len(e.f.posts)
	again := e.run(t, "start_analyst_view", `{"run_id":21}`)
	if len(e.f.posts) != posts || again["placed"] == nil || len(e.f.analystStarts) != 1 {
		t.Errorf("다시 부르기 %v", again)
	}
	got := e.run(t, "get_analyst_view", `{"card_id":"`+c["cardId"].(string)+`"}`)
	if got["run_id"] != float64(21) || got["opinion"] == nil {
		t.Errorf("읽기 %v", got)
	}
	view := e.run(t, "open_canvas", `{}`)
	found := false
	for _, x := range view["cards"].([]any) {
		if m := x.(map[string]any); m["kind"] == "analyst_view" && m["run_id"] == float64(21) {
			found = true
		}
	}
	if !found {
		t.Errorf("open_canvas 에 run_id 가 없습니다")
	}
}

func TestStartAnalystViewWaitsAndFails(t *testing.T) {
	e := analystSetup(t)
	e.f.jobStatus = []string{"RUNNING"}
	analystWait = 30 * time.Millisecond
	out := e.run(t, "start_analyst_view", `{"card_ids":["`+docN+`"],"company":"KT"}`)
	if out["run_id"] != float64(21) || out["status"] != "RUNNING" || !strings.Contains(out["note"].(string), "run_id") || len(e.f.posts) != 0 {
		t.Errorf("기다리기 %v", out)
	}
	e.f.mu.Lock() // 기다리다 그만둔 조회가 아직 오가고 있을 수 있다
	e.f.jobStatus = []string{"FAILED"}
	e.f.mu.Unlock()
	if _, err := e.call("start_analyst_view", `{"run_id":21}`); err == nil || !strings.Contains(err.Error(), "모델 서버") {
		t.Errorf("실패 %v", err)
	}
	if len(e.f.posts) != 0 {
		t.Error("실패했는데 카드를 올렸습니다")
	}
}

func TestStartAnalystViewRefusals(t *testing.T) {
	e := analystSetup(t)
	for _, tc := range []struct{ args, want string }{
		{`{"card_ids":["` + docN + `"],"company":"삼성"}`, "telescope 에 없는 회사"},
		{`{"card_ids":[],"company":"SKT"}`, "1장 이상"},
		{`{"card_ids":["` + cardA + `"],"company":"SKT"}`, "IR 문서 카드나 뉴스 카드"},
		{`{"card_ids":["` + docN + `","` + strings.ToUpper(docN) + `"],"company":"SKT"}`, "두 번"},
		{`{"card_ids":["99999999-9999-4999-8999-999999999999"],"company":"SKT"}`, "없는 카드"},
	} {
		if _, err := e.call("start_analyst_view", tc.args); err == nil || !strings.Contains(err.Error(), tc.want) {
			t.Errorf("%s: %v", tc.args, err)
		}
	}
	if len(e.f.analystStarts) != 0 {
		t.Error("거절한 요청이 서버로 갔습니다")
	}
	e.f.analystFail = "C001"
	if _, err := e.call("start_analyst_view", `{"card_ids":["`+docN+`"],"company":"SKT"}`); err == nil || err.Error() != "서버 메시지" {
		t.Errorf("서버 문구를 그대로 보여야 합니다: %v", err)
	}
	if _, err := e.call("get_analyst_view", `{"card_id":"`+cardA+`"}`); err == nil || !strings.Contains(err.Error(), "애널리스트 의견 카드가 아닙니다") {
		t.Errorf("다른 카드: %v", err)
	}

	out := e.run(t, "create_canvas", `{"name":"검토","where":"local"}`)
	if _, err := e.call("start_analyst_view", `{"canvas_id":"`+out["canvas_id"].(string)+`","card_ids":["`+docN+`"],"company":"SKT"}`); err == nil || !strings.Contains(err.Error(), "내 컴퓨터 페이지") {
		t.Errorf("내 컴퓨터 페이지: %v", err)
	}
}

func TestSendEventsStillBlocksAnalystCard(t *testing.T) {
	e := analystSetup(t)
	if _, err := e.call("send_canvas_events", `{"events":[{"type":"add_analyst_view","analystViewRunId":21,"text":"x"}]}`); err == nil {
		t.Error("send_canvas_events 로 애널리스트 카드를 만들 수 있습니다")
	}
}

func TestStartAnalystViewKeepsRunAndPage(t *testing.T) {
	e := analystSetup(t)
	// 다른 페이지에서 만든 실행은 이 페이지에 올리지 않는다
	e.f.analystCanvas = 9
	e.f.jobStatus = []string{"SUCCEEDED"}
	if _, err := e.call("start_analyst_view", `{"run_id":21}`); err == nil || !strings.Contains(err.Error(), "9번 페이지") {
		t.Errorf("다른 페이지: %v", err)
	}
	if len(e.f.posts) != 0 {
		t.Error("다른 페이지의 실행을 올렸습니다")
	}
	// 시작한 뒤에 실패하면 run_id 를 알려 이어 갈 수 있게 한다
	e.f.analystCanvas = 0
	e.f.jobFail = "C999"
	_, err := e.call("start_analyst_view", `{"card_ids":["`+docN+`"],"company":"SKT"}`)
	if err == nil || !strings.Contains(err.Error(), "run_id 는 21") {
		t.Errorf("실패 뒤 이어 가기: %v", err)
	}
}

func TestStartAnalystViewIsNotReportedAsSomeoneElses(t *testing.T) {
	e := analystSetup(t)
	e.f.jobStatus = []string{"SUCCEEDED"}
	e.f.applyLinks = true
	e.run(t, "canvas_changes", `{}`)
	out := e.run(t, "start_analyst_view", `{"card_ids":["`+docN+`","`+cardA+`"],"company":"SKT"}`)
	c := e.lastEvents(t)[0]
	e.f.cards = append(e.f.cards, map[string]any{"id": out["card_id"], "kind": "analyst_view", "analystViewRunId": 21, "text": c["text"], "x": c["x"], "y": c["y"]})
	got := e.run(t, "canvas_changes", `{}`)
	if got["changed"] != false {
		t.Errorf("stella 가 올린 의견 카드가 달라진 것으로 나왔습니다: %v", got["changes"])
	}
	if !strings.Contains(out["note"].(string), "투자 권유가 아닙니다") {
		t.Errorf("안내 %v", out["note"])
	}
}
