package canvas

import (
	"strings"
	"testing"
)

const docTableID = "dart:20261116002081#t341"

func evidenceData() map[string]any {
	return map[string]any{
		"/api/v1/filings/document-tables/" + docTableID: map[string]any{
			"tableId": docTableID, "title": "[87회 회사채]", "unit": "백만원", "origin": "code",
			"rows": [][]string{
				{"채권명", "발행일", "만기일", "발행액"},
				{"SK텔레콤주식회사 제87-1회 무보증사채", "2023.10.18", "2026.10.16", "115,000"},
				{"SK텔레콤주식회사 제87-2회 무보증사채", "2023.10.18", "2028.10.18", "100,000"},
			}},
		"/api/v1/documents/99/units/s24": map[string]any{"unitId": "s24", "title": "III. 재무에 관한 사항 > 7. 증권의 발행",
			"text": "[87회 회사채]\n채권명 | 발행일 | 만기일 | 발행액\nSK텔레콤주식회사 제87-1회 무보증사채 | 2023.10.18 | 2026.10.16 | 115,000\n당사는 사채관리계약을\n이행하였습니다."},
	}
}

// 원문 표는 내 컴퓨터 페이지에만 카드로 올리고, 고른 행이 원문 표에 있는지 확인한다.
func TestDocTableCard(t *testing.T) {
	e := setup(t)
	e.f.docData = evidenceData()
	// telescope 페이지에는 올리지 않는다(서버로 아무것도 보내지 않는다).
	if _, err := e.call("add_table_card", `{"canvas_id":7,"table_id":"`+docTableID+`","rows":[1]}`); err == nil || !strings.Contains(err.Error(), "telescope 페이지에는") {
		t.Fatalf("telescope 페이지: %v", err)
	}
	if len(e.f.posts) != 0 {
		t.Fatalf("서버로 보냈습니다: %v", e.f.posts)
	}
	e.run(t, "create_canvas", `{"name":"근거 시험","where":"local"}`)
	for _, bad := range []string{`"rows":[0]`, `"rows":[3]`, `"rows":[]`} {
		if _, err := e.call("add_table_card", `{"table_id":"`+docTableID+`",`+bad+`}`); err == nil {
			t.Errorf("받았습니다: %s", bad)
		}
	}
	out := e.run(t, "add_table_card", `{"table_id":"`+docTableID+`","rows":[1],"cols":[2]}`)
	card := out["card_id"].(string)
	if n, _ := out["note"].(string); !strings.Contains(n, "제87-1회") || !strings.Contains(n, "cols") {
		t.Fatalf("알림: %v", out["note"])
	}
	var got map[string]any
	for _, c := range e.run(t, "open_canvas", `{}`)["cards"].([]any) {
		if m := c.(map[string]any); m["card_id"] == card {
			got = m
		}
	}
	if got == nil || got["table_source"] != "원문 표" || got["table_id"] != docTableID || len(got["rows"].([]any)) != 1 || len(got["cols"].([]any)) != 0 {
		t.Fatalf("카드: %v", got)
	}
	// 행 강조는 원문 표 카드에도 된다.
	e.run(t, "mark_card", `{"card_id":"`+card+`","marks":[{"row":1,"note":"발행액"},{"text":"115,000"}]}`)
	// 원문 표 카드는 비교 카드로 묶지 않는다.
	if _, err := e.call("create_compare_card", `{"source_card_ids":["`+card+`"]}`); err == nil || !strings.Contains(err.Error(), "doc_cell") {
		t.Fatalf("비교 카드: %v", err)
	}
}

// 문서 카드에 근거 대목(단위와 원문 구절)을 담는다. 원문에 없는 구절과 telescope 페이지는 받지 않는다.
func TestDocumentCardFocus(t *testing.T) {
	e := setup(t)
	e.f.docData = evidenceData()
	if _, err := e.call("add_document_card", `{"canvas_id":7,"doc_id":"99","unit":"s24","quotes":["이행하였습니다"]}`); err == nil || !strings.Contains(err.Error(), "문서 번호만") {
		t.Fatalf("telescope 페이지: %v", err)
	}
	e.run(t, "create_canvas", `{"name":"근거 시험","where":"local"}`)
	if _, err := e.call("add_document_card", `{"doc_id":"99","unit":"s24","quotes":["117,000"]}`); err == nil || !strings.Contains(err.Error(), "원문에 없습니다") {
		t.Fatalf("없는 구절: %v", err)
	}
	if _, err := e.call("add_document_card", `{"doc_id":"99","quotes":["이행"]}`); err == nil {
		t.Fatal("단위 없는 구절을 받았습니다")
	}
	// 표의 한 줄(칸이 | 로 이어진 줄)과 줄이 바뀐 문장도 찾는다.
	out := e.run(t, "add_document_card", `{"doc_id":"99","unit":"99#s24","quotes":["SK텔레콤주식회사 제87-1회 무보증사채 | 2023.10.18 | 2026.10.16 | 115,000","사채관리계약을 이행하였습니다."]}`)
	card := out["card_id"].(string)
	var got map[string]any
	for _, c := range e.run(t, "open_canvas", `{}`)["cards"].([]any) {
		if m := c.(map[string]any); m["card_id"] == card {
			got = m
		}
	}
	if got == nil || got["unit"] != "s24" || got["where"] != "III. 재무에 관한 사항 > 7. 증권의 발행" || len(got["quotes"].([]any)) != 2 {
		t.Fatalf("카드: %v", got)
	}
	if len(e.f.posts) != 0 {
		t.Fatalf("내 컴퓨터 페이지의 카드가 서버로 갔습니다: %v", e.f.posts)
	}
}
