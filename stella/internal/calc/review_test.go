package calc

import (
	"context"
	"encoding/json"
	"strings"
	"testing"
)

func warnings(r *Result) string { return strings.Join(r.Warnings, "\n") }

// 앞 기간 값이 음수면 증감률의 부호가 거꾸로 나오므로 비우고 알린다.
func TestGrowthNegativeBase(t *testing.T) {
	f := &fake{metrics: map[string][]metricVal{
		"ni": annual("ni", map[string][]float64{"SKT": {-6546, 5382, 6000}}, "원"),
	}}
	c := f.server(t)
	res, err := run(t, c, `{"vars":{"n":{"metric":"ni","companies":["SKT"]}},"rows":[
		{"name":"성장","expr":"growth(n)","format":"percent"},
		{"name":"전년비","expr":"yoy(n)","format":"percent"},
		{"name":"차이","expr":"diff(n)","format":"amount"}]}`, Options{})
	if err != nil {
		t.Fatal(err)
	}
	for _, row := range res.Rows[:2] {
		if v := cellOf(row, "SKT", "2022"); v == nil || v.Value != nil || v.Display != Missing {
			t.Errorf("%s 음수 기준 %+v", row.Name, v)
		}
		if v := cellOf(row, "SKT", "2023"); !near(v.Value, (6000.0/5382-1)*100) {
			t.Errorf("%s 2023 %+v", row.Name, v)
		}
	}
	if v := cellOf(res.Rows[2], "SKT", "2022"); !near(v.Value, 5382+6546) {
		t.Errorf("diff %+v", v)
	}
	if w := warnings(res); !strings.Contains(w, "앞 기간(2021) 값이 음수라 증감률을 낼 수 없어 비웠습니다") || !strings.Contains(w, "diff") {
		t.Errorf("경고 %v", res.Warnings)
	}
}

// 회사마다 값이 있는 기간이 다르거나 서버가 기간을 빼고 주면, 합계·평균에 어느 기간이 빠졌는지 알린다.
func TestSumAvgMissingPeriods(t *testing.T) {
	f := &fake{metrics: map[string][]metricVal{
		"rev": append(annual("rev", map[string][]float64{"SKT": {1, 2, 3, 4, 5}, "KT": {10, 20, 30}}, "원"),
			metricVal{Company: "LGU+", Basis: "consolidated", Period: "2021", Value: 1, Unit: "원"},
			metricVal{Company: "LGU+", Basis: "consolidated", Period: "2025", Value: 1, Unit: "원"}),
	}}
	c := f.server(t)
	res, err := run(t, c, `{"vars":{"r":{"metric":"rev","companies":["SKT","KT","LGU+"]}},"rows":[
		{"name":"합","expr":"sum(r)","format":"amount"},{"name":"평균","expr":"avg(r)","format":"amount"}]}`, Options{})
	if err != nil {
		t.Fatal(err)
	}
	w := warnings(res)
	if strings.Contains(w, `"합" 줄의 SKT`) {
		t.Errorf("SKT 는 빠진 기간이 없습니다 %v", res.Warnings)
	}
	// KT 는 서버가 2024·2025 를 주지 않았다(칸 자체가 없음)
	if !strings.Contains(w, `"합" 줄의 KT 는 2024, 2025 에 값이 없어 그 2개 기간을 빼고 3개 기간(2021, 2022, 2023)으로 합계`) {
		t.Errorf("KT 경고 %v", res.Warnings)
	}
	if !strings.Contains(w, `"평균" 줄의 LGU+ 는 2022, 2023, 2024 에 값이 없어`) {
		t.Errorf("LGU+ 경고 %v", res.Warnings)
	}
	if v := cellOf(res.Rows[0], "KT", "2021~2025 합계"); v == nil || !near(v.Value, 60) {
		t.Errorf("KT 합 %+v", res.Rows[0].Cells)
	}
	// 어느 회사에도 없는 기간도 범위 안이면 빠진 것으로 센다
	f.metrics["rev"] = []metricVal{
		{Company: "SKT", Basis: "consolidated", Period: "2021", Value: 1, Unit: "원"},
		{Company: "SKT", Basis: "consolidated", Period: "2023", Value: 1, Unit: "원"},
	}
	res, err = run(t, c, `{"vars":{"r":{"metric":"rev","companies":["SKT"]}},"rows":[{"name":"합","expr":"sum(r)","format":"amount"}]}`, Options{})
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(warnings(res), "SKT 는 2022 에 값이 없어") {
		t.Errorf("가운데 빠진 기간 %v", res.Warnings)
	}
	if got := spanPeriods([]string{"2024Q3", "2025Q2"}); strings.Join(got, ",") != "2024Q3,2024Q4,2025Q1,2025Q2" {
		t.Errorf("분기 범위 %v", got)
	}
}

// 사내 자료의 글은 그 줄에 숫자 하나로 온전히 있어야 한다.
func TestInternalWholeNumber(t *testing.T) {
	cases := []struct {
		line, text string
		ok         bool
	}{
		{"매출,12,345,비고", "2,345", false},
		{"매출,12,345,비고", "12,345", true},
		{"손실 (1,234) 백만원", "1,234", false},
		{"손실 (1,234) 백만원", "(1,234)", true},
		{"차이 -500", "500", false},
		{"차이 -500", "-500", true},
		{"매출,11,234", "1,234", false},
		{"매출,11,234", "234", false},
		{"매출,11,234", "1", false},
		{"매출,11,234", "11", false},
		{"매출,11,234", "11,234", true},
		{"단가 1.5", "1", false},
		{"단가 1.5", "1.5", true},
		{"목표는 1,234.", "1,234", true},
		{"500 그리고 1500", "500", true},
		{"1500", "500", false},
		{"x", "", false},
	}
	for _, c := range cases {
		if got := numberAt(c.line, c.text); got != c.ok {
			t.Errorf("numberAt(%q, %q) = %v, want %v", c.line, c.text, got, c.ok)
		}
	}
	o := Options{Internal: func(string, int) (string, error) { return "매출,12,345,비고", nil }}
	if _, err := run(t, nil, `{"vars":{"i":{"internal":{"path":"a.csv","line":1,"text":"2,345"}}},"rows":[{"name":"x","expr":"i"}]}`, o); err == nil || !strings.Contains(err.Error(), "숫자 전체") {
		t.Errorf("일부 숫자를 받았습니다 %v", err)
	}
	res, err := run(t, nil, `{"vars":{"i":{"internal":{"path":"a.csv","line":1,"text":" 12,345 "}}},"rows":[{"name":"x","expr":"i"}]}`, o)
	if err != nil || *res.Rows[0].Cells[0].Value != 12345 {
		t.Errorf("온전한 숫자 %v %+v", err, res)
	}
}

func epsTable() map[string]any {
	return map[string]any{
		"tableId": "E1", "company": "SKT", "title": "주당이익", "basis": "연결", "unit": "백만원",
		"cols": []string{"당기"},
		"rows": []any{
			map[string]any{"r": 1, "label": "당기순이익", "values": []any{1_000_000}},
			map[string]any{"r": 2, "label": "가중평균유통보통주식수", "values": []any{"200,000,000"}},
			map[string]any{"r": 3, "label": "기본주당이익", "values": []any{5000}},
			map[string]any{"r": 4, "label": "부채비율", "values": []any{120.5}},
			map[string]any{"r": 5, "label": "보통주 당기순이익", "values": []any{900_000}},
		},
	}
}

// 금액 표 안의 주당 금액·주식 수·비율 행은 표의 단위를 따르지 않는다.
func TestCellRowUnits(t *testing.T) {
	c := (&fake{tables: map[string]any{"E1": epsTable()}}).server(t)
	res, err := run(t, c, `{"vars":{
		"ni":{"cell":{"tableId":"E1","row":1,"col":0}},
		"sh":{"cell":{"tableId":"E1","row":2,"col":0}},
		"eps":{"cell":{"tableId":"E1","row":3,"col":0}},
		"debt":{"cell":{"tableId":"E1","row":4,"col":0}},
		"cni":{"cell":{"tableId":"E1","row":5,"col":0}},
		"price":{"number":80000,"unit":"원","note":"주가"}},
		"rows":[{"name":"주당이익","expr":"ni / sh","format":"amount"},
		        {"name":"시가총액","expr":"sh * price","format":"amount"},
		        {"name":"PER","expr":"price / eps","format":"times"},
		        {"name":"부채비율","expr":"debt","format":"percent"},
		        {"name":"보통주 순이익","expr":"cni","format":"amount"}]}`, Options{})
	if err != nil {
		t.Fatal(err)
	}
	want := map[string]string{"주당이익": "5,000원", "시가총액": "16조원", "PER": "16.00배", "부채비율": "120.5%", "보통주 순이익": "9,000억원"}
	for _, row := range res.Rows {
		if got := row.Cells[0].Display; got != want[row.Name] {
			t.Errorf("%s = %s, want %s", row.Name, got, want[row.Name])
		}
	}
	in := map[string]Input{}
	for _, x := range res.Inputs {
		in[x.Var] = x
	}
	if x := in["sh"]; x.Unit != "주" || x.Format != FormatNumber || x.Display != "200,000,000주" || !strings.Contains(x.Source, "단위 주") {
		t.Errorf("주식 수 %+v", x)
	}
	if x := in["eps"]; x.Unit != "원" || x.Value != 5000 {
		t.Errorf("주당이익 %+v", x)
	}
	if x := in["ni"]; x.Unit != "백만원" || x.Value != 1e12 {
		t.Errorf("순이익 %+v", x)
	}
	if x := in["debt"]; x.Unit != "%" || x.Format != FormatPercent {
		t.Errorf("비율 %+v", x)
	}
}

// % 값(퍼센트 포인트)을 비율처럼 쓰면 알린다.
func TestPercentPointWarnings(t *testing.T) {
	c := (&fake{}).server(t)
	base := `{"vars":{"goal":{"number":100,"unit":"억원","note":"n"},"g":{"number":5,"unit":"%","note":"n"},"k":{"number":2,"note":"n"},"h":{"number":3,"unit":"%","note":"n"}},"rows":[`
	cases := []struct {
		row  string
		warn bool
	}{
		{`{"name":"x","expr":"goal * (1 + g)","format":"amount"}`, true},
		{`{"name":"x","expr":"goal * (1 + g / 100)","format":"amount"}`, false},
		{`{"name":"x","expr":"goal * g","format":"amount"}`, true},
		{`{"name":"x","expr":"goal * g / 100","format":"amount"}`, false},
		{`{"name":"x","expr":"g * goal / 100","format":"amount"}`, false},
		{`{"name":"x","expr":"goal * g * 0.01","format":"amount"}`, false},
		{`{"name":"x","expr":"-g * goal","format":"amount"}`, true},
		{`{"name":"x","expr":"g + k","format":"percent"}`, true},
		{`{"name":"x","expr":"g - h","format":"percent"}`, false},
		{`{"name":"x","expr":"g * 2 + h","format":"percent"}`, false},
		{`{"name":"x","expr":"goal / 100 * 3","format":"amount"}`, false},
		{`{"name":"x","expr":"goal * k","format":"amount"}`, false},
	}
	for _, cs := range cases {
		res, err := run(t, c, base+cs.row+`]}`, Options{})
		if err != nil {
			t.Errorf("%s: %v", cs.row, err)
			continue
		}
		got := strings.Contains(warnings(res), "퍼센트 포인트")
		if got != cs.warn {
			t.Errorf("%s: 알림 %v, want %v (%v)", cs.row, got, cs.warn, res.Warnings)
		}
	}
	// 지표의 % 값과 growth 의 결과도 같은 규칙이다
	f := &fake{metrics: map[string][]metricVal{
		"rev": annual("rev", map[string][]float64{"SKT": {100, 110}}, "원"),
		"m":   annual("m", map[string][]float64{"SKT": {10, 11}}, "%"),
	}}
	c = f.server(t)
	for row, warn := range map[string]bool{
		`{"name":"x","expr":"rev * m","format":"amount"}`:                       true,
		`{"name":"x","expr":"rev * m / 100","format":"amount"}`:                 false,
		`{"name":"x","expr":"rev * growth(rev)","format":"amount"}`:             true,
		`{"name":"x","expr":"rev * (1 + growth(rev) / 100)","format":"amount"}`: false,
		`{"name":"x","expr":"m - growth(rev)","format":"percent"}`:              false,
		`{"name":"x","expr":"rev / lag(rev, 1) * 100 - m","format":"percent"}`:  false,
	} {
		res, err := run(t, c, `{"vars":{"rev":{"metric":"rev","companies":["SKT"]},"m":{"metric":"m","companies":["SKT"]}},"rows":[`+row+`]}`, Options{})
		if err != nil {
			t.Errorf("%s: %v", row, err)
			continue
		}
		if got := strings.Contains(warnings(res), "퍼센트 포인트"); got != warn {
			t.Errorf("%s: 알림 %v, want %v (%v)", row, got, warn, res.Warnings)
		}
	}
	if !strings.Contains(Description, "퍼센트 포인트") || !strings.Contains(Description, "rev * (1 + g / 100)") {
		t.Error("설명에 % 값 규칙이 없습니다")
	}
}

// telescope 가 계산한 지표 값은 근거 칸이 없다고 표시하고, 지표는 사람이 읽는 이름으로 보인다.
func TestDerivedMetricAndNames(t *testing.T) {
	f := &fake{
		keys: []map[string]any{{"id": "op", "name": "영업이익", "kind": "flow"}, {"id": "rev", "name": "매출액", "kind": "flow"}},
		metrics: map[string][]metricVal{
			"op": {
				{Company: "SKT", Basis: "consolidated", Period: "2024", Value: 10, Unit: "억원", TableID: "TA"},
				{Company: "SKT", Basis: "consolidated", Period: "2025", Value: 12, Unit: "억원",
					Derived: map[string]any{"op": "sub", "expr": "연간 - 1~3분기", "inputs": []any{map[string]any{"tableId": "TX"}, map[string]any{"tableId": "TY"}, map[string]any{"tableId": "TX"}}}},
			},
			"rev": annual("rev", map[string][]float64{"SKT": {100, 120}}, "억원"),
		},
	}
	c := f.server(t)
	tools := Tools(c, Options{})
	out, err := tools[0].Run(context.Background(), json.RawMessage(`{"vars":{"o":{"metric":"op","companies":["SKT"],"from":"2024","to":"2025"},"r":{"metric":"rev","companies":["SKT"]}},
		"rows":[{"name":"이익률","expr":"o / r * 100","format":"percent"}]}`))
	if err != nil {
		t.Fatal(err)
	}
	b, _ := json.Marshal(out)
	var got struct {
		Inputs []map[string]any
		Note   string
	}
	_ = json.Unmarshal(b, &got)
	var derived, plain map[string]any
	for _, in := range got.Inputs {
		if in["var"] == "o" && in["period"] == "2025" {
			derived = in
		}
		if in["var"] == "o" && in["period"] == "2024" {
			plain = in
		}
	}
	if derived == nil || derived["derived"] == nil || derived["tableId"] != nil || derived["cite"] != nil {
		t.Errorf("계산한 값 %v", derived)
	}
	if df, _ := derived["derivedFrom"].([]any); len(df) != 2 || df[0] != "TX" || df[1] != "TY" {
		t.Errorf("derivedFrom %v", derived["derivedFrom"])
	}
	if src, _ := derived["source"].(string); !strings.Contains(src, "telescope 주요 지표 영업이익") || !strings.Contains(src, "근거 칸 없음") {
		t.Errorf("출처 %v", derived["source"])
	}
	if plain == nil || plain["tableId"] != "TA" || plain["derived"] != nil {
		t.Errorf("표에서 읽은 값 %v", plain)
	}
	if !strings.Contains(got.Note, "derived") || !strings.Contains(Description, "derived") {
		t.Errorf("안내에 derived 가 없습니다 %s", got.Note)
	}
	n := 0
	for _, p := range f.paths {
		if p == "/api/v1/financials/metrics/keys" {
			n++
		}
	}
	if n != 1 {
		t.Errorf("이름 목록을 %d번 읽었습니다", n)
	}
	// 이름 목록을 못 읽으면 번호를 그대로 쓴다
	f.keys = nil
	res, err := run(t, c, `{"vars":{"o":{"metric":"op","companies":["SKT"]}},"rows":[{"name":"x","expr":"o","format":"amount"}]}`, Options{})
	if err != nil {
		t.Fatal(err)
	}
	if src := res.Inputs[0].Source; !strings.HasPrefix(src, "telescope 주요 지표 op") {
		t.Errorf("대신 쓴 이름 %s", src)
	}
	// 이름 목록은 지표를 쓸 때만 읽는다
	f.mu.Lock()
	f.paths = nil
	f.mu.Unlock()
	if _, err := run(t, c, `{"vars":{"a":{"number":1,"note":"n"}},"rows":[{"name":"x","expr":"a"}]}`, Options{}); err != nil || len(f.paths) != 0 {
		t.Errorf("지표 없이 서버를 불렀습니다 %v %v", err, f.paths)
	}
}

// 음수 표시가 겹친 글은 뒤집어 양수로 읽지 않고 받지 않는다.
func TestDoubleNegativeRefused(t *testing.T) {
	for _, s := range []string{"(-879)", "(+879)", "( -1,234 )"} {
		if v, err := parseNumber(s); err == nil {
			t.Errorf("parseNumber(%q) = %v, 받지 않아야 합니다", s, v)
		}
	}
	for _, s := range []string{"△(879)", "△-879", "−(1,234)", "(-879)"} {
		if v, _, err := docNumber(s); err == nil {
			t.Errorf("docNumber(%q) = %v, 받지 않아야 합니다", s, v)
		}
	}
	for s, want := range map[string]float64{"(879)": -879, "△1,234": -1234, "−1,234": -1234, "-879": -879, "1,234.5": 1234.5} {
		if v, _, err := docNumber(s); err != nil || v != want {
			t.Errorf("docNumber(%q) = %v, %v (원하는 값 %v)", s, v, err, want)
		}
	}
}

// 음수 표시가 붙은 숫자에서 숫자만 떼어 양수로 읽지 못한다.
func TestNumberAtKeepsNegativeMark(t *testing.T) {
	for _, line := range []string{"영업손실 △1,234", "영업손실 △ 1,234", "영업손실 −1,234", "영업손실 ▲1,234", "영업손실 (1,234)", "영업손실 -1,234"} {
		if numberAt(line, "1,234") {
			t.Errorf("%q 에서 1,234 만 떼어 읽었습니다", line)
		}
	}
	for line, text := range map[string]string{"영업손실 △1,234": "△1,234", "매출 1,234 백만원": "1,234", "영업손실 −1,234": "−1,234"} {
		if !numberAt(line, text) {
			t.Errorf("%q 에서 %q 를 찾지 못했습니다", line, text)
		}
	}
}

// CSV·TSV 는 칸으로 나눠 맞춘다. 앞 칸 숫자와 쉼표로 붙은 값(4.146,40 의 40)도 온전한 칸이면 받는다.
func TestDelimitedCellAt(t *testing.T) {
	line := `목업,2026-12-15,KT,공모 제199-2회,2026-07-10,4.146,40,입금 확인,"1,234",목업 자료`
	if numberAt(line, "40") {
		t.Fatal("numberAt 이 40 을 받으면 이 테스트의 전제가 바뀐 것입니다")
	}
	for text, want := range map[string]bool{"40": true, "4.146": true, "1,234": true, "234": false, "4": false, "146,40": false} {
		if got := delimitedCellAt("장부.csv", line, text); got != want {
			t.Errorf("delimitedCellAt(csv, %q) = %v, want %v", text, got, want)
		}
	}
	if !delimitedCellAt("a/장부.TSV", "KT\t4.146\t40", "40") {
		t.Error("TSV 칸 40 을 찾지 못했습니다")
	}
	if delimitedCellAt("메모.txt", line, "40") {
		t.Error("CSV·TSV 가 아닌 파일은 칸으로 나누지 않아야 합니다")
	}
}

// 회사 이름의 (주)와 이름 중간의 % 는 단위 표기가 아니다. 금액 행은 표의 단위를 따른다.
func TestRowUnitOnlyAtNameEnd(t *testing.T) {
	money := units["백만원"]
	for _, label := range []string{"SK브로드밴드(주)", "(주)가나통신", "제87-1회 무보증사채(3.20%)", "지분 20% 이상 관계기업투자", "차입금(이자율 3%~5%)"} {
		if _, name, ok := rowUnit(label, money); ok {
			t.Errorf("%q 를 %s 행으로 봤습니다. 금액 행입니다", label, name)
		}
	}
	for label, want := range map[string]string{"가중평균유통보통주식수(주)": "주", "유통주식수 (주)": "주", "발행주식의 수": "주", "영업이익률(%)": "%", "부채비율": "%", "배당성향 %": "%", "기본주당이익": "원"} {
		if _, name, ok := rowUnit(label, money); !ok || name != want {
			t.Errorf("rowUnit(%q) = %q, %v (원하는 값 %q)", label, name, ok, want)
		}
	}
}

// percent 는 값을 그대로 % 로 적으므로, 100 을 곱하지 않은 비율에는 100배 작게 보인다고 알린다.
func TestPercentWithoutTimes100Warns(t *testing.T) {
	f := &fake{metrics: map[string][]metricVal{
		"rev": annual("rev", map[string][]float64{"SKT": {100, 110}}, "원"),
		"op":  annual("op", map[string][]float64{"SKT": {10, 11}}, "원"),
	}}
	c := f.server(t)
	vars := `"vars":{"rev":{"metric":"rev","companies":["SKT"],"from":"2021","to":"2022"},"op":{"metric":"op","companies":["SKT"],"from":"2021","to":"2022"}}`
	res, err := run(t, c, `{`+vars+`,"rows":[{"name":"이익률","expr":"op / rev","format":"percent"}]}`, Options{})
	if err != nil {
		t.Fatal(err)
	}
	if w := strings.Join(res.Warnings, "\n"); !strings.Contains(w, "* 100") || !strings.Contains(w, "이익률") {
		t.Errorf("100 을 곱하지 않은 percent 에 경고가 없습니다: %v", res.Warnings)
	}
	for _, expr := range []string{"op / rev * 100", "growth(rev)", "share(op, rev)"} {
		res, err := run(t, c, `{`+vars+`,"rows":[{"name":"이익률","expr":"`+expr+`","format":"percent"}]}`, Options{})
		if err != nil {
			t.Fatalf("%s: %v", expr, err)
		}
		if w := strings.Join(res.Warnings, "\n"); strings.Contains(w, "식에 * 100") {
			t.Errorf("%s: 맞게 쓴 식에 경고가 붙었습니다: %v", expr, res.Warnings)
		}
	}
}
