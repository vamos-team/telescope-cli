package canvas

import (
	"strings"
	"testing"
)

// 에이전트가 짚은 강조와 사용자가 칠한 강조는 따로 남고, 서로의 것을 지우지 않는다.
func TestMarks(t *testing.T) {
	e := setup(t)
	out := e.run(t, "create_canvas", `{"name":"강조 시험","where":"local"}`)
	id := out["canvas_id"].(string)
	table := e.run(t, "add_table_card", `{"table_id":"T1","rows":[0,4,11],"cols":[0]}`)["card_id"].(string)
	memo := e.run(t, "add_memo", `{"text":"영업이익이 줄었습니다"}`)["card_id"].(string)
	e.run(t, "open_canvas", `{}`)

	// 에이전트: 표의 행과 낱말을 칠한다.
	e.run(t, "mark_card", `{"card_id":"`+table+`","marks":[{"row":11,"note":"근거 값"},{"text":"영업이익","style":"bold"}]}`)
	// 메모 카드에 행을 칠하면 받지 않는다.
	if _, err := e.call("mark_card", `{"card_id":"`+memo+`","marks":[{"row":1}]}`); err == nil {
		t.Fatal("메모 카드에 행 강조를 받았습니다")
	}
	// 사용자: 화면에서 행 하나와 메모의 낱말을 칠한다.
	u := ForUser(nil, e.local)
	if err := u.SetMarks(t.Context(), id, table, "user", "add", []map[string]any{{"row": 4, "style": "mark"}}); err != nil {
		t.Fatal(err)
	}
	if err := u.SetMarks(t.Context(), id, memo, "user", "add", []map[string]any{{"text": "줄었습니다", "style": "bold"}}); err != nil {
		t.Fatal(err)
	}
	e.reload()
	ch := strings.Join(toStrings(e.run(t, "canvas_changes", `{}`)["changes"]), "\n")
	if !strings.Contains(ch, "강조 변경") || !strings.Contains(ch, "행 r=4(형광펜, 사용자)") || !strings.Contains(ch, `"줄었습니다"(굵게, 사용자)`) {
		t.Fatalf("달라진 것: %s", ch)
	}
	if strings.Contains(ch, "행 r=11(형광펜, 에이전트)\n") {
		t.Fatalf("에이전트가 한 일을 바뀐 것으로 알렸습니다: %s", ch)
	}

	// 에이전트가 자기 강조를 바꿔도 사용자의 강조는 남는다.
	e.run(t, "mark_card", `{"card_id":"`+table+`","marks":[{"row":0}],"replace":true}`)
	got := marksOfCard(t, e, table)
	if len(got) != 2 || !hasMark(got, "row", 4, "사용자") || !hasMark(got, "row", 0, "stella(에이전트)") {
		t.Fatalf("바꾼 뒤 강조: %v", got)
	}
	e.run(t, "mark_card", `{"card_id":"`+table+`","clear":true}`)
	got = marksOfCard(t, e, table)
	if len(got) != 1 || !hasMark(got, "row", 4, "사용자") {
		t.Fatalf("지운 뒤 강조: %v", got)
	}

	// 에이전트가 읽은 뒤 사용자가 칠한 것은, 그 사이 에이전트가 같은 카드에 칠해도 다음 canvas_changes 에 나온다.
	e.run(t, "canvas_changes", `{}`)
	if err := u.SetMarks(t.Context(), id, table, "user", "add", []map[string]any{{"text": "영업", "style": "mark"}}); err != nil {
		t.Fatal(err)
	}
	e.reload()
	e.run(t, "mark_card", `{"card_id":"`+table+`","marks":[{"row":11},{"row":0}]}`)
	ch = strings.Join(toStrings(e.run(t, "canvas_changes", `{}`)["changes"]), "\n")
	if !strings.Contains(ch, `"영업"(형광펜, 사용자)`) {
		t.Fatalf("에이전트가 칠한 뒤 사용자 강조를 놓쳤습니다: %s", ch)
	}
	// 화면에서 빼기는 그 자리만 뺀다(에이전트의 행 11 은 남는다).
	if err := u.SetMarks(t.Context(), id, table, "stella", "remove", []map[string]any{{"row": 0}}); err != nil {
		t.Fatal(err)
	}
	if err := u.SetMarks(t.Context(), id, table, "user", "remove", []map[string]any{{"text": "영업"}}); err != nil {
		t.Fatal(err)
	}
	e.reload()
	got = marksOfCard(t, e, table)
	if len(got) != 2 || !hasMark(got, "row", 4, "사용자") || !hasMark(got, "row", 11, "stella(에이전트)") {
		t.Fatalf("뺀 뒤 강조: %v", got)
	}
	e.run(t, "mark_card", `{"card_id":"`+table+`","clear":true}`)
	got = marksOfCard(t, e, table)
	if len(got) != 1 {
		t.Fatalf("지운 뒤 강조: %v", got)
	}

	// 사용자가 에이전트의 강조를 지운 뒤 에이전트가 다시 칠해도, 지운 것은 다음 canvas_changes 에 나온다.
	e.run(t, "mark_card", `{"card_id":"`+table+`","marks":[{"row":3}]}`)
	e.run(t, "canvas_changes", `{}`)
	if err := u.SetMarks(t.Context(), id, table, "stella", "remove", []map[string]any{{"row": 3}}); err != nil {
		t.Fatal(err)
	}
	e.reload()
	e.run(t, "mark_card", `{"card_id":"`+table+`","marks":[{"row":5}]}`)
	ch = strings.Join(toStrings(e.run(t, "canvas_changes", `{}`)["changes"]), "\n")
	if !strings.Contains(ch, "강조 변경") || strings.Contains(ch, "행 r=3") {
		t.Fatalf("사용자가 에이전트 강조를 지운 것을 놓쳤습니다: %s", ch)
	}
	e.run(t, "mark_card", `{"card_id":"`+table+`","clear":true}`)

	// telescope 페이지에는 남기지 않는다.
	if _, err := e.call("mark_card", `{"canvas_id":311,"card_id":"`+table+`","marks":[{"row":0}]}`); err == nil || !strings.Contains(err.Error(), "내 컴퓨터 페이지") {
		t.Fatalf("telescope 페이지: %v", err)
	}
	// 원시 이벤트로 강조를 보내지 않는다(누가 칠했는지 섞이지 않게).
	if _, err := e.call("send_canvas_events", `{"events":[{"type":"set_marks","cardId":"`+table+`","by":"user","marks":[]}]}`); err == nil {
		t.Fatal("원시 이벤트로 강조를 받았습니다")
	}
	// 뉴스 문서의 대목은 원문이 없어 받지 않는다.
	doc := e.run(t, "add_document_card", `{"doc_id":"NEWS:89E27B93C07F603A"}`)["card_id"].(string)
	if _, err := e.call("mark_card", `{"card_id":"`+doc+`","marks":[{"text":"요금","unit":"p1"}]}`); err == nil {
		t.Fatal("뉴스 대목을 받았습니다")
	}
	if len(e.f.posts) != 0 {
		t.Fatalf("내 컴퓨터 페이지의 강조가 서버로 갔습니다: %v", e.f.posts)
	}
}

func marksOfCard(t *testing.T, e *env, id string) []any {
	t.Helper()
	for _, c := range e.run(t, "open_canvas", `{}`)["cards"].([]any) {
		if m := c.(map[string]any); m["card_id"] == id {
			xs, _ := m["marks"].([]any)
			return xs
		}
	}
	t.Fatalf("카드 %s 가 없습니다", id)
	return nil
}

func hasMark(xs []any, k string, v int, by string) bool {
	for _, x := range xs {
		m := x.(map[string]any)
		if f, ok := toFloat(m[k]); ok && int(f) == v && m["by"] == by {
			return true
		}
	}
	return false
}
