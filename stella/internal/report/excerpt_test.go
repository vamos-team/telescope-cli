package report

import (
	"strings"
	"testing"
)

func TestExcerpt(t *testing.T) {
	long := strings.Repeat("가", 800) + "당사는 사채관리계약을\n이행하였습니다." + strings.Repeat("나", 800)
	ps, missing := Excerpt(long, []string{"사채관리계약을 이행하였습니다.", "없는 말"})
	var marked, all strings.Builder
	for _, p := range ps {
		all.WriteString(p.Text)
		if p.Mark {
			marked.WriteString(p.Text)
		}
	}
	if marked.String() != "사채관리계약을\n이행하였습니다." || len(missing) != 1 || missing[0] != "없는 말" {
		t.Fatalf("칠한 곳 %q, 못 찾음 %v", marked.String(), missing)
	}
	if !strings.HasPrefix(all.String(), "… ") || !strings.HasSuffix(all.String(), " …") || len([]rune(all.String())) > 2*quoteAround+60 {
		t.Fatalf("발췌 %q", all.String())
	}
	if ps, _ := Excerpt("짧은 글", nil); len(ps) != 1 || ps[0].Text != "짧은 글" {
		t.Fatalf("짧은 글 %v", ps)
	}
}

func TestDocTable(t *testing.T) {
	got := DocTable(map[string]any{"tableId": "x#t1", "title": "[표]", "unit": "백만원",
		"rows": []any{[]any{"이름", "값"}, []any{"가", "1,000"}, []any{"나"}}})
	rows := got["rows"].([]any)
	if got["title"] != "원문 표 · [표]" || len(got["cols"].([]any)) != 1 || len(rows) != 2 {
		t.Fatalf("%v", got)
	}
	if r := rows[1].(map[string]any); r["r"] != 2.0 || r["label"] != "나" || len(r["values"].([]any)) != 1 {
		t.Fatalf("짧은 행을 채우지 않았습니다: %v", r)
	}
}
