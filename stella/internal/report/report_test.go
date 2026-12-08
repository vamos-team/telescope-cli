package report

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"stella/internal/api"
)

func f(v float64) *float64 { return &v }

func pts(vs ...*float64) []map[string]any {
	var out []map[string]any
	for _, v := range vs {
		out = append(out, map[string]any{"value": v, "cites": []string{"[tbl-1#r1c1]"}, "publishedDate": "2026-03-10", "citesComplete": true})
	}
	return out
}

// server 는 그림과 표를 주는 가짜 telescope 다. 받은 그림 요청을 적어 둔다.
func server(t *testing.T) (*api.Client, *[]map[string]any) {
	var reqs []map[string]any
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		send := func(data any) { _ = json.NewEncoder(w).Encode(map[string]any{"data": data}) }
		switch {
		case r.Method == http.MethodPost && r.URL.Path == "/api/v1/dashboard/charts":
			var req map[string]any
			_ = json.NewDecoder(r.Body).Decode(&req)
			reqs = append(reqs, req)
			labels := []string{"2021", "2022", "2023", "2024", "2025"}
			base := map[string]any{"specVersion": 1, "kind": req["kind"], "subtitle": "연결 · 연간", "unit": "eok", "unitLabel": "억원", "labels": labels, "missingCount": 0}
			switch req["kind"] {
			case "perf_combo":
				base["chartType"], base["title"] = "combo", "가나통신 매출·영업이익 <추이>"
				base["series"] = []map[string]any{
					{"name": "매출", "format": "amount", "mark": "bar", "axis": "left", "points": pts(f(167486), f(173050), f(176085), f(179406), f(170992))},
					{"name": "영업이익", "format": "amount", "mark": "bar", "axis": "left", "points": pts(f(13872), f(16121), f(17532), f(18234), f(10732))},
					{"name": "영업이익률", "format": "percent", "mark": "line", "axis": "right", "points": pts(f(8.3), f(9.3), f(10.0), f(10.2), f(6.3))},
				}
			case "stab_ratios":
				base["chartType"], base["title"] = "lines", "가나통신 안정성"
				base["series"] = []map[string]any{
					{"name": "부채비율", "format": "percent", "mark": "line", "axis": "left", "points": pts(f(152.1), f(157.6), nil, f(149.8), f(151.2))},
					{"name": "유동비율", "format": "percent", "mark": "line", "axis": "left", "points": pts(f(91.3), f(90.1), f(94.4), f(88.2), f(86.0))},
				}
				base["referenceLines"] = []map[string]any{{"value": 100, "label": "100%", "axis": "left"}}
				base["missingCount"] = 1
			case "growth_rev_op":
				base["chartType"], base["title"] = "bars", "가나통신 성장률"
				base["series"] = []map[string]any{
					{"name": "매출 성장률", "format": "percent", "mark": "bar", "axis": "left", "points": pts(f(4.1), f(3.3), f(1.8), f(1.9), f(-4.7))},
					{"name": "영업이익 성장률", "format": "percent", "mark": "bar", "axis": "left", "points": pts(f(11.1), f(16.2), f(8.8), f(4.0), f(-41.1))},
				}
			case "peer_opm":
				base["chartType"], base["title"], base["labels"] = "hbars", "영업이익률 3사 순위", []string{"2025"}
				base["series"] = []map[string]any{
					{"name": "영업이익률", "company": "다라통신", "format": "percent", "mark": "bar", "axis": "left", "points": pts(f(8.9))},
					{"name": "영업이익률", "company": "가나통신", "format": "percent", "mark": "bar", "axis": "left", "highlight": true, "points": pts(f(6.3))},
					{"name": "영업이익률", "company": "마바통신", "format": "percent", "mark": "bar", "axis": "left", "points": pts(f(5.8))},
				}
			case "kpis":
				base["chartType"], base["title"] = "kpis", "가나통신 요약"
				base["series"] = []map[string]any{
					{"name": "매출", "format": "amount", "mark": "bar", "axis": "left", "points": pts(f(179406), f(170992))},
					{"name": "영업이익률", "format": "percent", "mark": "line", "axis": "left", "points": pts(f(10.2), f(6.3))},
					{"name": "CapEx", "format": "amount", "mark": "bar", "axis": "left", "points": pts(nil, nil)},
				}
				base["labels"] = []string{"2024", "2025"}
			case "bs_le":
				base["chartType"], base["title"], base["labels"], base["series"] = "bars", "빈 그림", []string{}, []any{}
			default:
				w.WriteHeader(400)
				_ = json.NewEncoder(w).Encode(map[string]any{"error": map[string]any{"code": "C001", "message": "잘못된 요청"}})
				return
			}
			send(base)
		case r.URL.Path == "/api/v1/filings/tables/tbl-1":
			d := 1
			send(map[string]any{"tableId": "tbl-1", "company": "가나통신", "title": "연결 손익계산서", "basis": "연결", "period": "2025", "unit": "백만원", "rceptDate": "2026-03-10",
				"cols": []string{"당기", "전기"}, "rows": []map[string]any{
					{"label": "영업수익", "values": []any{17099200.5, 17940600}},
					{"label": "영업비용 & 기타", "depth": d, "values": []any{16025985, nil}},
					{"label": "영업이익", "values": []any{1073215, 1823400}},
				}})
		case r.URL.EscapedPath() == "/api/v1/filings/document-tables/ir:x%23t9":
			send(map[string]any{"tableId": "ir:x#t9", "title": "가입자수", "unit": "천명", "origin": "vlm",
				"rows": [][]string{{"구분", "1Q25", "2Q25"}, {"MNO 가입자", "31,885", "31,006"}, {"순증", "98", "(879)"}}})
		default:
			w.WriteHeader(404)
			_ = json.NewEncoder(w).Encode(map[string]any{"error": map[string]any{"code": "C002", "message": "없음"}})
		}
	}))
	t.Cleanup(srv.Close)
	return api.New(srv.URL, func() (string, error) { return "test-token", nil }), &reqs
}

func run(t *testing.T, o Options, c *api.Client, args any) (map[string]any, error) {
	t.Helper()
	b, _ := json.Marshal(args)
	if o.Now == nil {
		o.Now = func() time.Time { return time.Date(2026, 1, 2, 0, 0, 0, 0, time.UTC) }
	}
	res, err := Tools(c, o)[0].Run(context.Background(), b)
	if err != nil {
		return nil, err
	}
	return res.(map[string]any), nil
}

func TestWriteReport(t *testing.T) {
	c, reqs := server(t)
	dir := t.TempDir()
	if d := os.Getenv("STELLA_SAMPLE_DIR"); d != "" {
		dir = d // 눈으로 볼 견본을 남길 때만 쓴다
	}
	opened := ""
	o := Options{Dir: dir, Page: func() string { return "통신 3사" }, Open: func(p string) error { opened = p; return nil }}
	blocks := []map[string]any{
		{"type": "text", "text": "첫 문단입니다.\n이어지는 줄입니다.\n\n- 목록 하나\n- **굵게** <script>alert(1)</script>"},
		{"type": "chart", "kind": "kpis", "company": "skt"},
		{"type": "chart", "kind": "perf_combo", "company": "SKT", "period": "q", "unit": "tril", "caption": "2025년에 이익률이 꺾였습니다."},
		{"type": "chart", "kind": "stab_ratios", "company": "KT", "period": "q", "basis": "separate"},
		{"type": "chart", "kind": "growth_rev_op", "company": "LGU+"},
		{"type": "chart", "kind": "peer_opm"},
		{"type": "table", "tableId": "tbl-1", "rows": []int{0, 2}, "caption": "손익계산서 요약입니다."},
		{"type": "table", "tableId": "ir:x#t9", "title": "분기별 가입자"},
		{"type": "note", "text": "확인하지 못한 것\n- 하나"},
	}
	res, err := run(t, o, c, map[string]any{"title": "가나통신 수익성: 2025년 급락", "lead": "이익률이 떨어졌습니다.", "usesInternal": true,
		"sections": []map[string]any{{"title": "실적", "blocks": blocks}}})
	if err != nil {
		t.Fatal(err)
	}
	path := res["path"].(string)
	if opened != path || res["opened"] != true || res["charts"] != 5 || res["tables"] != 2 {
		t.Errorf("결과 = %v, 띄운 파일 = %q", res, opened)
	}
	if filepath.Dir(path) != dir || !strings.HasPrefix(filepath.Base(path), "2026-01-02 가나통신 수익성 2025년 급락") {
		t.Errorf("저장 위치 = %s", path)
	}
	b, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	h := string(b)
	for _, want := range []string{
		"사내 자료 포함", "telescope 페이지 「통신 3사」", "<li>굵게 &lt;script&gt;alert(1)&lt;/script&gt;</li>",
		"<p>첫 문단입니다. 이어지는 줄입니다.</p>",
		"가나통신 매출·영업이익 &lt;추이&gt;", `<svg class="chart"`, "매출(억원)", "영업이익률(%)", "170,992", "6.3%",
		"전기 대비 -4.7%", "전기 대비 -3.9%p", "값이 없는 칸 1개", "근거 공시 표 1개", "가장 늦은 공시 접수일 2026-03-10",
		"1  다라통신", "17,099,200.50", "전체 3행 가운데 2행만", "단위 백만원", "(879)", "그림을 모델이 읽은 표", "<h3>분기별 가입자</h3>", "<h3>가나통신 연결 손익계산서</h3>",
		`<div class="note">`,
	} {
		if !strings.Contains(h, want) {
			t.Errorf("보고서에 %q 가 없음", want)
		}
	}
	for _, bad := range []string{"<script>alert", "영업비용 &amp; 기타", "http://", "https://", "<link", "src="} {
		if bad == "http://" {
			h = strings.ReplaceAll(h, `xmlns="http://www.w3.org/2000/svg"`, "")
		}
		if strings.Contains(h, bad) {
			t.Errorf("보고서에 %q 가 있음", bad)
		}
	}
	// 연간으로만 계산되는 그림은 분기를 달라고 해도 연간으로 받는다.
	r := *reqs
	if r[0]["company"] != "SKT" || r[1]["period"] != "q" || r[1]["unit"] != "tril" || r[2]["period"] != nil || r[2]["basis"] != "separate" || r[4]["company"] != nil {
		t.Errorf("그림 요청 = %v", r)
	}
	// 같은 제목으로 다시 만들면 덮어쓰지 않는다.
	res2, err := run(t, o, c, map[string]any{"title": "가나통신 수익성: 2025년 급락", "sections": []map[string]any{{"title": "a", "blocks": blocks[:1]}}})
	if err != nil || res2["path"] == path {
		t.Errorf("둘째 파일 = %v, %v", res2, err)
	}
}

func TestWriteReportStopsOnProblems(t *testing.T) {
	c, _ := server(t)
	dir := t.TempDir()
	_, err := run(t, Options{Dir: dir}, c, map[string]any{"title": "점검", "sections": []map[string]any{{"title": "a", "blocks": []map[string]any{
		{"type": "chart", "kind": "perf_combo", "company": "SKB"},
		{"type": "chart", "kind": "pie", "company": "SKT"},
		{"type": "chart", "kind": "bs_le", "company": "SKT"},
		{"type": "chart", "kind": "cf_act", "company": "SKT"},
		{"type": "table", "tableId": "없는표"},
		{"type": "table", "tableId": "tbl-1", "rows": []int{9}},
		{"type": "image"},
	}}}})
	if err == nil {
		t.Fatal("문제가 있는데 만듦")
	}
	for _, want := range []string{"1장 1번째 블록", "SKT, KT, LGU+ 만", "없는 그림 종류", "그릴 값이 없습니다", "받지 않았습니다", "찾지 못했습니다", "없는 행", "type 은"} {
		if !strings.Contains(err.Error(), want) {
			t.Errorf("오류에 %q 가 없음: %v", want, err)
		}
	}
	if list, _ := os.ReadDir(dir); len(list) != 0 {
		t.Errorf("파일이 남음: %v", list)
	}
	for _, in := range []map[string]any{{"sections": []any{}}, {"title": "제목"}} {
		if _, err := run(t, Options{Dir: dir}, c, in); err == nil {
			t.Errorf("모자란 입력을 받음: %v", in)
		}
	}
}

func TestNotOpened(t *testing.T) {
	c, _ := server(t)
	res, err := run(t, Options{Dir: t.TempDir()}, c, map[string]any{"title": "점검", "sections": []map[string]any{{"title": "a", "blocks": []map[string]any{{"type": "text", "text": "글"}}}}})
	if err != nil || res["opened"] != false || !strings.Contains(res["note"].(string), "열어 달라고") {
		t.Errorf("결과 = %v, %v", res, err)
	}
}

func TestNumbers(t *testing.T) {
	for _, c := range []struct {
		v      float64
		format string
		want   string
	}{{1234567, "amount", "1,234,567"}, {-1234.4, "amount", "-1,234"}, {12.34, "amount", "12.3"}, {-0.04, "percent", "0.0%"}, {150, "percent", "150.0%"}, {999, "amount", "999"}} {
		if got := num(c.v, c.format); got != c.want {
			t.Errorf("num(%v) = %q, 원하는 값 %q", c.v, got, c.want)
		}
	}
	tk := ticks(0, 179406)
	if tk[0] != 0 || tk[len(tk)-1] < 179406 || len(tk) > 7 {
		t.Errorf("눈금 = %v", tk)
	}
	if tk := ticks(5, 5); len(tk) < 2 {
		t.Errorf("값이 하나일 때 눈금 = %v", tk)
	}
}
