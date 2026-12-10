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

// send_canvas_events 로는 원문 표 카드와 근거 대목을 올리지 않는다(행과 구절을 확인하는 전용 도구를 거치게 한다).
func TestSendRawKeepsEvidenceChecks(t *testing.T) {
	e := setup(t)
	e.f.docData = evidenceData()
	if _, err := e.call("send_canvas_events", `{"canvas_id":7,"events":[{"type":"add_card","tableId":"`+docTableID+`","rows":[1],"cols":[]}]}`); err == nil || !strings.Contains(err.Error(), "telescope 페이지에는") {
		t.Fatalf("telescope 페이지의 원문 표: %v", err)
	}
	if len(e.f.posts) != 0 {
		t.Fatalf("서버로 보냈습니다: %v", e.f.posts)
	}
	e.run(t, "create_canvas", `{"name":"근거 시험","where":"local"}`)
	for _, bad := range []string{
		`{"type":"add_card","tableId":"` + docTableID + `","rows":[0,999],"cols":[]}`,
		`{"type":"add_doc","docId":"99","unit":"s24","where":"1쪽","quotes":["원문에 없는 지어낸 구절"]}`,
		`{"type":"add_doc","docId":"99","where":"1쪽"}`,
	} {
		if _, err := e.call("send_canvas_events", `{"events":[`+bad+`]}`); err == nil {
			t.Errorf("받았습니다: %s", bad)
		}
	}
	card := e.run(t, "add_table_card", `{"table_id":"`+docTableID+`","rows":[1]}`)["card_id"].(string)
	if _, err := e.call("send_canvas_events", `{"events":[{"type":"add_rows","cardId":"`+card+`","rows":[0]}]}`); err == nil {
		t.Error("원문 표 카드에 이벤트로 행을 더했습니다")
	}
	for _, c := range e.run(t, "open_canvas", `{}`)["cards"].([]any) {
		if m := c.(map[string]any); m["card_id"] == card && len(m["rows"].([]any)) != 1 {
			t.Fatalf("행이 바뀌었습니다: %v", m["rows"])
		}
	}
	// 문서 번호만 담은 문서 카드와 메모는 그대로 보낼 수 있다
	e.run(t, "send_canvas_events", `{"events":[{"type":"add_doc","docId":"99"},{"type":"add_memo","text":"메모"}]}`)
}

// 원문 표 카드는 화면이 읽는 행(앞의 200행) 안에서만 고르고, 알림은 합쳐진 이름 열을 이어 행을 가른다.
func TestDocTableCardLimitsAndLabels(t *testing.T) {
	e := setup(t)
	rows := [][]string{{"잔여만기", "잔여만기", "1년 이하"}, {"미상환 잔액", "공모", "1,173,360"}, {"미상환 잔액", "합계", "1,173,360"}}
	for len(rows) < DocTableShown+5 {
		rows = append(rows, []string{"기타", "", "1"})
	}
	e.f.docData = map[string]any{"/api/v1/filings/document-tables/" + docTableID: map[string]any{
		"tableId": docTableID, "title": "미상환 잔액", "unit": "백만원", "origin": "code", "rows": rows}}
	e.run(t, "create_canvas", `{"name":"근거 시험","where":"local"}`)
	if _, err := e.call("add_table_card", `{"table_id":"`+docTableID+`","rows":[201]}`); err == nil || !strings.Contains(err.Error(), "200행") {
		t.Fatalf("화면에 보이지 않는 행: %v", err)
	}
	out := e.run(t, "add_table_card", `{"table_id":"`+docTableID+`","rows":[1,2]}`)
	if n, _ := out["note"].(string); !strings.Contains(n, "미상환 잔액 · 공모") || !strings.Contains(n, "미상환 잔액 · 합계") {
		t.Fatalf("알림: %v", out["note"])
	}
}
