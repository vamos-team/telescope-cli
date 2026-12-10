package canvas

import (
	"encoding/json"
	"strings"
	"testing"
)

const stampS = "55555555-5555-4555-8555-555555555555"

// 도장(#763): 읽을 때 이름과 안내를 붙이고, 잇기·메모·질문 메모에서는 빼거나 미리 막고, 내 컴퓨터 페이지로는 가져오지 않는다.
func TestStamps(t *testing.T) {
	e := setup(t)
	e.current = "7"
	e.f.cards = []map[string]any{
		{"id": cardA, "kind": "table", "x": 40.0, "y": 40.0, "tableId": "T9", "rows": []any{1.0}, "cols": []any{0.0}},
		{"id": stampS, "kind": "stamp", "stamp": "fix", "x": 60.0, "y": 50.0, "createdBy": map[string]any{"id": 2.0, "name": "라마"}},
	}

	out := e.run(t, "open_canvas", `{}`)
	var st map[string]any
	for _, c := range out["cards"].([]any) {
		if m := c.(map[string]any); m["kind"] == "stamp" {
			st = m
		}
	}
	if st == nil || st["stamp"] != "fix" || st["stamp_name"] != "수정 필요" || !strings.Contains(st["note"].(string), "근거가 아니며") || st["created_by"] != "라마" {
		t.Errorf("도장 카드 = %v", st)
	}

	n := len(e.f.posts)
	if _, err := e.call("link_cards", `{"source_card_id":"`+cardA+`","target_card_id":"`+stampS+`"}`); err == nil || !strings.Contains(err.Error(), "도장") {
		t.Errorf("도장 잇기 = %v", err)
	}
	if _, err := e.call("update_memo", `{"target_id":"`+stampS+`","text":"메모"}`); err == nil || !strings.Contains(err.Error(), "도장") {
		t.Errorf("도장 메모 = %v", err)
	}
	if len(e.f.posts) != n {
		t.Fatal("도장에 닿는 이벤트를 보냈습니다")
	}

	// 질문 메모: 도장만 빼고 묶음은 보낸다
	q := e.run(t, "add_question_memo", `{"topic":"SKT 감가상각","with_question":false,"card_ids":["`+cardA+`","`+stampS+`"]}`)
	evs := e.lastEvents(t)
	if len(evs) != 2 || evs[1]["target"] != cardA || !strings.Contains(q["note"].(string), "도장 1개") {
		t.Errorf("질문 메모 = %v / %v", evs, q)
	}

	// stella 는 도장을 찍거나 옮기거나 지우지 않는다(서버는 본인 도장이면 받아 주므로 보내기 전에 막는다)
	before := len(e.f.posts)
	for name, args := range map[string]string{
		"remove_card":          `{"card_id":"` + stampS + `"}`,
		"move_card":            `{"card_id":"` + stampS + `","x":10,"y":20}`,
		"send_canvas_events":   `{"events":[{"type":"add_stamp","stamp":"fix","x":1,"y":2}]}`,
		"send_canvas_events ":  `{"events":[{"type":"move_card","cardId":"` + strings.ToUpper(stampS) + `","x":1,"y":2}]}`,
		"send_canvas_events  ": `{"events":[{"type":"remove_card","cardId":"` + stampS + `"}]}`,
	} {
		if _, err := e.call(strings.TrimSpace(name), args); err == nil || !strings.Contains(err.Error(), "stella 는") {
			t.Errorf("%s 로 도장에 손댐: %v", name, err)
		}
	}
	if len(e.f.posts) != before {
		t.Errorf("도장 조작이 서버로 감: %v", e.f.posts[before:])
	}

	// 남의 도장 말고도 K005 가 오면 알기 쉽게 옮긴다
	e.f.failCode = "K005"
	if _, err := e.call("remove_card", `{"card_id":"`+cardA+`"}`); err == nil || !strings.Contains(err.Error(), "다른 사람이 찍은 도장") {
		t.Errorf("K005 = %v", err)
	}
	e.f.failCode = ""

	// 바뀐 점: 도장 찍음으로 알린다
	e.run(t, "canvas_changes", `{}`)
	e.f.cards = append(e.f.cards, map[string]any{"id": cardB, "kind": "stamp", "stamp": "review", "x": 1.0, "y": 2.0, "createdBy": map[string]any{"id": 3.0, "name": "바사"}})
	ch := e.run(t, "canvas_changes", `{}`)
	b, _ := jsonString(ch)
	if !strings.Contains(b, "도장 찍음") || !strings.Contains(b, "검토 요청") {
		t.Errorf("바뀐 점 = %s", b)
	}

	// 내 컴퓨터 페이지로 복사할 때 도장은 빼고 알린다
	cp := e.run(t, "create_canvas", `{"where":"local","from_canvas_id":"7"}`)
	if cp["card_count"] != float64(1) || !strings.Contains(cp["note"].(string), "도장 2개") {
		t.Errorf("복사 = %v", cp)
	}
}

func jsonString(v any) (string, error) {
	b, err := json.Marshal(v)
	return string(b), err
}
