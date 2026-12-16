package chat

import (
	"bytes"
	"context"
	"reflect"
	"strings"
	"testing"

	"errors"
	"os"
	"path/filepath"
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
		Version: "t", User: "가나", In: strings.NewReader("첫 질문\n/page\n/refresh\n둘째 질문\nexit\n"), Out: &out,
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
	for _, want := range []string{"7  시험 페이지", "▀█✦█✦█▀", "  시험 페이지 › ", "✓ 페이지를 읽습니다", "답: 첫 질문", "페이지 목록", "새 대화 · 페이지는 그대로입니다", "답: 둘째 질문"} {
		if !strings.Contains(text, want) {
			t.Fatalf("%q 가 화면에 없습니다:\n%s", want, text)
		}
	}
	if len(resumes) != 2 || resumes[0] != "" || resumes[1] != "" {
		t.Fatalf("/refresh 뒤에는 새 대화여야 합니다: %v", resumes)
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
		Version: "t", User: "가나", In: strings.NewReader("3\n질문\n1\nexit\n"), Out: &out,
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
	// 첫 입력의 3 은 /page 이고, 질문을 한 뒤의 1 은 에이전트에게 가는 대답이다.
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
	if found, picking := suggest("  /lo"); !picking || names(found) != "/login /logout" {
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
	for _, l := range e.menu(found, picking, 0, 40, 30) {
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
		f := s.footer(newStyle(false), w, "")
		if width(f) > w || !strings.Contains(f, "✦ 통신 3사") || strings.Contains(f, "177") || !strings.HasSuffix(f, "/ 명령") {
			t.Errorf("너비 %d (%d칸): %q", w, width(f), f)
		}
	}
	s.Canvas = func() (string, string) { return "", "" }
	if f := s.footer(newStyle(false), 80, ""); !strings.Contains(f, "페이지 없음") {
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
	want := []Cite{{Table: "20260101000001:D320000", Row: 12, Col: 0}, {Table: "20260101000001:D320000", Row: 12, Col: 1}, {Doc: "20", Unit: "p11"}, {Doc: "7"}}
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

func TestLoginFolderAndNewPageInsideChat(t *testing.T) {
	var out bytes.Buffer
	acct := Account{Employee: "0001"}
	var asked, pages, folders []string
	resumes := []string{}
	s := &Session{
		Version: "t", Out: &out,
		// 로그인 전에 질문, 폴더 정하기, 로그인(사번은 기본값), 새 페이지, 질문, 대화 초기화, 질문
		In:     strings.NewReader("질문 하나\n/page\n/folder /자료/폴더\n/login\n\n시험용-비밀\n/new 3분기 검토\n/new\n이름으로 만든 페이지\n첫 질문\n/refresh\n둘째 질문\nexit\n"),
		Canvas: func() (string, string) { return "", "" },
		Ask: func(_ context.Context, prompt, resume string, _ func(agent.Event)) (agent.Result, error) {
			asked = append(asked, prompt)
			resumes = append(resumes, resume)
			return agent.Result{Text: "답: " + prompt, SessionID: "s1"}, nil
		},
		Command: func(string, []string) (string, bool) { return "", false },
		Explain: func(err error) string { return err.Error() },
		Account: func() Account { return acct },
		Login: func(emp, pw string) (string, error) {
			if emp != "0001" || pw != "시험용-비밀" {
				return "", errors.New("사번 또는 비밀번호가 올바르지 않습니다")
			}
			acct.LoggedIn, acct.User = true, "가나"
			return "✓ 가나 님, 로그인되었습니다.", nil
		},
		SetFolder: func(kind, dir string) (string, error) {
			folders = append(folders, kind+"="+dir)
			acct.Dir = dir
			return "✓ 사내 자료 폴더를 정했습니다: " + dir, nil
		},
		NewPage: func(name string, local bool, from string) (string, error) {
			if local || from != "" {
				t.Errorf("터미널이 아닐 때는 telescope 페이지로 만들어야 합니다: %v %q", local, from)
			}
			pages = append(pages, name)
			return "✓ 새 페이지를 만들었습니다: " + name, nil
		},
	}
	if err := s.Run(false); err != nil {
		t.Fatal(err)
	}
	got := out.String()
	for _, want := range []string{
		"로그인이 필요합니다", "1  로그인하기", "2  사내 자료 폴더 정하기", "먼저 로그인이 필요합니다. /login 을 입력해 주세요.",
		"✓ 사내 자료 폴더를 정했습니다: /자료/폴더", "사번 [0001]: ", "비밀번호: ", "✓ 가나 님, 로그인되었습니다.", "가나 님",
		"✓ 새 페이지를 만들었습니다: 3분기 검토", "새 페이지 이름: ", "✓ 새 페이지를 만들었습니다: 이름으로 만든 페이지",
		"답: 첫 질문", "새 대화 · 페이지는 그대로입니다", "답: 둘째 질문",
	} {
		if !strings.Contains(got, want) {
			t.Errorf("화면에 %q 가 없음", want)
		}
	}
	if strings.Contains(got, "시험용-비밀") {
		t.Error("비밀번호가 화면에 보임")
	}
	if strings.Count(got, "먼저 로그인이 필요합니다") != 2 {
		t.Errorf("로그인 전의 질문과 /page 는 막아야 합니다: %d번", strings.Count(got, "먼저 로그인이 필요합니다"))
	}
	if len(asked) != 2 || asked[0] != "첫 질문" || resumes[0] != "" || resumes[1] != "" {
		t.Errorf("질문 %v, 이어 가기 %v", asked, resumes)
	}
	if len(folders) != 1 || folders[0] != "internal=/자료/폴더" || len(pages) != 2 {
		t.Errorf("폴더 %v, 페이지 %v", folders, pages)
	}
}

func TestChoicesFollowState(t *testing.T) {
	out, in := Account{}, Account{LoggedIn: true}
	dir := t.TempDir()
	for _, c := range []struct {
		line   string
		a      Account
		canvas bool
		want   string
	}{
		{"1", out, false, "/login"}, {"2", out, false, "/folder"}, {"3", out, false, ""},
		{"1", in, false, "/page"}, {"2", in, false, "/new"}, {"3", in, false, "/folder"},
		{"1", in, true, "/open"}, {"2", in, true, "/view"}, {"3", in, true, "/page"}, {"4", in, true, "/new"}, {"5", in, true, "/folder"},
		{"3", Account{LoggedIn: true, Dir: dir}, false, ""}, {"12", in, true, ""}, {"질문", in, true, ""},
		// 정해 둔 폴더가 없어졌으면 다시 정하기를 권한다
		{"3", Account{LoggedIn: true, Dir: filepath.Join(dir, "없어진 폴더")}, false, "/folder"},
	} {
		if got := shortcut(c.line, c.a, c.canvas); got != c.want {
			t.Errorf("shortcut(%q, 로그인 %v, 페이지 %v) = %q, 원하는 값 %q", c.line, c.a.LoggedIn, c.canvas, got, c.want)
		}
	}
}

func TestReportsListAndFolder(t *testing.T) {
	var out bytes.Buffer
	var opened []string
	s := &Session{
		Version: "t", User: "가나", In: strings.NewReader("/reports\n/reports 폴더\nexit\n"), Out: &out,
		Canvas: func() (string, string) { return "7", "시험 페이지" },
		Ask: func(context.Context, string, string, func(agent.Event)) (agent.Result, error) {
			t.Error("모델을 부르면 안 됩니다")
			return agent.Result{}, nil
		},
		Explain: func(err error) string { return err.Error() },
		Reports: func() ([]Page, string, error) {
			return []Page{{ID: "/r/a.html", Name: "3사 비교", Info: "12월 9일 · 사내 자료 포함"}}, "/r", nil
		},
		OpenFile: func(p string) error { opened = append(opened, p); return nil },
	}
	if err := s.Run(false); err != nil {
		t.Fatal(err)
	}
	got := out.String()
	for _, want := range []string{"지난 보고서 (새것부터)", "3사 비교  · 12월 9일 · 사내 자료 포함", "보고서 폴더를 열었습니다: /r"} {
		if !strings.Contains(got, want) {
			t.Errorf("%q 가 없습니다:\n%s", want, got)
		}
	}
	if len(opened) != 1 || opened[0] != "/r" {
		t.Errorf("연 것 %v", opened)
	}
}

func TestOpenAlias(t *testing.T) {
	for in, want := range map[string]string{
		"page open": "/open", "Page Open": "/open", "stella page open": "/open", "/page open": "/open",
		"/page  open": "/open", "/open": "/open", "/page": "/page", "페이지 열어 줘": "페이지 열어 줘", "open": "open",
	} {
		if got := openAlias(in); got != want {
			t.Errorf("openAlias(%q) = %q, 원하는 값 %q", in, got, want)
		}
	}
}

func TestSubdirsSkipsHiddenAndCountsFiles(t *testing.T) {
	dir := t.TempDir()
	for _, d := range []string{"나", "가", ".숨김"} {
		if err := os.Mkdir(filepath.Join(dir, d), 0o755); err != nil {
			t.Fatal(err)
		}
	}
	for _, f := range []string{"a.txt", "b.txt", ".c"} {
		if err := os.WriteFile(filepath.Join(dir, f), nil, 0o644); err != nil {
			t.Fatal(err)
		}
	}
	names, files := subdirs(dir)
	if strings.Join(names, ",") != "가,나" || files != 2 {
		t.Errorf("폴더 %v, 파일 %d", names, files)
	}
}

func TestNumberNewsCite(t *testing.T) {
	out, list := number("요금 인하 기사가 났습니다 [news:89e27b93c07f603a]. 매출은 [doc:20#p11]")
	if out != "요금 인하 기사가 났습니다[1]. 매출은[2]" || len(list) != 2 || list[0].Doc != "news:89e27b93c07f603a" || list[1].Doc != "20" || list[1].Unit != "p11" {
		t.Errorf("%q %+v", out, list)
	}
}

func TestQuestionReachesAgentWithoutStellaWording(t *testing.T) {
	var out bytes.Buffer
	var qs [][]string
	var prompts []string
	s := &Session{
		Version: "t", User: "가나", In: strings.NewReader("/view\nSKT 이익이 왜 줄었어\n/report 3사 비교\nexit\n"), Out: &out,
		Canvas: func() (string, string) { return "7", "시험 페이지" },
		Ask: func(ctx context.Context, prompt, _ string, _ func(agent.Event)) (agent.Result, error) {
			qs, prompts = append(qs, agent.QuestionsOf(ctx)), append(prompts, prompt)
			return agent.Result{Text: "답", SessionID: "s1"}, nil
		},
		Command: func(string, []string) (string, bool) { return "", false },
		Explain: func(err error) string { return err.Error() },
		View: func() (string, error) {
			return "페이지의 공시 표 카드 「손익」(card_id 1111)를 기준으로 답해 주세요.\n질문: 왜 줄었어?", nil
		},
	}
	if err := s.Run(true); err != nil {
		t.Fatal(err)
	}
	// 차례마다 최근 질문을 새것부터 넘긴다. /report 차례는 빈 글로 한 칸을 차지한다
	want := [][]string{{"왜 줄었어?"}, {"SKT 이익이 왜 줄었어", "왜 줄었어?"}, {"", "SKT 이익이 왜 줄었어", "왜 줄었어?"}}
	if !reflect.DeepEqual(qs, want) || !strings.Contains(prompts[0], "card_id 1111") {
		t.Errorf("질문 %q, 보낸 글 %q", qs, prompts)
	}
}

func TestRecentQuestionsResetWithConversation(t *testing.T) {
	var out bytes.Buffer
	var qs [][]string
	in := "질문1\n질문2\n/refresh\n캔버스에 올려 줘\n" + strings.Repeat("또\n", keepQuestions) + "exit\n"
	s := &Session{
		Version: "t", User: "가나", In: strings.NewReader(in), Out: &out,
		Canvas: func() (string, string) { return "", "" },
		Ask: func(ctx context.Context, _, _ string, _ func(agent.Event)) (agent.Result, error) {
			qs = append(qs, agent.QuestionsOf(ctx))
			return agent.Result{Text: "답", SessionID: "s1"}, nil
		},
		Command: func(string, []string) (string, bool) { return "", false },
		Explain: func(err error) string { return err.Error() },
	}
	if err := s.Run(true); err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(qs[1], []string{"질문2", "질문1"}) {
		t.Errorf("둘째 차례 %q", qs[1])
	}
	// 새 대화는 앞의 질문을 넘기지 않는다
	if !reflect.DeepEqual(qs[2], []string{"캔버스에 올려 줘"}) {
		t.Errorf("새 대화 첫 차례 %q", qs[2])
	}
	last := qs[len(qs)-1]
	if len(last) != keepQuestions || last[0] != "또" || last[keepQuestions-1] != "또" {
		t.Errorf("최근 %d개만 남아야 합니다: %q", keepQuestions, last)
	}
	if got := qs[len(qs)-2]; got[len(got)-1] != "캔버스에 올려 줘" {
		t.Errorf("앞 차례 %q", got)
	}
}

func TestPlaceWideCharAtEdge(t *testing.T) {
	// 폭 5에 "ab가" 다음 "나"는 줄 끝 한 칸에 들지 않아 다음 줄 첫 칸으로 간다
	if r, c := place("ab가", '나', 5); r != 1 || c != 0 {
		t.Errorf("(%d,%d)", r, c)
	}
	if r, c := place("ab가나", 0, 5); r != 1 || c != 2 {
		t.Errorf("(%d,%d)", r, c)
	}
	if r, c := place("abcd", 'e', 5); r != 0 || c != 4 {
		t.Errorf("(%d,%d)", r, c)
	}
	if r, c := place("abcde", 0, 5); r != 1 || c != 0 {
		t.Errorf("(%d,%d)", r, c)
	}
}

// 표가 창보다 넓어도 숫자 칸은 자르지 않는다. 글이 든 넓은 열부터 줄이고, 그래도 안 되면 줄마다 풀어 적는다.
func TestTableNeverCutsNumbers(t *testing.T) {
	md := "| 회사 | 영업이익 | 비고 |\n|---|---|---|\n| SKT | 1조 732억원 | 일회성 비용이 반영되어 전년보다 크게 줄었습니다 |\n| KT | - | 해당 없음 |\n| LGU+ | 8,921억원 | 5G 가입자 증가 |"
	out := RenderWidth(md, false, 60)
	for _, want := range []string{"1조 732억원", "8,921억원", "영업이익"} {
		if !strings.Contains(out, want) {
			t.Errorf("숫자 열이 잘렸습니다(%q 없음):\n%s", want, out)
		}
	}
	for _, l := range strings.Split(out, "\n") {
		if width(l) > 60 {
			t.Errorf("줄이 창을 넘습니다(%d칸): %q", width(l), l)
		}
	}
	// 숫자 열만으로 창을 넘으면 표를 그리지 않고 풀어 적는다. 값은 하나도 잘리지 않는다.
	wide := "| 계정 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |\n|---|---|---|---|---|---|---|\n| 영업수익 | 16조 7,486억원 | 17조 3,050억원 | 17조 6,085억원 | 17조 9,406억원 | 14조 3,726억원 | 4조 4,973억원 |\n| 영업이익 | 1조 3,872억원 | 1조 6,121억원 | 1조 7,532억원 | 1조 8,234억원 | 1조 732억원 | 5,523억원 |"
	out = RenderWidth(wide, false, 80)
	for _, want := range []string{"영업수익", "영업이익", "16조 7,486억원", "4조 4,973억원", "5,523억원", "2026"} {
		if !strings.Contains(out, want) {
			t.Errorf("풀어 적은 표에 %q 가 없습니다:\n%s", want, out)
		}
	}
	if strings.Contains(out, "…") {
		t.Errorf("값이 잘렸습니다:\n%s", out)
	}
	for _, l := range strings.Split(out, "\n") {
		if width(l) > 80 {
			t.Errorf("줄이 창을 넘습니다(%d칸): %q", width(l), l)
		}
	}
}

// 대화 밖에서 고르게 되어 있는 화면(터미널이 아님)에서는 /api 가 지금 상태만 알린다.
func TestAPICommandWithoutTerminal(t *testing.T) {
	var out bytes.Buffer
	s := &Session{
		Version: "t", User: "가나", Out: &out, In: strings.NewReader("/api\nexit\n"),
		Canvas:  func() (string, string) { return "", "" },
		Command: func(string, []string) (string, bool) { return "", false },
		Explain: func(err error) string { return err.Error() },
		Agent: &AgentSetup{State: func() AgentState {
			return AgentState{Kind: "api", Base: "https://host/v1", Model: "시험-모델", HasKey: true}
		}},
	}
	if err := s.Run(false); err != nil {
		t.Fatal(err)
	}
	if got := out.String(); !strings.Contains(got, "지금 답하는 모델: OpenAI 호환 API · 시험-모델") || !strings.Contains(got, "stella api") {
		t.Errorf("화면 = %s", got)
	}
}

// /model 에 이름을 붙이면 바로 바꾸고, 터미널이 아닌 곳에서는 목록 대신 지금 상태와 쓰는 법을 알린다.
func TestModelCommand(t *testing.T) {
	var out bytes.Buffer
	var set []string
	s := &Session{
		Version: "t", User: "가나", Out: &out, In: strings.NewReader("/model 시험-모델-2\n/model\nexit\n"),
		Canvas:  func() (string, string) { return "", "" },
		Command: func(string, []string) (string, bool) { return "", false },
		Explain: func(err error) string { return err.Error() },
		Models: func() ([]Page, string, string, error) {
			return []Page{{ID: "시험-모델-1", Name: "시험-모델-1"}}, "시험-모델-1", "host 의 모델을 고릅니다 (지금: 시험-모델-1)", nil
		},
		SetModel: func(id string) (string, error) {
			set = append(set, id)
			return "✓ 이제 " + id + " 모델로 답합니다.", nil
		},
	}
	if err := s.Run(false); err != nil {
		t.Fatal(err)
	}
	got := out.String()
	if len(set) != 1 || set[0] != "시험-모델-2" || !strings.Contains(got, "✓ 이제 시험-모델-2 모델로 답합니다.") {
		t.Errorf("바꾼 모델 %v, 화면 %s", set, got)
	}
	if !strings.Contains(got, "지금: 시험-모델-1") || !strings.Contains(got, "/model <이름>") {
		t.Errorf("목록 없이 알리는 글이 없습니다: %s", got)
	}
}

// 답을 받다가 실패하면 그 이유를 그대로 보인다. "멈췄습니다"는 사용자가 멈췄을 때만 쓴다.
func TestFailedAnswerShowsReason(t *testing.T) {
	var out bytes.Buffer
	s := &Session{
		Version: "t", User: "가나", In: strings.NewReader("질문\nexit\n"), Out: &out,
		Canvas: func() (string, string) { return "", "" },
		Ask: func(context.Context, string, string, func(agent.Event)) (agent.Result, error) {
			return agent.Result{}, errors.New("모델 서버가 gpt5 모델을 모릅니다")
		},
		Command: func(string, []string) (string, bool) { return "", false },
		Explain: func(err error) string { return err.Error() },
	}
	if err := s.Run(false); err != nil {
		t.Fatal(err)
	}
	got := out.String()
	if !strings.Contains(got, "모델 서버가 gpt5 모델을 모릅니다") || strings.Contains(got, "멈췄습니다") {
		t.Errorf("실패한 이유가 보이지 않습니다:\n%s", got)
	}
}

// /model 에 서버에 없는 이름을 넣으면 바꾸지 않고, 비슷한 이름을 알린다(터미널이 아니면 고르는 목록 없이 글로).
func TestModelCommandUnknownName(t *testing.T) {
	var out bytes.Buffer
	var set []string
	s := &Session{
		Version: "t", User: "가나", Out: &out, In: strings.NewReader("/model gpt5\nexit\n"),
		Canvas:  func() (string, string) { return "", "" },
		Command: func(string, []string) (string, bool) { return "", false },
		Explain: func(err error) string { return err.Error() },
		Models:  func() ([]Page, string, string, error) { return nil, "gpt-5.2", "", nil },
		SetModel: func(id string) (string, error) {
			set = append(set, id)
			return "", &UnknownModel{Name: id, Host: "host", Similar: []string{"gpt-5.2", "gpt-5.2-mini"}}
		},
	}
	if err := s.Run(false); err != nil {
		t.Fatal(err)
	}
	got := out.String()
	if len(set) != 1 || !strings.Contains(got, "host 에는 gpt5 모델이 없어 바꾸지 않았습니다. 비슷한 이름: gpt-5.2, gpt-5.2-mini") {
		t.Errorf("바꾼 모델 %v, 화면 %s", set, got)
	}
}

// 정해 둔 사내 자료 폴더가 없어졌으면 첫 화면에 그렇게 알리고 다시 정하기를 권한다.
func TestHomeWarnsGoneFolder(t *testing.T) {
	gone := filepath.Join(t.TempDir(), "없어진 폴더")
	s := &Session{Version: "9.9", User: "가나", Dir: gone, Model: func() string { return "" }}
	out := s.home(newStyle(false), Home{}, 100)
	if !strings.Contains(out, "! 사내 자료 폴더를 찾지 못해 이번에는 읽지 않습니다") || !strings.Contains(out, "/folder") {
		t.Errorf("없어진 폴더를 알리지 않습니다:\n%s", out)
	}
	s.Dir = t.TempDir()
	if out := s.home(newStyle(false), Home{}, 100); strings.Contains(out, "찾지 못해") || !strings.Contains(out, "사내 자료: ") {
		t.Errorf("있는 폴더인데 경고합니다:\n%s", out)
	}
}
