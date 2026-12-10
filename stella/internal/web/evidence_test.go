package web

import (
	"context"
	"encoding/json"
	"strings"
	"testing"
)

// 원문 표 카드는 원문 표를 공시 표와 같은 모양(글자 그대로)으로, 근거 대목을 담은 문서 카드는 그 단위 원문의 칠한 발췌를 함께 넘긴다.
func TestEvidenceCards(t *testing.T) {
	f := &fakePage{stamp: "s1", cards: []any{
		map[string]any{"card_id": "c-dt", "kind": "table", "table_id": "dart:1#t3", "rows": []any{1.0}},
		map[string]any{"card_id": "c-doc", "kind": "doc", "doc_id": "99", "unit": "s24", "where": "7. 증권", "quotes": []string{"115,000", "없는 구절"}},
	}}
	var calls []string
	s, err := Start(Options{ID: "L12345678", Page: f,
		Tool: func(ctx context.Context, name string, args map[string]any) (map[string]any, error) {
			b, _ := json.Marshal(args)
			calls = append(calls, name+string(b))
			switch name {
			case "get_document_table":
				return map[string]any{"tableId": "dart:1#t3", "title": "[87회 회사채]", "unit": "백만원", "origin": "vlm",
					"rows": []any{[]any{"채권명", "발행액"}, []any{"제87-1회", "115,000"}}}, nil
			case "get_document":
				return map[string]any{"documentId": 99.0, "kind": "dart", "summary": "자동 요약"}, nil
			case "get_document_unit":
				if args["startChar"] == 0 {
					return map[string]any{"text": "앞부분 ", "truncated": true, "nextStartChar": 4.0}, nil
				}
				return map[string]any{"text": "제87-1회 | 115,000 | 끝", "truncated": false}, nil
			}
			return nil, nil
		},
		Dir: func() string { return "" }, ReadFile: func(dir, rel string) (string, error) { return "", nil },
	})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { s.Close() })
	key := map[string]string{"X-Stella-Key": s.key}
	code, out := call(t, s, "GET", "/api/card?id=c-dt", "", key)
	tb, _ := out["table"].(map[string]any)
	if code != 200 || tb["doc"] != true || tb["title"] != "원문 표 · [87회 회사채]" || tb["labelHead"] != "채권명" || tb["note"] == nil {
		t.Fatalf("원문 표 %d %v", code, out)
	}
	rows := tb["rows"].([]any)
	if r := rows[0].(map[string]any); r["r"] != 1.0 || r["label"] != "제87-1회" || r["values"].([]any)[0] != "115,000" {
		t.Fatalf("행 %v", rows)
	}
	code, out = call(t, s, "GET", "/api/card?id=c-doc", "", key)
	fo, _ := out["focus"].(map[string]any)
	if code != 200 || fo == nil || fo["where"] != "7. 증권" {
		t.Fatalf("근거 대목 %d %v", code, out)
	}
	var marked []string
	for _, p := range fo["pieces"].([]any) {
		if m := p.(map[string]any); m["m"] == true {
			marked = append(marked, m["t"].(string))
		}
	}
	if strings.Join(marked, ",") != "115,000" || len(fo["missing"].([]any)) != 1 {
		t.Fatalf("칠한 곳 %v / %v", marked, fo)
	}
	if !strings.Contains(strings.Join(calls, "\n"), `get_document_unit{"documentId":"99","maxChars":20000,"startChar":4,"unitId":"s24"}`) {
		t.Fatalf("이어 읽지 않았습니다: %v", calls)
	}
}
