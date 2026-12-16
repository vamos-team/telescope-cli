package telescope

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"regexp"
	"strings"
	"sync"
	"testing"

	"stella/internal/api"
	"stella/internal/picked"
	"stella/internal/tool"
)

// fake 는 경로마다 정해 둔 응답을 주는 가짜 서버다. 받은 요청을 적어 둔다.
type fake struct {
	t      *testing.T
	routes map[string]func(w http.ResponseWriter, r *http.Request)
	url    string
	seen   []*http.Request
	paths  []string // EscapedPath
	mu     sync.Mutex
}

func newFake(t *testing.T) (*fake, []tool.Tool) {
	f := &fake{t: t, routes: map[string]func(http.ResponseWriter, *http.Request){}}
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/api/v1/companies" && f.routes[r.URL.Path] == nil { // 회사 목록(따로 정하지 않으면 통신 3사와 비상장 SKB)
			ok(w, testCompanies)
			return
		}
		f.mu.Lock() // find_in_document 는 여러 단위를 동시에 읽는다
		f.seen = append(f.seen, r)
		f.paths = append(f.paths, r.URL.EscapedPath())
		f.mu.Unlock()
		if r.Method != http.MethodGet && !(r.Method == http.MethodPost && r.URL.Path == "/api/v1/news/live/pins") {
			t.Errorf("GET 이 아닌 요청: %s %s", r.Method, r.URL.Path)
		}
		if !strings.HasPrefix(r.URL.Path, "/api/v1/") {
			t.Errorf("공개 API 밖의 경로: %s", r.URL.Path)
		}
		if got := r.Header.Get("Authorization"); got != "Bearer test-token" {
			t.Errorf("인증 헤더 = %q", got)
		}
		h, ok := f.routes[r.URL.Path]
		if !ok {
			fail(w, 404, "C002", "요청한 리소스를 찾을 수 없습니다.", nil)
			return
		}
		h(w, r)
	}))
	t.Cleanup(srv.Close)
	dir := t.TempDir()
	oldPicked := picked.Dir
	picked.Dir = func() (string, error) { return dir, nil }
	t.Cleanup(func() { picked.Dir = oldPicked })
	f.url = srv.URL
	c := api.New(srv.URL, func() (string, error) { return "test-token", nil })
	return f, Tools(c)
}

func ok(w http.ResponseWriter, data any) {
	w.Header().Set("Content-Type", "application/json")
	_ = json.NewEncoder(w).Encode(map[string]any{"data": data})
}

func fail(w http.ResponseWriter, status int, code, msg string, data any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(map[string]any{"data": data, "error": map[string]any{"code": code, "message": msg}})
}

func (f *fake) data(path string, data any) {
	f.routes[path] = func(w http.ResponseWriter, r *http.Request) { ok(w, data) }
}

// call 은 도구를 부르고 결과를 JSON 을 거쳐 map 으로 돌려준다.
func call(t *testing.T, tools []tool.Tool, name, args string) (map[string]any, error) {
	t.Helper()
	for _, tl := range tools {
		if tl.Name != name {
			continue
		}
		res, err := tl.Run(context.Background(), json.RawMessage(args))
		if err != nil {
			return nil, err
		}
		b, err := json.Marshal(res)
		if err != nil {
			t.Fatalf("결과를 JSON 으로 바꾸지 못함: %v", err)
		}
		var m map[string]any
		if err := json.Unmarshal(b, &m); err != nil {
			t.Fatalf("결과가 객체가 아님: %s", b)
		}
		return m, nil
	}
	t.Fatalf("도구 없음: %s", name)
	return nil, nil
}

func TestToolsShape(t *testing.T) {
	_, tools := newFake(t)
	want := []string{"search_filing_tables", "get_filing_table", "list_filing_tables", "get_document_table",
		"list_documents", "search_live_news", "pick_live_news", "get_document", "list_document_units", "get_document_unit", "search_documents", "find_in_document", "list_coverage", "list_metric_keys", "get_dashboard"}
	if len(tools) != len(want) {
		t.Fatalf("도구 수 = %d", len(tools))
	}
	name := regexp.MustCompile(`^[a-z_]+$`)
	for i, tl := range tools {
		if tl.Name != want[i] || !name.MatchString(tl.Name) {
			t.Errorf("이름 %d = %q", i, tl.Name)
		}
		if tl.Description == "" || tl.Run == nil || tl.Schema["type"] != "object" {
			t.Errorf("%s: 설명·실행·스키마가 비었음", tl.Name)
		}
		if _, err := json.Marshal(tl.Schema); err != nil {
			t.Errorf("%s: 스키마를 JSON 으로 못 바꿈: %v", tl.Name, err)
		}
		props := tl.Schema["properties"].(map[string]any)
		for _, r := range tl.Schema["required"].([]string) {
			if _, ok := props[r]; !ok {
				t.Errorf("%s: 필수 인자 %s 가 속성에 없음", tl.Name, r)
			}
		}
	}
}

func TestSearchFilingTables(t *testing.T) {
	f, tools := newFake(t)
	var items []map[string]any
	for i := 0; i < 12; i++ {
		items = append(items, map[string]any{
			"tableId": fmt.Sprintf("20260101000001:D%06d", i), "company": "가나통신", "title": "연결 손익계산서",
			"basis": "연결", "period": "2025", "unit": "원", "score": 0.91,
			"hits": []map[string]any{{"r": 3, "label": "영업이익", "grp": "손익", "why": "계정 이름"}},
		})
	}
	f.data("/api/v1/filings/search", items)

	res, err := call(t, tools, "search_filing_tables", `{"q":"  영업이익 "}`)
	if err != nil {
		t.Fatal(err)
	}
	if got := f.seen[0].URL.Query().Get("q"); got != "영업이익" {
		t.Errorf("q = %q", got)
	}
	tables := res["tables"].([]any)
	if len(tables) != defSearch || res["total"].(float64) != 12 || res["truncated"] != true || res["note"] == nil {
		t.Errorf("잘림 표시가 틀림: %d %v %v", len(tables), res["total"], res["truncated"])
	}
	first := tables[0].(map[string]any)
	if first["tableId"] != "20260101000001:D000000" || first["company"] != "가나통신" {
		t.Errorf("첫 표 = %v", first)
	}
	h := first["hits"].([]any)[0].(map[string]any)
	if h["r"].(float64) != 3 || h["label"] != "영업이익" {
		t.Errorf("hit = %v", h)
	}

	if _, err := call(t, tools, "search_filing_tables", `{"q":" "}`); err == nil {
		t.Error("빈 검색어를 받음")
	}
	if len(f.seen) != 1 {
		t.Errorf("빈 검색어로 서버를 부름")
	}
}

func TestGetFilingTable(t *testing.T) {
	f, tools := newFake(t)
	var rows []map[string]any
	for i := 0; i < 5; i++ {
		rows = append(rows, map[string]any{"r": i, "label": fmt.Sprintf("계정%d", i), "path": "a/b", "grp": "g", "depth": 1,
			"notes": []string{"12"}, "values": []any{123456789012.5, nil}, "acodes": []any{"x", nil}, "conceptId": "c"})
	}
	f.data("/api/v1/filings/tables/20260101000001:D000001", map[string]any{
		"tableId": "20260101000001:D000001", "rceptNo": "20260101000001", "company": "가나통신", "corpCode": "00000001",
		"title": "연결 재무상태표", "noteNo": nil, "rceptDate": "2026-01-01", "basis": "연결", "period": "2025", "unit": "원",
		"cols": []string{"당기", "전기"}, "colPeriods": []any{map[string]any{"type": "instant", "end": "2025-12-31"}, nil},
		"rows": rows, "headerRows": 1, "labelCols": 1, "raw": []any{}, "dataset": map[string]any{"version": "v1", "dataVersionId": 7},
	})

	res, err := call(t, tools, "get_filing_table", `{"tableId":"20260101000001:D000001","maxRows":2,"startRow":"1"}`)
	if err != nil {
		t.Fatal(err)
	}
	got := res["rows"].([]any)
	if len(got) != 2 || got[0].(map[string]any)["label"] != "계정1" {
		t.Errorf("행 = %v", got)
	}
	r0 := got[0].(map[string]any)
	if _, has := r0["acodes"]; has {
		t.Error("필요 없는 필드(acodes)가 남음")
	}
	if v := r0["values"].([]any); v[0].(float64) != 123456789012.5 || v[1] != nil {
		t.Errorf("값 = %v", v)
	}
	if res["totalRows"].(float64) != 5 || res["truncated"] != true || res["nextStartRow"].(float64) != 3 {
		t.Errorf("잘림 = %v %v %v", res["totalRows"], res["truncated"], res["nextStartRow"])
	}
	if res["tableId"] != "20260101000001:D000001" || res["rceptNo"] != "20260101000001" || res["dataVersionId"].(float64) != 7 {
		t.Errorf("번호 = %v", res)
	}
	if _, has := res["raw"]; has {
		t.Error("raw 가 남음")
	}

	if _, err := call(t, tools, "get_filing_table", `{"tableId":"dart:1#t1"}`); err == nil || !strings.Contains(err.Error(), "get_document_table") {
		t.Errorf("원문 표 번호 안내가 없음: %v", err)
	}
}

func TestFilingTableGone(t *testing.T) {
	f, tools := newFake(t)
	f.routes["/api/v1/filings/tables/20260101000001:D000001"] = func(w http.ResponseWriter, r *http.Request) {
		fail(w, 410, "F001", "정정공시로 대체된 표입니다.", map[string]any{"tableId": "20260101000001:D000001", "supersededBy": "20260202000002:D000001"})
	}
	_, err := call(t, tools, "get_filing_table", `{"tableId":"20260101000001:D000001"}`)
	if err == nil || !strings.Contains(err.Error(), "F001") || !strings.Contains(err.Error(), "20260202000002:D000001") {
		t.Errorf("err = %v", err)
	}
}

func TestListFilingTables(t *testing.T) {
	f, tools := newFake(t)
	f.data("/api/v1/filings/tables", []map[string]any{
		{"tableId": "20260101000001:U000012", "title": "리스", "noteNo": "12", "basis": "연결", "source": "xbrl"},
		{"tableId": "dart:20260101000001#t12", "title": "리스(원문)", "noteNo": "12", "basis": "연결", "source": "doc", "origin": "code"},
	})
	res, err := call(t, tools, "list_filing_tables", `{"rceptNo":"20260101000001","noteNo":"12","basis":"연결"}`)
	if err != nil {
		t.Fatal(err)
	}
	q := f.seen[0].URL.Query()
	if q.Get("rceptNo") != "20260101000001" || q.Get("noteNo") != "12" || q.Get("basis") != "연결" {
		t.Errorf("쿼리 = %v", q)
	}
	tb := res["tables"].([]any)
	if len(tb) != 2 || tb[1].(map[string]any)["source"] != "doc" || tb[1].(map[string]any)["tableId"] != "dart:20260101000001#t12" {
		t.Errorf("tables = %v", tb)
	}
	if _, err := call(t, tools, "list_filing_tables", `{"rceptNo":"20260101000001","noteNo":"12","basis":"consolidated"}`); err == nil {
		t.Error("틀린 basis 를 받음")
	}
	if _, err := call(t, tools, "list_filing_tables", `{"rceptNo":"20260101000001"}`); err == nil {
		t.Error("빠진 인자를 받음")
	}
}

func TestGetDocumentTable(t *testing.T) {
	f, tools := newFake(t)
	rows := [][]string{{"구분", "당기"}, {"매출", "1,000"}, {"비용", strings.Repeat("가", 400)}}
	f.data("/api/v1/filings/document-tables/dart:20260101000001#t12", map[string]any{
		"tableId": "dart:20260101000001#t12", "title": "요약", "unit": "백만원", "origin": "code", "rows": rows,
	})
	res, err := call(t, tools, "get_document_table", `{"tableId":"dart:20260101000001#t12","maxRows":2}`)
	if err != nil {
		t.Fatal(err)
	}
	if !strings.HasSuffix(f.paths[0], "%23t12") {
		t.Errorf("# 을 %%23 으로 보내지 않음: %s", f.paths[0])
	}
	if len(res["rows"].([]any)) != 2 || res["truncated"] != true || res["origin"] != "code" || res["verified"] != false {
		t.Errorf("res = %v", res)
	}
	res, err = call(t, tools, "get_document_table", `{"tableId":"dart:20260101000001#t12","startRow":2}`)
	if err != nil {
		t.Fatal(err)
	}
	row := res["rows"].([]any)[0].(map[string]any)
	cell := row["cells"].([]any)[1].(string)
	if n := len([]rune(cell)); n != maxCellChars+1 {
		t.Errorf("긴 칸을 줄이지 않음: %d", n)
	}
	// 이어 읽어도 행 번호는 표 전체에서의 번호이고, 머리 행을 따로 준다
	if row["r"].(float64) != 2 || fmt.Sprint(res["header"]) != "[구분 당기]" {
		t.Errorf("행 번호나 머리 행이 틀림: r=%v header=%v", row["r"], res["header"])
	}
	if _, err := call(t, tools, "get_document_table", `{"tableId":"20260101000001:D000001"}`); err == nil {
		t.Error("공시 표 번호를 받음")
	}
}

func TestListAndGetDocument(t *testing.T) {
	f, tools := newFake(t)
	var items []map[string]any
	for i := 1; i <= 25; i++ {
		items = append(items, map[string]any{"why": "제목: 실적", "doc": map[string]any{
			"id": i, "kind": "ir", "company": "가나통신", "title": fmt.Sprintf("실적 자료 %d", i), "publisher": "가나통신",
			"date": "2026-02-01", "summary": nil, "figures": []any{}, "tags": []any{}, "url": "", "uploaded": false,
			"documentKey": fmt.Sprintf("ir:00000001:2025Q%d", i%4+1),
		}})
	}
	f.data("/api/v1/documents", items)
	res, err := call(t, tools, "list_documents", `{"kind":["IR","prelim"],"company":"가나통신","q":"실적","offset":20}`)
	if err != nil {
		t.Fatal(err)
	}
	q := f.seen[0].URL.Query()
	if q.Get("kind") != "ir,prelim" || q.Get("company") != "가나통신" || q.Get("q") != "실적" {
		t.Errorf("쿼리 = %v", q)
	}
	docs := res["documents"].([]any)
	d0 := docs[0].(map[string]any)
	if len(docs) != 5 || d0["documentId"].(float64) != 21 || d0["why"] != "제목: 실적" || res["truncated"] != false {
		t.Errorf("docs = %d %v", len(docs), d0)
	}
	res, _ = call(t, tools, "list_documents", `{"kind":"dart"}`)
	if f.seen[1].URL.Query().Get("kind") != "dart" || res["nextOffset"].(float64) != defDocs {
		t.Errorf("기본 쪽 = %v", res["nextOffset"])
	}

	f.data("/api/v1/documents/21", map[string]any{
		"id": 21, "kind": "internal", "company": "가나통신", "title": "내부 메모", "publisher": "", "date": "2026-03-01",
		"summary": strings.Repeat("요", maxSummary+10), "figures": []any{map[string]any{"label": "매출", "value": "10", "unit": "억원", "period": "2025"}},
		"tags": []any{"매출"}, "url": "", "uploaded": true, "documentKey": nil,
	})
	res, err = call(t, tools, "get_document", `{"documentId":"21"}`)
	if err != nil {
		t.Fatal(err)
	}
	if res["documentId"].(float64) != 21 || res["uploaded"] != true || res["summaryTruncated"] != true || len(res["figures"].([]any)) != 1 {
		t.Errorf("doc = %v", res)
	}
	// main 의 응답 모양(summaryVersion 없음)이어도 업로드 문서의 요약과 수치는 모델이 만든 것이라 안내를 붙인다
	if res["summaryNote"] != UploadSummaryNote {
		t.Errorf("업로드 문서에 업로드 요약 안내가 없음: %v", res["summaryNote"])
	}
	if _, err := call(t, tools, "get_document", `{}`); err == nil {
		t.Error("번호 없는 요청을 받음")
	}

	// 공시 원문의 요약은 적재 때 모델이 만든 자동 요약이다(#645). 목록에는 첫 문장, 단건에는 안내를 붙인다.
	dart := map[string]any{"id": 99, "kind": "dart", "company": "가나통신", "title": "분기보고서", "date": "2026-11-16",
		"summary": "\n가나통신은 통신 회사입니다.\n영업이익이 늘었습니다.", "url": ""}
	f.data("/api/v1/documents", []map[string]any{{"why": "", "doc": dart}})
	res, _ = call(t, tools, "list_documents", `{"kind":"dart"}`)
	if d := res["documents"].([]any)[0].(map[string]any); d["summaryPreview"] != "가나통신은 통신 회사입니다." || d["summary"] != nil {
		t.Errorf("목록 맛보기 = %v", d)
	}
	f.data("/api/v1/documents/99", dart)
	res, _ = call(t, tools, "get_document", `{"documentId":"99"}`)
	if res["summaryNote"] != AutoSummaryNote || res["summary"] == nil {
		t.Errorf("자동 요약 안내 = %v", res)
	}
}

func TestDocumentUnits(t *testing.T) {
	f, tools := newFake(t)
	f.data("/api/v1/documents/3/units", []map[string]any{
		{"unitId": "s1", "title": "사업의 내용", "page": nil}, {"unitId": "s2", "title": "재무에 관한 사항", "page": nil}, {"unitId": "p3", "title": "", "page": 3},
	})
	res, err := call(t, tools, "list_document_units", `{"documentId":3,"limit":2}`)
	if err != nil {
		t.Fatal(err)
	}
	units := res["units"].([]any)
	if len(units) != 2 || units[0].(map[string]any)["unitId"] != "s1" || res["nextOffset"].(float64) != 2 || res["documentId"].(float64) != 3 {
		t.Errorf("units = %v", res)
	}

	f.data("/api/v1/documents/3/units/s2", map[string]any{
		"unitId": "s2", "title": "재무에 관한 사항", "page": nil, "text": strings.Repeat("가나다라마", 4),
		"tableIds": []string{"20260101000001:D000001", "dart:20260101000001#t12"},
	})
	res, err = call(t, tools, "get_document_unit", `{"documentId":3,"unitId":"s2","maxChars":7,"startChar":5}`)
	if err != nil {
		t.Fatal(err)
	}
	if res["text"] != "가나다라마가나" || res["totalChars"].(float64) != 20 || res["truncated"] != true || res["nextStartChar"].(float64) != 12 {
		t.Errorf("unit = %v", res)
	}
	if len(res["tableIds"].([]any)) != 2 {
		t.Errorf("tableIds = %v", res["tableIds"])
	}
	// 없는 단위는 C002
	_, err = call(t, tools, "get_document_unit", `{"documentId":3,"unitId":"s9"}`)
	if err == nil || !strings.Contains(err.Error(), "C002") {
		t.Errorf("err = %v", err)
	}
}

func TestGetDashboard(t *testing.T) {
	f, tools := newFake(t)
	f.data("/api/v1/financials/metrics", map[string]any{
		"values": []map[string]any{
			{"metric": "rev", "company": "가나통신", "basis": "consolidated", "period": "2025", "value": 1000000000000, "unit": "KRW",
				"conceptId": "c1", "tableId": "20260101000001:D000002"},
			{"metric": "opm", "company": "가나통신", "basis": "consolidated", "period": "2025", "value": 0.12, "unit": "ratio",
				"conceptId": "", "tableId": nil, "derived": map[string]any{"op": "div", "expr": "op/rev", "inputs": []any{}}},
		},
		"missing": []map[string]any{{"metric": "capex", "company": "가나통신", "basis": "consolidated", "period": "2025", "reason": "NO_FACT"}},
		"dataset": map[string]any{"version": "v1", "loadedAt": "2026-01-02", "dataVersionId": 9},
	})
	res, err := call(t, tools, "get_dashboard", `{"companies":"가나통신","metrics":"rev,opm","from":"2024","to":"2025Q4","limit":1}`)
	if err != nil {
		t.Fatal(err)
	}
	q := f.seen[0].URL.Query()
	if q.Get("companies") != "가나통신" || q.Get("metrics") != "rev,opm" || q.Get("from") != "2024" || q.Get("to") != "2025Q4" {
		t.Errorf("쿼리 = %v", q)
	}
	vals := res["values"].([]any)
	v0 := vals[0].(map[string]any)
	if len(vals) != 1 || v0["tableId"] != "20260101000001:D000002" || v0["value"].(float64) != 1e12 || res["truncated"] != true {
		t.Errorf("values = %v", res)
	}
	if res["missingTotal"].(float64) != 1 || res["dataVersionId"].(float64) != 9 {
		t.Errorf("missing/dataset = %v", res)
	}
	// 터미널 도구용 경로는 회사와 지표를 꼭 받으므로, 비우면 세 회사와 값이 오는 모든 지표로 채운다.
	f.data("/api/v1/financials/metrics/keys", []any{
		map[string]any{"id": "rev", "kind": "flow"}, map[string]any{"id": "op", "kind": "flow"}, map[string]any{"id": "x", "kind": "none"},
	})
	if _, err := call(t, tools, "get_dashboard", ``); err != nil {
		t.Fatal(err)
	}
	q = f.seen[len(f.seen)-1].URL.Query()
	if q.Get("companies") != "SKT,KT,LGU+" || q.Get("metrics") != "rev,op" || q.Has("from") {
		t.Errorf("빈 인자의 쿼리: %s", f.seen[len(f.seen)-1].URL.RawQuery)
	}
}

func TestErrors(t *testing.T) {
	f, tools := newFake(t)
	f.routes["/api/v1/filings/search"] = func(w http.ResponseWriter, r *http.Request) {
		fail(w, 503, "F002", "재무 자료를 조회할 수 없습니다. 잠시 후 다시 시도해 주세요.", nil)
	}
	f.routes["/api/v1/financials/metrics"] = func(w http.ResponseWriter, r *http.Request) {
		fail(w, 400, "C001", "입력값이 올바르지 않습니다.", nil)
	}
	f.routes["/api/v1/documents"] = func(w http.ResponseWriter, r *http.Request) {
		fail(w, 400, "C001", "문서 종류(kind)는 dart, ir, prelim, ar, news 중에서 고를 수 있습니다.", nil)
	}
	f.routes["/api/v1/documents/5"] = func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(502)
		_, _ = w.Write([]byte("bad gateway"))
	}

	_, err := call(t, tools, "search_filing_tables", `{"q":"매출"}`)
	if err == nil || !strings.Contains(err.Error(), "telescope에 조회할 데이터가 아직 준비되지 않았습니다") || !strings.Contains(err.Error(), "F002") {
		t.Errorf("F002 = %v", err)
	}
	// 모르는 회사·지표는 서버가 C001 로 답한다. 빈 항목은 보내지 않는다.
	_, err = call(t, tools, "get_dashboard", `{"companies":"없는회사,, 없는회사 ,","metrics":"rev"}`)
	if err == nil || !strings.Contains(err.Error(), "(C001)") || !strings.Contains(err.Error(), "list_coverage") || strings.Contains(err.Error(), "\n") {
		t.Errorf("C001 = %v", err)
	}
	if got := f.seen[len(f.seen)-1].URL.Query().Get("companies"); got != "없는회사" {
		t.Errorf("companies = %q", got)
	}
	// 모양이 틀린 기간과 뒤집힌 범위는 서버를 부르지 않고 알려 준다.
	n := len(f.seen)
	for _, in := range []string{`{"from":"25"}`, `{"from":"2025Q4","to":"2024"}`} {
		if _, err = call(t, tools, "get_dashboard", in); err == nil || strings.Contains(err.Error(), "C001") {
			t.Errorf("%s = %v", in, err)
		}
	}
	for _, in := range []string{`{"rceptNo":"123","noteNo":"12","basis":"연결"}`, `{"rceptNo":"20260101000001","noteNo":"주석12","basis":"연결"}`} {
		if _, err = call(t, tools, "list_filing_tables", in); err == nil {
			t.Errorf("%s 를 받음", in)
		}
	}
	if len(f.seen) != n {
		t.Errorf("틀린 입력으로 서버를 %d번 부름", len(f.seen)-n)
	}
	_, err = call(t, tools, "list_documents", `{"kind":"memo"}`)
	if err == nil || !strings.Contains(err.Error(), "문서 종류") || !strings.Contains(err.Error(), "C001") {
		t.Errorf("C001 kind = %v", err)
	}
	_, err = call(t, tools, "get_document", `{"documentId":5}`)
	if err == nil || !strings.Contains(err.Error(), "HTTP 502") {
		t.Errorf("502 = %v", err)
	}
	if _, err = call(t, tools, "get_document", `{"documentId":"abc"}`); err == nil {
		t.Error("숫자가 아닌 번호를 받음")
	}
}

func TestNotLoggedIn(t *testing.T) {
	c := api.New("http://127.0.0.1:0", func() (string, error) { return "", api.ErrNotLoggedIn })
	_, err := call(t, Tools(c), "list_documents", `{}`)
	if err == nil || !strings.Contains(err.Error(), "stella login") {
		t.Errorf("err = %v", err)
	}
}

func TestFindInDocument(t *testing.T) {
	f, tools := newFake(t)
	f.data("/api/v1/documents/7/units", []map[string]any{
		{"unitId": "p1", "title": "1쪽", "page": 1}, {"unitId": "p2", "title": "2쪽", "page": 2}, {"unitId": "p3", "title": "3쪽", "page": 3},
	})
	f.data("/api/v1/documents/7/units/p1", map[string]any{"unitId": "p1", "page": 1, "text": "[VLM 판독, 확인 필요] 표지\n[VLM 판독, 확인 필요] 2분기 실적"})
	f.data("/api/v1/documents/7/units/p2", map[string]any{"unitId": "p2", "page": 2, "tableIds": []string{"ir:x#vp2-1"},
		"text": "[VLM 판독, 확인 필요] 사고 재무 영향\n[VLM 판독, 확인 필요] - 보상 프로그램 100억 원\n[VLM 판독, 확인 필요] 그 밖의 줄"})
	f.data("/api/v1/documents/7/units/p3", map[string]any{"unitId": "p3", "page": 3, "text": "주주 환원"})

	res, err := call(t, tools, "find_in_document", `{"documentId":7,"q":"보상, 사고 재무"}`)
	if err != nil {
		t.Fatal(err)
	}
	hits := res["hits"].([]any)
	if len(hits) != 1 || res["searchedUnits"].(float64) != 3 {
		t.Fatalf("결과 = %v", res)
	}
	h := hits[0].(map[string]any)
	lines := h["lines"].([]any)
	if h["unitId"] != "p2" || h["page"].(float64) != 2 || len(lines) != 2 || lines[0] != "사고 재무 영향" || lines[1] != "- 보상 프로그램 100억 원" ||
		len(h["tableIds"].([]any)) != 1 {
		t.Errorf("맞은 곳 = %v", h)
	}

	// 없으면 없다고 알리되, 표 안은 찾지 않았음을 함께 알린다.
	res, err = call(t, tools, "find_in_document", `{"documentId":7,"q":"과징금"}`)
	if err != nil || len(res["hits"].([]any)) != 0 || !strings.Contains(res["note"].(string), "표 안의 글자는 찾지 않았") {
		t.Errorf("없을 때 = %v %v", res, err)
	}

	// 읽지 못한 단위가 있으면 "없다"고 단정하지 못하게 알린다.
	delete(f.routes, "/api/v1/documents/7/units/p2")
	res, err = call(t, tools, "find_in_document", `{"documentId":7,"q":"보상"}`)
	if err != nil || res["unreadUnits"].(float64) != 1 || len(res["hits"].([]any)) != 0 || strings.Contains(res["note"].(string), "나오지 않습니다") {
		t.Errorf("일부를 못 읽었을 때 = %v %v", res, err)
	}

	if _, err := call(t, tools, "find_in_document", `{"documentId":7,"q":" , "}`); err == nil {
		t.Error("빈 낱말을 받았다")
	}
}

func TestUnitTextDropsRepeatedReadingMark(t *testing.T) {
	f, tools := newFake(t)
	f.data("/api/v1/documents/7/units/p2", map[string]any{"unitId": "p2", "page": 2, "text": "[VLM 판독, 확인 필요] 첫 줄\n[VLM 판독, 확인 필요] 둘째 줄"})
	res, err := call(t, tools, "get_document_unit", `{"documentId":7,"unitId":"p2"}`)
	if err != nil || res["text"] != "첫 줄\n둘째 줄" || res["reading"] == nil {
		t.Errorf("%v %v", res, err)
	}
	f.data("/api/v1/documents/7/units/s1", map[string]any{"unitId": "s1", "text": "공시 본문"})
	res, _ = call(t, tools, "get_document_unit", `{"documentId":7,"unitId":"s1"}`)
	if res["text"] != "공시 본문" || res["reading"] != nil {
		t.Errorf("표시가 없는 본문 = %v", res)
	}
}

func TestSearchDocuments(t *testing.T) {
	f, tools := newFake(t)
	mark := "[VLM 판독, 확인 필요]"
	f.routes["/api/v1/documents/search"] = func(w http.ResponseWriter, r *http.Request) {
		q := r.URL.Query()
		if q.Get("corpCode") != "SK브로드밴드" {
			t.Errorf("corpCode = %q", q.Get("corpCode"))
		}
		if q.Get("limit") != "6" {
			t.Errorf("limit = %q", q.Get("limit"))
		}
		if strings.HasPrefix(q.Get("q"), mark) {
			ok(w, map[string]any{"asOfDate": "2026-01-02", "missingDocuments": 0, "hits": []map[string]any{
				{"documentId": 9, "company": "가나통신", "docType": "IR", "period": "2025Q2", "unitId": "ir:x#p10", "page": 10,
					"tableIds": []string{"ir:x#vp10-1"}, "text": mark + " 사고 재무 영향\n" + mark + " 보상 100억 원", "score": 0.9},
				{"documentId": 3, "company": "가나통신", "docType": "사업보고서", "unitId": "dart:y#s2", "text": "표시 없는 글", "score": 0.8},
			}})
			return
		}
		ok(w, map[string]any{"asOfDate": "2026-01-02", "missingDocuments": 2, "hits": []map[string]any{
			{"documentId": 3, "company": "가나통신", "docType": "분기보고서", "period": "2025Q1", "publishedDate": "2025-05-01", "unitId": "dart:a#s20", "section": "위험", "text": "정보 보호에  힘씁니다", "score": 0.5},
			{"documentId": 4, "company": "가나통신", "docType": "반기보고서", "period": "2025Q2", "publishedDate": "2025-08-01", "unitId": "dart:b#s20", "text": "정보 보호에 힘씁니다", "score": 0.5},
			{"documentId": 5, "company": "가나통신", "docType": "사업보고서", "unitId": "dart:c#s7", "text": "다른 글", "score": 0.4},
		}})
	}
	res, err := call(t, tools, "search_documents", `{"q":"사고 비용","company":"skb","limit":2}`)
	if err != nil {
		t.Fatal(err)
	}
	b, _ := json.Marshal(res)
	var out struct {
		Passages []struct {
			DocumentID int64    `json:"documentId"`
			UnitID     string   `json:"unitId"`
			Text       string   `json:"text"`
			Reading    string   `json:"reading"`
			AlsoIn     int      `json:"alsoIn"`
			TableIDs   []string `json:"tableIds"`
		} `json:"passages"`
		Missing int    `json:"missingDocuments"`
		Note    string `json:"note"`
	}
	if err := json.Unmarshal(b, &out); err != nil {
		t.Fatal(err)
	}
	if len(out.Passages) != 2 {
		t.Fatalf("대목 수 = %d: %s", len(out.Passages), b)
	}
	// 같은 글은 최근 문서 하나로 줄이고, 그림을 읽은 쪽이 바로 뒤에 실린다.
	p0, p1 := out.Passages[0], out.Passages[1]
	if p0.DocumentID != 4 || p0.UnitID != "s20" || p0.AlsoIn != 1 {
		t.Errorf("첫 대목 = %+v", p0)
	}
	if p1.DocumentID != 9 || p1.UnitID != "p10" || p1.Reading == "" || strings.Contains(p1.Text, mark) || len(p1.TableIDs) != 1 {
		t.Errorf("둘째 대목 = %+v", p1)
	}
	if out.Missing != 2 || !strings.Contains(out.Note, "2건") {
		t.Errorf("빠진 문서 안내 = %d %q", out.Missing, out.Note)
	}
	if len(f.paths) != 2 {
		t.Errorf("요청 수 = %d", len(f.paths))
	}
	if _, err := call(t, tools, "search_documents", `{"q":" "}`); err == nil {
		t.Error("빈 질문을 받음")
	}
}

func TestSearchDocumentsWhenReadingSearchFails(t *testing.T) {
	f, tools := newFake(t)
	f.routes["/api/v1/documents/search"] = func(w http.ResponseWriter, r *http.Request) {
		if strings.HasPrefix(r.URL.Query().Get("q"), "[VLM") {
			fail(w, 500, "C999", "오류", nil)
			return
		}
		ok(w, map[string]any{"asOfDate": "2026-01-02", "hits": []map[string]any{{"documentId": 3, "company": "가나통신", "docType": "IR", "unitId": "ir:x#p2", "text": "글"}}})
	}
	res, err := call(t, tools, "search_documents", `{"q":"배당"}`)
	if err != nil {
		t.Fatal(err)
	}
	b, _ := json.Marshal(res)
	if !strings.Contains(string(b), "find_in_document") || !strings.Contains(string(b), `"unitId":"p2"`) {
		t.Errorf("결과 = %s", b)
	}
}

func TestListMetricKeys(t *testing.T) {
	f, tools := newFake(t)
	f.data("/api/v1/financials/metrics/keys", []map[string]any{
		{"id": "rev", "name": "매출", "kind": "flow", "quarterly": true, "separateFor": []string{"가나통신"}},
		{"id": "mob", "name": "무선 가입자", "kind": "none", "quarterly": false},
	})
	res, err := call(t, tools, "list_metric_keys", ``)
	if err != nil {
		t.Fatal(err)
	}
	b, _ := json.Marshal(res)
	if !strings.Contains(string(b), `"id":"rev"`) || !strings.Contains(string(b), `"kind":"none"`) {
		t.Errorf("결과 = %s", b)
	}
}

func TestDescribe(t *testing.T) {
	f, _ := newFake(t)
	f.data("/api/v1/filings/tables/20260101000001:D320000", map[string]any{"company": "가나통신", "title": "손익계산서", "basis": "연결", "unit": "원",
		"cols": []string{"당기", "전기"}, "colPeriods": []map[string]any{{"end": "2025-12-31"}, {"end": "2024-12-31"}},
		"rows": []map[string]any{{"r": 0, "label": "영업수익", "values": []any{17099213000000.0, nil}}, {"r": 12, "label": "손익 > 영업이익", "values": []any{1073215000000.0, 1823409000000.0}}, {"r": 23, "label": "기본주당이익", "values": []any{1825.0, 5780.0}}}})
	f.data("/api/v1/documents/20", map[string]any{"id": 20, "company": "가나통신", "title": "2025년 2분기 실적발표"})
	f.data("/api/v1/documents/20/units/p11", map[string]any{"unitId": "p11", "page": 11, "text": "글"})
	f.data("/api/v1/documents/96", map[string]any{"id": 96, "company": "가나통신", "title": "사업보고서"})
	f.data("/api/v1/documents/96/units/s20", map[string]any{"unitId": "s20", "title": "III. 재무 > 3. 주석"})
	c := api.New(f.url, func() (string, error) { return "test-token", nil })
	got := Describe(context.Background(), c, []Ref{
		{Table: "20260101000001:D320000", Row: 12, Col: 0}, {Table: "20260101000001:D320000", Row: 23, Col: 1}, {Table: "20260101000001:D320000", Row: 0, Col: 1},
		{Table: "20260101000001:D320000", Row: 5, Col: 0}, {Table: "20260101000001:D320000", Row: 12, Col: 9}, {Table: "20269999999999:D1", Row: 0, Col: 0},
		{Doc: "20", Unit: "p11"}, {Doc: "96", Unit: "s20"}, {Doc: "20"}, {Doc: "20", Unit: "p99"}, {Doc: "5"},
	})
	want := []Proof{
		{"가나통신 손익계산서(연결) · 영업이익 · 당기(2025-12) 10,732억원", true}, {"가나통신 손익계산서(연결) · 기본주당이익 · 전기(2024-12) 5,780원", true},
		{"가나통신 손익계산서(연결) · 영업수익 · 전기(2024-12) 값 없음", true},
		{"가나통신 손익계산서(연결) · 5번째 행 0번째 열은 이 표에 없습니다", false}, {"가나통신 손익계산서(연결) · 12번째 행 9번째 열은 이 표에 없습니다", false},
		{"공시 표(20269999999999:D1)를 telescope에서 확인하지 못했습니다", false},
		{"가나통신 2025년 2분기 실적발표 · 11쪽", true}, {"가나통신 사업보고서 · III. 재무 > 3. 주석", true}, {"가나통신 2025년 2분기 실적발표", true},
		{"가나통신 2025년 2분기 실적발표 · p99 대목을 확인하지 못했습니다", false}, {"문서 5번을 telescope에서 확인하지 못했습니다", false},
	}
	for i := range want {
		if got[i] != want[i] {
			t.Errorf("%d: %+v\n원하는 값 %+v", i, got[i], want[i])
		}
	}
	// 같은 표는 한 번만 읽는다.
	n := 0
	for _, p := range f.paths {
		if strings.Contains(p, "D320000") {
			n++
		}
	}
	if n != 1 {
		t.Errorf("표를 %d번 읽음", n)
	}
}

// 뉴스 기사는 문서 번호가 "news:16자리" 글이다(#611). 목록에 섞여도 깨지지 않고, 열 때는 주소에 인코딩해 넣는다.
func TestNewsDocuments(t *testing.T) {
	f, tools := newFake(t)
	const nid = "news:89e27b93c07f603a"
	f.data("/api/v1/documents", []any{
		map[string]any{"doc": map[string]any{"id": 20, "kind": "ir", "company": "SKT", "title": "실적발표"}},
		map[string]any{"doc": map[string]any{"id": nid, "kind": "news", "company": "SKT", "title": "기사", "publisher": "가나일보", "date": "2026-12-01", "url": "https://example.com/a", "img": "https://example.com/i.png"}, "why": "제목"},
	})
	f.data("/api/v1/documents/"+nid, map[string]any{"id": nid, "kind": "news", "company": "SKT", "title": "기사", "publisher": "가나일보", "date": "2026-12-01", "summary": "요약", "url": "https://example.com/a"})
	res, err := call(t, tools, "list_documents", `{}`)
	if err != nil {
		t.Fatal(err)
	}
	docs := res["documents"].([]any)
	if docs[0].(map[string]any)["documentId"] != float64(20) || docs[1].(map[string]any)["documentId"] != nid {
		t.Errorf("문서 번호 = %v", docs)
	}
	got, err := call(t, tools, "get_document", `{"documentId":"`+nid+`"}`)
	if err != nil {
		t.Fatal(err)
	}
	if got["documentId"] != nid || got["summary"] != "요약" || got["publisher"] != "가나일보" || got["note"] == nil || got["uploaded"] != nil {
		t.Errorf("뉴스 열기 = %v", got)
	}
	if p := f.paths[len(f.paths)-1]; p != "/api/v1/documents/news%3A89e27b93c07f603a" && p != "/api/v1/documents/"+nid {
		t.Errorf("주소 = %s", p)
	}
	// 본문 단위가 없으므로 서버를 부르지 않고 알린다.
	n := len(f.paths)
	units, _ := call(t, tools, "list_document_units", `{"documentId":"`+nid+`"}`)
	find, _ := call(t, tools, "find_in_document", `{"documentId":"`+nid+`","q":"요금"}`)
	if _, err := call(t, tools, "get_document_unit", `{"documentId":"`+nid+`","unitId":"p1"}`); err == nil {
		t.Error("뉴스의 본문 단위를 막지 않았습니다")
	}
	if len(f.paths) != n || units["note"] == nil || find["note"] == nil {
		t.Errorf("뉴스 단위 = %v %v (요청 %d)", units, find, len(f.paths)-n)
	}
	for _, bad := range []string{`"news:xyz"`, `"0"`, `"abc"`, `-3`} {
		if _, err := call(t, tools, "get_document", `{"documentId":`+bad+`}`); err == nil {
			t.Errorf("잘못된 번호를 받았습니다: %s", bad)
		}
	}
	if _, err := call(t, tools, "get_document", `{"documentId":"20"}`); err != nil && !strings.Contains(err.Error(), "C002") {
		t.Errorf("숫자 글 번호: %v", err)
	}
	// 근거 표기도 뉴스를 읽는다.
	p := Describe(context.Background(), api.New(f.url, func() (string, error) { return "test-token", nil }), []Ref{{Doc: nid}})
	if !p[0].OK || p[0].Text != "뉴스 · 가나일보 기사 (2026-12-01)" {
		t.Errorf("뉴스 근거 = %+v", p[0])
	}
}

// 종류를 정하지 않으면 telescope 가 뉴스도 찾는데, 뉴스 검색어 한도(10낱말·200자)를 넘으면 목록 전체가 실패한다. 이때는 뉴스를 빼고 찾는다.
func TestListDocumentsLongQuery(t *testing.T) {
	f, tools := newFake(t)
	f.data("/api/v1/documents", []any{})
	long := "SK텔레콤 2025년 1분기 실적 발표 무선 가입자 해지율 유심 해킹 보상 비용"
	res, err := call(t, tools, "list_documents", `{"q":"`+long+`"}`)
	if err != nil {
		t.Fatal(err)
	}
	if k := f.seen[0].URL.Query().Get("kind"); k != "dart,ir,prelim" || !strings.Contains(res["note"].(string), "뉴스는 빼고") {
		t.Errorf("kind=%q note=%v", k, res["note"])
	}
	if _, err := call(t, tools, "list_documents", `{"kind":"news","q":"`+long+`"}`); err == nil {
		t.Error("뉴스만 찾을 때 긴 검색어를 막지 않았습니다")
	}
	if _, err := call(t, tools, "list_documents", `{"q":"1분기 실적"}`); err != nil || f.seen[len(f.seen)-1].URL.Query().Has("kind") {
		t.Errorf("짧은 검색어: %v", err)
	}
}

// 실시간 뉴스 검색(#686): 적재 전 기사라 번호를 빼고 출처만 돌려준다. 가짜 결과와 횟수 제한은 알기 쉽게 알린다.
func TestSearchLiveNews(t *testing.T) {
	f, tools := newFake(t)
	f.data("/api/v1/news/live", map[string]any{"items": []any{map[string]any{"id": "news:00112233aabbccdd", "kind": "news", "company": "SKT",
		"title": "요금제 개편", "publisher": "가나일보", "date": "2026-12-09", "publishedAt": nil, "summary": "새 요금제", "url": "https://example.com/a",
		"item": map[string]any{"title": "요금제 개편"}}}})
	res, err := call(t, tools, "search_live_news", `{"company":"skt","q":"  요금제  "}`)
	if err != nil {
		t.Fatal(err)
	}
	if q := f.seen[0].URL.Query(); q.Get("company") != "SKT" || q.Get("q") != "요금제" {
		t.Errorf("쿼리 = %v", q)
	}
	a := res["articles"].([]any)[0].(map[string]any)
	if a["title"] != "요금제 개편" || a["publisher"] != "가나일보" || a["id"] != "news:00112233aabbccdd" || a["item"] != nil || res["note"] == nil {
		t.Errorf("결과 = %v", res)
	}
	for _, bad := range []string{`{"company":"삼성","q":"x"}`, `{"company":"KT","q":"  "}`, `{"company":"KT","q":"` + strings.Repeat("가", 101) + `"}`} {
		if _, err := call(t, tools, "search_live_news", bad); err == nil {
			t.Errorf("잘못된 입력을 받음: %s", bad)
		}
	}
	f.data("/api/v1/news/live", map[string]any{"items": []any{map[string]any{"title": "가짜 기사", "summary": "가짜 결과입니다(NewsLiveClientStub). 실제 네이버 검색이 아닙니다."}}})
	res, _ = call(t, tools, "search_live_news", `{"company":"KT","q":"5G"}`)
	if len(res["articles"].([]any)) != 0 || !strings.Contains(res["note"].(string), "가짜") {
		t.Errorf("가짜 결과 = %v", res)
	}
	f.routes["/api/v1/news/live"] = func(w http.ResponseWriter, r *http.Request) {
		fail(w, 429, "D003", "요청이 너무 잦습니다. 잠시 후 다시 시도해 주세요.", nil)
	}
	if _, err := call(t, tools, "search_live_news", `{"company":"KT","q":"5G"}`); err == nil || !strings.Contains(err.Error(), "1분에 10번") {
		t.Errorf("횟수 제한 = %v", err)
	}
}

// 기사 고르기(#686 공개 POST /api/v1/news/live/pins): 검색이 준 item 을 그대로 보내고, 판에 따라 바로 열리거나(develop, pending)
// 다음 적재 뒤에 열린다(main, C002). 도구 서버가 새로 떠 검색 결과를 모르면 같은 검색을 한 번 다시 한다.
func TestPickLiveNews(t *testing.T) {
	f, tools := newFake(t)
	const id = "news:00112233aabbccdd"
	item := map[string]any{"title": "요금제 <b>개편</b>", "originallink": "https://example.com/a", "link": "https://n.news/a", "pubDate": "Wed, 09 Dec 2026 10:00:00 +0900"}
	f.data("/api/v1/news/live", map[string]any{"items": []any{map[string]any{"id": id, "kind": "news", "company": "SKT",
		"title": "요금제 개편", "publisher": "가나일보", "date": "2026-12-09", "summary": "새 요금제", "url": "https://example.com/a", "item": item}}})
	var pinBody map[string]any
	pinStatus := 202
	f.routes["/api/v1/news/live/pins"] = func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			t.Errorf("고르기 메서드 = %s", r.Method)
		}
		_ = json.NewDecoder(r.Body).Decode(&pinBody)
		if pinStatus == 429 {
			fail(w, 429, "D003", "요청이 너무 잦습니다. 잠시 후 다시 시도해 주세요.", nil)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(202)
		_ = json.NewEncoder(w).Encode(map[string]any{"data": map[string]any{"articleId": id, "note": "고른 기사는 다음 데이터 적재 뒤 자료 검색과 카드에서 열 수 있어요."}})
	}
	// develop: 고르자마자 적재 전 표시와 함께 열린다
	f.data("/api/v1/documents/"+id, map[string]any{"id": id, "kind": "news", "title": "요금제 개편", "publisher": "가나일보", "date": "2026-12-09", "pending": true})

	if _, err := call(t, tools, "search_live_news", `{"company":"SKT","q":"요금제","sort":"sim"}`); err != nil {
		t.Fatal(err)
	}
	if q := f.seen[len(f.seen)-1].URL.Query(); q.Get("sort") != "sim" {
		t.Errorf("정렬 = %v", q)
	}
	if _, err := call(t, tools, "search_live_news", `{"company":"SKT","q":"요금제","sort":"latest"}`); err == nil {
		t.Error("모르는 정렬을 받았습니다")
	}
	n := len(f.seen)
	res, err := call(t, tools, "pick_live_news", `{"company":"skt","q":"요금제","sort":"sim","ids":["NEWS:00112233AABBCCDD"]}`)
	if err != nil {
		t.Fatal(err)
	}
	if f.seen[n].URL.Path != "/api/v1/news/live/pins" {
		t.Errorf("기억한 검색 결과가 있는데 다시 찾았습니다: %s", f.seen[n].URL.Path)
	}
	if pinBody["company"] != "SKT" || pinBody["query"] != "요금제" {
		t.Errorf("고르기 본문 = %v", pinBody)
	}
	if got, _ := json.Marshal(pinBody["item"]); !strings.Contains(string(got), "originallink") || !strings.Contains(string(got), "pubDate") {
		t.Errorf("item 을 그대로 보내지 않았습니다: %s", got)
	}
	p := res["picked"].([]any)[0].(map[string]any)
	if p["id"] != id || p["status"] != "opened" || p["pending"] != true || !strings.Contains(res["note"].(string), "공용") {
		t.Errorf("고른 결과 = %v", res)
	}
	if !picked.Has(id) {
		t.Error("고른 기사를 기억하지 않았습니다")
	}
	// 열어 보면 적재 전 표시가 붙는다
	doc, err := call(t, tools, "get_document", `{"documentId":"`+id+`"}`)
	if err != nil || doc["pending"] != true || !strings.Contains(doc["note"].(string), "적재 전") {
		t.Errorf("적재 전 기사 열기 = %v, %v", doc, err)
	}

	// main: 새로 뜬 도구 서버(검색 결과 모름) → 같은 검색을 다시 하고 고른다. 문서는 아직 C002
	c := api.New(f.url, func() (string, error) { return "test-token", nil })
	fresh := Tools(c)
	delete(f.routes, "/api/v1/documents/"+id)
	n = len(f.seen)
	res, err = call(t, fresh, "pick_live_news", `{"company":"SKT","q":"요금제","ids":["`+id+`"]}`)
	if err != nil {
		t.Fatal(err)
	}
	if f.seen[n].URL.Path != "/api/v1/news/live" {
		t.Errorf("검색을 다시 하지 않았습니다: %s", f.seen[n].URL.Path)
	}
	p = res["picked"].([]any)[0].(map[string]any)
	if p["status"] != "after_load" || !strings.Contains(res["note"].(string), "다음 적재 뒤에") {
		t.Errorf("적재 뒤 열리는 기사 = %v", res)
	}
	// 근거 확인도 고른 기사라고 알린다
	if pr := Describe(context.Background(), c, []Ref{{Doc: id}}); pr[0].OK || !strings.Contains(pr[0].Text, "골랐지만") {
		t.Errorf("고른 기사 근거 = %+v", pr)
	}

	for _, bad := range []string{`{"company":"SKT","q":"요금제","ids":[]}`, `{"company":"SKT","q":"요금제","ids":["news:12"]}`,
		`{"company":"SKT","q":"요금제","ids":["news:ffffffffffffffff"]}`,
		`{"company":"SKT","q":"요금제","ids":["news:0000000000000001","news:0000000000000002","news:0000000000000003","news:0000000000000004","news:0000000000000005","news:0000000000000006"]}`} {
		if _, err := call(t, tools, "pick_live_news", bad); err == nil {
			t.Errorf("잘못된 고르기를 받음: %s", bad)
		}
	}
	pinStatus = 429
	if _, err := call(t, tools, "pick_live_news", `{"company":"SKT","q":"요금제","ids":["`+id+`"]}`); err == nil || !strings.Contains(err.Error(), "1분에 20번") {
		t.Errorf("고르기 횟수 제한 = %v", err)
	}
}

// 자동 요약 판별(#784 summaryVersion)과 업로드 문서의 모델 요약(#787, #791)
func TestDocumentAutoSummary(t *testing.T) {
	f, tools := newFake(t)
	f.data("/api/v1/documents/31", map[string]any{"id": 31, "kind": "internal", "title": "사내 업로드", "publisher": "사내 업로드", "uploaded": true,
		"summary": "모델이 쓴 요약", "summaryVersion": "upload-summary-1:m", "figures": []any{map[string]any{"label": "매출", "value": "1"}}})
	f.data("/api/v1/documents/32", map[string]any{"id": 32, "kind": "ir", "title": "IR", "summary": "IR 요약", "summaryVersion": "ir-summary-1:m"})
	f.data("/api/v1/documents/33", map[string]any{"id": 33, "kind": "ir", "title": "IR", "summary": "사람이 쓴 설명"})
	f.data("/api/v1/documents/34", map[string]any{"id": 34, "kind": "dart", "title": "사업보고서", "summary": "옛 판 요약"})
	// main 의 응답 모양: summaryVersion 칸이 없는 업로드 문서, 요약 없이 수치만 있는 업로드 문서, 아무것도 없는 업로드 문서
	f.data("/api/v1/documents/35", map[string]any{"id": 35, "kind": "internal", "title": "사내 업로드", "uploaded": true,
		"summary": "모델이 쓴 요약", "figures": []any{map[string]any{"label": "매출", "value": "1"}}})
	f.data("/api/v1/documents/36", map[string]any{"id": 36, "kind": "internal", "title": "사내 업로드", "uploaded": true,
		"summary": "", "figures": []any{map[string]any{"label": "매출", "value": "1"}}})
	f.data("/api/v1/documents/37", map[string]any{"id": 37, "kind": "internal", "title": "사내 업로드", "uploaded": true, "figures": []any{}})
	for id, want := range map[string]string{"31": UploadSummaryNote, "32": AutoSummaryNote, "33": "", "34": AutoSummaryNote,
		"35": UploadSummaryNote, "36": UploadSummaryNote, "37": ""} {
		d, err := call(t, tools, "get_document", `{"documentId":"`+id+`"}`)
		if err != nil {
			t.Fatal(err)
		}
		got, _ := d["summaryNote"].(string)
		if got != want {
			t.Errorf("문서 %s 의 요약 안내 = %q", id, got)
		}
	}
	d, _ := call(t, tools, "get_document", `{"documentId":"31"}`)
	if d["summaryVersion"] != "upload-summary-1:m" || d["uploaded"] != true || d["figures"] == nil {
		t.Errorf("업로드 문서 = %v", d)
	}
	if (serverDoc{Kind: "ir", Summary: "첫 줄\n둘째", SummaryVersion: "v"}).autoPreview() != "첫 줄" || (serverDoc{Kind: "ir", Summary: "x"}).autoPreview() != "" {
		t.Error("목록의 자동 요약 맛보기 조건이 맞지 않습니다")
	}
}

// 회사 목록과 연도 범위는 코드에 적어 두지 않고 telescope 가 돌려준 값에서 읽는다.
func TestCoverage(t *testing.T) {
	f, tools := newFake(t)
	f.routes["/api/v1/dashboard"] = func(w http.ResponseWriter, r *http.Request) {
		if q := r.URL.Query(); q.Get("companies") != "" || q.Get("from") != "" || q.Get("metrics") != "rev" {
			t.Errorf("회사와 기간은 비워서 물어야 합니다: %s", r.URL.RawQuery)
		}
		ok(w, map[string]any{"values": []map[string]any{
			{"company": "가나통신", "period": "2023"}, {"company": "가나통신", "period": "2024Q3"}, {"company": "다라통신", "period": "2022"},
			{"company": "가나통신", "period": "2024"}, {"company": "다라통신", "period": "2025Q1"},
		}})
	}
	res, err := call(t, tools, "list_coverage", ``)
	if err != nil {
		t.Fatal(err)
	}
	b, _ := json.Marshal(res)
	if got := string(b); got != `{"catalog":[{"company":"SKT","listed":true,"name":"SK텔레콤"},{"company":"KT","listed":true,"name":"케이티"},{"company":"LGU+","listed":true,"name":"LG유플러스"},{"company":"SKB","listed":false,"name":"SK브로드밴드"}],"companies":["가나통신","다라통신"],"latestQuarter":"2025Q1","years":[2022,2023,2024]}` {
		t.Errorf("범위 = %s", got)
	}
}

// testCompanies 는 시험용 회사 목록이다(실제로는 telescope 의 GET /api/v1/companies).
var testCompanies = []map[string]any{
	{"shortName": "SKT", "name": "SK텔레콤", "listed": true},
	{"shortName": "KT", "name": "케이티", "listed": true},
	{"shortName": "LGU+", "name": "LG유플러스", "listed": true},
	{"shortName": "SKB", "name": "SK브로드밴드", "listed": false},
}
