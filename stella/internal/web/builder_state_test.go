package web

import (
	"encoding/json"
	"os/exec"
	"strings"
	"testing"
)

// runJSAsync 는 runJS 와 같되 expr 이 돌려주는 Promise 가 끝난 뒤의 값을 받는다.
func runJSAsync(t *testing.T, names []string, prelude, expr string, out any) {
	t.Helper()
	node, err := exec.LookPath("node")
	if err != nil {
		t.Skip("node 가 없어 브라우저 쪽 확인을 건너뜁니다")
	}
	b, err := static.ReadFile("static/app.js")
	if err != nil {
		t.Fatal(err)
	}
	src := "function str(v) { return v === undefined || v === null ? \"\" : String(v); }\n" + prelude + "\n"
	for _, n := range names {
		src += jsFunc(t, string(b), n) + "\n"
	}
	src += "(async function () { var r = await (" + expr + "); process.stdout.write(JSON.stringify(r)); })().catch(function (e) { console.error(e); process.exit(1); });\n"
	res, err := exec.Command(node, "-e", src).Output()
	if err != nil {
		t.Fatalf("node: %v\n%s", err, src)
	}
	if err := json.Unmarshal(res, out); err != nil {
		t.Fatalf("%v: %s", err, res)
	}
}

// 판에 올리기: 올리는 중에 다시 누른 글쇠는 무시하고, 올린 뒤에는 바꾸기 전까지 같은 계산을 다시 올리지 않는다.
func TestBuilderSubmitGuard(t *testing.T) {
	prelude := `
var spec = { a: 1 }, sent = 0, notes = [];
function bldSpec() { return { spec: spec }; }
function bldTitle() { return ""; }
function notice(t) { notes.push(t); }
function bldPlace() { return [0, 0]; }
function bldFrom() { return []; }
function markFresh() {}
function ensureVisible() {}
function renderCalc() {}
function h() { return {}; }
var world = { querySelector: function () { return null; } };
var BLD = { cmp: { done: "올렸습니다" } };
var bld = {};
function act() { sent++; return new Promise(function (r) { setTimeout(function () { r({ card_id: "N1" }); }, 30); }); }
function api() { return Promise.resolve({ calc: {} }); }
function wait(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
function newP() {
	var prev = { classList: { add: function () {}, remove: function () {} }, querySelector: function () { return null; }, firstChild: null, appendChild: function () {}, textContent: "" };
	return { name: "cmp", ids: [], seq: 0, timer: 0, st: {}, add: {}, msg: {}, prev: prev };
}`
	var got map[string]any
	runJSAsync(t, []string{"bldBtn", "bldSubmit", "bldChanged"}, prelude, `(async function () {
		var P = newP(), out = {};
		bldChanged(P); await wait(450);
		out.ready = !P.add.disabled;
		bldSubmit(P); bldSubmit(P); bldSubmit(P); // 글쇠를 누르고 있거나 빨리 여러 번 누른 것
		out.whileBusy = sent; out.busyDisabled = P.add.disabled;
		await wait(60);
		out.afterSent = sent; out.sameDisabled = P.add.disabled; out.sameTitle = P.add.title;
		bldSubmit(P);
		out.sameAgain = sent; out.sameNote = notes[notes.length - 1];
		spec = { a: 2 }; bldChanged(P); await wait(450);
		out.changedEnabled = !P.add.disabled;
		spec = { a: 1 }; bldChanged(P); await wait(450); // 바꿨다가 되돌린 같은 계산은 다시 올릴 수 있다
		out.backEnabled = !P.add.disabled;
		bldSubmit(P); await wait(60);
		out.final = sent;
		return out;
	})()`, &got)
	want := map[string]any{"ready": true, "whileBusy": 1.0, "busyDisabled": true, "afterSent": 1.0, "sameDisabled": true, "sameTitle": "이미 올린 계산입니다",
		"sameAgain": 1.0, "changedEnabled": true, "backEnabled": true, "final": 2.0}
	for k, v := range want {
		if got[k] != v {
			t.Errorf("%s = %v, 바라는 것 %v (%v)", k, got[k], v, got)
		}
	}
	if n, _ := got["sameNote"].(string); !strings.Contains(n, "이미 올린 계산") {
		t.Errorf("같은 계산 안내: %q", n)
	}
}

// 비교·시각화 창을 다시 열 때: 아무 카드도 고르지 않았거나 같은 카드면 고치던 설정을 두고,
// 다른 카드로 새로 채우면 고치던 설정을 "이전 설정으로 되돌리기"로 되살린다.
func TestBuilderReopenKeepsEdits(t *testing.T) {
	prelude := `
var state = { byId: { a: { card_id: "a", kind: "memo" }, b: { card_id: "b", kind: "memo" }, c: { card_id: "c", kind: "memo" } } };
var COMPANIES = ["SKT", "KT", "LGU+"], YEARS = [2021, 2022, 2023, 2024, 2025];
var BLD = { cmp: { max: 2 }, viz: { max: 4 } };
var bld = { keys: [], tables: {} };
var drawn = [], said = [];
function bldDraw(P) { drawn.push(P); }
function bldKeys() { return Promise.resolve([]); }
function loadTable() {}
function keyName() { return ""; }
function status(t) { said.push(t); }
function dashMetric() { return ""; }`
	names := append([]string{"sameIds", "bldOpen", "bldRestore", "fillNames"}, "isDocTable", "newSlot", "prefillSlots", "slotName", "varOf")
	var got map[string]any
	runJSAsync(t, names, prelude, `(async function () {
		var out = {};
		bldOpen("cmp", ["a", "b"]);
		var P1 = bld.cmp;
		P1.dirty = true; P1.st.tpl = "custom"; P1.st.expr = "A / B";
		bldOpen("cmp", []);
		out.emptyKeeps = bld.cmp === P1 && P1.st.expr === "A / B";
		bldOpen("cmp", ["a", "b"]);
		out.sameKeeps = bld.cmp === P1;
		bldOpen("cmp", ["c"]);
		var P2 = bld.cmp;
		out.replaced = P2 !== P1 && P2.st.tpl !== "custom";
		out.undoKept = P2.undo === P1;
		bldRestore(P2);
		out.restored = bld.cmp === P1 && P1.st.expr === "A / B" && P1.undo === null;
		out.said = said[said.length - 1];
		// 고치지 않은 설정은 되돌릴 것을 남기지 않는다
		bldOpen("viz", ["a"]);
		bldOpen("viz", ["b"]);
		out.cleanNoUndo = !bld.viz.undo;
		// 새로 채운 뒤 그것도 고쳤으면 되돌린 뒤 다시 그쪽으로 갈 수 있다
		P1.dirty = true;
		bldOpen("cmp", ["c"]);
		var P3 = bld.cmp; P3.dirty = true;
		bldRestore(P3);
		out.swap = bld.cmp === P1 && P1.undo === P3;
		return out;
	})()`, &got)
	for _, k := range []string{"emptyKeeps", "sameKeeps", "replaced", "undoKept", "restored", "cleanNoUndo", "swap"} {
		if got[k] != true {
			t.Errorf("%s = %v (%v)", k, got[k], got)
		}
	}
	if got["said"] != "이전 설정으로 되돌렸습니다." {
		t.Errorf("안내: %v", got["said"])
	}
}

// 글쇠 처리와 화면 틀: Delete 는 고른 카드를 먼저 지우고, C/V 는 열린 창을 다시 채우지 않으며,
// ⌘/Ctrl+Enter 를 누르고 있어도 한 번만 올린다. 알림은 고른 카드 띠 위로 올라가고, 가운데 폭의 보기 단추는 한 줄이다.
func TestKeysAndLayoutGuards(t *testing.T) {
	read := func(name string) string {
		b, err := static.ReadFile("static/" + name)
		if err != nil {
			t.Fatal(err)
		}
		return string(b)
	}
	js, css := read("app.js"), read("app.css")
	picked := strings.Index(js, `state.picked.some(function (id) { return state.byId[id]; })) { e.preventDefault(); removePicked(); }`)
	opened := strings.Index(js, `state.sel.type === "card" && state.byId[state.sel.id]) { e.preventDefault(); removeCard(state.byId[state.sel.id]); }`)
	if picked < 0 || opened < 0 || picked > opened {
		t.Errorf("Delete 는 고른 카드를 먼저 지워야 합니다 (%d, %d)", picked, opened)
	}
	for _, want := range []string{
		`if (panelOpen() !== "cmp") openCompare();`, `if (panelOpen() !== "viz") openViz();`,
		`e.preventDefault(); if (!e.repeat) bldSubmit(bld[n]);`, `e.preventDefault(); if (!e.repeat) bldSubmit(bld[pn]); return;`,
		`"이전 설정으로 되돌리기"`, `noticeLift();`,
	} {
		if !strings.Contains(js, want) {
			t.Errorf("app.js 에 %q 가 없습니다", want)
		}
	}
	if strings.Count(js, "noticeLift();") < 3 {
		t.Error("알림 높이를 고른 카드 띠·도구 창·알림에서 맞춰야 합니다")
	}
	if !strings.Contains(css, "bottom: max(var(--notice-b, 70px), var(--notice-lift, 0px))") {
		t.Error("알림이 고른 카드 띠 위로 올라가지 않습니다")
	}
	i := strings.Index(css, "@media (min-width: 700px) and (max-width: 1099px)")
	if i < 0 {
		t.Fatal("가운데 폭 규칙이 없습니다")
	}
	mid := css[i : i+strings.Index(css[i:], "\n}\n")]
	for _, want := range []string{"main.looking #viewbar { right: calc(var(--panel-w) + 16px); max-width: calc(100% - var(--panel-w) - 28px); flex-wrap: nowrap;", "overflow-x: auto;", "main.looking #viewbar > * { flex: none; }"} {
		if !strings.Contains(mid, want) {
			t.Errorf("가운데 폭 규칙에 %q 가 없습니다", want)
		}
	}
}
