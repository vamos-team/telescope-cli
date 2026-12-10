package canvas

import (
	"strings"
	"testing"
)

// 요약 메모: 웹 AI 요약 카드와 같은 모양(제목 → 회사별 개조식 → AI 해석 → 근거)을 도구가 짜고, 근거 카드에서 메모로 선을 긋는다.
func TestSummaryMemo(t *testing.T) {
	e := setup(t)
	e.current = "7"
	e.f.applyLinks = true
	e.f.cards = []map[string]any{
		{"id": cardA, "kind": "table", "x": 40.0, "y": 100.0, "tableId": "T9"},
		{"id": cardB, "kind": "doc", "x": 500.0, "y": 60.0, "docId": "20"},
		{"id": memoC, "kind": "summary", "x": 3000.0, "y": 60.0, "text": "웹 요약"},
		{"id": stampS, "kind": "stamp", "stamp": "like", "x": 10.0, "y": 10.0},
	}
	args := `{"title":"SKT·KT 감가상각비 요약",
		"points":[{"group":"kt","text":"- 2025년 감가상각비 4,203.0억원 [20260319000111:D320000#r5c0]"},
		          {"group":"SKT","text":"**2025년 4분기 감가상각비 5,907.0억원**, 2024년 4분기 6,200.0억원"},
		          {"group":"비교","text":"SKT 감가상각비가 KT보다 1,704.0억원 많음"},
		          {"group":"SKT","text":"2025년 4분기 영업이익 4,102.0억원"}],
		"interpretation":["두 회사 모두 감가상각비가 줄었습니다. [doc:20#p3]"],
		"card_ids":["` + cardA + `","` + cardB + `","` + memoC + `","` + stampS + `"]}`
	out := e.run(t, "add_summary_memo", args)
	evs := e.lastEvents(t)
	want := "stella 요약 · SKT·KT 감가상각비 요약\n" +
		"\nSKT\n- 2025년 4분기 감가상각비 5,907.0억원, 2024년 4분기 6,200.0억원\n- 2025년 4분기 영업이익 4,102.0억원\n" +
		"\nKT\n- 2025년 감가상각비 4,203.0억원\n" +
		"\n비교\n- SKT 감가상각비가 KT보다 1,704.0억원 많음\n" +
		"\nAI 해석\n- 두 회사 모두 감가상각비가 줄었습니다.\n" +
		"\n근거 카드 2장(공시 표 1장, 문서 1장) · 기준 2026년 1분기"
	if len(evs) != 3 || evs[0]["type"] != "add_memo" || evs[0]["text"] != want || out["text"] != want {
		t.Fatalf("메모 = %q\n기대 = %q", evs[0]["text"], want)
	}
	if evs[0]["createdBy"] != nil {
		t.Error("요약 메모에 만든 사람을 적었습니다")
	}
	// 근거 카드의 오른쪽 칸
	if evs[0]["x"] != 500.0+cellW || evs[0]["y"] != 60.0 {
		t.Errorf("자리 (%v, %v)", evs[0]["x"], evs[0]["y"])
	}
	for i, src := range []string{cardA, cardB} {
		if l := evs[i+1]; l["type"] != "add_link" || l["source"] != src || l["target"] != evs[0]["cardId"] {
			t.Errorf("선 %d = %v", i, l)
		}
	}
	note, _ := out["note"].(string)
	if len(out["link_ids"].([]any)) != 2 || !strings.Contains(note, "웹 AI 카드 1장") || !strings.Contains(note, "도장 1개") {
		t.Errorf("결과 = %v", out)
	}

	// 해석이 없으면 웹 화면처럼 없다고 적는다. 글 목록으로 받은 사실은 묶음 없이 둔다
	e.run(t, "add_summary_memo", `{"title":"KT 배당","points":["주당 배당금 2,000원"],"card_ids":["`+cardA+`"]}`)
	if got := e.lastEvents(t)[0]["text"].(string); !strings.Contains(got, "stella 요약 · KT 배당\n\n- 주당 배당금 2,000원\n") || !strings.Contains(got, "덧붙일 해석이 없습니다") {
		t.Errorf("해석 없음 = %q", got)
	}

	n := len(e.f.posts)
	for _, bad := range []string{
		`{"title":"","points":["a"],"card_ids":["` + cardA + `"]}`,
		`{"title":"` + strings.Repeat("가", 31) + `","points":["a"],"card_ids":["` + cardA + `"]}`,
		`{"title":"t","points":[],"card_ids":["` + cardA + `"]}`,
		`{"title":"t","points":["a"],"card_ids":[]}`,
		`{"title":"t","points":["a"],"card_ids":["` + memoC + `","` + stampS + `"]}`,
		`{"title":"t","points":["a"],"interpretation":["1","2","3","4"],"card_ids":["` + cardA + `"]}`,
		`{"title":"t","points":["a"],"card_ids":["66666666-6666-4666-8666-666666666666"]}`,
	} {
		if _, err := e.call("add_summary_memo", bad); err == nil {
			t.Errorf("잘못된 입력을 받음: %s", bad)
		}
	}
	if len(e.f.posts) != n {
		t.Error("잘못된 입력으로 이벤트를 보냈습니다")
	}
}

// 내 컴퓨터 페이지에도 같은 모양으로 붙는다(사내 자료 카드도 근거가 된다).
func TestSummaryMemoLocal(t *testing.T) {
	e := setup(t)
	cv := e.run(t, "create_canvas", `{"where":"local","name":"검토"}`)
	id := cv["canvas_id"].(string)
	m := e.run(t, "add_memo", `{"text":"사내 메모"}`)
	out := e.run(t, "add_summary_memo", `{"title":"사내 정리","points":[{"group":"사내","text":"예산 10억원"}],"card_ids":["`+m["card_id"].(string)+`"]}`)
	d, err := e.local.load(id)
	if err != nil {
		t.Fatal(err)
	}
	c := findCard(d, out["card_id"].(string))
	if c == nil || !strings.HasPrefix(str(c, "text"), "stella 요약 · 사내 정리\n\n사내\n- 예산 10억원") || c["createdBy"] != nil || len(d.Links) != 1 {
		t.Errorf("내 컴퓨터 페이지 요약 = %v / %v", c, d.Links)
	}
}
