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
		case r.URL.Path == "/api/v1/companies": // 회사 목록(telescope 가 정한 순서)
			send([]map[string]any{{"shortName": "SKT", "name": "SK텔레콤", "listed": true}, {"shortName": "KT", "name": "케이티", "listed": true},
				{"shortName": "LGU+", "name": "LG유플러스", "listed": true}, {"shortName": "SKB", "name": "SK브로드밴드", "listed": false}})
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
					{"label": "기본주당이익", "values": []any{0.001745, 0.006285}},
				}})
		case r.URL.Path == "/api/v1/documents/7/units/p11":
			pg := 11
			send(map[string]any{"unitId": "p11", "page": pg, "text": "[VLM 판독, 확인 필요] 사이버 침해 사고 재무 영향\n[원문 표 ir:x#vp11-1] 표 자리\n[VLM 판독, 확인 필요] 연결 매출 17.8조 → 17.0조 <하향>\n" + strings.Repeat("가", 900) + "\n고객 감사 패키지 5,000억 원"})
		case r.URL.Path == "/api/v1/analyst-views/21":
			send(map[string]any{"id": 21, "status": "SUCCEEDED", "asOfDate": "2026-03-31", "company": "SKT", "result": map[string]any{
				"company":         "SKT",
				"opinion":         map[string]any{"label": "BUY", "probs": map[string]any{"BUY": 0.82, "HOLD": 0.17, "SELL": 0.01}},
				"targetDirection": map[string]any{"label": "KEEP", "probs": map[string]any{"UP": 0.21, "KEEP": 0.74, "DOWN": 0.05}},
				"currentPrice":    map[string]any{"value": 52300, "unit": "원", "date": "2026-03-31"},
				"agenda":          []any{map[string]any{"keyword": "감가상각비"}},
				"summary":         map[string]any{"title": "B2B 성장 <주목>", "body": "비용이 관건입니다 [doc:41]."},
				"meta":            map[string]any{"missingInputs": []any{"직전 리포트"}, "model": map[string]any{"name": "skala3-telescope/Jupeter-v1.1"}},
			}})
		case r.URL.Path == "/api/v1/analyst-insights":
			send(map[string]any{"company": r.URL.Query().Get("company"), "year": 2025, "status": "NONE", "asOfDate": "2025-12-31"})
		case r.URL.Path == "/api/v1/documents/7":
			send(map[string]any{"id": 7, "company": "가나통신", "title": "2025년 2분기 실적발표"})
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
	o := Options{Dir: dir, Open: func(p string) error { opened = p; return nil }, Page: func(context.Context) (*Page, error) {
		return &Page{Name: "통신 3사", Cards: []Source{{Kind: "table", TableID: "tbl-1"}, {Kind: "doc", DocID: "7"}, {Kind: "doc", DocID: "8"}, {Kind: "memo", Text: "3분기가 가장 나빴다 <b>"}, {Kind: "analyst_view", Text: "AI 의견 제목"}, {Kind: "summary", Text: "AI 정리 제목"}}}, nil
	}}
	blocks := []map[string]any{
		{"type": "text", "text": "첫 문단입니다.\n이어지는 줄입니다.\n\n- 목록 하나 ==핵심 구절== [[손익]]\n- **굵게** <script>alert(1)</script> 짝 없는 **기호 [[가이던스]]"},
		{"type": "chart", "kind": "kpis", "company": "skt"},
		{"type": "chart", "kind": "perf_combo", "company": "SKT", "period": "q", "unit": "tril", "caption": "2025년에 이익률이 꺾였습니다."},
		{"type": "chart", "kind": "stab_ratios", "company": "KT", "period": "q", "basis": "separate"},
		{"type": "chart", "kind": "growth_rev_op", "company": "LGU+"},
		{"type": "chart", "kind": "peer_opm"},
		{"type": "table", "id": "손익", "tableId": "tbl-1", "rows": []int{0, 3}, "cols": []int{0}, "marks": []map[string]any{{"row": 2, "col": 0}}, "caption": "손익계산서 요약입니다."},
		{"type": "table", "tableId": "tbl-1", "unit": "raw"},
		{"type": "quote", "id": "가이던스", "documentId": 7, "unitId": "ir:x#p11", "highlights": []string{"17.8조 → 17.0조 <하향>", "고객 감사 패키지 5,000억 원"}, "caption": "가이던스를 낮췄습니다."},
		{"type": "table", "tableId": "ir:x#t9", "title": "분기별 가입자"},
		{"type": "note", "text": "확인하지 못한 것\n- 하나"},
	}
	res, err := run(t, o, c, map[string]any{"title": "가나통신 수익성: 2025년 급락", "lead": "이익률이 떨어졌습니다.", "usesInternal": true,
		"sections": []map[string]any{{"title": "실적", "blocks": blocks}}})
	if err != nil {
		t.Fatal(err)
	}
	path := res["path"].(string)
	if opened != path || res["opened"] != true || res["charts"] != 5 || res["tables"] != 3 || res["quotes"] != 1 {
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
		"사내 자료 포함", "telescope 페이지 「통신 3사」", `<li><strong>굵게</strong> &lt;script&gt;alert(1)&lt;/script&gt; 짝 없는 기호 <a class="ref" href="#ev-8">근거 8</a></li>`,
		`<li>목록 하나 <mark>핵심 구절</mark> <a class="ref" href="#ev-6">근거 6</a></li>`,
		// 표: 억원으로 바꾸고, 근거로 표시한 행은 고르지 않았어도 넣고, 금액이 작은 행은 원문 단위 그대로 둔다.
		`<tr class="hl"><td class="lab" style="padding-left:14px">영업이익</td><td class="n hlc">10,732</td></tr>`,
		"단위 억원(원문의 백만원 단위를 바꿔 반올림), 단위를 따로 적은 행은 원문 그대로", "기본주당이익 (백만원)", "전체 4행 가운데 3행만",
		`<figure id="ev-6">`, `<span class="onpage">페이지 카드</span>`, "단위 백만원 · 접수일",
		// 인용: 원문에서 가져오고 구절을 칠한다. 판독 표시는 뗀다.
		"<mark>17.8조 → 17.0조 &lt;하향&gt;</mark>", "<mark>고객 감사 패키지 5,000억 원</mark>", "telescope 문서 7 · 11쪽", "그림을 모델이 읽은 글이라",
		"참고한 페이지 「통신 3사」", `<li class="used"><span class="kind">문서</span>가나통신 2025년 2분기 실적발표<span class="onpage">보고서에 실림</span>`,
		`<li class="used"><span class="kind">표</span>가나통신 연결 손익계산서<span`, "이 보고서에 싣지 않은 카드: 문서 1장, 웹 AI 카드 2장",
		"3분기가 가장 나빴다 &lt;b&gt;",
		"<p>첫 문단입니다. 이어지는 줄입니다.</p>",
		"가나통신 매출·영업이익 &lt;추이&gt;", `<svg class="chart"`, "매출(억원)", "영업이익률(%)", "170,992", "6.3%",
		"전년 대비 -4.7%", "전년 대비 -3.9%p", "값이 없는 칸 1개", "근거 공시 표 1개", "가장 늦은 공시 접수일 2026-03-10",
		"1  다라통신", "17,099,200.50", "(879)", "그림을 모델이 읽은 표", "분기별 가입자</span></h3>", "가나통신 연결 손익계산서<span",
		`<div class="note">`,
	} {
		if !strings.Contains(h, want) {
			t.Errorf("보고서에 %q 가 없음", want)
		}
	}
	for _, bad := range []string{"AI 의견 제목", "AI 정리 제목", "<script>alert", "VLM 판독", "원문 표 ir:x#vp11", strings.Repeat("가", 400), "http://", "https://", "<link", "src="} {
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
	res2, err := run(t, o, c, map[string]any{"title": "가나통신 수익성: 2025년 급락", "sections": []map[string]any{{"title": "a", "blocks": blocks[1:2]}}})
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
		{"type": "table", "tableId": "tbl-1", "marks": []map[string]any{{"row": 0, "col": 5}}},
		{"type": "quote", "documentId": 7, "unitId": "p11", "highlights": []string{"원문에 없는 말"}},
		{"type": "text", "text": "없는 근거 [[없음]]"},
		{"type": "image"},
	}}}})
	if err == nil {
		t.Fatal("문제가 있는데 만듦")
	}
	for _, want := range []string{"1장 1번째 블록", "상장사가 아니", "없는 그림 종류", "그릴 값이 없습니다", "받지 않았습니다", "찾지 못했습니다", "없는 행", "없는 열", "원문에 없습니다", "[[없음]] 라는 id", "type 은"} {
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

// 내 컴퓨터 페이지를 바탕으로 쓰면 에이전트가 표시하지 않아도 "사내 자료 포함"이 붙고, 사내 자료 카드가 끝에 실린다.
func TestReportFromLocalPage(t *testing.T) {
	c, _ := server(t)
	o := Options{Dir: t.TempDir(), Page: func(context.Context) (*Page, error) {
		return &Page{Name: "사내 검토", Local: true, Cards: []Source{{Kind: "file", Path: "재무/계획.xlsx (2~4줄)"}, {Kind: "memo", Text: "마케팅비 7,830억"}}}, nil
	}}
	res, err := run(t, o, c, map[string]any{"title": "검토", "lead": "요약입니다.",
		"sections": []map[string]any{{"title": "a", "blocks": []map[string]any{{"type": "text", "text": "본문"}}}}})
	if err != nil {
		t.Fatal(err)
	}
	b, err := os.ReadFile(res["path"].(string))
	if err != nil {
		t.Fatal(err)
	}
	h := string(b)
	for _, want := range []string{"사내 자료 포함", "내 컴퓨터 페이지 「사내 검토」 기준", "내 컴퓨터 페이지의 카드와 메모",
		`<span class="kind">사내 자료</span>재무/계획.xlsx (2~4줄)`, "마케팅비 7,830억"} {
		if !strings.Contains(h, want) {
			t.Errorf("보고서에 %q 가 없음", want)
		}
	}
}

func TestReportAnalystBox(t *testing.T) {
	c, _ := server(t)
	dir := t.TempDir()
	o := Options{Dir: dir, Open: func(string) error { return nil }}
	out, err := run(t, o, c, map[string]any{"title": "의견", "sections": []map[string]any{{"title": "참고", "blocks": []map[string]any{
		{"type": "text", "text": "모델 기반 참고 의견입니다."},
		{"type": "analyst", "analystViewId": 21, "caption": "참고로만 봅니다."},
		{"type": "table", "tableId": "tbl-1"},
	}}}})
	if err != nil {
		t.Fatal(err)
	}
	b, _ := os.ReadFile(out["path"].(string))
	html := string(b)
	for _, want := range []string{"모델 기반 애널리스트 의견", "투자의견 <b>매수</b>", "82%", "목표가 방향 <b>유지</b>", "52,300원 (2026-03-31 종가)",
		"감가상각비", "웹 AI가 풀어 쓴 글", "B2B 성장 &lt;주목&gt;", "실제 애널리스트 리포트가 아닙니다", "고른 자료 기준 모델 추정이며 투자 권유가 아닙니다", "입력에 없던 것: 직전 리포트", "Jupeter-v1.1", "근거 1"} {
		if !strings.Contains(html, want) {
			t.Errorf("보고서에 %q 가 없습니다", want)
		}
	}
	if strings.Contains(html, "[doc:41]") || strings.Contains(html, "근거 2") {
		t.Error("애널리스트 상자에 근거 표시나 근거 번호가 붙었습니다")
	}

	for _, tc := range []struct {
		block map[string]any
		want  string
	}{
		{map[string]any{"type": "analyst", "company": "KT", "year": 2025}, "아직 결과가 없습니다(NONE)"},
		{map[string]any{"type": "analyst", "analystViewId": 21, "id": "의견"}, "id 를 빼 주세요"},
		{map[string]any{"type": "analyst"}, "analystViewId"},
	} {
		_, err := run(t, o, c, map[string]any{"title": "x", "sections": []map[string]any{{"title": "x", "blocks": []map[string]any{tc.block}}}})
		if err == nil || !strings.Contains(err.Error(), tc.want) {
			t.Errorf("%v: %v", tc.block, err)
		}
	}
}

func TestSectionTitleDropsNumber(t *testing.T) {
	cases := map[string]string{
		"3. 4분기를 움직일 AIDC 요인": "4분기를 움직일 AIDC 요인",
		"1) 결론":               "결론",
		"(2) 비용":              "비용",
		"Ⅲ. 전망":               "전망",
		"II. 위험":              "위험",
		"제2장 손익":              "손익",
		"4 - 남은 과제":           "남은 과제",
		"2025년 손익":            "2025년 손익",
		"3.5% 성장의 뜻":          "3.5% 성장의 뜻",
		"5G 가입자":              "5G 가입자",
		"Q3 실적":               "Q3 실적",
		"I.":                  "I.",
		"  매출  ":              "매출",
	}
	for in, want := range cases {
		if got := sectionTitle(in); got != want {
			t.Errorf("sectionTitle(%q) = %q, want %q", in, got, want)
		}
	}
}
