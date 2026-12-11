package web

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os/exec"
	"strings"
	"sync"
	"testing"

	"stella/internal/api"
	"stella/internal/calc"
)

// fakeMetrics 는 주요 지표 경로만 답하는 가짜 telescope 다. 받은 요청의 경로와 질의를 남긴다.
func fakeMetrics(t *testing.T) (*api.Client, *[]string) {
	t.Helper()
	var mu sync.Mutex
	var got []string
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		got = append(got, r.URL.Path+"?"+r.URL.RawQuery)
		mu.Unlock()
		if r.URL.Path != "/api/v1/financials/metrics" {
			w.WriteHeader(404)
			return
		}
		m := r.URL.Query().Get("metrics")
		vals := map[string][]float64{"rev": {100000, 110000}, "op": {10000, 13200}}[m]
		var out []map[string]any
		for _, co := range strings.Split(r.URL.Query().Get("companies"), ",") {
			for i, v := range vals {
				out = append(out, map[string]any{"metric": m, "company": co, "basis": "consolidated", "period": []string{"2024", "2025"}[i],
					"value": v, "unit": "억원", "tableId": "T-" + co})
			}
		}
		_ = json.NewEncoder(w).Encode(map[string]any{"data": map[string]any{"values": out, "missing": []any{}}})
	}))
	t.Cleanup(srv.Close)
	return api.New(srv.URL, func() (string, error) { return "tok", nil }), &got
}

func TestCalcCard(t *testing.T) {
	c, reqs := fakeMetrics(t)
	spec := map[string]any{"title": "영업이익률", "vars": map[string]any{
		"rev":  map[string]any{"metric": "rev", "companies": []any{"SKT", "KT"}, "from": "2024", "to": "2025"},
		"op":   map[string]any{"metric": "op", "companies": []any{"SKT", "KT"}, "from": "2024", "to": "2025"},
		"plan": map[string]any{"internal": map[string]any{"path": "계획.txt", "line": 2, "text": "13,000"}, "unit": "억원"},
	}, "rows": []any{
		map[string]any{"name": "영업이익률", "expr": "op / rev * 100", "format": "percent"},
		map[string]any{"name": "계획 대비", "expr": "op - plan", "format": "amount"},
	}}
	f := &fakePage{stamp: "s1", cards: []any{map[string]any{"card_id": "c-calc", "kind": "calc", "title": "영업이익률", "spec": spec}}}
	runs := 0
	var reads []string
	s, err := Start(Options{ID: "L12345678", Page: f,
		Tool: func(ctx context.Context, name string, args map[string]any) (map[string]any, error) { return nil, nil },
		Dir:  func() string { return "/사내" },
		ReadFile: func(dir, rel string) (string, error) {
			reads = append(reads, dir+"|"+rel)
			return "항목\n영업이익 계획 13,000\n", nil
		},
		Calc: func(ctx context.Context, sp *calc.Spec, o calc.Options) (*calc.Result, error) {
			runs++
			return calc.Run(ctx, c, sp, o)
		},
	})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { s.Close() })
	key := map[string]string{"X-Stella-Key": s.key}
	code, m := call(t, s, "GET", "/api/card?id=c-calc", "", key)
	if code != 200 {
		t.Fatalf("%d %v", code, m)
	}
	k, _ := m["calc"].(map[string]any)
	if k == nil || !strings.HasPrefix(k["svg"].(string), "<svg") || len(k["legend"].([]any)) != 4 {
		t.Fatalf("그림: %v", k)
	}
	if h := k["head"].([]any); len(h) != 2 || h[1] != "2025" {
		t.Errorf("머리줄: %v", h)
	}
	rows := k["rows"].([]any)
	if len(rows) != 4 {
		t.Fatalf("표 줄(줄 2 × 회사 2): %v", rows)
	}
	r0 := rows[0].(map[string]any)
	if r0["name"] != "SKT 영업이익률" || r0["cells"].([]any)[1].(map[string]any)["v"] != "12.0%" {
		t.Errorf("첫 줄: %v", r0)
	}
	r2 := rows[2].(map[string]any)
	if r2["cells"].([]any)[1].(map[string]any)["v"] != "200억원" {
		t.Errorf("계획 대비: %v", r2)
	}
	p := k["preview"].([]any)[0].(map[string]any)
	if last := p["last"].([]any); len(last) != 2 || last[0].(map[string]any)["v"] != "12.0%" || last[0].(map[string]any)["label"] != "2025" {
		t.Errorf("맛보기: %v", p)
	}
	if e := k["exprs"].([]any); len(e) != 2 || e[0].(map[string]any)["expr"] != "op / rev * 100" {
		t.Errorf("식: %v", e)
	}
	var badges []string
	for _, x := range k["inputs"].([]any) {
		badges = append(badges, x.(map[string]any)["badge"].(string))
	}
	if b := strings.Join(badges, ","); !strings.Contains(b, "주요 지표") || !strings.Contains(b, "사내 자료") || k["internal"] != true {
		t.Errorf("쓴 값: %v", k["inputs"])
	}
	// 사내 자료는 이 컴퓨터에서만 읽고, telescope 요청에는 들어가지 않는다.
	if len(reads) != 1 || reads[0] != "/사내|계획.txt" {
		t.Errorf("사내 자료 읽기: %v", reads)
	}
	for _, q := range *reqs {
		if strings.Contains(q, "13") || strings.Contains(q, "plan") || strings.Contains(q, "txt") {
			t.Errorf("사내 자료가 telescope 로 갔습니다: %s", q)
		}
	}
	// 사내 자료 값이 든 계산은 파일이 바뀌면 바로 보이도록 기억해 두지 않고 매번 다시 계산한다.
	call(t, s, "GET", "/api/card?id=c-calc", "", key)
	if runs != 2 || len(reads) != 2 {
		t.Errorf("계산 횟수: %d, 읽기: %d", runs, len(reads))
	}
}

func TestCalcCardErrors(t *testing.T) {
	f := &fakePage{stamp: "s1", cards: []any{
		map[string]any{"card_id": "c-none", "kind": "calc", "title": "x"},
		map[string]any{"card_id": "c-in", "kind": "calc", "title": "x", "spec": map[string]any{
			"vars": map[string]any{"a": map[string]any{"internal": map[string]any{"path": "a.txt", "line": 1, "text": "1"}}},
			"rows": []any{map[string]any{"name": "a", "expr": "a"}}}},
	}}
	dir := ""
	s, err := Start(Options{ID: "L12345678", Page: f,
		Tool:     func(ctx context.Context, name string, args map[string]any) (map[string]any, error) { return nil, nil },
		Dir:      func() string { return dir },
		ReadFile: func(d, rel string) (string, error) { return "1\n", nil },
		Calc: func(ctx context.Context, sp *calc.Spec, o calc.Options) (*calc.Result, error) {
			return calc.Run(ctx, nil, sp, o)
		},
	})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { s.Close() })
	key := map[string]string{"X-Stella-Key": s.key}
	if code, m := call(t, s, "GET", "/api/card?id=c-none", "", key); code != 400 || !strings.Contains(m["error"].(string), "규격") {
		t.Errorf("규격 없음: %d %v", code, m)
	}
	if code, m := call(t, s, "GET", "/api/card?id=c-in", "", key); code != 400 || !strings.Contains(m["error"].(string), "폴더") {
		t.Errorf("폴더 없음: %d %v", code, m)
	}
	dir = "/사내"
	if code, m := call(t, s, "GET", "/api/card?id=c-in", "", key); code != 200 || m["calc"] == nil {
		t.Errorf("폴더를 정한 뒤: %d %v", code, m)
	}
}

// jsFunc 는 app.js 에서 이름 붙은 함수 하나의 소스를 잘라 낸다(두 칸 들여쓴 닫는 괄호까지).
func jsFunc(t *testing.T, js, name string) string {
	t.Helper()
	i := strings.Index(js, "  function "+name+"(")
	if i < 0 {
		t.Fatalf("app.js 에 %s 가 없습니다", name)
	}
	j := strings.Index(js[i:], "\n  }\n")
	if j < 0 {
		t.Fatalf("%s 의 끝을 찾지 못했습니다", name)
	}
	return js[i : i+j+4]
}

// runJS 는 app.js 의 함수 몇 개를 node 로 돌려 expr 의 결과를 JSON 으로 받는다.
func runJS(t *testing.T, names []string, expr string, out any) {
	t.Helper()
	node, err := exec.LookPath("node")
	if err != nil {
		t.Skip("node 가 없어 브라우저 쪽 확인을 건너뜁니다")
	}
	b, err := static.ReadFile("static/app.js")
	if err != nil {
		t.Fatal(err)
	}
	// 회사와 연도는 화면이 telescope 에서 읽어 채운다. 시험에서는 읽어 온 것으로 둔다.
	src := "globalThis.COMPANIES = [\"SKT\", \"KT\", \"LGU+\"]; globalThis.YEARS = [2021, 2022, 2023, 2024, 2025];\n" +
		"function str(v) { return v === undefined || v === null ? \"\" : String(v); }\n"
	for _, n := range names {
		src += jsFunc(t, string(b), n) + "\n"
	}
	src += "process.stdout.write(JSON.stringify(" + expr + "));\n"
	cmd := exec.Command(node, "-e", src)
	res, err := cmd.Output()
	if err != nil {
		t.Fatalf("node: %v\n%s", err, src)
	}
	if err := json.Unmarshal(res, out); err != nil {
		t.Fatalf("%v: %s", err, res)
	}
}

// 찾은 점 9: 맛보기는 줄마다 한 줄이고, 값의 기간이 다르면 하나의 "마지막 기간"으로 묶지 않고 값마다 제 기간을 붙인다.
func TestCalcSnipLineLabels(t *testing.T) {
	var got []map[string]string
	runJS(t, []string{"calcSnipLine"}, `[
		{name: "영업이익률", last: [{company: "SKT", label: "2025", v: "6.3%"}, {company: "KT", label: "2025", v: "8.7%"}, {company: "LGU+", label: "2025", v: "5.8%"}]},
		{name: "영업이익률", last: [{company: "SKT", label: "2025", v: "6.3%"}, {company: "KT", label: "2024", v: "8.7%"}]},
		{name: "매출 연평균 성장률", last: [{company: "", label: "2021~2025", v: "3.1%"}]},
		{name: "계획 대비", last: []},
		{name: "", last: [{label: "", v: "1"}]}
	].map(calcSnipLine)`, &got)
	nb := " "
	want := []map[string]string{
		{"name": "영업이익률", "rest": "2025: SKT" + nb + "6.3% · KT" + nb + "8.7% · LGU+" + nb + "5.8%"},
		{"name": "영업이익률", "rest": "SKT" + nb + "6.3%" + nb + "(2025) · KT" + nb + "8.7%" + nb + "(2024)"},
		{"name": "매출 연평균 성장률", "rest": "2021~2025: 3.1%"},
		{"name": "계획 대비", "rest": "값 없음"},
		{"name": "계산", "rest": "1"},
	}
	if len(got) != len(want) {
		t.Fatalf("%v", got)
	}
	for i := range want {
		if got[i]["name"] != want[i]["name"] || got[i]["rest"] != want[i]["rest"] {
			t.Errorf("%d: %q, 기대 %q", i, got[i], want[i])
		}
	}
}

// 맛보기: 줄마다 따로 보이고, 세 줄을 넘으면 "외 n줄"로 줄이며, 하나의 "마지막 기간" 머리말은 더 쓰지 않는다.
func TestCalcSnipStatic(t *testing.T) {
	b, _ := static.ReadFile("static/app.js")
	js := string(b)
	for _, want := range []string{`pv.slice(0, 3).forEach(function (p) { out.push({ calc: calcSnipLine(p) }); });`, `"외 " + (pv.length - 3) + "줄"`, `if (x.calc) return h("div", { class: "cl"`} {
		if !strings.Contains(js, want) {
			t.Errorf("app.js 에 %q 가 없습니다", want)
		}
	}
	if strings.Contains(js, `"마지막 기간 " + lab`) {
		t.Error("모든 값에 한 기간을 붙이는 머리말이 남아 있습니다")
	}
	c, _ := static.ReadFile("static/app.css")
	if !strings.Contains(string(c), ".card .s .cl { white-space: normal;") {
		t.Error("계산 맛보기 줄이 두 줄까지 감기지 않습니다")
	}
}

// 찾은 점 14: telescope 에서 읽은 값이 없으면 "telescope 에서 다시 읽어" 라고 적지 않는다.
func TestCalcViewRemote(t *testing.T) {
	one := 1.0
	mk := func(kinds ...string) *calc.Result {
		r := &calc.Result{Title: "x", Labels: []string{""}, Rows: []calc.RowResult{{Name: "a", Expr: "a",
			Cells: []calc.Cell{{Value: &one, Display: "1"}}}}}
		for _, k := range kinds {
			r.Inputs = append(r.Inputs, calc.Input{Var: "a", Kind: k, Display: "1"})
		}
		return r
	}
	for _, c := range []struct {
		kinds            []string
		remote, internal bool
	}{
		{[]string{calc.KindNumber}, false, false},
		{[]string{calc.KindNumber, calc.KindInternal}, false, true},
		{[]string{calc.KindMetric}, true, false},
		{[]string{calc.KindCell, calc.KindInternal}, true, true},
	} {
		v := calcView(mk(c.kinds...))
		if (v["remote"] == true) != c.remote || (v["internal"] == true) != c.internal {
			t.Errorf("%v: remote=%v internal=%v", c.kinds, v["remote"], v["internal"])
		}
	}
	var notes []string
	runJS(t, []string{"calcSourceNote"}, `[{}, {internal: true}, {remote: true}, {remote: true, internal: true}].map(calcSourceNote)`, &notes)
	want := []string{
		"카드에는 계산 규격만 있고, 볼 때마다 적어 둔 값과 사내 자료로 계산합니다.",
		"카드에는 계산 규격만 있고, 볼 때마다 적어 둔 값과 사내 자료로 계산합니다. 사내 자료 값은 이 컴퓨터에서만 읽고 telescope 로 보내지 않습니다.",
		"카드에는 계산 규격만 있고, 볼 때마다 telescope 에서 값을 다시 읽어 계산합니다.",
		"카드에는 계산 규격만 있고, 볼 때마다 telescope 에서 값을 다시 읽어 계산합니다. 사내 자료 값은 이 컴퓨터에서만 읽고 telescope 로 보내지 않습니다.",
	}
	for i := range want {
		if i >= len(notes) || notes[i] != want[i] {
			t.Errorf("%d: %v", i, notes)
		}
	}
}

// 펼친 카드는 넓어지는 움직임이 끝난 뒤 판을 옮겨 화면 안에 들인다(카드 자리는 그대로).
func TestExpandEnsureVisibleAfterGrow(t *testing.T) {
	b, _ := static.ReadFile("static/app.js")
	js := string(b)
	fo := jsFunc(t, js, "finishOpen")
	if !strings.Contains(fo, `afterGrow(el, function () { ensureVisible(el, true); })`) {
		t.Errorf("finishOpen 이 너비 움직임 뒤에 판을 옮기지 않습니다:\n%s", fo)
	}
	ag := jsFunc(t, js, "afterGrow")
	for _, want := range []string{`e.propertyName === "width"`, `setTimeout(go, 320)`, `el.classList.contains("open")`} {
		if !strings.Contains(ag, want) {
			t.Errorf("afterGrow 에 %q 가 없습니다", want)
		}
	}
	ev := jsFunc(t, js, "ensureVisible")
	if strings.Contains(ev, ".style.left") || strings.Contains(ev, "c.x") {
		t.Error("ensureVisible 은 카드가 아니라 판만 옮겨야 합니다")
	}
	if !strings.Contains(js, `if (!cardEl._growing) requestAnimationFrame(function () { ensureVisible(cardEl); });`) {
		t.Error("내용이 늦게 와 길어진 카드를 화면 안에 두지 않습니다")
	}
}

// telescope 값만 쓴 계산은 잠시 기억해 두고, 사내 자료 숫자가 바뀌면 다음에 볼 때 바로 줄이 바뀌었다고 알린다.
func TestCalcCardCacheAndChangedInternal(t *testing.T) {
	c, _ := fakeMetrics(t)
	only := map[string]any{"vars": map[string]any{"rev": map[string]any{"metric": "rev", "companies": []any{"SKT"}, "from": "2024", "to": "2025"}},
		"rows": []any{map[string]any{"name": "매출", "expr": "rev", "format": "amount"}}}
	withIn := map[string]any{"vars": map[string]any{"cap": map[string]any{"internal": map[string]any{"path": "회의록.txt", "line": 1, "text": "18"}, "unit": "%"}},
		"rows": []any{map[string]any{"name": "한도", "expr": "cap", "format": "percent"}}}
	f := &fakePage{stamp: "s1", cards: []any{
		map[string]any{"card_id": "c-t", "kind": "calc", "title": "t", "spec": only},
		map[string]any{"card_id": "c-i", "kind": "calc", "title": "i", "spec": withIn},
	}}
	runs := 0
	file := "마케팅비는 매출 대비 18% 이내\n"
	s, err := Start(Options{ID: "L12345678", Page: f,
		Tool:     func(ctx context.Context, name string, args map[string]any) (map[string]any, error) { return nil, nil },
		Dir:      func() string { return "/사내" },
		ReadFile: func(dir, rel string) (string, error) { return file, nil },
		Calc: func(ctx context.Context, sp *calc.Spec, o calc.Options) (*calc.Result, error) {
			runs++
			return calc.Run(ctx, c, sp, o)
		},
	})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { s.Close() })
	key := map[string]string{"X-Stella-Key": s.key}
	call(t, s, "GET", "/api/card?id=c-t", "", key)
	call(t, s, "GET", "/api/card?id=c-t", "", key)
	if runs != 1 {
		t.Errorf("telescope 값만 쓴 계산을 %d번 했습니다", runs)
	}
	if code, m := call(t, s, "GET", "/api/card?id=c-i", "", key); code != 200 || m["calc"] == nil {
		t.Fatalf("%d %v", code, m)
	}
	file = "마케팅비는 매출 대비 20% 이내\n"
	code, m := call(t, s, "GET", "/api/card?id=c-i", "", key)
	b, _ := json.Marshal(m)
	if code == 200 && m["calc"] != nil || !strings.Contains(string(b), "지금 그 줄") || !strings.Contains(string(b), "20%") {
		t.Errorf("바뀐 사내 자료를 알리지 않았습니다: %d %s", code, b)
	}
}
