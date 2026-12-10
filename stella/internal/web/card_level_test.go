package web

import (
	"strings"
	"testing"
)

// 카드 모양: 자동이면 80% 아래에서 요약, 85% 이상에서 자세히, 그 사이는 지금 모양을 둔다.
// 정리해서 요약으로 둔 것은 사용자가 85% 이상으로 키워야 풀리고, 화면이 맞춘 배율로는 풀리지 않는다.
func TestChooseLevel(t *testing.T) {
	var got []map[string]any
	runJS(t, []string{"chooseLevel"}, `[
		chooseLevel("auto", "full", 1.0, false, false),
		chooseLevel("auto", "full", 0.79, false, false),
		chooseLevel("auto", "full", 0.82, false, false),
		chooseLevel("auto", "sum", 0.82, false, false),
		chooseLevel("auto", "sum", 0.85, false, true),
		chooseLevel("auto", "full", 1.1, true, false),
		chooseLevel("auto", "sum", 0.9, true, true),
		chooseLevel("auto", "sum", 0.84, true, true),
		chooseLevel("full", "sum", 0.4, true, false),
		chooseLevel("sum", "full", 2.0, false, true)
	]`, &got)
	want := []struct {
		level  string
		forced bool
	}{
		{"full", false}, {"sum", false}, {"full", false}, {"sum", false}, {"full", false},
		{"sum", true}, {"full", false}, {"sum", true}, {"full", false}, {"sum", false},
	}
	for i, w := range want {
		if got[i]["level"] != w.level || got[i]["forced"] != w.forced {
			t.Errorf("%d: %v, want %s/%v", i, got[i], w.level, w.forced)
		}
	}
	// 0.8 과 0.85 사이를 오가도 깜박이지 않는다
	var flips int
	runJS(t, []string{"chooseLevel"}, `(function () {
		var cur = "full", n = 0, zs = [0.9, 0.84, 0.81, 0.79, 0.81, 0.84, 0.83, 0.86, 0.82, 0.8, 0.79];
		zs.forEach(function (z) { var r = chooseLevel("auto", cur, z, false, true); if (r.level !== cur) n++; cur = r.level; });
		return n;
	})()`, &flips)
	if flips != 3 {
		t.Errorf("모양이 %d번 바뀌었습니다(0.79 에서 요약, 0.86 에서 자세히, 0.79 에서 요약으로 세 번이어야 합니다)", flips)
	}
}

// 요약 카드의 줄: 종류마다 핵심 한두 줄을 맛보기에서 꺼낸다.
func TestSumLines(t *testing.T) {
	var got map[string]struct {
		Title string           `json:"title"`
		Badge string           `json:"badge"`
		Lines []map[string]any `json:"lines"`
	}
	runJS(t, []string{"sumLines"}, `(function () {
		var o = {};
		o.memo = sumLines({ kind: "memo", text: "\n  요금 인상 영향\n질문: KT 는 어떤가요?\n둘째 줄\n셋째 줄" }, {});
		o.empty = sumLines({ kind: "memo", text: "  " }, {});
		o.table = sumLines({ kind: "table" }, { title: "SKT 연결 손익계산서", company: "SKT",
			snip: [{ hint: "2024 4Q · 단위 억원", col: "2024 4Q", unit: "억원" }, { v: ["매출액", "45,000"], r: 0 }, { v: ["영업이익", "3,100"], r: 3 }, { v: ["당기순이익", "1,900"], r: 7 }] });
		o.doc = sumLines({ kind: "doc", marks: [{ unit: "u3", where: "12쪽", text: "가" }] }, { title: "KT IR 자료", snip: [{ hint: "IR 자료 · 2025-02-10" }, { sum: "요약" }] });
		o.calc = sumLines({ kind: "calc", title: "영업이익률" }, { snip: [
			{ calc: { name: "영업이익률", rest: "2024 4Q: SKT 7.1% · KT 5.2%" } },
			{ calc: { name: "매출 성장률", rest: "값 없음" } }, { calc: { name: "셋째", rest: "x" } }, { hint: "외 1줄" }] });
		o.dash = sumLines({ kind: "dash", panel: "revenue" }, { title: "매출 추이", raw: { chart: { cards: [{ name: "SKT 매출", period: "2024", value: "17.9", unit: "조원" }] } } });
		o.file = sumLines({ kind: "file", path: "재무/예산/2025.txt", from: 3, to: 9 }, { snip: [{ lines: [{ n: 3, text: "  " }, { n: 4, text: "광고비 12억" }] }] });
		o.cmp = sumLines({ kind: "compare", sources: ["a", "b"] }, { title: "표 2장을 묶은 카드",
			srcSnips: [[{ v: ["매출액", "1"] }, { v: ["영업이익", "2"] }], [{ v: ["매출액", "3"] }]], raw: { chart: { legend: [{ name: "SKT" }, { name: "KT" }] } } });
		o.av = sumLines({ kind: "analyst_view", text: "SKT 매수 의견 확률 62% 입니다." }, {});
		o.ai = sumLines({ kind: "summary", text: "통신 3사 요약\n둘째 줄" }, {});
		o.fail = sumLines({ kind: "table" }, { title: "공시 표 9", snip: [{ hint: "내용을 읽지 못했습니다: x", retry: true }] });
		return o;
	})()`, &got)
	line := func(k string, i int) string {
		ls := got[k].Lines
		if i >= len(ls) {
			return ""
		}
		s, _ := ls[i]["t"].(string)
		if v, _ := ls[i]["v"].(string); v != "" {
			s += " | " + v
		}
		return s
	}
	for _, c := range []struct{ key, title, l0, l1 string }{
		{"memo", "요금 인상 영향", "질문: KT 는 어떤가요?", "둘째 줄"},
		{"empty", "(빈 메모)", "", ""},
		{"table", "SKT 연결 손익계산서", "SKT · 2024 4Q · 억원", "매출액 | 45,000"},
		{"doc", "KT IR 자료", "IR 자료 · 2025-02-10", "짚은 곳 · 12쪽"},
		{"calc", "영업이익률", "영업이익률 · 2024 4Q: SKT 7.1% · KT 5.2%", "매출 성장률 · 값 없음"},
		{"dash", "매출 추이", "SKT 매출 · 2024 | 17.9 조원", ""},
		{"file", "2025.txt", "재무/예산 · 3~9줄", "광고비 12억"},
		{"cmp", "표 2장을 묶은 카드", "계정 · 매출액 · 영업이익", "SKT · KT"},
		{"av", "SKT 매수 의견 확률 62% 입니다.", "의견 | 매수 · 62%", ""},
		{"ai", "통신 3사 요약", "둘째 줄", ""},
		{"fail", "공시 표 9", "내용을 읽지 못했습니다", ""},
	} {
		if got[c.key].Title != c.title || line(c.key, 0) != c.l0 || line(c.key, 1) != c.l1 {
			t.Errorf("%s: %q / %q / %q, want %q / %q / %q", c.key, got[c.key].Title, line(c.key, 0), line(c.key, 1), c.title, c.l0, c.l1)
		}
	}
	if n := len(got["table"].Lines); n != 3 {
		t.Errorf("표 요약은 머리 한 줄과 행 두 줄까지입니다: %d줄", n)
	}
	if r, ok := got["table"].Lines[2]["r"].(float64); !ok || r != 3 {
		t.Errorf("표 요약의 행은 강조를 칠할 행 번호를 가져야 합니다: %v", got["table"].Lines[2])
	}
	if len(got["calc"].Lines) != 2 || got["ai"].Badge != "웹 AI" || got["memo"].Badge != "" {
		t.Errorf("계산은 두 줄까지, 웹 AI 정리에는 배지: %v %q %q", got["calc"].Lines, got["ai"].Badge, got["memo"].Badge)
	}
}

// 화소 맞추기: 판을 어떤 배율·위치로 옮겨도 펼친 카드는 기기 화소 경계에서 시작한다.
func TestPinOffsetSnaps(t *testing.T) {
	var got struct {
		Before float64 `json:"before"`
		After  float64 `json:"after"`
		Move   float64 `json:"move"`
	}
	runJS(t, []string{"snapPx", "pinOffset"}, `(function () {
		var before = 0, after = 0, move = 0, n = 0;
		[1, 2, 1.5].forEach(function (dpr) {
			[0.55, 0.62, 0.7333, 0.84, 1, 1.2].forEach(function (z) {
				[[37.3, 12.71], [-140.05, 88.4], [3.5, 0.25]].forEach(function (v) {
					[[0, 0], [130, 77], [911, 1203]].forEach(function (p) {
						var wx = snapPx(v[0], dpr), wy = snapPx(v[1], dpr);
						var sx = v[0] + p[0] * z; // 예전: 판 위치도 펼친 카드도 맞추지 않음
						before = Math.max(before, Math.abs(sx * dpr - Math.round(sx * dpr)));
						var o = pinOffset(wx, wy, p[0], p[1], z, dpr);
						var ax = wx + (p[0] + o[0]) * z, ay = wy + (p[1] + o[1]) * z;
						after = Math.max(after, Math.abs(ax * dpr - Math.round(ax * dpr)), Math.abs(ay * dpr - Math.round(ay * dpr)));
						move = Math.max(move, Math.abs(o[0] * z), Math.abs(o[1] * z));
						n++;
					});
				});
			});
		});
		return { before: before, after: after, move: move };
	})()`, &got)
	t.Logf("펼친 카드 왼쪽 위의 기기 화소 어긋남: 예전 최대 %.3f화소 → 지금 최대 %.2g화소 (옮긴 거리 최대 %.3f화소)", got.Before, got.After, got.Move)
	if got.After > 1e-6 || got.Move > 0.5+1e-9 {
		t.Errorf("화소 경계에 맞지 않습니다: %+v", got)
	}
}

// 요약 카드와 모양 고르기가 화면에 남아 있는지 본다(실제 모습은 브라우저에서 확인).
func TestCardLevelStatic(t *testing.T) {
	read := func(name string) string {
		b, err := static.ReadFile("static/" + name)
		if err != nil {
			t.Fatal(err)
		}
		return string(b)
	}
	js, css, page := read("app.js"), read("app.css"), read("index.html")
	view := page[strings.Index(page, `<div id="viewbar"`):strings.Index(page, `<div id="selBar"`)]
	for _, id := range []string{"lvSeg", "lvAuto", "lvFull", "lvSum"} {
		if !strings.Contains(view, `id="`+id+`"`) {
			t.Errorf("보기 묶음에 %s 가 없습니다", id)
		}
	}
	for _, want := range []string{
		"#world.lv-sum .card:not(.open) { width: 200px;", "#world.lv-sum .card:not(.open) > .sm { display: block; }",
		"#world.lvswap .card:not(.open) { animation: lvIn 180ms", "-webkit-font-smoothing: antialiased", "shape-rendering: crispEdges",
	} {
		if !strings.Contains(css, want) {
			t.Errorf("app.css 에 %q 가 없습니다", want)
		}
	}
	for _, want := range []string{
		`var CARD_W = 260, SUM_W = 200;`, `localStorage.setItem(LEVEL_KEY, state.levelPref)`,
		`if (state.levelPref === "auto") { state.levelForced = true; updateLevel(false); }`,
		`apply.user = true;`, `Array.prototype.forEach.call(world.querySelectorAll(".card.open, .pop"), pin);`, `snapPx(state.view.y + br.top, d) - br.top`,
		`nodes.push({ id: id, g: gi, w: layoutW(), h: hh,`,
	} {
		if !strings.Contains(js, want) {
			t.Errorf("app.js 에 %q 가 없습니다", want)
		}
	}
	if strings.Contains(js, "+ CARD_W") || strings.Contains(js, "CARD_W /") || strings.Contains(js, "* CARD_W") {
		t.Error("자리 잡기와 선 긋기는 지금 모양의 너비(cardW)로 재야 합니다")
	}
	if strings.Contains(js, `"scale(" + (1 / state.view.z) + ")"`) {
		t.Error("펼친 카드를 화소 경계에 맞추지 않고 1/z 로만 되돌립니다")
	}
}
