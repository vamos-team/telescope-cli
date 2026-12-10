package web

import (
	"strings"
	"testing"
)

// 왼쪽 도구줄 틀: 머리줄에는 이름과 저장 상태만, 만들기·정리 단추는 도구줄에, 보기 단추는 오른쪽 아래, 도구 창 셋은 같은 틀을 쓴다.
func TestLayoutRailShell(t *testing.T) {
	read := func(name string) string {
		b, err := static.ReadFile("static/" + name)
		if err != nil {
			t.Fatal(err)
		}
		return string(b)
	}
	page, css, js := read("index.html"), read("app.css"), read("app.js")
	head := page[strings.Index(page, `<header id="top">`):strings.Index(page, `</header>`)]
	if strings.Contains(head, "<button") || strings.Contains(head, "<select") || !strings.Contains(head, `id="saveState"`) {
		t.Error("머리줄에는 단추 없이 페이지 이름과 저장 상태만 둡니다")
	}
	rail := page[strings.Index(page, `<nav id="rail"`):strings.Index(page, `</nav>`)]
	for _, id := range []string{"btnMemo", "btnLook", "btnCmp", "btnViz", "btnArrange", "btnFrames", "btnReload", "btnHelp"} {
		if !strings.Contains(rail, `id="`+id+`"`) {
			t.Errorf("도구줄에 %s 가 없습니다", id)
		}
	}
	view := page[strings.Index(page, `<div id="viewbar"`):strings.Index(page, `<div id="selBar"`)]
	for _, id := range []string{"unit", "btnOut", "btnZoom", "btnIn", "btnFit"} {
		if !strings.Contains(view, `id="`+id+`"`) {
			t.Errorf("보기 묶음에 %s 가 없습니다", id)
		}
	}
	for _, id := range []string{"look", "cmp", "viz"} {
		if !strings.Contains(page, `<aside id="`+id+`" class="tpanel"`) {
			t.Errorf("%s 창이 도구 창 틀을 쓰지 않습니다", id)
		}
	}
	if strings.Contains(page, `<footer`) {
		t.Error("늘 떠 있던 아래 안내 줄은 도움말로 옮겼습니다")
	}
	for _, want := range []string{"@media (min-width: 1100px)", "@media (min-width: 700px) and (max-width: 1099px)", "@media (max-width: 699px)", "max-height: 85vh", ".tpanel > .box { flex: 1 1 auto; min-height: 0; overflow-y: auto;", "#lookTable > .row:last-child { position: sticky; bottom: 0;", ".card.picked::before", "#marquee"} {
		if !strings.Contains(css, want) {
			t.Errorf("app.css 에 %q 가 없습니다", want)
		}
	}
	if strings.Contains(css, "max-height: 40vh") {
		t.Error("조회 목록이 창 높이와 따로 40vh 로 묶여 아래가 잘립니다")
	}
	for _, want := range []string{"function openCompare(ids)", "function openViz(ids)", "var toolFill = { cmp: null, viz: null };", `e.code === "KeyC"`, `e.code === "KeyV"`, "if (closePanel()) return true;\n    if (state.sel) { select(null); return true; }\n    if (state.picked.length)"} {
		if !strings.Contains(js, want) {
			t.Errorf("app.js 에 %q 가 없습니다", want)
		}
	}
}

// 상자로 고르기: 판 좌표의 상자에 조금이라도 걸친 카드를 판에 놓인 차례대로 고른다.
func TestCardsInBox(t *testing.T) {
	var got [][]string
	runJS(t, []string{"cardsInBox"}, `(function () {
		globalThis.state = { cards: [{card_id: "a"}, {card_id: "b"}, {card_id: "c"}, {card_id: "gone"}] };
		globalThis.cardRects = function () { return {
			a: {x: 0, y: 0, w: 260, h: 80}, b: {x: 400, y: 0, w: 260, h: 80}, c: {x: 0, y: 300, w: 560, h: 400}
		}; };
		return [
			cardsInBox([250, 70], [410, 90]),
			cardsInBox([270, 90], [390, 290]),
			cardsInBox([-10, -10], [1000, 1000]),
			cardsInBox([500, 650], [520, 660])
		];
	})()`, &got)
	want := [][]string{{"a", "b"}, {}, {"a", "b", "c"}, {"c"}}
	if len(got) != len(want) {
		t.Fatalf("%v", got)
	}
	for i := range want {
		if strings.Join(got[i], ",") != strings.Join(want[i], ",") {
			t.Errorf("%d: %v, 기대 %v", i, got[i], want[i])
		}
	}
}
