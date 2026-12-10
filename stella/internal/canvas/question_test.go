package canvas

import (
	"encoding/json"
	"strings"
	"testing"
)

// setQuestions 는 대화 화면이 넘기는 최근 질문(0 번이 이번 차례)을 정한다.
func setQuestions(t *testing.T, qs ...string) {
	t.Helper()
	b, err := json.Marshal(qs)
	if err != nil {
		t.Fatal(err)
	}
	t.Setenv(QuestionsEnv, string(b))
}

func TestQuestionMemoOnServerPage(t *testing.T) {
	e := setup(t)
	e.current = "7"
	setQuestions(t, "  SKT 영업이익이 왜 줄었는지 알려 줘  ")
	e.f.applyLinks = true
	e.f.cards = []map[string]any{
		{"id": cardA, "kind": "doc", "x": 520, "y": 400},
		{"id": cardB, "kind": "table", "x": 960, "y": 60},
	}

	out := e.run(t, "add_question_memo", `{"topic":"  SKT 2025년  영업이익 감소 원인 ","question_turn":0,"card_ids":["`+cardA+`","`+strings.ToUpper(cardA)+`","`+cardB+`"]}`)
	evs := e.lastEvents(t)
	if len(evs) != 3 {
		t.Fatalf("이벤트 %v", evs)
	}
	m := evs[0]
	want := "SKT 2025년 영업이익 감소 원인\n\n질문: SKT 영업이익이 왜 줄었는지 알려 줘"
	if m["type"] != "add_memo" || m["text"] != want || m["cardId"] != out["card_id"] || out["text"] != want {
		t.Errorf("메모 %v / %v", m, out)
	}
	if m["createdBy"] != nil {
		t.Errorf("telescope 페이지에 만든 사람을 직접 보냈습니다: %v", m)
	}
	// 시작 카드들의 왼쪽 한 칸, 가장 위 카드의 높이
	if m["x"] != float64(520-cellW) || m["y"] != float64(60) {
		t.Errorf("자리 (%v, %v)", m["x"], m["y"])
	}
	for i, tgt := range []string{cardA, cardB} {
		l := evs[i+1]
		if l["type"] != "add_link" || l["source"] != m["cardId"] || l["target"] != tgt || !isV4(l["linkId"].(string)) {
			t.Errorf("선 %d: %v", i, l)
		}
	}
	if len(out["link_ids"].([]any)) != 2 || out["note"] != nil {
		t.Errorf("결과 %v", out)
	}
}

func TestQuestionMemoChoices(t *testing.T) {
	e := setup(t)
	e.current = "7"
	setQuestions(t, strings.Repeat("가", maxQuestion+10))
	e.f.cards = []map[string]any{
		{"id": cardA, "kind": "table", "x": 40, "y": 40},
		{"id": cardB, "kind": "analyst_view", "x": 500, "y": 40},
	}

	// 질문이 길면 잘라 붙이고 알린다
	out := e.run(t, "add_question_memo", `{"topic":"KT 배당","question_turn":0,"card_ids":["`+cardA+`"]}`)
	m := e.lastEvents(t)[0]
	if !strings.HasSuffix(m["text"].(string), "…") || len([]rune(m["text"].(string))) != len([]rune("KT 배당\n\n질문: "))+maxQuestion+1 {
		t.Errorf("긴 질문 %q", m["text"])
	}
	if !strings.Contains(out["note"].(string), "앞 500자") {
		t.Errorf("알림 %v", out["note"])
	}

	// 차례를 고르지 않으면 주제만, 이을 카드 없음
	out = e.run(t, "add_question_memo", `{"topic":"KT 배당"}`)
	m = e.lastEvents(t)[0]
	if m["text"] != "KT 배당" || len(e.lastEvents(t)) != 1 || !strings.Contains(out["note"].(string), "주제만") || !strings.Contains(out["note"].(string), "link_cards") {
		t.Errorf("주제만: %v / %v", m, out)
	}
	// 자리를 정하지 않으면 빈자리에 놓여 다른 카드와 겹치지 않는다
	x, y := m["x"].(float64), m["y"].(float64)
	for _, c := range e.f.cards {
		dx, dy := x-float64(c["x"].(int)), y-float64(c["y"].(int))
		if dx > -cellW && dx < cellW && dy > -cellH && dy < cellH {
			t.Errorf("(%v, %v) 가 카드와 겹칩니다", x, y)
		}
	}

	// 질문을 받지 못했으면(대화형 실행) 차례를 골라도 주제만
	t.Setenv(QuestionsEnv, "")
	out = e.run(t, "add_question_memo", `{"topic":"KT 배당","question_turn":1}`)
	if e.lastEvents(t)[0]["text"] != "KT 배당" || !strings.Contains(out["note"].(string), "받지 못해") {
		t.Errorf("질문 없음: %v", out)
	}

	posts := len(e.f.posts)
	for _, tc := range []struct{ args, want string }{
		{`{"topic":""}`, "주제"},
		{`{"topic":"` + strings.Repeat("가", maxTopic+1) + `"}`, "너무 깁니다"},
		{`{"topic":"x","card_ids":["not-a-uuid"]}`, "UUID"},
		{`{"topic":"x","card_ids":["` + cardB + `"]}`, "웹 AI 카드"},
		{`{"topic":"x","card_ids":["99999999-9999-4999-8999-999999999999"]}`, "없는 카드"},
	} {
		if _, err := e.call("add_question_memo", tc.args); err == nil || !strings.Contains(err.Error(), tc.want) {
			t.Errorf("%s: %v", tc.args, err)
		}
	}
	if len(e.f.posts) != posts {
		t.Errorf("거절한 요청이 서버로 갔습니다")
	}
}

func TestQuestionMemoOnLocalPage(t *testing.T) {
	e := setup(t)
	e.local.User = "안정범"
	e.reload()
	setQuestions(t, "우리 계획 대비 SKT 실적")
	out := e.run(t, "create_canvas", `{"name":"검토","where":"local"}`)
	id := out["canvas_id"].(string)
	table := e.run(t, "add_table_card", `{"table_id":"T1","rows":[0],"cols":[1]}`)
	q := e.run(t, "add_question_memo", `{"topic":"SKT 실적과 사내 계획 비교","question_turn":0,"card_ids":["`+table["card_id"].(string)+`"]}`)
	if len(e.f.posts) != 0 {
		t.Fatalf("내 컴퓨터 페이지의 조작이 서버로 갔습니다")
	}
	d, err := e.local.load(id)
	if err != nil {
		t.Fatal(err)
	}
	c := findCard(d, q["card_id"].(string))
	if c == nil || c["kind"] != "memo" || personOf(c["createdBy"]) != "안정범" || !strings.HasSuffix(str(c, "text"), "질문: 우리 계획 대비 SKT 실적") {
		t.Fatalf("메모 %v", c)
	}
	if len(d.Links) != 1 || !strings.EqualFold(d.Links[0].Source, q["card_id"].(string)) {
		t.Errorf("선 %v", d.Links)
	}
	if v := cardView(c); v["created_by"] != "안정범" {
		t.Errorf("보이는 모양 %v", v)
	}
}

func TestQuestionMemoPlacementAndLostLinks(t *testing.T) {
	e := setup(t)
	e.current = "7"
	setQuestions(t, "질문")
	e.f.applyLinks = true
	e.f.goneCard = cardB
	// 앞 묶음의 카드가 시작 카드 바로 왼쪽 칸을 차지하고 있다
	e.f.cards = []map[string]any{
		{"id": "33333333-3333-4333-8333-333333333333", "kind": "table", "x": 40, "y": 40},
		{"id": cardA, "kind": "doc", "x": 480, "y": 40},
		{"id": cardB, "kind": "table", "x": 480, "y": 380},
	}
	out := e.run(t, "add_question_memo", `{"topic":"KT 배당","card_ids":["`+cardA+`","`+cardB+`"]}`)
	m := e.lastEvents(t)[0]
	x, y := m["x"].(float64), m["y"].(float64)
	if x >= 480 {
		t.Errorf("메모가 시작 카드의 왼쪽이 아닙니다: (%v, %v)", x, y)
	}
	for _, c := range e.f.cards {
		dx, dy := x-float64(c["x"].(int)), y-float64(c["y"].(int))
		if dx > -cellW && dx < cellW && dy > -cellH && dy < cellH {
			t.Errorf("(%v, %v) 가 카드와 겹칩니다", x, y)
		}
	}
	if len(out["link_ids"].([]any)) != 1 || !strings.Contains(out["note"].(string), "선 1개는 잇지 못했습니다") {
		t.Errorf("결과 %v", out)
	}
}

func TestSendEventsCannotSetAuthor(t *testing.T) {
	e := setup(t)
	out := e.run(t, "create_canvas", `{"name":"검토","where":"local"}`)
	id := out["canvas_id"].(string)
	e.run(t, "send_canvas_events", `{"events":[{"type":"add_memo","text":"결론","createdBy":{"name":"다른 사람"}}]}`)
	d, err := e.local.load(id)
	if err != nil {
		t.Fatal(err)
	}
	if len(d.Cards) != 1 || d.Cards[0]["createdBy"] != nil {
		t.Errorf("만든 사람을 이벤트로 적을 수 있습니다: %v", d.Cards)
	}
}

func TestQuestionMemoPicksTurn(t *testing.T) {
	e := setup(t)
	e.current = "7"
	// 이번 메시지는 앞의 답을 올려 달라는 말, 그 앞이 보고서 요청, 그 앞이 원래 질문
	setQuestions(t, "캔버스에 표현해줄래?", "", "SKT 영업이익이 왜 줄었어?", "KT 배당은?")
	e.f.cards = []map[string]any{{"id": cardA, "kind": "table", "x": 400, "y": 40}}

	out := e.run(t, "add_question_memo", `{"topic":"SKT 영업이익 감소 원인","question_turn":2,"card_ids":["`+cardA+`"]}`)
	if want := "SKT 영업이익 감소 원인\n\n질문: SKT 영업이익이 왜 줄었어?"; out["text"] != want || e.lastEvents(t)[0]["text"] != want {
		t.Errorf("원래 질문을 붙여야 합니다: %v", out["text"])
	}
	// 같은 질문의 같은 주제는 다시 붙일 수 있다
	e.run(t, "add_question_memo", `{"topic":"SKT 영업이익 감소 원인","question_turn":2}`)

	posts := len(e.f.posts)
	for _, tc := range []struct{ args, want string }{
		// 주제가 다른 메모에 같은 질문 줄을 붙이지 않는다
		{`{"topic":"KT 배당 흐름","question_turn":2}`, "이미 「SKT 영업이익 감소 원인」"},
		{`{"topic":"x","question_turn":1}`, "질문이 아니라"},
		{`{"topic":"x","question_turn":4}`, "0(이번 메시지)부터 3 사이"},
		{`{"topic":"x","question_turn":-1}`, "남아 있지 않습니다"},
	} {
		if _, err := e.call("add_question_memo", tc.args); err == nil || !strings.Contains(err.Error(), tc.want) {
			t.Errorf("%s: %v", tc.args, err)
		}
	}
	if len(e.f.posts) != posts {
		t.Errorf("거절한 요청이 서버로 갔습니다")
	}
	// 다른 질문은 다른 메모에 붙는다
	out = e.run(t, "add_question_memo", `{"topic":"KT 배당 흐름","question_turn":3}`)
	if !strings.HasSuffix(out["text"].(string), "질문: KT 배당은?") {
		t.Errorf("다른 질문 %v", out["text"])
	}
}
