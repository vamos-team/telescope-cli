package view

import (
	"context"
	"strings"
	"testing"
)

// 원문 표 카드는 "원문 표"로 보이고 칸을 글자 그대로 보인다. 근거 대목을 담은 문서 카드는 그 대목을 칠해 먼저 보이고 자동 요약은 아래에 둔다.
func TestEvidenceCardsInView(t *testing.T) {
	f := &fakeSrc{cards: []any{
		map[string]any{"card_id": "d1", "kind": "table", "table_id": "dart:1#t3", "rows": []any{1.0}, "x": 0.0, "y": 0.0},
		map[string]any{"card_id": "d2", "kind": "doc", "doc_id": "99", "unit": "s24", "where": "7. 증권", "quotes": []any{"115,000"}, "x": 0.0, "y": 400.0},
	}}
	src := f.source()
	base := src.Tool
	src.Tool = func(ctx context.Context, name string, args map[string]any) (map[string]any, error) {
		switch name {
		case "get_document_table":
			return map[string]any{"tableId": "dart:1#t3", "title": "[87회 회사채]", "unit": "백만원",
				"rows": []any{[]any{"채권명", "발행액"}, []any{"제87-1회", "115,000"}}}, nil
		case "get_document_unit":
			return map[string]any{"text": "발행 내역\n제87-1회 | 115,000 | 끝"}, nil
		case "get_document":
			return map[string]any{"kind": "dart", "title": "분기보고서", "summary": "모델 요약", "summaryNote": "자동"}, nil
		}
		return base(ctx, name, args)
	}
	m := newModel(src, false)
	m.reload("")
	m.sel = m.firstCard()
	var table, doc string
	for range m.rows {
		c := m.current()
		if c == nil {
			break
		}
		s := strings.Join(m.detailLines(80), "\n")
		if c.kind == "table" {
			table = s
		} else {
			doc = s
		}
		m.move(1)
	}
	if !strings.Contains(table, "원문 표  원문 표 · [87회 회사채]") || !strings.Contains(table, "115,000") || !strings.Contains(table, "단위: 백만원") {
		t.Fatalf("원문 표:\n%s", table)
	}
	i, j := strings.Index(doc, "▸ 115,000"), strings.Index(doc, "모델 요약")
	if !strings.Contains(doc, "근거 대목 · 7. 증권") || i < 0 || j < i {
		t.Fatalf("문서:\n%s", doc)
	}
}
