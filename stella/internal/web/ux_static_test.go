package web

import (
	"strings"
	"testing"
)

// 브라우저 화면의 작은 고침이 남아 있는지 본다(실제 동작은 브라우저에서 확인).
func TestStaticUXFixes(t *testing.T) {
	read := func(name string) string {
		b, err := static.ReadFile("static/" + name)
		if err != nil {
			t.Fatal(err)
		}
		return string(b)
	}
	js, css, page := read("app.js"), read("app.css"), read("index.html")
	for _, c := range []struct{ src, want, why string }{
		{js, `e.key !== "Escape" && !e.defaultPrevented) dismissError(e)`, "⌘/Ctrl+Enter 로 띄운 오류 알림이 같은 글쇠에 바로 닫히지 않아야 합니다"},
		{js, `document.querySelector("main").classList.toggle("looking"`, "조회 창이 뜨면 판 위 띠를 비켜야 합니다"},
		{css, `main.looking .floatbar`, "조회 창이 뜨면 판 위 띠를 비켜야 합니다"},
		{js, `if (id && (state.preview || state.arranging))`, "정리 미리보기 중에는 잇기를 켜지 않아야 합니다"},
		{js, `$("arrangeBy").value = pv.mode; $("arrStyle").value = pv.style; $("arrGap").value = pv.gap;`, "다시 놓기를 그만두면 띠의 값을 되돌려야 합니다"},
		{js, `판에 올리려면 ⌘/Ctrl+Enter 를, 버리려면 그만두기를 누릅니다.`, "새 메모 칸의 Esc 안내는 그만두기를 가리켜야 합니다"},
		{css, `.card.tinted.sel { border-left-color: var(--accent); }`, "고른 카드의 왼쪽 테두리는 강조 색이어야 합니다"},
		{page, `대화 화면에서 다음에 물으면 stella 가 바뀐 내용을 읽고 답합니다.`, "아래 줄 기본 안내"},
	} {
		if !strings.Contains(c.src, c.want) {
			t.Errorf("%s: %q 가 없습니다", c.why, c.want)
		}
	}
	// 미리보기를 그만둘 때 저장된 고른 값이 바뀌지 않게, saveArrPrefs 는 다시 놓은 뒤에 부른다
	i := strings.Index(js, "function relayout()")
	j := strings.Index(js[i:], "function endPreview()")
	body := js[i : i+j]
	if strings.LastIndex(body, "saveArrPrefs();") < strings.LastIndex(body, "confirm(") || !strings.Contains(body, "if (!pv) { saveArrPrefs(); return; }") {
		t.Error("relayout 이 확인을 받기 전에 고른 값을 저장합니다")
	}
}
