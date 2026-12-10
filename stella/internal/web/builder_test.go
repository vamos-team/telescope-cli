package web

import (
	"encoding/json"
	"strings"
	"testing"

	"stella/internal/calc"
)

// 비교·시각화 창이 만드는 계산 규격을 node 로 만들어 보고, 그 규격을 calc.Parse 가 받는지까지 본다.
var builderFns = []string{"isDocTable", "periodParam", "periodWord", "newSlot", "slotName", "varOf", "cmpTemplates", "cmpTitle", "cmpSpec", "vizTitle", "vizSpec", "dashMetric", "prefillSlots"}

const builderPrelude = `((function () {
	function m(id, name, extra) { var s = newSlot("metric"); s.metric = id; s.mname = name; s.from = "2022"; s.to = "2025"; return Object.assign(s, extra || {}); }
	function cell(t, r, c, name) { var s = newSlot("cell"); s.cell = { tableId: t, row: r, col: c, rowName: name }; return s; }
	function num(v, unit, note) { var s = newSlot("number"); s.number = v; s.unit = unit; s.note = note; return s; }
	globalThis.m = m; globalThis.cell = cell; globalThis.num = num;
})(), `

type built struct {
	Spec json.RawMessage `json:"spec"`
	Err  string          `json:"err"`
	Note string          `json:"note"`
}

func TestBuilderPeriod(t *testing.T) {
	var got []string
	runJS(t, builderFns, `[periodParam("2026", ""), periodParam("2026", "3"), periodParam("", "1"), periodParam("", ""),
		periodWord("2026"), periodWord("2026Q3"), periodWord("Q1"), periodWord(""), periodWord("x")]`, &got)
	want := []string{"2026", "2026Q3", "1분기", "", "2026년", "2026년 3분기", "1분기", "", ""}
	if strings.Join(got, "|") != strings.Join(want, "|") {
		t.Errorf("%q, 기대 %q", got, want)
	}
}

func parseOK(t *testing.T, name string, b built) *calc.Spec {
	t.Helper()
	if b.Err != "" {
		t.Fatalf("%s: 오류 %q", name, b.Err)
	}
	sp, err := calc.Parse(b.Spec)
	if err != nil {
		t.Fatalf("%s: calc.Parse 가 받지 않습니다: %v\n%s", name, err, b.Spec)
	}
	return sp
}

func TestCompareTemplates(t *testing.T) {
	var got map[string]built
	runJS(t, builderFns, builderPrelude+`(function () {
		var out = {};
		["ratio", "diff", "share", "growth", "yoy", "cagr"].forEach(function (k) {
			out[k] = cmpSpec({ tpl: k, slots: [m("op", "영업이익"), m("rev", "매출")], chart: "bars", title: "" });
		});
		out.custom = cmpSpec({ tpl: "custom", slots: [m("op", "영업이익"), m("rev", "매출")], expr: "(A - B) / B * 100", fmt: "percent", chart: "none", title: "내 식" });
		out.customA = cmpSpec({ tpl: "custom", slots: [m("op", "영업이익"), num("", "", "")], expr: "yoy(A)", fmt: "", chart: "bars", title: "" });
		out.cells = cmpSpec({ tpl: "ratio", slots: [cell("T1", 4, 0, "영업이익"), cell("T2", 2, 1, "매출액")], chart: "bars", title: "" });
		out.plan = cmpSpec({ tpl: "ratio", slots: [m("op", "영업이익", { companies: ["KT"] }), num("1,250", "억원", "2026 사업계획")], chart: "bars", title: "" });
		out.growthCell = cmpSpec({ tpl: "growth", slots: [cell("T1", 4, 0, "영업이익"), m("rev", "매출")], chart: "bars", title: "" });
		out.noNote = cmpSpec({ tpl: "ratio", slots: [m("op", "영업이익"), num("10", "억원", " ")], chart: "bars", title: "" });
		out.noRow = cmpSpec({ tpl: "diff", slots: [cell("T1", null, 0, ""), m("rev", "매출")], chart: "bars", title: "" });
		out.noVar = cmpSpec({ tpl: "custom", slots: [m("op", "영업이익"), m("rev", "매출")], expr: "1 + 2", chart: "bars", title: "" });
		out.noCo = cmpSpec({ tpl: "ratio", slots: [m("op", "영업이익", { companies: [] }), m("rev", "매출")], chart: "bars", title: "" });
		return out;
	})())`, &got)

	want := map[string]struct {
		expr, format, chart, title string
		rows                       int
	}{
		"ratio":  {"A / B * 100", "percent", "bars", "영업이익 ÷ 매출 비교", 1},
		"diff":   {"A - B", "", "bars", "영업이익 − 매출 비교", 1},
		"share":  {"share(A, B)", "percent", "bars", "영업이익 비중 · 매출 비교", 1},
		"growth": {"growth(A)", "percent", "combo", "영업이익 증감률 비교", 2},
		"yoy":    {"yoy(A)", "percent", "combo", "영업이익 전년 대비 비교", 2},
		"cagr":   {"cagr(A)", "percent", "combo", "영업이익 연평균 성장률 비교", 2},
		"custom": {"(A - B) / B * 100", "percent", "none", "내 식", 1},
	}
	for k, w := range want {
		sp := parseOK(t, k, got[k])
		last := sp.Rows[len(sp.Rows)-1]
		if len(sp.Rows) != w.rows || last.Expr != w.expr || last.Format != w.format || sp.Chart == nil || sp.Chart.Type != w.chart || sp.Title != w.title {
			t.Errorf("%s: rows=%d %q %q chart=%v title=%q", k, len(sp.Rows), last.Expr, last.Format, sp.Chart, sp.Title)
		}
		if sp.Vars["A"].Metric != "op" {
			t.Errorf("%s: A 가 영업이익이 아닙니다 %+v", k, sp.Vars["A"])
		}
		if _, hasB := sp.Vars["B"]; hasB != (w.rows == 1) {
			t.Errorf("%s: B 를 쓰는지가 맞지 않습니다", k)
		}
	}
	if sp := parseOK(t, "customA", got["customA"]); len(sp.Vars) != 1 {
		t.Errorf("식에 쓰지 않은 B 는 넣지 않습니다: %v", sp.Vars)
	}
	if sp := parseOK(t, "cells", got["cells"]); sp.Vars["A"].Cell == nil || sp.Vars["A"].Cell.TableID != "T1" || sp.Vars["A"].Cell.Row != 4 || sp.Vars["B"].Cell.Col != 1 || sp.Rows[0].Name != "영업이익 ÷ 매출액" {
		t.Errorf("표 칸: %+v %+v", sp.Vars, sp.Rows)
	}
	if sp := parseOK(t, "plan", got["plan"]); sp.Vars["B"].Number == nil || *sp.Vars["B"].Number != 1250 || sp.Vars["B"].Unit != "억원" || sp.Vars["B"].Note != "2026 사업계획" || sp.Vars["A"].Companies[0] != "KT" {
		t.Errorf("직접 넣은 값: %+v", sp.Vars)
	}
	for k, want := range map[string]string{"growthCell": "주요 지표로만", "noNote": "B: 직접 넣은 값은 어디서 온 값인지", "noRow": "A: 표에서 행을", "noVar": "A 나 B", "noCo": "A: 회사를"} {
		if !strings.Contains(got[k].Err, want) {
			t.Errorf("%s: %q 에 %q 가 없습니다", k, got[k].Err, want)
		}
	}
}

func TestVizSpec(t *testing.T) {
	var got map[string]built
	runJS(t, builderFns, builderPrelude+`(function () {
		return {
			auto: vizSpec({ slots: [m("rev", "매출"), m("op", "영업이익")], chart: "auto", growth: false, title: "" }),
			lines: vizSpec({ slots: [m("rev", "매출"), cell("T1", 3, 0, "매출액"), num("5", "%", "목표 성장률")], chart: "lines", growth: true, title: "" }),
			many: vizSpec({ slots: [m("rev", "매출"), m("op", "영업이익"), m("ni", "당기순이익"), m("rev", "매출", { companies: ["KT"] })], chart: "combo", growth: true, title: "4개" }),
			none: vizSpec({ slots: [], chart: "auto" }),
			bad: vizSpec({ slots: [m("rev", "매출"), num("x", "", "메모")], chart: "auto" })
		};
	})())`, &got)
	sp := parseOK(t, "auto", got["auto"])
	if sp.Chart != nil || len(sp.Rows) != 2 || sp.Rows[0].Expr != "A" || sp.Rows[1].Expr != "B" || sp.Title != "매출 · 영업이익 그림" {
		t.Errorf("자동: %+v %+v %q", sp.Chart, sp.Rows, sp.Title)
	}
	sp = parseOK(t, "lines", got["lines"])
	if sp.Chart == nil || sp.Chart.Type != "lines" || len(sp.Rows) != 4 || sp.Rows[3].Expr != "growth(A)" || sp.Rows[3].Format != "percent" {
		t.Errorf("선과 증감률(주요 지표에만): %+v %+v", sp.Chart, sp.Rows)
	}
	sp = parseOK(t, "many", got["many"])
	if len(sp.Rows) != calc.MaxRows || sp.Rows[3].Name != "매출 (4)" || sp.Title != "4개" || !strings.Contains(got["many"].Note, "6개까지") {
		t.Errorf("여러 값: %d %+v %q", len(sp.Rows), sp.Rows, got["many"].Note)
	}
	if got["none"].Err == "" || !strings.HasPrefix(got["bad"].Err, "값 2: 숫자를") {
		t.Errorf("오류: %q %q", got["none"].Err, got["bad"].Err)
	}
}

func TestPrefillSlots(t *testing.T) {
	var got []map[string]any
	runJS(t, builderFns, `prefillSlots([
		{ card_id: "m1", kind: "memo" },
		{ card_id: "t1", kind: "table", table_id: "T9", rows: [7, 2], cols: [1] },
		{ card_id: "c1", kind: "calc", spec: { vars: { z: { number: 1 }, a: { metric: "op", companies: ["KT"], from: "2023Q1", to: "2025", freq: "quarter" } } } },
		{ card_id: "d1", kind: "dash", panel: "v2:perf_combo:LGU+:q:consolidated:eok" },
		{ card_id: "d2", kind: "dash", panel: "kpis" },
		{ card_id: "t2", kind: "table", table_id: "T10" }
	], 3)`, &got)
	if len(got) != 3 {
		t.Fatalf("%v", got)
	}
	cell := got[0]["cell"].(map[string]any)
	if got[0]["src"] != "cell" || got[0]["card"] != "t1" || cell["tableId"] != "T9" || cell["row"] != 7.0 || cell["col"] != 1.0 {
		t.Errorf("표 카드: %v", got[0])
	}
	if got[1]["src"] != "metric" || got[1]["metric"] != "op" || got[1]["freq"] != "quarter" || got[1]["from"] != "2023" || got[1]["companies"].([]any)[0] != "KT" {
		t.Errorf("계산 카드: %v", got[1])
	}
	if got[2]["metric"] != "rev" || got[2]["card"] != "d1" || got[2]["companies"].([]any)[0] != "LGU+" || got[2]["freq"] != "quarter" {
		t.Errorf("지표 카드: %v", got[2])
	}
}

// 조회 창의 회사·기간 고르기와 두 창의 연결.
func TestBuilderStatic(t *testing.T) {
	read := func(name string) string {
		b, err := static.ReadFile("static/" + name)
		if err != nil {
			t.Fatal(err)
		}
		return string(b)
	}
	page, js := read("index.html"), read("app.js")
	for _, id := range []string{`id="lookFilt"`, `id="lookCo"`, `id="lookYear"`, `id="lookQtr"`, `id="lookActive"`} {
		if !strings.Contains(page, id) {
			t.Errorf("index.html 에 %s 가 없습니다", id)
		}
	}
	for _, want := range []string{`"&company=" + encodeURIComponent(f.company)`, `"&period=" + encodeURIComponent(f.period)`, `" · 검색어에서 읽음"`, `"기간이 맞지 않아 뺀 표 "`,
		`api("POST", "/api/calc-preview", { spec: r.spec })`, `op: "add_calc", spec: r.spec`, `toolFill.cmp = function (ids)`, `toolFill.viz = function (ids)`,
		`"✓ 비교 카드를 올렸습니다."`, `"✓ 그림 카드를 올렸습니다."`, `renderCalc(P.prev, j.calc || {})`, `}, 400);`} {
		if !strings.Contains(js, want) {
			t.Errorf("app.js 에 %q 가 없습니다", want)
		}
	}
}

// 창이 만든 규격을 그대로 미리 계산(/api/calc-preview)하고 판에 올린다(/api/do add_calc). 서버는 가짜 지표로 계산한다.
func TestBuilderSpecsRun(t *testing.T) {
	var got map[string]built
	runJS(t, builderFns, builderPrelude+`(function () {
		var co = { companies: ["SKT", "KT"], from: "2024", to: "2025" };
		return {
			ratio: cmpSpec({ tpl: "ratio", slots: [m("op", "영업이익", co), m("rev", "매출", co)], chart: "bars", title: "" }),
			yoy: cmpSpec({ tpl: "yoy", slots: [m("rev", "매출", co), m("op", "영업이익", co)], chart: "bars", title: "" }),
			viz: vizSpec({ slots: [m("rev", "매출", co), m("op", "영업이익", co)], chart: "combo", growth: true, title: "" })
		};
	})())`, &got)
	s, f, _ := calcServer(t)
	key := map[string]string{"X-Stella-Key": s.key, "Content-Type": "application/json"}
	for _, k := range []string{"ratio", "yoy", "viz"} {
		parseOK(t, k, got[k])
		code, m := call(t, s, "POST", "/api/calc-preview", `{"spec":`+string(got[k].Spec)+`}`, key)
		if code != 200 || m["calc"] == nil {
			t.Fatalf("%s 미리 계산: %d %v", k, code, m)
		}
		if svg, _ := m["calc"].(map[string]any)["svg"].(string); !strings.HasPrefix(svg, "<svg") {
			t.Errorf("%s: 그림이 없습니다 %v", k, m["calc"])
		}
	}
	if v := func() any {
		_, m := call(t, s, "POST", "/api/calc-preview", `{"spec":`+string(got["ratio"].Spec)+`}`, key)
		return m["calc"].(map[string]any)["rows"].([]any)[0].(map[string]any)["cells"].([]any)[1].(map[string]any)["v"]
	}(); v != "12.0%" {
		t.Errorf("영업이익 ÷ 매출 값: %v", v)
	}
	code, m := call(t, s, "POST", "/api/do", `{"op":"add_calc","spec":`+string(got["ratio"].Spec)+`,"x":10,"y":20,"from":["a"]}`, key)
	if code != 200 || m["card_id"] == nil || len(f.did) != 1 {
		t.Fatalf("올리기: %d %v %v", code, m, f.did)
	}
}
