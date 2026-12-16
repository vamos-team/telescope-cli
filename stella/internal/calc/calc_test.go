package calc

import (
	"context"
	"encoding/json"
	"errors"
	"math"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"

	"stella/internal/api"
)

// ---- 식 ----

func evalScalar(t *testing.T, expr string) *float64 {
	t.Helper()
	n, err := parseExpr(expr)
	if err != nil {
		t.Fatalf("%s: %v", expr, err)
	}
	e := &evaluator{vars: map[string]val{}, row: "t", warn: func(string) {}}
	v, err := e.eval(n)
	if err != nil {
		t.Fatalf("%s: %v", expr, err)
	}
	return v.one.v
}

func TestExprPrecedence(t *testing.T) {
	cases := map[string]float64{
		"1 + 2 * 3":       7,
		"(1 + 2) * 3":     9,
		"10 - 4 - 3":      3,
		"100 / 10 / 2":    5,
		"-2 * 3":          -6,
		"--2":             2,
		"-(1 + 2) * -2":   6,
		"2 * -3 + 1":      -5,
		"+4 - -1":         5,
		"1.5e2 / 3":       50,
		"8 / 4 * 2":       4,
		"((((7))))":       7,
		"1 - 2 * 3 + 4/2": -3,
	}
	for expr, want := range cases {
		got := evalScalar(t, expr)
		if got == nil || math.Abs(*got-want) > 1e-9 {
			t.Errorf("%s = %v, want %v", expr, got, want)
		}
	}
}

func TestExprErrors(t *testing.T) {
	for _, expr := range []string{
		"1 +", "(1 + 2", "1 2", "rev2(", "foo(rev)", "growth", "growth(rev, op)", "lag(rev)", "lag(rev, 0)",
		"lag(rev, 9)", "lag(rev, 1.5)", "lag(rev, n)", "rev $ 2", "3rev", "*2", "1 + )", "share(rev)", "매출 + 1",
	} {
		if _, err := parseExpr(expr); err == nil {
			t.Errorf("%q 를 받았습니다", expr)
		}
	}
	if _, err := parseExpr(strings.Repeat("(", 60) + "1" + strings.Repeat(")", 60)); err == nil {
		t.Error("너무 깊은 식을 받았습니다")
	}
	if got := refs(mustParse(t, "op / rev * 100 + growth(rev) - lag(op, 2)")); strings.Join(got, ",") != "op,rev" {
		t.Errorf("refs %v", got)
	}
}

func mustParse(t *testing.T, s string) node {
	t.Helper()
	n, err := parseExpr(s)
	if err != nil {
		t.Fatal(err)
	}
	return n
}

// ---- 규격 검사 ----

func TestParseValidation(t *testing.T) {
	ok := `{"title":"t","vars":{"rev":{"metric":"rev"}},"rows":[{"name":"매출","expr":"rev","format":"amount"}]}`
	sp, err := Parse(json.RawMessage(ok))
	if err != nil {
		t.Fatal(err)
	}
	v := sp.Vars["rev"]
	if len(v.Companies) != 0 || v.Freq != "year" || v.Basis != "consolidated" { // 회사는 계산할 때 telescope 의 상장사로 채운다
		t.Errorf("기본값 %+v", v)
	}
	// {"spec": {...}} 로 감싼 모양
	if _, err := Parse(json.RawMessage(`{"spec":` + ok + `}`)); err != nil {
		t.Errorf("감싼 모양: %v", err)
	}
	bad := map[string]string{
		"모르는 항목":        `{"vars":{"a":{"number":1,"note":"n"}},"rows":[{"name":"x","expr":"a"}],"foo":1}`,
		"vars 없음":       `{"rows":[{"name":"x","expr":"1"}]}`,
		"rows 없음":       `{"vars":{"a":{"number":1,"note":"n"}}}`,
		"이름 규칙":         `{"vars":{"1a":{"number":1,"note":"n"}},"rows":[{"name":"x","expr":"1"}]}`,
		"함수 이름":         `{"vars":{"sum":{"number":1,"note":"n"}},"rows":[{"name":"x","expr":"1"}]}`,
		"출처 둘":          `{"vars":{"a":{"number":1,"note":"n","metric":"rev"}},"rows":[{"name":"x","expr":"a"}]}`,
		"출처 없음":         `{"vars":{"a":{}},"rows":[{"name":"x","expr":"a"}]}`,
		"note 없음":       `{"vars":{"a":{"number":1}},"rows":[{"name":"x","expr":"a"}]}`,
		"단위":            `{"vars":{"a":{"number":1,"note":"n","unit":"달러"}},"rows":[{"name":"x","expr":"a"}]}`,
		"모르는 값":         `{"vars":{"a":{"number":1,"note":"n"}},"rows":[{"name":"x","expr":"rev2 + a"}]}`,
		"format":        `{"vars":{"a":{"number":1,"note":"n"}},"rows":[{"name":"x","expr":"a","format":"won"}]}`,
		"원문 표":          `{"vars":{"c":{"cell":{"tableId":"1:D1#3","row":1,"col":0}}},"rows":[{"name":"x","expr":"c"}]}`,
		"freq":          `{"vars":{"r":{"metric":"rev","freq":"month"}},"rows":[{"name":"x","expr":"r"}]}`,
		"연간에 분기":        `{"vars":{"r":{"metric":"rev","from":"2025Q1"}},"rows":[{"name":"x","expr":"r"}]}`,
		"순서":            `{"vars":{"r":{"metric":"rev","from":"2025","to":"2021"}},"rows":[{"name":"x","expr":"r"}]}`,
		"기간 한도":         `{"vars":{"r":{"metric":"rev","freq":"quarter","from":"2015Q1","to":"2025Q4"}},"rows":[{"name":"x","expr":"r"}]}`,
		"회사 한도":         `{"vars":{"r":{"metric":"rev","companies":["SKT","KT","LGU+","SK브로드밴드","X"]}},"rows":[{"name":"x","expr":"r"}]}`,
		"basis":         `{"vars":{"r":{"metric":"rev","basis":"etc"}},"rows":[{"name":"x","expr":"r"}]}`,
		"metric unit":   `{"vars":{"r":{"metric":"rev","unit":"원"}},"rows":[{"name":"x","expr":"r"}]}`,
		"internal 빠짐":   `{"vars":{"i":{"internal":{"path":"a.csv","line":0,"text":"1"}}},"rows":[{"name":"x","expr":"i"}]}`,
		"internal 글":    `{"vars":{"i":{"internal":{"path":"a.csv","line":1,"text":"abc"}}},"rows":[{"name":"x","expr":"i"}]}`,
		"chart":         `{"vars":{"a":{"number":1,"note":"n"}},"rows":[{"name":"x","expr":"a"}],"chart":{"type":"pie"}}`,
		"배열 아님":         `[1]`,
		"모양":            `{"vars":{"a":{"number":"x","note":"n"}},"rows":[{"name":"x","expr":"a"}]}`,
		"lag n":         `{"vars":{"r":{"metric":"rev"}},"rows":[{"name":"x","expr":"lag(r, 10)"}]}`,
		"줄 이름 길이":       `{"vars":{"a":{"number":1,"note":"n"}},"rows":[{"name":"` + strings.Repeat("가", 41) + `","expr":"a"}]}`,
		"식 길이":          `{"vars":{"a":{"number":1,"note":"n"}},"rows":[{"name":"x","expr":"` + strings.Repeat("a+", 100) + `a"}]}`,
		"cell 에 unit":   `{"vars":{"c":{"cell":{"tableId":"1:D1","row":1,"col":0},"unit":"원"}},"rows":[{"name":"x","expr":"c"}]}`,
		"number 에 회사":   `{"vars":{"a":{"number":1,"note":"n","companies":["SKT"]}},"rows":[{"name":"x","expr":"a"}]}`,
		"음수 행":          `{"vars":{"c":{"cell":{"tableId":"1:D1","row":-1,"col":0}}},"rows":[{"name":"x","expr":"c"}]}`,
		"빈 tableId":     `{"vars":{"c":{"cell":{"tableId":" ","row":1,"col":0}}},"rows":[{"name":"x","expr":"c"}]}`,
		"줄 이름 없음":       `{"vars":{"a":{"number":1,"note":"n"}},"rows":[{"name":"","expr":"a"}]}`,
		"식 없음":          `{"vars":{"a":{"number":1,"note":"n"}},"rows":[{"name":"x","expr":" "}]}`,
		"제목 길이":         `{"title":"` + strings.Repeat("가", 81) + `","vars":{"a":{"number":1,"note":"n"}},"rows":[{"name":"x","expr":"a"}]}`,
		"함수 이름만":        `{"vars":{"a":{"number":1,"note":"n"}},"rows":[{"name":"x","expr":"growth"}]}`,
		"모르는 함수":        `{"vars":{"a":{"number":1,"note":"n"}},"rows":[{"name":"x","expr":"max(a)"}]}`,
		"이름 21자":        `{"vars":{"abcdefghijabcdefghijk":{"number":1,"note":"n"}},"rows":[{"name":"x","expr":"1"}]}`,
		"internal path": `{"vars":{"i":{"internal":{"path":"","line":1,"text":"1"}}},"rows":[{"name":"x","expr":"i"}]}`,
	}
	for name, raw := range bad {
		if _, err := Parse(json.RawMessage(raw)); err == nil {
			t.Errorf("%s: 받았습니다", name)
		} else if strings.Contains(err.Error(), "json:") {
			t.Errorf("%s: 영어 오류 %v", name, err)
		}
	}
	// 한도: vars 9개, rows 7줄
	vars := map[string]any{}
	for i := 0; i < 9; i++ {
		vars["v"+string(rune('a'+i))] = map[string]any{"number": 1, "note": "n"}
	}
	b, _ := json.Marshal(map[string]any{"vars": vars, "rows": []any{map[string]any{"name": "x", "expr": "va"}}})
	if _, err := Parse(b); err == nil || !strings.Contains(err.Error(), "8개") {
		t.Errorf("vars 한도: %v", err)
	}
	rows := []any{}
	for i := 0; i < 7; i++ {
		rows = append(rows, map[string]any{"name": "x", "expr": "1"})
	}
	b, _ = json.Marshal(map[string]any{"vars": map[string]any{"a": map[string]any{"number": 1, "note": "n"}}, "rows": rows})
	if _, err := Parse(b); err == nil || !strings.Contains(err.Error(), "6줄") {
		t.Errorf("rows 한도: %v", err)
	}
	// 모르는 이름의 오류 글
	_, err = Parse(json.RawMessage(`{"vars":{"a":{"number":1,"note":"n"}},"rows":[{"name":"x","expr":"rev2 + a"}]}`))
	if err == nil || !strings.Contains(err.Error(), "rev2 라는 값이 vars 에 없습니다") {
		t.Errorf("모르는 이름 오류 %v", err)
	}
	// 겹침 빼기(회사 키로 맞추는 일은 계산할 때 telescope 의 회사 목록으로 한다)
	sp, err = Parse(json.RawMessage(`{"vars":{"r":{"metric":"rev","companies":["skt","LG유플러스","SKT"],"basis":"별도","freq":"분기","from":"2024q1","to":"2025Q4"}},"rows":[{"name":"x","expr":"r","format":"amount"}]}`))
	if err != nil {
		t.Fatal(err)
	}
	if v := sp.Vars["r"]; strings.Join(v.Companies, ",") != "skt,LG유플러스,SKT" || v.Basis != "separate" || v.Freq != "quarter" || v.From != "2024Q1" {
		t.Errorf("맞춘 값 %+v", v)
	}
}

// ---- 보이기 ----

func TestDisplay(t *testing.T) {
	money := map[float64]string{
		17_099_200_000_000: "17조 992억원",
		852_000_000_000:    "8,520억원",
		320_000_000:        "3억 2,000만원",
		300_000_000:        "3억원",
		2_000_000_000_000:  "2조원",
		45_000_000:         "4,500만원",
		45_400_000:         "4,540만원",
		4_550_000:          "455만원",
		4_567_000:          "457만원",
		99_995_000:         "1억원",
		999_999.6:          "100만원",
		1_500_000:          "150만원",
		-852_000_000_000:   "-8,520억원",
		532_000:            "53만 2,000원",
		120_000:            "12만원",
		8_300:              "8,300원",
		-8_300:             "-8,300원",
		0.4:                "0원",
		0:                  "0원",
		12_345_678_900_000: "12조 3,457억원",
		9_999_960_000_000:  "10조원",
	}
	for v, want := range money {
		if got := Money(v); got != want {
			t.Errorf("Money(%v) = %q, want %q", v, got, want)
		}
	}
	p := func(f float64) *float64 { return &f }
	if got := Display(p(12.345), FormatPercent); got != "12.3%" {
		t.Error(got)
	}
	if got := Display(p(-3.04), FormatPercent); got != "-3.0%" {
		t.Error(got)
	}
	if got := Display(p(0.012), FormatPercent); got != "0.01%" {
		t.Error(got)
	}
	if got := Display(p(1.25), FormatTimes); got != "1.25배" {
		t.Error(got)
	}
	if got := Display(p(1234567.891), FormatNumber); got != "1,234,567.89" {
		t.Error(got)
	}
	if got := Display(p(1000), FormatNumber); got != "1,000" {
		t.Error(got)
	}
	if got := Display(p(-0.001), FormatNumber); got != "0" {
		t.Error(got)
	}
	if got := Display(nil, FormatAmount); got != Missing {
		t.Error(got)
	}
	if got := Commas(1e20, 0, true); got != "100,000,000,000,000,000,000" {
		t.Error(got)
	}
}

// ---- 가짜 telescope ----

type metricVal struct {
	Company, Basis, Period string
	Value                  float64
	Unit, TableID          string
	Member                 string
	Derived                map[string]any
}

type fake struct {
	mu      sync.Mutex
	queries []string
	paths   []string
	metrics map[string][]metricVal
	missing []map[string]any
	tables  map[string]any
	docs    map[string]any   // 원문 표(번호 → get 응답의 data)
	keys    []map[string]any // 지표 이름 목록. nil 이면 404
}

func (f *fake) server(t *testing.T) *api.Client {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/api/v1/companies" { // 회사 목록(telescope 가 정한 순서)
			_ = json.NewEncoder(w).Encode(map[string]any{"data": []map[string]any{
				{"shortName": "SKT", "name": "SK텔레콤", "listed": true}, {"shortName": "KT", "name": "케이티", "listed": true},
				{"shortName": "LGU+", "name": "LG유플러스", "listed": true}, {"shortName": "SKB", "name": "SK브로드밴드", "listed": false}}})
			return
		}
		f.mu.Lock()
		f.paths = append(f.paths, r.URL.Path)
		f.queries = append(f.queries, r.URL.RawQuery)
		f.mu.Unlock()
		switch {
		case r.URL.Path == "/api/v1/financials/metrics/keys" && f.keys != nil:
			_ = json.NewEncoder(w).Encode(map[string]any{"data": f.keys})
		case r.URL.Path == "/api/v1/financials/metrics":
			m := r.URL.Query().Get("metrics")
			vals, ok := f.metrics[m]
			if !ok {
				w.WriteHeader(400)
				_ = json.NewEncoder(w).Encode(map[string]any{"error": map[string]any{"code": "C001", "message": "bad"}})
				return
			}
			cos := strings.Split(r.URL.Query().Get("companies"), ",")
			from, to := r.URL.Query().Get("from"), r.URL.Query().Get("to")
			var out []map[string]any
			for _, v := range vals {
				in := false
				for _, c := range cos {
					in = in || c == v.Company
				}
				if !in || (from != "" && bound(v.Period, true) < bound(from, true)) || (to != "" && bound(v.Period, false) > bound(to, false)) {
					continue
				}
				x := map[string]any{"metric": m, "company": v.Company, "basis": v.Basis, "period": v.Period, "value": v.Value, "unit": v.Unit}
				if v.TableID != "" {
					x["tableId"] = v.TableID
				}
				if v.Member != "" {
					x["member"] = v.Member
				}
				if v.Derived != nil {
					x["derived"] = v.Derived
				}
				out = append(out, x)
			}
			_ = json.NewEncoder(w).Encode(map[string]any{"data": map[string]any{"values": out, "missing": f.missing}})
		case strings.HasPrefix(r.URL.Path, "/api/v1/filings/document-tables/"):
			if !strings.Contains(r.URL.EscapedPath(), "%23") {
				w.WriteHeader(400) // 번호의 # 은 %23 으로 와야 한다
				return
			}
			tb, ok := f.docs[strings.TrimPrefix(r.URL.Path, "/api/v1/filings/document-tables/")]
			if !ok {
				w.WriteHeader(404)
				_ = json.NewEncoder(w).Encode(map[string]any{"error": map[string]any{"code": "C002", "message": "없음"}})
				return
			}
			_ = json.NewEncoder(w).Encode(map[string]any{"data": tb})
		case strings.HasPrefix(r.URL.Path, "/api/v1/filings/tables/"):
			id := strings.TrimPrefix(r.URL.Path, "/api/v1/filings/tables/")
			tb, ok := f.tables[id]
			if !ok {
				w.WriteHeader(404)
				_ = json.NewEncoder(w).Encode(map[string]any{"error": map[string]any{"code": "C002", "message": "없음"}})
				return
			}
			_ = json.NewEncoder(w).Encode(map[string]any{"data": tb})
		default:
			w.WriteHeader(404)
		}
	}))
	t.Cleanup(srv.Close)
	return api.New(srv.URL, func() (string, error) { return "tok", nil })
}

func annual(metric string, vals map[string][]float64, unit string) []metricVal {
	var out []metricVal
	for co, vs := range vals {
		for i, v := range vs {
			out = append(out, metricVal{Company: co, Basis: "consolidated", Period: []string{"2021", "2022", "2023", "2024", "2025"}[i], Value: v, Unit: unit, TableID: "T" + metric + co})
		}
	}
	_ = metric
	return out
}

func run(t *testing.T, c *api.Client, raw string, o Options) (*Result, error) {
	t.Helper()
	sp, err := Parse(json.RawMessage(raw))
	if err != nil {
		t.Fatalf("Parse: %v", err)
	}
	return Run(context.Background(), c, sp, o)
}

func cellOf(r RowResult, co, label string) *Cell {
	for i := range r.Cells {
		if r.Cells[i].Company == co && r.Cells[i].Label == label {
			return &r.Cells[i]
		}
	}
	return nil
}

func near(p *float64, want float64) bool {
	return p != nil && math.Abs(*p-want) < 1e-6*math.Max(1, math.Abs(want))
}

func TestRunMetricsAndFunctions(t *testing.T) {
	f := &fake{metrics: map[string][]metricVal{
		"rev": annual("rev", map[string][]float64{"SKT": {100, 110, 0, 120, 144}, "KT": {200, 220, 242}}, "원"),
		"op":  annual("op", map[string][]float64{"SKT": {10, 11, 12, 12, 18}, "KT": {20, 0, 22}}, "원"),
	}}
	// SKT 2023 rev 는 0: growth 2024 는 0 나누기
	c := f.server(t)
	res, err := run(t, c, `{"title":"이익률","vars":{
		"rev":{"metric":"rev","companies":["SKT","KT"],"from":"2021","to":"2025"},
		"op":{"metric":"op","companies":["SKT","KT"],"from":"2021","to":"2025"}},
		"rows":[
		 {"name":"영업이익률","expr":"op / rev * 100","format":"percent"},
		 {"name":"성장","expr":"growth(rev)","format":"percent"},
		 {"name":"차이","expr":"diff(op)","format":"amount"},
		 {"name":"전기","expr":"lag(op, 2)","format":"amount"},
		 {"name":"CAGR","expr":"cagr(rev)","format":"percent"},
		 {"name":"합계","expr":"sum(op) / sum(rev) * 100","format":"percent"}]}`, Options{})
	if err != nil {
		t.Fatal(err)
	}
	m := res.Rows[0]
	if !near(cellOf(m, "SKT", "2025").Value, 12.5) || cellOf(m, "SKT", "2025").Display != "12.5%" {
		t.Errorf("이익률 %+v", cellOf(m, "SKT", "2025"))
	}
	if v := cellOf(m, "SKT", "2023"); v.Value != nil || v.Display != Missing {
		t.Errorf("0 나누기 %+v", v)
	}
	// KT 는 2024, 2025 값이 없다: 칸이 없다(0 으로 채우지 않는다)
	if cellOf(m, "KT", "2024") != nil {
		t.Error("없는 칸이 생겼습니다")
	}
	// 회사 순서는 vars 의 회사 순서
	if m.Cells[0].Company != "SKT" || m.Cells[len(m.Cells)-1].Company != "KT" {
		t.Errorf("회사 순서 %v %v", m.Cells[0].Company, m.Cells[len(m.Cells)-1].Company)
	}
	g := res.Rows[1]
	if cellOf(g, "SKT", "2021").Value != nil || !near(cellOf(g, "SKT", "2022").Value, 10) || cellOf(g, "SKT", "2024").Value != nil || !near(cellOf(g, "SKT", "2025").Value, 20) {
		t.Errorf("growth %+v", g.Cells)
	}
	if len(cellOf(g, "SKT", "2025").Inputs) != 2 {
		t.Errorf("growth 입력 %v", cellOf(g, "SKT", "2025").Inputs)
	}
	d := res.Rows[2]
	if !near(cellOf(d, "SKT", "2025").Value, 6) || cellOf(d, "SKT", "2025").Display != "6원" || cellOf(d, "KT", "2022").Value == nil || *cellOf(d, "KT", "2022").Value != -20 {
		t.Errorf("diff %+v", d.Cells)
	}
	l := res.Rows[3]
	if !near(cellOf(l, "SKT", "2025").Value, 12) || cellOf(l, "SKT", "2022").Value != nil {
		t.Errorf("lag %+v", l.Cells)
	}
	cg := res.Rows[4]
	if len(cg.Cells) != 2 {
		t.Fatalf("cagr 칸 %+v", cg.Cells)
	}
	if v := cellOf(cg, "SKT", "2021~2025"); v == nil || !near(v.Value, (math.Pow(1.44, 0.25)-1)*100) {
		t.Errorf("cagr SKT %+v", cg.Cells)
	}
	if v := cellOf(cg, "KT", "2021~2023"); v == nil || !near(v.Value, 10) {
		t.Errorf("cagr KT %+v", cg.Cells)
	}
	s := res.Rows[5]
	if v := cellOf(s, "SKT", "2021~2025 합계"); v == nil || !near(v.Value, 63.0/474*100) {
		t.Errorf("합계 %+v", s.Cells)
	}
	if v := cellOf(s, "KT", "2021~2023 합계"); v != nil {
		t.Errorf("합계 이름은 계열 전체 범위를 따릅니다 %+v", s.Cells)
	}
	if v := cellOf(s, "KT", "2021~2025 합계"); v == nil || !near(v.Value, 42.0/662*100) {
		t.Errorf("합계 KT %+v", s.Cells)
	}
	// 정렬된 기간 이름
	if got := strings.Join(res.Labels, ","); got != "2021,2022,2023,2024,2025,2021~2023,2021~2025,2021~2025 합계" {
		t.Errorf("Labels %s", got)
	}
	// 경고: 0 나누기
	if !strings.Contains(strings.Join(res.Warnings, "\n"), "0으로 나누게") {
		t.Errorf("경고 %v", res.Warnings)
	}
	// 그림: 모두 percent 가 아님(amount 섞임) → combo
	if res.Chart == nil || res.Chart.Type != "combo" || res.Chart.Title != "이익률" {
		t.Errorf("그림 %+v", res.Chart)
	}
	// metric 입력: cite 없이 tableId
	if in := res.Inputs[0]; in.Kind != KindMetric || in.Cite != "" || in.TableID == "" || !strings.Contains(in.Source, "주요 지표") {
		t.Errorf("입력 %+v", in)
	}
	// 요청에 회사·지표·기간이 들어갔다
	q := strings.Join(f.queries, " ")
	if !strings.Contains(q, "companies=SKT%2CKT") || !strings.Contains(q, "from=2021") || !strings.Contains(q, "metrics=op") {
		t.Errorf("조회 %s", q)
	}
}

func TestMetricFreqAndBasis(t *testing.T) {
	f := &fake{metrics: map[string][]metricVal{
		"rev": {
			{Company: "SKT", Basis: "consolidated", Period: "2024", Value: 1000, Unit: "원"},
			{Company: "SKT", Basis: "consolidated", Period: "2024Q1", Value: 250, Unit: "원"},
			{Company: "SKT", Basis: "consolidated", Period: "2024Q4", Value: 260, Unit: "원"},
			{Company: "SKT", Basis: "consolidated", Period: "2025Q1", Value: 300, Unit: "원"},
			{Company: "SKT", Basis: "separate", Period: "2025Q1", Value: 200, Unit: "원"},
			{Company: "SKT", Basis: "separate", Period: "2024Q1", Value: 160, Unit: "원"},
			{Company: "KT", Basis: "consolidated", Period: "2025Q1", Value: 400, Unit: "원"},
			{Company: "KT", Basis: "consolidated", Period: "2024Q1", Value: 500, Unit: "원"},
		},
		"asset": {{Company: "SKT", Basis: "consolidated", Period: "2024", Value: 1, Unit: "원", Member: "토지"}},
	}, missing: []map[string]any{{"metric": "rev", "company": "KT", "basis": "consolidated", "period": "2024Q4", "reason": "공시 없음"}}}
	c := f.server(t)
	// 분기만 쓰고, 연결이 기본
	res, err := run(t, c, `{"vars":{"r":{"metric":"rev","companies":["SKT","KT"],"freq":"quarter"}},
		"rows":[{"name":"매출","expr":"r","format":"amount"},{"name":"yoy","expr":"yoy(r)","format":"percent"},{"name":"qoq","expr":"growth(r)","format":"percent"}]}`, Options{})
	if err != nil {
		t.Fatal(err)
	}
	if v := cellOf(res.Rows[0], "SKT", "2025Q1"); v == nil || *v.Value != 300 {
		t.Errorf("연결 값 %+v", res.Rows[0].Cells)
	}
	if cellOf(res.Rows[0], "SKT", "2024") != nil {
		t.Error("연간 값이 섞였습니다")
	}
	if v := cellOf(res.Rows[1], "SKT", "2025Q1"); !near(v.Value, 20) {
		t.Errorf("yoy %+v", v)
	}
	if v := cellOf(res.Rows[1], "KT", "2025Q1"); !near(v.Value, -20) {
		t.Errorf("yoy KT %+v", v)
	}
	if v := cellOf(res.Rows[2], "SKT", "2025Q1"); !near(v.Value, (300.0/260-1)*100) {
		t.Errorf("qoq 는 2024Q4 대비 %+v", v)
	}
	if got := strings.Join(res.Labels, ","); got != "2024Q1,2024Q4,2025Q1" {
		t.Errorf("Labels %s", got)
	}
	if !strings.Contains(strings.Join(res.Warnings, "\n"), "KT 2024Q4(공시 없음)") {
		t.Errorf("없는 칸 경고 %v", res.Warnings)
	}
	// 별도: SKT 는 별도 값을, KT 는 별도가 없어 연결 값을 쓰고 알린다
	res, err = run(t, c, `{"vars":{"r":{"metric":"rev","companies":["SKT","KT"],"freq":"quarter","basis":"separate"}},"rows":[{"name":"매출","expr":"r","format":"amount"}]}`, Options{})
	if err != nil {
		t.Fatal(err)
	}
	if v := cellOf(res.Rows[0], "SKT", "2025Q1"); *v.Value != 200 {
		t.Errorf("별도 값 %+v", v)
	}
	if v := cellOf(res.Rows[0], "KT", "2025Q1"); *v.Value != 400 {
		t.Errorf("KT 대신 값 %+v", v)
	}
	if !strings.Contains(strings.Join(res.Warnings, "\n"), "KT 의 rev 는 별도 값이 하나도 없어 모든 기간에 연결 값을 썼습니다") {
		t.Errorf("basis 경고 %v", res.Warnings)
	}
	// SKT 는 별도 값이 있으므로 별도가 없는 2024Q4 를 연결 값으로 채우지 않고 비운다(한 계열 안에 기준을 섞지 않는다)
	if v := cellOf(res.Rows[0], "SKT", "2024Q4"); v != nil {
		t.Errorf("기준이 섞였습니다 %+v", v)
	}
	if v := cellOf(res.Rows[0], "SKT", "2024Q1"); v == nil || *v.Value != 160 {
		t.Errorf("별도 2024Q1 %+v", v)
	}
	if !strings.Contains(strings.Join(res.Warnings, "\n"), "SKT 의 rev 는 2024Q4 에 별도 값이 없어 그 기간을 비웠습니다(연결 값과 섞지 않습니다)") {
		t.Errorf("비운 기간 경고 %v", res.Warnings)
	}
	// 연간
	res, err = run(t, c, `{"vars":{"r":{"metric":"rev","companies":["SKT"]}},"rows":[{"name":"매출","expr":"r","format":"amount"}]}`, Options{})
	if err != nil || len(res.Rows[0].Cells) != 1 || res.Rows[0].Cells[0].Label != "2024" {
		t.Errorf("연간 %v %+v", err, res)
	}
	// 계정별 지표
	if _, err := run(t, c, `{"vars":{"a":{"metric":"asset","companies":["SKT"]}},"rows":[{"name":"x","expr":"a","format":"amount"}]}`, Options{}); err == nil || !strings.Contains(err.Error(), "계정별") {
		t.Errorf("member %v", err)
	}
	// 모르는 지표 → C001 안내
	if _, err := run(t, c, `{"vars":{"a":{"metric":"zzz"}},"rows":[{"name":"x","expr":"a","format":"amount"}]}`, Options{}); err == nil || !strings.Contains(err.Error(), "list_metric_keys") {
		t.Errorf("C001 %v", err)
	}
	// 값 없음
	if _, err := run(t, c, `{"vars":{"a":{"metric":"rev","companies":["LGU+"]}},"rows":[{"name":"x","expr":"a","format":"amount"}]}`, Options{}); err == nil {
		t.Error("빈 결과를 받았습니다")
	}
}

func TestMetricPeriodLimit(t *testing.T) {
	var vals []metricVal
	for y := 2000; y < 2026; y++ {
		vals = append(vals, metricVal{Company: "SKT", Basis: "consolidated", Period: period{Y: y}.String(), Value: 1, Unit: "원"})
	}
	c := (&fake{metrics: map[string][]metricVal{"rev": vals}}).server(t)
	if _, err := run(t, c, `{"vars":{"r":{"metric":"rev","companies":["SKT"]}},"rows":[{"name":"x","expr":"r","format":"amount"}]}`, Options{}); err == nil || !strings.Contains(err.Error(), "24") {
		t.Errorf("기간 한도 %v", err)
	}
}

func table(unit string) map[string]any {
	return map[string]any{
		"tableId": "20260318000532:D320000", "company": "SKT", "title": "연결 손익계산서", "basis": "연결", "unit": unit,
		"cols": []string{"제41기", "제40기"},
		"rows": []any{
			map[string]any{"r": 3, "label": "매출액", "values": []any{17_099_200, 17_940_600}},
			map[string]any{"r": 12, "label": "영업이익", "values": []any{1_000_000, nil}},
			map[string]any{"r": 13, "label": "주당이익", "values": []any{"1,234", "(56)"}},
			map[string]any{"r": 14, "label": "메모", "values": []any{"해당없음"}},
		},
	}
}

func TestCellUnitsAndCites(t *testing.T) {
	f := &fake{
		tables:  map[string]any{"20260318000532:D320000": table("백만원")},
		metrics: map[string][]metricVal{"rev": {{Company: "SKT", Basis: "consolidated", Period: "2025", Value: 1708, Unit: "억원"}}},
	}
	c := f.server(t)
	res, err := run(t, c, `{"vars":{
		"c1":{"cell":{"tableId":"20260318000532:D320000","row":3,"col":0}},
		"c2":{"cell":{"tableId":"20260318000532:D320000","row":12,"col":0}},
		"rev":{"metric":"rev","companies":["SKT"],"from":"2025","to":"2025"}},
		"rows":[{"name":"매출","expr":"c1","format":"amount"},
		        {"name":"이익률","expr":"c2 / c1 * 100","format":"percent"},
		        {"name":"표 대 지표","expr":"c1 - rev","format":"amount"}]}`, Options{})
	if err != nil {
		t.Fatal(err)
	}
	one := res.Rows[0].Cells[0]
	if one.Company != "" || one.Label != "" || *one.Value != 17_099_200e6 || one.Display != "17조 992억원" {
		t.Errorf("칸 %+v", one)
	}
	if strings.Join(one.Cites, ",") != "[20260318000532:D320000#r3c0]" {
		t.Errorf("cites %v", one.Cites)
	}
	if c := res.Rows[1].Cells[0]; !near(c.Value, 1_000_000.0/17_099_200*100) || len(c.Cites) != 2 {
		t.Errorf("비율 %+v", c)
	}
	// 백만원 표 칸 - 억원 지표: 원으로 맞춰 계산
	if c := cellOf(res.Rows[2], "SKT", "2025"); c == nil || !near(c.Value, 17_099_200e6-1708e8) {
		t.Errorf("단위 맞춤 %+v", res.Rows[2].Cells)
	} else if len(c.Cites) != 1 || len(c.Inputs) != 2 {
		t.Errorf("섞인 칸 근거 %+v", c)
	}
	// 같은 표는 한 번만 읽는다
	n := 0
	for _, p := range f.paths {
		if strings.HasPrefix(p, "/api/v1/filings/tables/") {
			n++
		}
	}
	if n != 1 {
		t.Errorf("표를 %d번 읽었습니다", n)
	}
	var cellIn *Input
	for i := range res.Inputs {
		if res.Inputs[i].Var == "c1" {
			cellIn = &res.Inputs[i]
		}
	}
	if cellIn == nil || cellIn.Kind != KindCell || cellIn.Label != "제41기" || !strings.Contains(cellIn.Source, "매출액") || !strings.Contains(cellIn.Source, "단위 백만원") {
		t.Errorf("칸 입력 %+v", cellIn)
	}
	// 글자 숫자와 괄호 음수 칸. 주당이익 행은 백만원 표 안에 있어도 원 그대로다
	res, err = run(t, c, `{"vars":{"e":{"cell":{"tableId":"20260318000532:D320000","row":13,"col":1}}},"rows":[{"name":"x","expr":"e * 2","format":"amount"}]}`, Options{})
	if err != nil || *res.Rows[0].Cells[0].Value != -112 {
		t.Errorf("괄호 음수 %v %+v", err, res)
	}
	for name, raw := range map[string]string{
		"빈 칸":  `{"row":12,"col":1}`,
		"글자 칸": `{"row":14,"col":0}`,
		"없는 행": `{"row":99,"col":0}`,
		"없는 열": `{"row":3,"col":5}`,
		"없는 표": ``,
	} {
		cell := `{"tableId":"20260318000532:D320000",` + strings.TrimPrefix(raw, "{")
		if raw == "" {
			cell = `{"tableId":"1:D1","row":1,"col":0}`
		}
		if _, err := run(t, c, `{"vars":{"e":{"cell":`+cell+`}},"rows":[{"name":"x","expr":"e","format":"amount"}]}`, Options{}); err == nil {
			t.Errorf("%s: 받았습니다", name)
		}
	}
}

func TestNumberAndInternal(t *testing.T) {
	var reads []string
	o := Options{Internal: func(path string, line int) (string, error) {
		reads = append(reads, path)
		if path == "사업계획.csv" && line == 3 {
			return "2026,매출 목표, (1,234) ,비고", nil
		}
		return "", errors.New("없는 파일")
	}}
	f := &fake{}
	c := f.server(t)
	raw := `{"vars":{
		"goal":{"number":1.2,"unit":"조원","note":"사용자가 말한 내년 매출 목표"},
		"inA":{"internal":{"path":"사업계획.csv","line":3,"text":"(1,234)"},"unit":"백만원"},
		"pct":{"number":25,"unit":"%","note":"목표 이익률"}},
		"rows":[{"name":"합","expr":"goal + inA","format":"amount"},{"name":"이익","expr":"goal * pct / 100","format":"amount"},{"name":"비율","expr":"inA / goal","format":"times"}]}`
	res, err := run(t, c, raw, o)
	if err != nil {
		t.Fatal(err)
	}
	if v := res.Rows[0].Cells[0]; *v.Value != 1.2e12-1234e6 || v.Display != "1조 1,988억원" {
		t.Errorf("합 %+v", v)
	}
	if v := res.Rows[1].Cells[0]; *v.Value != 0.3e12 || v.Display != "3,000억원" {
		t.Errorf("이익 %+v", v)
	}
	if v := res.Rows[2].Cells[0]; v.Display != "-0.00배" && v.Display != "0.00배" {
		t.Errorf("배 %+v", v)
	}
	if len(f.paths) != 0 {
		t.Errorf("서버를 불렀습니다: %v", f.paths)
	}
	kinds := map[string]Input{}
	for _, in := range res.Inputs {
		kinds[in.Var] = in
	}
	if in := kinds["goal"]; in.Kind != KindNumber || !strings.HasPrefix(in.Source, "직접 넣은 값") || in.Display != "1조 2,000억원" {
		t.Errorf("number 입력 %+v", in)
	}
	if in := kinds["inA"]; in.Kind != KindInternal || !strings.HasPrefix(in.Source, "사내 자료") || in.Value != -1234e6 {
		t.Errorf("internal 입력 %+v", in)
	}
	if in := kinds["pct"]; in.Display != "25.0%" {
		t.Errorf("퍼센트 입력 %+v", in)
	}
	if !res.HasInternal() || res.Tool()["internal"] == nil {
		t.Error("사내 자료 표시가 없습니다")
	}
	// 줄에 없는 글
	if _, err := run(t, c, `{"vars":{"i":{"internal":{"path":"사업계획.csv","line":3,"text":"9,999"}}},"rows":[{"name":"x","expr":"i"}]}`, o); err == nil || !strings.Contains(err.Error(), "온전한 숫자로 찾지") {
		t.Errorf("없는 글 %v", err)
	}
	// 폴더 없음
	if _, err := run(t, c, `{"vars":{"i":{"internal":{"path":"사업계획.csv","line":3,"text":"(1,234)"}}},"rows":[{"name":"x","expr":"i"}]}`, Options{}); err == nil || !strings.Contains(err.Error(), "폴더") {
		t.Errorf("폴더 없음 %v", err)
	}
	// 읽기 실패
	if _, err := run(t, c, `{"vars":{"i":{"internal":{"path":"x.csv","line":1,"text":"1"}}},"rows":[{"name":"x","expr":"i"}]}`, o); err == nil {
		t.Error("읽기 실패를 받았습니다")
	}
	// metric 과 섞어도 사내 자료의 글과 경로는 서버로 가지 않는다
	f.metrics = map[string][]metricVal{"rev": annual("rev", map[string][]float64{"SKT": {1e12, 2e12}}, "원")}
	if _, err := run(t, c, `{"vars":{"r":{"metric":"rev","companies":["SKT"]},"i":{"internal":{"path":"사업계획.csv","line":3,"text":"(1,234)"},"unit":"백만원"}},"rows":[{"name":"x","expr":"i / r * 100","format":"percent"}]}`, o); err != nil {
		t.Fatal(err)
	}
	for _, q := range append(append([]string{}, f.queries...), f.paths...) {
		if strings.Contains(q, "1234") || strings.Contains(q, "%EC%82%AC%EC%97%85") || strings.Contains(q, "사업계획") {
			t.Errorf("사내 자료가 요청에 들어갔습니다: %s", q)
		}
	}
	// 서버 없이도 number 만으로 계산한다
	res, err = run(t, nil, `{"vars":{"a":{"number":3,"note":"n"},"b":{"number":4,"note":"n"}},"rows":[{"name":"x","expr":"a / b * 100","format":"percent"}]}`, Options{})
	if err != nil || res.Rows[0].Cells[0].Display != "75.0%" || res.Chart.Type != "lines" {
		t.Errorf("스칼라만 %v %+v", err, res)
	}
	// 서버가 필요한데 없으면 오류
	if _, err := run(t, nil, `{"vars":{"r":{"metric":"rev"}},"rows":[{"name":"x","expr":"r","format":"amount"}]}`, Options{}); err == nil {
		t.Error("서버 없이 metric 을 받았습니다")
	}
}

func TestDimensionChecks(t *testing.T) {
	c := (&fake{}).server(t)
	base := `{"vars":{"a":{"number":1,"unit":"억원","note":"n"},"b":{"number":2,"unit":"억원","note":"n"},"p":{"number":10,"unit":"%","note":"n"},"k":{"number":3,"note":"n"}},"rows":[`
	ok := map[string]string{
		`{"name":"x","expr":"a + b","format":"amount"}`:            "3억원",
		`{"name":"x","expr":"a / b * 100","format":"percent"}`:     "50.0%",
		`{"name":"x","expr":"a * k","format":"amount"}`:            "3억원",
		`{"name":"x","expr":"p + k","format":"percent"}`:           "13.0%",
		`{"name":"x","expr":"share(a, b)","format":"percent"}`:     "50.0%",
		`{"name":"x","expr":"b / a","format":"times"}`:             "2.00배",
		`{"name":"x","expr":"a - a"}`:                              "0원",
		`{"name":"x","expr":"-a","format":"amount"}`:               "-1억원",
		`{"name":"x","expr":"a / (b - b)","format":"percent"}`:     Missing,
		`{"name":"x","expr":"share(a, b - b)","format":"percent"}`: Missing,
		`{"name":"x","expr":"a * a / b","format":"amount"}`:        "5,000만원",
	}
	for row, want := range ok {
		res, err := run(t, c, base+row+`]}`, Options{})
		if err != nil {
			t.Errorf("%s: %v", row, err)
			continue
		}
		if got := res.Rows[0].Cells[0].Display; got != want {
			t.Errorf("%s = %s, want %s", row, got, want)
		}
	}
	bad := map[string]string{
		`{"name":"x","expr":"a + p","format":"amount"}`:        "금액과 비율",
		`{"name":"x","expr":"a / b","format":"amount"}`:        "amount",
		`{"name":"x","expr":"a","format":"percent"}`:           "금액입니다",
		`{"name":"x","expr":"a * b","format":"amount"}`:        "곱한",
		`{"name":"x","expr":"k / a","format":"number"}`:        "나눈",
		`{"name":"x","expr":"share(a, p)","format":"percent"}`: "같은 종류",
		`{"name":"x","expr":"growth(a)","format":"percent"}`:   "기간이 있는 값",
		`{"name":"x","expr":"sum(k)","format":"number"}`:       "기간이 있는 값",
	}
	for row, want := range bad {
		_, err := run(t, c, base+row+`]}`, Options{})
		if err == nil || !strings.Contains(err.Error(), want) {
			t.Errorf("%s: %v (want %q)", row, err, want)
		}
	}
	// 0 나누기는 경고
	res, _ := run(t, c, base+`{"name":"x","expr":"a / (b - b)","format":"percent"}]}`, Options{})
	if len(res.Warnings) == 0 {
		t.Error("0 나누기 경고가 없습니다")
	}
	// 쓰지 않은 값은 읽지 않고 알린다
	if !strings.Contains(strings.Join(res.Warnings, " "), "읽지 않았습니다") {
		t.Errorf("안 쓴 값 경고 %v", res.Warnings)
	}
}

func TestFunctionsOnSeriesEdgeCases(t *testing.T) {
	f := &fake{metrics: map[string][]metricVal{
		"rev": annual("rev", map[string][]float64{"SKT": {-5, 10, 20}, "KT": {0, 0, 0}}, "원"),
		"op":  annual("op", map[string][]float64{"SKT": {1, 2}}, "원"),
	}}
	c := f.server(t)
	res, err := run(t, c, `{"vars":{"r":{"metric":"rev","companies":["SKT","KT"]},"o":{"metric":"op","companies":["SKT","KT"]}},"rows":[
		{"name":"cagr","expr":"cagr(r)","format":"percent"},
		{"name":"growth","expr":"growth(r)","format":"percent"},
		{"name":"평균","expr":"avg(r)","format":"amount"},
		{"name":"합","expr":"r + o","format":"amount"}]}`, Options{})
	if err != nil {
		t.Fatal(err)
	}
	if v := cellOf(res.Rows[0], "SKT", "2021~2023"); v == nil || v.Value != nil {
		t.Errorf("처음 값이 음수인 cagr %+v", res.Rows[0].Cells)
	}
	if v := cellOf(res.Rows[1], "KT", "2022"); v == nil || v.Value != nil {
		t.Errorf("0 대비 growth %+v", v)
	}
	if v := cellOf(res.Rows[2], "SKT", "2021~2023 평균"); v == nil || !near(v.Value, 25.0/3) {
		t.Errorf("avg %+v", res.Rows[2].Cells)
	}
	// 한쪽에만 있는 칸은 값 없음(0 으로 채우지 않음)
	if v := cellOf(res.Rows[3], "SKT", "2023"); v == nil || v.Value != nil {
		t.Errorf("합집합 칸 %+v", res.Rows[3].Cells)
	}
	if v := cellOf(res.Rows[3], "SKT", "2022"); !near(v.Value, 12) {
		t.Errorf("합 %+v", v)
	}
	// cagr 결과에 다시 growth 를 쓸 수 없다
	if _, err := run(t, c, `{"vars":{"r":{"metric":"rev","companies":["SKT"]}},"rows":[{"name":"x","expr":"growth(cagr(r))","format":"percent"}]}`, Options{}); err == nil {
		t.Error("growth(cagr(r)) 를 받았습니다")
	}
}

func TestPeriodHelpers(t *testing.T) {
	p, _ := parsePeriod("2025Q1")
	if p.shift(-1).String() != "2024Q4" || p.shift(-4).String() != "2024Q1" || p.shift(3).String() != "2025Q4" {
		t.Error(p.shift(-1), p.shift(-4), p.shift(3))
	}
	y, _ := parsePeriod("2025")
	if y.shift(-2).String() != "2023" {
		t.Error(y.shift(-2))
	}
	a, _ := parsePeriod("2023Q2")
	if years(a, p) != 1.75 {
		t.Error(years(a, p))
	}
	ls := []string{"2025", "2024Q4", "2021~2025 합계", "", "2024", "2024Q1"}
	sortLabels(ls)
	if strings.Join(ls, ",") != ",2024,2024Q1,2024Q4,2025,2021~2025 합계" {
		t.Error(ls)
	}
	for s, want := range map[string]float64{" 1,234 ": 1234, "(56)": -56, "-3.5": -3.5, "( 1,000 )": -1000} {
		if v, err := parseNumber(s); err != nil || v != want {
			t.Errorf("%q → %v %v", s, v, err)
		}
	}
	for _, s := range []string{"", "abc", "NaN", "()"} {
		if _, err := parseNumber(s); err == nil {
			t.Errorf("%q 를 받았습니다", s)
		}
	}
}

func TestToolShape(t *testing.T) {
	f := &fake{
		tables:  map[string]any{"20260318000532:D320000": table("백만원")},
		metrics: map[string][]metricVal{"rev": annual("rev", map[string][]float64{"SKT": {100e8, 110e8}}, "원")},
	}
	c := f.server(t)
	tools := Tools(c, Options{})
	if len(tools) != 1 || tools[0].Name != "calculate" || tools[0].Schema["type"] != "object" {
		t.Fatalf("도구 %+v", tools)
	}
	for _, w := range []string{"머릿속", "display", "cite", "growth", "cagr", "share", "list_metric_keys", "최대 8개", "최대 6줄", "예:"} {
		if !strings.Contains(tools[0].Description, w) {
			t.Errorf("설명에 %q 가 없습니다", w)
		}
	}
	out, err := tools[0].Run(context.Background(), json.RawMessage(`{"title":"t","vars":{
		"r":{"metric":"rev","companies":["SKT"],"from":"2021","to":"2022"},
		"c":{"cell":{"tableId":"20260318000532:D320000","row":12,"col":0}}},
		"rows":[{"name":"비중","expr":"c / r * 100","format":"percent"},{"name":"매출","expr":"r","format":"amount"}],"chart":{"type":"none"}}`))
	if err != nil {
		t.Fatal(err)
	}
	m := out.(map[string]any)
	b, _ := json.Marshal(m)
	var got struct {
		Title string `json:"title"`
		Rows  []struct {
			Name, Expr, Format string
			Cells              []struct {
				Company, Period, Display string
				Value                    *float64
				Cites                    []string
			}
		}
		Inputs []map[string]any
		Note   string
		Chart  any
	}
	if err := json.Unmarshal(b, &got); err != nil {
		t.Fatal(err)
	}
	if got.Title != "t" || len(got.Rows) != 2 || got.Note == "" || got.Chart != nil {
		t.Errorf("모양 %s", b)
	}
	c0 := got.Rows[0].Cells[1]
	if c0.Company != "SKT" || c0.Period != "2022" || len(c0.Cites) != 1 || c0.Cites[0] != "[20260318000532:D320000#r12c0]" || c0.Display == "" {
		t.Errorf("칸 %+v", c0)
	}
	if v := got.Rows[1].Cells[0]; *v.Value != 100e8 || v.Display != "100억원" {
		t.Errorf("금액 칸 %+v", v)
	}
	var sawCite, sawTable bool
	for _, in := range got.Inputs {
		if in["cite"] != nil {
			sawCite = in["kind"] == "cell"
		}
		if in["tableId"] != nil {
			sawTable = in["kind"] == "metric" && in["cite"] == nil
		}
		for _, k := range []string{"var", "display", "source", "kind"} {
			if in[k] == nil {
				t.Errorf("입력에 %s 가 없습니다 %v", k, in)
			}
		}
	}
	if !sawCite || !sawTable {
		t.Errorf("입력 %v", got.Inputs)
	}
	if len(b) > 4000 {
		t.Errorf("결과가 큽니다: %d바이트", len(b))
	}
	if _, err := tools[0].Run(context.Background(), json.RawMessage(`{"vars":{}}`)); err == nil {
		t.Error("빈 규격을 받았습니다")
	}
}

func TestRunDoesNotMutateSpecAndIsConcurrent(t *testing.T) {
	f := &fake{metrics: map[string][]metricVal{"rev": annual("rev", map[string][]float64{"SKT": {1, 2}}, "원")}}
	c := f.server(t)
	sp := &Spec{Vars: map[string]VarSpec{"r": {Metric: "rev", Companies: []string{"skt"}}}, Rows: []RowSpec{{Name: "x", Expr: "growth(r)", Format: "percent"}}}
	var wg sync.WaitGroup
	for i := 0; i < 4; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			if _, err := Run(context.Background(), c, sp, Options{}); err != nil {
				t.Error(err)
			}
		}()
	}
	wg.Wait()
	if sp.Vars["r"].Companies[0] != "skt" || sp.Vars["r"].Freq != "" {
		t.Errorf("규격이 바뀌었습니다 %+v", sp.Vars["r"])
	}
}

func TestChartAuto(t *testing.T) {
	c := (&fake{}).server(t)
	res, _ := run(t, c, `{"title":"T","vars":{"a":{"number":1,"unit":"원","note":"n"}},"rows":[{"name":"x","expr":"a","format":"amount"}]}`, Options{})
	if res.Chart.Type != "bars" || res.Chart.Title != "T" {
		t.Errorf("%+v", res.Chart)
	}
	res, _ = run(t, c, `{"vars":{"a":{"number":1,"unit":"원","note":"n"}},"rows":[{"name":"x","expr":"a","format":"amount"}],"chart":{"type":"lines","title":"그림"}}`, Options{})
	if res.Chart.Type != "lines" || res.Chart.Title != "그림" || res.Title != "계산" {
		t.Errorf("%+v %s", res.Chart, res.Title)
	}
}

// 원문 표 칸(doc_cell): 칸 글을 다시 읽어 숫자로 바꾸고, 단위는 표의 unit 을 쓴다. text 가 칸과 다르면 받지 않는다.
func TestDocCell(t *testing.T) {
	const id = "dart:20261116002081#t341"
	f := &fake{docs: map[string]any{id: map[string]any{
		"tableId": id, "title": "[87회 회사채]", "unit": "백만원", "origin": "code",
		"rows": [][]string{
			{"채권명", "발행일", "만기일", "발행액"},
			{"SK텔레콤주식회사 제87-1회 무보증사채", "2023.10.18", "2026.10.16", "115,000"},
			{"SK텔레콤주식회사 제87-2회 무보증사채", "2023.10.18", "2028.10.18", "100,000"},
			{"감소분", "", "", "△5,000"},
			{"이자율", "", "", "4.1%"},
		}}}}
	c := f.server(t)
	res, err := run(t, c, `{"vars":{
		"a":{"doc_cell":{"tableId":"`+id+`","row":1,"col":3,"text":"115,000"}},
		"b":{"doc_cell":{"table_id":"`+id+`","row":2,"col":3,"text":"100,000"}},
		"d":{"doc_cell":{"tableId":"`+id+`","row":3,"col":3,"text":"△5,000"}},
		"r":{"doc_cell":{"tableId":"`+id+`","row":4,"col":3,"text":"4.1%"}}},
		"rows":[{"name":"합","expr":"a + b + d","format":"amount"},{"name":"이자율","expr":"r","format":"percent"}]}`, Options{})
	if err != nil {
		t.Fatal(err)
	}
	if v := res.Rows[0].Cells[0].Value; v == nil || *v != 210_000e6 {
		t.Fatalf("합 %+v", res.Rows[0].Cells[0])
	}
	if v := res.Rows[1].Cells[0].Value; v == nil || *v != 4.1 {
		t.Fatalf("이자율 %+v", res.Rows[1].Cells[0])
	}
	var a *Input
	for i := range res.Inputs {
		if res.Inputs[i].Var == "a" {
			a = &res.Inputs[i]
		}
	}
	if a == nil || a.Kind != KindDocCell || a.TableID != id || a.Cite != "" || a.Label != "" ||
		a.Source != "원문 표 · [87회 회사채] · SK텔레콤주식회사 제87-1회 무보증사채 · 발행액 · 단위 백만원" || a.Display != "1,150억원" {
		t.Fatalf("입력 %+v", a)
	}
	// 같은 표는 한 번만 읽는다
	n := 0
	for _, p := range f.paths {
		if strings.HasPrefix(p, "/api/v1/filings/document-tables/") {
			n++
		}
	}
	if n != 1 {
		t.Errorf("원문 표를 %d번 읽었습니다", n)
	}
	// text 가 칸과 다르거나, 숫자가 아닌 칸이거나, 없는 칸이면 계산하지 않는다
	for _, bad := range []string{
		`{"doc_cell":{"tableId":"` + id + `","row":1,"col":3,"text":"15,000"}}`,
		`{"doc_cell":{"tableId":"` + id + `","row":1,"col":1,"text":"2023.10.18"}}`,
		`{"doc_cell":{"tableId":"` + id + `","row":9,"col":3,"text":"1"}}`,
		`{"doc_cell":{"tableId":"` + id + `","row":1,"col":9,"text":"1"}}`,
	} {
		if _, err := run(t, c, `{"vars":{"x":`+bad+`},"rows":[{"name":"x","expr":"x"}]}`, Options{}); err == nil {
			t.Errorf("받았습니다: %s", bad)
		}
	}
	// 머리 행, # 없는 번호, 단위를 덧붙인 것은 규격에서 막는다
	for _, bad := range []string{
		`{"doc_cell":{"tableId":"` + id + `","row":0,"col":3,"text":"발행액"}}`,
		`{"doc_cell":{"tableId":"` + id + `","row":1,"col":3}}`, // 칸의 글(text)이 없으면 행을 잘못 옮겨도 모른다
		`{"doc_cell":{"tableId":"20260318000532:D320000","row":1,"col":3}}`,
		`{"doc_cell":{"tableId":"` + id + `","row":1,"col":3},"unit":"억원"}`,
		`{"cell":{"tableId":"` + id + `","row":1,"col":3}}`,
	} {
		if _, err := Parse(json.RawMessage(`{"vars":{"x":` + bad + `},"rows":[{"name":"x","expr":"x"}]}`)); err == nil {
			t.Errorf("규격을 받았습니다: %s", bad)
		}
	}
	if d := docNumberOK("(1,234)"); d != -1234 {
		t.Errorf("괄호 음수 %v", d)
	}
	if d := docNumberOK("−1,234"); d != -1234 {
		t.Errorf("− 음수 %v", d)
	}
	for _, bad := range []string{"1e3", "0x1p4", "Inf", "-", "12원"} {
		if _, _, err := docNumber(bad); err == nil {
			t.Errorf("숫자로 읽었습니다: %q", bad)
		}
	}
	// 검산하지 않은 값이라는 알림은 늘 붙는다
	found := false
	for _, w := range res.Warnings {
		found = found || strings.Contains(w, "검산하지 않은")
	}
	if !found {
		t.Errorf("검산하지 않은 값이라는 알림이 없습니다: %v", res.Warnings)
	}
}

// 첫 칸이 합쳐진 원문 표는 이름 열을 이어 행을 가른다. 단위를 모르면 알린다.
func TestDocCellMergedLabel(t *testing.T) {
	const id = "dart:20261116002081#t310"
	f := &fake{docs: map[string]any{id: map[string]any{
		"tableId": id, "title": "미상환 잔액", "unit": "", "origin": "code",
		"rows": [][]string{
			{"잔여만기", "잔여만기", "1년 이하", "합 계"},
			{"미상환 잔액", "공모", "1,173,360", "5,153,360"},
			{"미상환 잔액", "합계", "1,173,360", "5,560,880"},
		}}}}
	c := f.server(t)
	res, err := run(t, c, `{"vars":{
		"a":{"doc_cell":{"tableId":"`+id+`","row":1,"col":2,"text":"1,173,360"}},
		"b":{"doc_cell":{"tableId":"`+id+`","row":2,"col":2,"text":"1,173,360"}}},
		"rows":[{"name":"차","expr":"b - a"}]}`, Options{})
	if err != nil {
		t.Fatal(err)
	}
	src := map[string]string{}
	for _, in := range res.Inputs {
		src[in.Var] = in.Source
	}
	if !strings.Contains(src["a"], "미상환 잔액 · 공모 · 1년 이하") || !strings.Contains(src["b"], "미상환 잔액 · 합계 · 1년 이하") {
		t.Fatalf("행 이름이 갈리지 않습니다: %v", src)
	}
	warned := false
	for _, w := range res.Warnings {
		warned = warned || strings.Contains(w, "단위가 적혀 있지 않아")
	}
	if !warned {
		t.Errorf("단위를 모른다는 알림이 없습니다: %v", res.Warnings)
	}
	if got := DocRowLabel([]string{"채권명", "발행일"}, []string{"제87-1회", "2023.10.18"}, 0); got != "제87-1회" {
		t.Errorf("이름 열이 아닌 칸을 이었습니다: %q", got)
	}
}

func docNumberOK(s string) float64 {
	v, _, _ := docNumber(s)
	return v
}
