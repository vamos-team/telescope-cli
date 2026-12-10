package report

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"sync"
	"testing"

	"stella/internal/api"
	"stella/internal/calc"
)

// calcServer 는 주요 지표와 공시 표를 주는 가짜 telescope 다. 받은 요청의 주소를 모두 적어 둔다.
func calcServer(t *testing.T) (*api.Client, func() []string) {
	var mu sync.Mutex
	var seen []string
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		seen = append(seen, r.URL.String())
		mu.Unlock()
		send := func(data any) { _ = json.NewEncoder(w).Encode(map[string]any{"data": data}) }
		switch {
		case r.URL.Path == "/api/v1/financials/metrics":
			q := r.URL.Query()
			vals := map[string]map[string][]float64{ // 억원, 2024·2025
				"rev": {"SKT": {179406, 170992}, "KT": {263870, 280000}},
				"op":  {"SKT": {18234, 10732}, "KT": {8095, 21000}},
			}[q.Get("metrics")]
			if vals == nil {
				w.WriteHeader(400)
				_ = json.NewEncoder(w).Encode(map[string]any{"error": map[string]any{"code": "C001", "message": "bad"}})
				return
			}
			var out []map[string]any
			for _, co := range strings.Split(q.Get("companies"), ",") {
				for i, p := range []string{"2024", "2025"} {
					if v, ok := vals[co]; ok {
						out = append(out, map[string]any{"metric": q.Get("metrics"), "company": co, "basis": "consolidated", "period": p, "value": v[i], "unit": "억원", "tableId": "tbl-" + co + p})
					}
				}
			}
			send(map[string]any{"values": out, "missing": []any{}})
		case r.URL.Path == "/api/v1/filings/tables/tbl-9":
			send(map[string]any{"tableId": "tbl-9", "company": "SKT", "title": "연결 손익계산서", "basis": "연결", "unit": "백만원",
				"cols": []string{"당기", "전기"}, "rows": []map[string]any{
					{"r": 1, "label": "영업수익", "values": []any{17099200, 17940600}},
					{"r": 3, "label": "영업이익", "values": []any{1073215, "1,823,400"}},
				}})
		default:
			w.WriteHeader(404)
			_ = json.NewEncoder(w).Encode(map[string]any{"error": map[string]any{"code": "C002", "message": "없음"}})
		}
	}))
	t.Cleanup(srv.Close)
	return api.New(srv.URL, func() (string, error) { return "test-token", nil }), func() []string {
		mu.Lock()
		defer mu.Unlock()
		return append([]string{}, seen...)
	}
}

var marginSpec = map[string]any{
	"title": "2사 수익성",
	"vars": map[string]any{
		"rev": map[string]any{"metric": "rev", "companies": []string{"SKT", "KT"}, "from": "2024", "to": "2025"},
		"op":  map[string]any{"metric": "op", "companies": []string{"SKT", "KT"}, "from": "2024", "to": "2025"},
	},
	"rows": []map[string]any{
		{"name": "영업이익", "expr": "op", "format": "amount"},
		{"name": "영업이익률", "expr": "op / rev * 100", "format": "percent"},
	},
}

var scalarSpec = map[string]any{
	"title": "목표 대비",
	"vars": map[string]any{
		"c1":   map[string]any{"cell": map[string]any{"tableId": "tbl-9", "row": 3, "col": 0}},
		"goal": map[string]any{"number": 2e12, "unit": "원", "note": "사용자가 말한 내년 목표"},
		"plan": map[string]any{"internal": map[string]any{"path": "사업계획.csv", "line": 3, "text": "1,234"}, "unit": "억원"},
	},
	"rows": []map[string]any{
		{"name": "목표 대비 영업이익", "expr": "c1 / goal * 100", "format": "percent"},
		{"name": "계획 영업이익", "expr": "plan", "format": "amount"},
	},
	"chart": map[string]any{"type": "none"},
}

func TestCalcSpec(t *testing.T) {
	c, _ := calcServer(t)
	b, _ := json.Marshal(marginSpec)
	sp, err := calc.Parse(b)
	if err != nil {
		t.Fatal(err)
	}
	r, err := calc.Run(context.Background(), c, sp, calc.Options{})
	if err != nil {
		t.Fatal(err)
	}
	cs := CalcSpec(r)
	if cs == nil || cs.Kind != "calc" || cs.ChartType != "combo" || cs.Title != "2사 수익성" || cs.Subtitle != "stella 계산 · SKT, KT" || cs.UnitLabel != "억원" || cs.Unit != "eok" {
		t.Fatalf("그림 자료 = %+v", cs)
	}
	if strings.Join(cs.Labels, ",") != "2024,2025" || len(cs.Series) != 4 {
		t.Fatalf("기간·계열 = %v, %d", cs.Labels, len(cs.Series))
	}
	s0, s3 := cs.Series[0], cs.Series[3]
	if s0.Name != "SKT 영업이익" || s0.Mark != "bar" || s0.Axis != "left" || s0.Format != "amount" || *s0.Points[1].Value != 10732 {
		t.Errorf("금액 계열 = %+v", s0)
	}
	if s3.Name != "KT 영업이익률" || s3.Mark != "line" || s3.Axis != "right" || s3.Format != "percent" {
		t.Errorf("비율 계열 = %+v", s3)
	}
	if v := *s3.Points[1].Value; v < 7.49 || v > 7.51 {
		t.Errorf("KT 2025 영업이익률 = %v", v)
	}
	if Draw(cs) == "" {
		t.Error("그림이 그려지지 않음")
	}

	// 선 그림이면 금액도 선이고, 회사가 하나면 계열 이름은 줄 이름만 쓴다.
	one := &calc.Result{Title: "하나", Labels: []string{"2024", "2025"}, Chart: &calc.ChartSpec{Type: "lines"}, Rows: []calc.RowResult{{
		Name: "매출", Format: "amount", Cells: []calc.Cell{{Company: "SKT", Label: "2024", Value: f(1e12), Cites: []string{"[t#r1c0]"}}, {Company: "SKT", Label: "2025"}},
	}}}
	cs = CalcSpec(one)
	if s := cs.Series[0]; s.Name != "매출" || s.Mark != "line" || *s.Points[0].Value != 1e4 || s.Points[1].Value != nil || s.Points[0].Cites[0] != "[t#r1c0]" || cs.Missing != 1 {
		t.Errorf("선 그림 = %+v, 빈 칸 %d", s, cs.Missing)
	}

	// 그림이 없는 결과는 nil 이다.
	if CalcSpec(&calc.Result{}) != nil || CalcSpec(nil) != nil {
		t.Error("그림 없는 결과에 그림 자료가 생김")
	}

	// 계열이 8개를 넘으면 앞 8개만 그리고 경고를 한 번만 더한다.
	many := &calc.Result{Labels: []string{"2025"}, Chart: &calc.ChartSpec{Type: "lines"}}
	for _, name := range []string{"가", "나", "다"} {
		row := calc.RowResult{Name: name, Format: "percent"}
		for _, co := range []string{"SKT", "KT", "LGU+"} {
			row.Cells = append(row.Cells, calc.Cell{Company: co, Label: "2025", Value: f(1)})
		}
		many.Rows = append(many.Rows, row)
	}
	CalcSpec(many)
	if cs = CalcSpec(many); len(cs.Series) != 8 || len(many.Warnings) != 1 || !strings.Contains(many.Warnings[0], "9개 가운데 앞의 8개") {
		t.Errorf("계열 %d개, 경고 %v", len(cs.Series), many.Warnings)
	}
}

func TestWriteReportCalc(t *testing.T) {
	c, seen := calcServer(t)
	dir := t.TempDir()
	if d := os.Getenv("STELLA_SAMPLE_DIR"); d != "" {
		dir = d
	}
	lines := map[string][]string{"사업계획.csv": {"구분,금액", "매출,9,999", "영업이익,\"1,234\"", "끝"}}
	o := Options{Dir: dir, CalcInternal: func(path string, line int) (string, error) {
		ls, ok := lines[path]
		if !ok || line < 1 || line > len(ls) {
			return "", errors.New("없는 줄")
		}
		return ls[line-1], nil
	}, Page: func(context.Context) (*Page, error) {
		return &Page{Name: "통신", Cards: []Source{{Kind: "calc", Text: "계산 카드"}}}, nil
	}}
	res, err := run(t, o, c, map[string]any{"title": "수익성 계산", "lead": "KT 이익률이 올랐습니다 [[이익률]].",
		"sections": []map[string]any{{"title": "계산", "blocks": []map[string]any{
			{"type": "calc", "id": "이익률", "spec": marginSpec, "caption": "두 회사의 이익률입니다."},
			{"type": "calc", "spec": scalarSpec, "view": "table", "title": "목표와 계획"},
		}}}})
	if err != nil {
		t.Fatal(err)
	}
	if res["calcs"] != 2 {
		t.Errorf("결과 = %v", res)
	}
	b, err := os.ReadFile(res["path"].(string))
	if err != nil {
		t.Fatal(err)
	}
	h := string(b)
	for _, want := range []string{
		"사내 자료 포함", // 사내 자료 값으로 계산했다
		`<figure id="ev-1" class="calc">`, `<a class="ref" href="#ev-1">근거 1</a>`, "2사 수익성", "stella 계산 · SKT, KT", `<svg class="chart"`,
		"SKT 영업이익(억원)", "KT 영업이익률(%)", "두 회사의 이익률입니다.",
		"<td class=\"lab\">SKT 영업이익</td><td class=\"n\">1조 8,234억원</td><td class=\"n\">1조 732억원</td>",
		"<td class=\"lab\">KT 영업이익률</td><td class=\"n\">3.1%</td><td class=\"n\">7.5%</td>",
		"<code>영업이익률 = op / rev * 100</code>", "계산에 쓴 값 8개", "telescope 주요 지표 op", "표 tbl-SKT2025",
		// 값 하나짜리 계산: 표 칸, 직접 넣은 값, 사내 자료
		`<figure id="ev-2" class="calc">`, "목표와 계획</span></h3>", `<th class="n">값</th>`, "53.7%", "1,234억원",
		"[tbl-9#r3c0]", "직접 넣은 값 · 사용자가 말한 내년 목표", `<span class="badge">직접 넣은 값</span>`,
		"사내 자료 · 사업계획.csv 3번째 줄", `<span class="badge">사내 자료</span>`,
		"이 보고서에 싣지 않은 카드: 계산 1장",
		// 바닥글과 칸의 자료 줄은 쓴 값의 종류를 그대로 적는다(직접 넣은 값과 사내 자료 값이 섞였다)
		"stella가 telescope의 공개 자료와 사내 자료를 받아 만들었습니다", "계산 칸을 뺀 그림과 표의 숫자는 telescope가 계산한 값 그대로이고",
		"계산 칸의 숫자는 stella가 telescope 값, 직접 넣은 값과 사내 자료 값으로 식대로 계산했으며",
		`자료: 위 "계산에 쓴 값"(telescope 값)을 stella가`, `자료: 위 "계산에 쓴 값"(telescope 값, 직접 넣은 값과 사내 자료 값)을 stella가`,
	} {
		if !strings.Contains(h, want) {
			t.Errorf("보고서에 %q 가 없음", want)
		}
	}
	if strings.Count(h, "<svg") != 1 {
		t.Error("view table 인 계산 칸에 그림이 들어감")
	}
	// 사내 자료의 말과 직접 넣은 값은 telescope 로 가지 않는다.
	for _, u := range seen() {
		for _, bad := range []string{"1,234", "1%2C234", "%EC%82%AC%EC%97%85", "사업계획", "2000000000000", "2e"} {
			if strings.Contains(u, bad) {
				t.Errorf("요청 %q 에 %q 가 들어감", u, bad)
			}
		}
	}
}

func TestWriteReportCalcProblems(t *testing.T) {
	c, _ := calcServer(t)
	dir := t.TempDir()
	cases := []struct {
		block map[string]any
		want  string
	}{
		{map[string]any{"type": "calc", "spec": scalarSpec}, "사내 자료 폴더가 정해지지 않았습니다"},
		{map[string]any{"type": "calc", "spec": map[string]any{"vars": map[string]any{"x": map[string]any{"number": 1, "note": "n"}}, "rows": []map[string]any{{"name": "a", "expr": "x"}}, "chart": map[string]any{"type": "none"}}, "view": "chart"}, "chart.type 이 none"},
		{map[string]any{"type": "calc", "spec": marginSpec, "view": "pie"}, "view 는 chart, table, both"},
		{map[string]any{"type": "calc"}, "spec 에 계산 규격을 넣어 주세요"},
		{map[string]any{"type": "calc", "spec": map[string]any{"vars": map[string]any{"x": map[string]any{"number": 1, "note": "n"}}, "rows": []map[string]any{{"name": "a", "expr": "rev2"}}}}, "rev2"},
	}
	for _, tc := range cases {
		_, err := run(t, Options{Dir: dir}, c, map[string]any{"title": "t", "sections": []map[string]any{{"title": "s", "blocks": []map[string]any{tc.block}}}})
		if err == nil || !strings.Contains(err.Error(), tc.want) || !strings.Contains(err.Error(), "(계산)") {
			t.Errorf("%v: 오류 = %v", tc.block, err)
		}
	}
	if ents, _ := os.ReadDir(dir); len(ents) != 0 {
		t.Errorf("문제가 있는데 파일이 생김: %d개", len(ents))
	}

	// spec 을 JSON 글로 감싸 보내도 받는다.
	b, _ := json.Marshal(marginSpec)
	res, err := run(t, Options{Dir: dir}, c, map[string]any{"title": "t", "sections": []map[string]any{{"title": "s", "blocks": []map[string]any{{"type": "calc", "spec": string(b), "view": "chart"}}}}})
	if err != nil || res["calcs"] != 1 {
		t.Fatalf("글로 감싼 spec: %v %v", res, err)
	}
	h, _ := os.ReadFile(res["path"].(string))
	if strings.Contains(string(h), "사내 자료 포함") || strings.Contains(string(h), "<table class=\"vals\"><thead><tr><th></th>") {
		t.Error("사내 자료가 없는데 표시가 붙었거나, view chart 인데 결과 표가 들어감")
	}
	// telescope 값만 썼으면 바닥글도 telescope 값만 말한다.
	if !strings.Contains(string(h), "계산 칸의 숫자는 stella가 telescope 값으로 식대로 계산했으며") || strings.Contains(string(h), "공개 자료와 사내 자료") || strings.Contains(string(h), "직접 넣은 값과") {
		t.Error("telescope 값만 쓴 계산의 바닥글이 맞지 않음")
	}
}

// 기간 합계·평균·연평균 성장률과 값 하나짜리 줄은 그림의 x 축에 끼지 않고 표에만 보인다.
func TestCalcSpecPeriodsOnly(t *testing.T) {
	c, _ := calcServer(t)
	spec := map[string]any{
		"title": "성장",
		"vars": map[string]any{
			"rev": map[string]any{"metric": "rev", "companies": []string{"SKT", "KT"}, "from": "2024", "to": "2025"},
			"op":  map[string]any{"metric": "op", "companies": []string{"SKT", "KT"}, "from": "2024", "to": "2025"},
		},
		"rows": []map[string]any{
			{"name": "영업이익률", "expr": "op / rev * 100", "format": "percent"},
			{"name": "매출 성장률", "expr": "cagr(rev)", "format": "percent"},
			{"name": "영업이익 합계", "expr": "sum(op)", "format": "amount"},
		},
	}
	b, _ := json.Marshal(spec)
	sp, err := calc.Parse(b)
	if err != nil {
		t.Fatal(err)
	}
	r, err := calc.Run(context.Background(), c, sp, calc.Options{})
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(strings.Join(r.Labels, ","), "~") {
		t.Fatalf("결과에 기간 묶음 칸이 없어 시험이 뜻이 없음: %v", r.Labels)
	}
	cs := CalcSpec(r)
	if strings.Join(cs.Labels, ",") != "2024,2025" {
		t.Errorf("x 축 = %v", cs.Labels)
	}
	if len(cs.Series) != 2 || cs.Series[0].Name != "SKT 영업이익률" || cs.Series[1].Name != "KT 영업이익률" {
		t.Errorf("계열 = %+v", cs.Series)
	}
	// 그림에 금액 줄이 없으니 단위도 비율 하나다.
	if cs.UnitLabel != "" || cs.Series[0].Axis != "left" {
		t.Errorf("단위 %q, 축 %q", cs.UnitLabel, cs.Series[0].Axis)
	}
	if svg := Draw(cs); svg == "" || strings.Contains(svg, "~") {
		t.Error("그림이 없거나 x 축에 기간 묶음이 들어감")
	}
	CalcSpec(r) // 다시 불러도 알림은 한 번
	n := 0
	for _, w := range r.Warnings {
		if strings.Contains(w, "그림에서 빼고 표에만 보였습니다") {
			n++
		}
	}
	if n != 1 {
		t.Errorf("알림 = %v", r.Warnings)
	}

	// 기간별 값이 하나도 없으면 계열 없는 자료가 되고(그림 없음), 표로만 보인다고 알린다.
	only := &calc.Result{Labels: []string{"", "2024~2025"}, Chart: &calc.ChartSpec{Type: "lines"}, Rows: []calc.RowResult{
		{Name: "값", Format: "percent", Cells: []calc.Cell{{Label: "", Value: f(1)}}},
		{Name: "성장률", Format: "percent", Cells: []calc.Cell{{Company: "SKT", Label: "2024~2025", Value: f(2)}}},
	}}
	cs = CalcSpec(only)
	if cs == nil || len(cs.Labels) != 0 || len(cs.Series) != 0 || Draw(cs) != "" {
		t.Errorf("기간 없는 그림 자료 = %+v", cs)
	}
	if len(only.Warnings) != 1 || !strings.Contains(only.Warnings[0], "그림 없이 표로만 보였습니다") {
		t.Errorf("알림 = %v", only.Warnings)
	}
}

// 보고서: 기간이 없는 계산은 view both 면 표만 싣고 알림을 붙이며, view chart 면 표로 바꾸라고 알린다.
func TestWriteReportCalcNoPeriods(t *testing.T) {
	c, _ := calcServer(t)
	dir := t.TempDir()
	spec := map[string]any{
		"vars": map[string]any{"rev": map[string]any{"metric": "rev", "companies": []string{"SKT"}, "from": "2024", "to": "2025"}},
		"rows": []map[string]any{{"name": "매출 성장률", "expr": "cagr(rev)", "format": "percent"}},
	}
	res, err := run(t, Options{Dir: dir}, c, map[string]any{"title": "t", "sections": []map[string]any{{"title": "s", "blocks": []map[string]any{{"type": "calc", "spec": spec}}}}})
	if err != nil {
		t.Fatal(err)
	}
	h, _ := os.ReadFile(res["path"].(string))
	if strings.Contains(string(h), "<svg") || !strings.Contains(string(h), "주의: 기간별 값이 없어 그림 없이 표로만 보였습니다") || !strings.Contains(string(h), "<th class=\"n\">2024~2025</th>") {
		t.Error("기간 없는 계산이 표만으로, 알림과 함께 실리지 않음")
	}
	_, err = run(t, Options{Dir: dir}, c, map[string]any{"title": "t", "sections": []map[string]any{{"title": "s", "blocks": []map[string]any{{"type": "calc", "spec": spec, "view": "chart"}}}}})
	if err == nil || !strings.Contains(err.Error(), "기간별 값이 없어 그림을 그릴 수 없습니다") {
		t.Errorf("view chart 오류 = %v", err)
	}
}

// 선 그림에 금액 줄과 비율 줄이 섞이면 비율은 오른쪽 축에 둔다. 왼쪽 축은 억원, 오른쪽 축은 % 로 적힌다.
func TestCalcSpecLinesMixedAxis(t *testing.T) {
	r := &calc.Result{Labels: []string{"2024", "2025"}, Chart: &calc.ChartSpec{Type: "lines"}, Rows: []calc.RowResult{
		{Name: "매출", Format: "amount", Cells: []calc.Cell{{Company: "SKT", Label: "2024", Value: f(1.5e12)}, {Company: "SKT", Label: "2025", Value: f(1.7e12)}}},
		{Name: "이익률", Format: "percent", Cells: []calc.Cell{{Company: "SKT", Label: "2024", Value: f(7)}, {Company: "SKT", Label: "2025", Value: f(10)}}},
	}}
	cs := CalcSpec(r)
	if a, p := cs.Series[0], cs.Series[1]; a.Mark != "line" || a.Axis != "left" || p.Mark != "line" || p.Axis != "right" {
		t.Fatalf("계열 = %+v / %+v", a, p)
	}
	svg := Draw(cs)
	if !strings.Contains(svg, "%") || !strings.Contains(svg, "15,000") {
		t.Errorf("축 눈금에 억원과 %% 가 함께 보이지 않음")
	}
	// 금액 줄이 없으면 비율은 왼쪽 축에 남는다.
	r.Rows = r.Rows[1:]
	if cs = CalcSpec(r); cs.Series[0].Axis != "left" {
		t.Errorf("금액 없는 선 그림의 축 = %q", cs.Series[0].Axis)
	}
}
