package analyst

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"stella/internal/api"
)

func TestInsightAndTool(t *testing.T) {
	var q string
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/api/v1/companies" {
			_ = json.NewEncoder(w).Encode(map[string]any{"data": []map[string]any{
				{"shortName": "SKT", "name": "SK텔레콤", "listed": true}, {"shortName": "KT", "name": "케이티", "listed": true}}})
			return
		}
		q = r.URL.RawQuery
		data := map[string]any{"company": "KT", "year": 2025, "status": "READY", "analystInsightId": 3, "jobId": 11, "asOfDate": "2025-12-31",
			"result": map[string]any{"company": "KT", "year": 2025,
				"opinion":         map[string]any{"label": "HOLD", "probs": map[string]any{"BUY": 0.3, "HOLD": 0.6}},
				"targetDirection": map[string]any{"label": "SIDEWAYS"}, // 정해진 라벨이 아니면 버린다
				"summary":         map[string]any{"body": "\n수익성이 낮아졌습니다 [20250314000111:D320000#r5c0]. 배당은 유지됩니다."}}}
		_ = json.NewEncoder(w).Encode(map[string]any{"data": data})
	}))
	defer srv.Close()
	c := api.New(srv.URL, func() (string, error) { return "tok", nil })
	out, err := Tools(c)[0].Run(context.Background(), json.RawMessage(`{"company":"kt","year":2025}`))
	if err != nil {
		t.Fatal(err)
	}
	m := out.(map[string]any)
	if q != "company=KT&year=2025" && q != "year=2025&company=KT" {
		t.Errorf("조회 %q", q)
	}
	op := m["opinion"].(map[string]any)
	if op["label"] != "중립" || op["probs"].(map[string]any)["매도"] != nil || m["target_direction"] != nil || m["insight_id"] != int64(3) {
		t.Errorf("결과 %v", m)
	}
	v, _ := Insight(context.Background(), c, "KT", 2025)
	if got := v.CardText(); got != "수익성이 낮아졌습니다." {
		t.Errorf("카드 글 %q", got)
	}
	if s := v.Summary(); s != "투자의견 중립(매수 30%, 중립 60%, 매도 알 수 없음)" {
		t.Errorf("요약 %q", s)
	}
	if _, err := Tools(c)[0].Run(context.Background(), json.RawMessage(`{"company":"삼성","year":2025}`)); err == nil {
		t.Error("모르는 회사를 받았습니다")
	}
}

func TestNotReadyNotes(t *testing.T) {
	for _, st := range []string{"NONE", "PENDING", "FAILED"} {
		m := (&View{Annual: true, Status: st, Company: "SKT", Year: 2024}).Tool()
		if m["note"] == "" || m["opinion"] != nil {
			t.Errorf("%s: %v", st, m)
		}
	}
	if (&View{}).CardText() != "애널리스트 Agent" {
		t.Error("빈 결과의 카드 글")
	}
}

func TestWaitStopsAtDeadline(t *testing.T) {
	var n atomic.Int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		n.Add(1)
		_ = json.NewEncoder(w).Encode(map[string]any{"data": map[string]any{"status": "RUNNING"}})
	}))
	defer srv.Close()
	c := api.New(srv.URL, func() (string, error) { return "tok", nil })
	ctx, cancel := context.WithTimeout(context.Background(), 40*time.Millisecond)
	defer cancel()
	st, _, err := Wait(ctx, c, 31, 5*time.Millisecond)
	if err != nil || st != "RUNNING" || n.Load() < 2 {
		t.Errorf("상태 %q, 오류 %v, 조회 %d번", st, err, n.Load())
	}
	if !strings.Contains(Note, "참고") {
		t.Error("안내")
	}
}
