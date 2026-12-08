package chat

import (
	"bytes"
	"context"
	"strings"
	"testing"

	"stella/internal/agent"
)

func TestRenderTableAlignsWideText(t *testing.T) {
	out := Render("| 구분 | 값 |\n|---|---|\n| 가나 | 1,234 |\n| **합계** | 12 |\n\n- 항목 **굵게**", false)
	lines := strings.Split(out, "\n")
	if !strings.HasPrefix(lines[0], "┌") || width(lines[0]) != width(lines[2]) || width(lines[2]) != width(lines[4]) {
		t.Fatalf("표의 줄 너비가 맞지 않습니다:\n%s", out)
	}
	if strings.Contains(out, "**") || !strings.Contains(out, "• 항목 굵게") {
		t.Fatalf("굵게 표시와 목록이 그려지지 않았습니다:\n%s", out)
	}
}

func TestActivity(t *testing.T) {
	if got := Activity("search_filing_tables", map[string]any{"q": "영업이익"}); got != "telescope에서 공시 표를 찾습니다: 영업이익" {
		t.Fatal(got)
	}
	if got := Activity("Read", nil); !strings.Contains(got, "에이전트 모델로 전달") || !strings.Contains(got, "telescope로는 보내지 않음") {
		t.Fatal(got)
	}
}

func TestRunKeepsConversationAndHandlesCommands(t *testing.T) {
	var out bytes.Buffer
	var resumes []string
	s := &Session{
		Version: "t", User: "가나", In: strings.NewReader("첫 질문\n/page\n/new\n둘째 질문\nexit\n"), Out: &out,
		Canvas: func() (string, string) { return "7", "시험 페이지" },
		Ask: func(_ context.Context, prompt, resume string, on func(agent.Event)) (agent.Result, error) {
			resumes = append(resumes, resume)
			on(agent.Event{Tool: "open_canvas"})
			return agent.Result{Text: "답: " + prompt, SessionID: "s1"}, nil
		},
		Command: func(name string, _ []string) (string, bool) { return "페이지 목록", name == "page" },
		Explain: func(err error) string { return err.Error() },
	}
	if err := s.Run(false); err != nil {
		t.Fatal(err)
	}
	text := out.String()
	for _, want := range []string{"7  시험 페이지", "▀█✦█✦█▀", "  시험 페이지 › ", "✓ 페이지를 읽습니다", "답: 첫 질문", "페이지 목록", "새 대화를 시작합니다", "답: 둘째 질문"} {
		if !strings.Contains(text, want) {
			t.Fatalf("%q 가 화면에 없습니다:\n%s", want, text)
		}
	}
	if len(resumes) != 2 || resumes[0] != "" || resumes[1] != "" {
		t.Fatalf("/new 뒤에는 새 대화여야 합니다: %v", resumes)
	}
}

func TestHomeScreen(t *testing.T) {
	s := &Session{Version: "9.9", User: "가나", Model: func() string { return "" }}
	h := Home{Keep: "12월 22일까지 로그인 유지", Canvas: &CanvasInfo{ID: "7", Name: "아주 긴 이름의 시험 페이지 " + strings.Repeat("가", 40),
		Kinds: map[string]int{"memo": 3, "table": 5, "doc": 9, "compare": 1}, With: 2, Updated: "12월 8일 09:32 고침"}}
	for _, w := range []int{120, 80, 40} {
		out := s.home(newStyle(false), h, w)
		for _, l := range strings.Split(out, "\n") {
			if width(l) > max(w, 70) {
				t.Errorf("너비 %d 에서 줄이 넘칩니다(%d칸): %q", w, width(l), l)
			}
		}
		for _, want := range []string{"▄█▄", "telescope-cli 9.9", "● 가나 님", "12월 22일까지 로그인 유지", "메모 3", "/view"} {
			if !strings.Contains(out, want) {
				t.Errorf("너비 %d: %q 가 없습니다:\n%s", w, want, out)
			}
		}
		// 상자의 세 줄은 너비가 같아야 한다.
		var box []int
		for _, l := range strings.Split(out, "\n") {
			if strings.Contains(l, "╭ 작업") || strings.HasPrefix(l, "  │") || strings.HasPrefix(l, "  ╰──") {
				box = append(box, width(l))
			}
		}
		if len(box) != 4 || box[0] != box[1] || box[1] != box[2] || box[2] != box[3] {
			t.Errorf("너비 %d: 상자 줄 너비 %v\n%s", w, box, out)
		}
	}
	out := s.home(newStyle(false), Home{}, 80)
	if !strings.Contains(out, "아직 정하지 않았습니다") || strings.Contains(out, "/view") {
		t.Errorf("페이지가 없을 때:\n%s", out)
	}
}

func TestShortcutOnlyBeforeFirstQuestion(t *testing.T) {
	var out bytes.Buffer
	var asked, cmds []string
	views := 0
	s := &Session{
		Version: "t", User: "가나", In: strings.NewReader("2\n질문\n1\nexit\n"), Out: &out,
		Canvas: func() (string, string) { return "7", "시험 페이지" },
		Ask: func(_ context.Context, prompt, _ string, _ func(agent.Event)) (agent.Result, error) {
			asked = append(asked, prompt)
			return agent.Result{Text: "답"}, nil
		},
		Command: func(name string, _ []string) (string, bool) { cmds = append(cmds, name); return "목록", true },
		Explain: func(err error) string { return err.Error() },
		View:    func() (string, error) { views++; return "", nil },
	}
	if err := s.Run(false); err != nil {
		t.Fatal(err)
	}
	// 첫 입력의 2 는 /page 이고, 질문을 한 뒤의 1 은 에이전트에게 가는 대답이다.
	if len(cmds) != 1 || cmds[0] != "page" || len(asked) != 2 || asked[1] != "1" || views != 0 {
		t.Errorf("명령 %v, 질문 %v, 화면 %d", cmds, asked, views)
	}
}

func TestSuggestCommands(t *testing.T) {
	names := func(cs []command) string {
		var out []string
		for _, c := range cs {
			out = append(out, c.name)
		}
		return strings.Join(out, " ")
	}
	if found, picking := suggest("/"); !picking || len(found) != len(commands) {
		t.Errorf("/ 만 치면 전부 보인다: %v", names(found))
	}
	if found, picking := suggest("  /lo"); !picking || names(found) != "/logout" {
		t.Errorf("앞에 빈칸이 있어도 찾는다: %v", names(found))
	}
	if found, picking := suggest("/s"); !picking || names(found) != "/share /status" {
		t.Errorf("/s: %v", names(found))
	}
	// 값을 넣는 중에는 그 명령의 쓰는 법만 보이고, 고르는 중이 아니다.
	if found, picking := suggest("/page 통"); picking || names(found) != "/page" {
		t.Errorf("/page 통: %v %v", names(found), picking)
	}
	for _, text := range []string{"질문입니다", "", "/없는명령", "/view 뒤에 값"} {
		if found, _ := suggest(text); len(found) != 0 {
			t.Errorf("%q 에는 목록이 없어야 한다: %v", text, names(found))
		}
	}
	e := &lineEditor{}
	found, picking := suggest("/")
	for _, l := range e.menu(found, picking, 0, 40) {
		if width(l) > 40 {
			t.Errorf("좁은 창에서 줄이 넘칩니다: %q", l)
		}
	}
}

func TestLogoutAsksFirst(t *testing.T) {
	run := func(input string) (string, int) {
		var out bytes.Buffer
		n := 0
		s := &Session{
			Version: "t", User: "가나", In: strings.NewReader(input), Out: &out,
			Canvas: func() (string, string) { return "", "" },
			Ask: func(context.Context, string, string, func(agent.Event)) (agent.Result, error) {
				return agent.Result{}, nil
			},
			Command: func(string, []string) (string, bool) { return "", false },
			Explain: func(err error) string { return err.Error() },
			Logout:  func() error { n++; return nil },
		}
		if err := s.Run(false); err != nil {
			t.Fatal(err)
		}
		return out.String(), n
	}
	if out, n := run("/logout\n\nexit\n"); n != 0 || !strings.Contains(out, "로그아웃하지 않았습니다") {
		t.Errorf("그냥 Enter 는 로그아웃이 아니다: %d\n%s", n, out)
	}
	if out, n := run("/logout\ny\n질문\n"); n != 1 || !strings.Contains(out, "로그아웃했습니다") || strings.Contains(out, "답") {
		t.Errorf("y 면 로그아웃하고 끝낸다: %d\n%s", n, out)
	}
}

func TestFooterShowsCanvasName(t *testing.T) {
	s := &Session{Canvas: func() (string, string) { return "177", "통신 3사 2025년 유출 사고 영향 분석 (SKT 중심)" }}
	for _, w := range []int{120, 80, 40} {
		f := s.footer(newStyle(false), w)
		if width(f) > w || !strings.Contains(f, "✦ 통신 3사") || strings.Contains(f, "177") || !strings.HasSuffix(f, "/ 명령") {
			t.Errorf("너비 %d (%d칸): %q", w, width(f), f)
		}
	}
	s.Canvas = func() (string, string) { return "", "" }
	if f := s.footer(newStyle(false), 80); !strings.Contains(f, "페이지 없음") {
		t.Errorf("페이지가 없을 때: %q", f)
	}
	e := &lineEditor{}
	if r := e.rule(40); width(r) != 39 {
		t.Errorf("선의 너비 %d", width(r))
	}
}

func TestReportAsk(t *testing.T) {
	ask, ok := reportAsk("/report 3사 수익성 비교 중심으로")
	if !ok || !strings.Contains(ask, "write_report") || !strings.Contains(ask, "요청: 3사 수익성 비교 중심으로") || !strings.Contains(ask, "페이지는 고치지 않습니다") {
		t.Errorf("ask = %q, %v", ask, ok)
	}
	if ask, ok := reportAsk("/REPORT"); !ok || strings.Contains(ask, "요청:") {
		t.Errorf("ask = %q, %v", ask, ok)
	}
	for _, line := range []string{"/reports", "보고서 만들어 줘", "/page"} {
		if _, ok := reportAsk(line); ok {
			t.Errorf("%q 를 보고서 명령으로 봄", line)
		}
	}
}

func TestCitesBecomeNumbers(t *testing.T) {
	md := "영업이익은 ==1조 732억 원==입니다 [20260101000001:D320000#r12c0]. 전년은 1조 8,234억 원입니다 [20260101000001:D320000#r12c1][doc:20#p11].\n" +
		"| 계정 | 값 |\n|---|---|\n| 영업이익 [20260101000001:D320000#r12c0] | 10,732 |\n다시 [doc:20#p11], 문서 전체 [doc:7]. 그냥 [참고] 는 그대로."
	text, cites := number(md)
	want := []Cite{{Table: "20260101000001:D320000", Row: 12, Col: 0}, {Table: "20260101000001:D320000", Row: 12, Col: 1}, {Doc: 20, Unit: "p11"}, {Doc: 7}}
	if len(cites) != len(want) {
		t.Fatalf("근거 = %+v", cites)
	}
	for i := range want {
		if cites[i] != want[i] {
			t.Errorf("근거 %d = %+v", i, cites[i])
		}
	}
	for _, s := range []string{"입니다[1].", "입니다[2][3].", "영업이익[1] |", "다시[3], 문서 전체[4].", "[참고]"} {
		if !strings.Contains(text, s) {
			t.Errorf("%q 가 없음: %s", s, text)
		}
	}
	// 색이 없으면 표시 기호만 걷어 내고, 표의 칸 너비도 흐트러지지 않는다.
	out := Render(text, false)
	if strings.Contains(out, "==") || !strings.Contains(out, "1조 732억 원입니다[1].") || !strings.Contains(out, "│ 영업이익[1] │") {
		t.Errorf("그린 답 = %s", out)
	}
	if out := Render(text, true); !strings.Contains(out, "\033[48;5;229m\033[38;5;16m1조 732억 원\033[0m") || !strings.Contains(out, "\033[38;5;111m[1]\033[0m") {
		t.Errorf("색을 넣은 답 = %q", out)
	}
	lines := evidenceLines(style{}, cites, []Evidence{{Text: "가나통신 손익계산서(연결) · 영업이익 · 당기 10,732억원", OK: true}, {Text: "없는 칸입니다"}})
	got := strings.Join(lines, "\n")
	for _, s := range []string{"근거", "[1] 가나통신 손익계산서(연결) · 영업이익 · 당기 10,732억원", "[2] 없는 칸입니다", "[3] 문서 20 · p11", "[4] 문서 7"} {
		if !strings.Contains(got, s) {
			t.Errorf("%q 가 없음: %s", s, got)
		}
	}
	if _, cites := number("근거 없는 답 [1] 과 [표] 입니다."); len(cites) != 0 {
		t.Errorf("근거가 아닌 것을 근거로 봄: %+v", cites)
	}
}
