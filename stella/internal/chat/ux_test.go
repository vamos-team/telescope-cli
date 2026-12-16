package chat

import (
	"bytes"
	"context"
	"errors"
	"strings"
	"testing"
	"time"

	"stella/internal/agent"
)

func TestHomeShowsConnectionOnlyWhenChecked(t *testing.T) {
	s := &Session{Version: "t", User: "가나", Model: func() string { return "" }}
	c := func() *CanvasInfo { return &CanvasInfo{ID: "7", Name: "시험", Kinds: map[string]int{}, With: -1} }
	if out := s.home(newStyle(false), Home{Canvas: c()}, 80); strings.Contains(out, "연결됨") {
		t.Errorf("확인하지 않았는데 연결됨이 보입니다:\n%s", out)
	}
	if out := s.home(newStyle(false), Home{Canvas: c(), Online: true}, 80); !strings.Contains(out, "● 가나 님  · telescope 연결됨") || !strings.Contains(out, "아직 카드가 없습니다") {
		t.Errorf("연결을 확인했을 때:\n%s", out)
	}
	h := Home{Canvas: &CanvasInfo{ID: "7", Name: "시험", With: -1}, Err: "telescope 에 연결하지 못했습니다 · /status 로 확인합니다"}
	for _, w := range []int{120, 80, 40} {
		out := s.home(newStyle(false), h, w)
		for _, want := range []string{"○ 가나 님", "telescope 에 연결하지", "카드 수를 읽지 못했습니다", "/view"} {
			if !strings.Contains(out, want) {
				t.Errorf("너비 %d: %q 가 없습니다:\n%s", w, want, out)
			}
		}
		if w >= 80 && !strings.Contains(out, "· /status 로 확인합니다") {
			t.Errorf("너비 %d: 할 일 안내가 없습니다:\n%s", w, out)
		}
		for _, bad := range []string{"연결됨", "아직 카드가 없습니다", "●"} {
			if strings.Contains(out, bad) {
				t.Errorf("너비 %d: 실패했는데 %q 가 보입니다:\n%s", w, bad, out)
			}
		}
		for _, l := range strings.Split(out, "\n") {
			if width(l) > max(w, 70) {
				t.Errorf("너비 %d 에서 줄이 넘칩니다: %q", w, l)
			}
		}
	}
}

func TestCtrlCTwiceToQuit(t *testing.T) {
	var out bytes.Buffer
	s := &Session{}
	ed := &lineEditor{out: &out}
	var armed time.Time
	now := time.Unix(1000, 0)
	// 입력 칸이 닫혀 있으면 예전처럼 바로 끝낸다.
	if !s.interrupted(ed, &armed, now) {
		t.Fatal("입력 칸이 없을 때는 끝내야 합니다")
	}
	typed := "질문"
	draws := 0
	ed.onInt = func() bool {
		if typed == "" {
			return false
		}
		typed = ""
		return true
	}
	ed.repaint = func() { draws++ }
	// 친 글이 있으면 지우기만 한다.
	if s.interrupted(ed, &armed, now) || typed != "" || !armed.IsZero() {
		t.Fatalf("친 글을 지우기만 해야 합니다: %q %v", typed, armed)
	}
	// 빈 칸에서 처음 누르면 안내만 보인다.
	if s.interrupted(ed, &armed, now) || ed.notice != "한 번 더 누르면 끝냅니다" || draws != 1 {
		t.Fatalf("첫 번째: 안내 %q, 그리기 %d", ed.notice, draws)
	}
	// 2초 안에 다시 누르면 끝낸다.
	if !s.interrupted(ed, &armed, now.Add(time.Second)) {
		t.Fatal("2초 안에 두 번 누르면 끝내야 합니다")
	}
	// 2초가 지나면 처음부터 다시 센다.
	armed = now
	if s.interrupted(ed, &armed, now.Add(3*time.Second)) {
		t.Fatal("2초가 지난 뒤의 Ctrl-C 는 첫 번째로 봐야 합니다")
	}
	// 안내를 띄운 뒤 글쇠를 눌러 안내가 걷혔으면(치고 지운 경우), 2초 안이라도 다음 Ctrl-C 는 첫 번째로 본다.
	armed = time.Time{}
	if s.interrupted(ed, &armed, now) || ed.notice == "" {
		t.Fatal("안내가 보여야 합니다")
	}
	ed.notice = "" // read 의 handle 이 글쇠를 받으면 이렇게 거둔다
	if s.interrupted(ed, &armed, now.Add(time.Second)) {
		t.Fatal("안내가 걷힌 뒤의 Ctrl-C 로 바로 끝내면 안 됩니다")
	}
	if ed.notice == "" || !s.interrupted(ed, &armed, now.Add(1500*time.Millisecond)) {
		t.Fatal("다시 띄운 안내가 보이는 동안에는 한 번 더 누르면 끝내야 합니다")
	}
	// 글을 지운 Ctrl-C 는 남은 안내를 거둬, 다음 Ctrl-C 가 끝내기가 되지 않게 한다.
	armed = now
	typed = "다시"
	if s.interrupted(ed, &armed, now.Add(time.Second)) || ed.notice != "" {
		t.Fatalf("글을 지울 때 안내를 거둬야 합니다: %q", ed.notice)
	}
	if s.interrupted(ed, &armed, now.Add(1200*time.Millisecond)) {
		t.Fatal("글을 지운 다음 Ctrl-C 는 첫 번째로 봐야 합니다")
	}
	// 안내는 그 번호의 것만 거둔다.
	_, _, _, seq := ed.interrupt("한 번 더 누르면 끝냅니다")
	ed.clearNotice(seq - 1)
	if ed.notice == "" {
		t.Fatal("지난 안내의 시간이 다 되었다고 새 안내를 지우면 안 됩니다")
	}
	ed.clearNotice(seq)
	if ed.notice != "" {
		t.Fatal("안내가 지워지지 않았습니다")
	}
	if !strings.Contains(help, "두 번 누르면 끝냅니다") {
		t.Error("도움말에 Ctrl-C 안내가 없습니다")
	}
}

func TestProgressLabelShowsElapsedAndHowToStop(t *testing.T) {
	p := &progress{st: style{}, w: 80, cur: "telescope에서 공시 표를 찾습니다", stoppable: true}
	if got := p.label(time.Second); got != p.cur {
		t.Errorf("1초: %q", got)
	}
	if got := p.label(4 * time.Second); !strings.HasSuffix(got, "· 4초") {
		t.Errorf("4초: %q", got)
	}
	if got := p.label(12 * time.Second); !strings.HasSuffix(got, "· 12초 · Ctrl-C 로 멈춥니다") {
		t.Errorf("12초: %q", got)
	}
	p.stoppable = false
	if got := p.label(12 * time.Second); strings.Contains(got, "Ctrl-C") {
		t.Errorf("멈출 수 없는 일에 멈추는 법을 보이면 안 됩니다: %q", got)
	}
	p.w, p.stoppable = 30, true
	if got := p.label(12 * time.Second); width(got)+4 > 30 {
		t.Errorf("좁은 창에서 넘칩니다(%d칸): %q", width(got), got)
	}
	// 움직임을 끄면 시작한 일을 한 줄로만 알린다.
	var out bytes.Buffer
	t.Setenv("STELLA_NO_ANIM", "1")
	s := &Session{Out: &out, Color: true}
	q := s.spin(newStyle(true), true, "근거를 확인하고 있습니다", true)
	q.quit()
	if strings.Contains(out.String(), "⠋") || strings.Contains(out.String(), "\033[?25l") || !strings.Contains(out.String(), "근거를 확인하고 있습니다") {
		t.Errorf("움직임을 끈 화면: %q", out.String())
	}
}

func TestRenderFitsTablesAndMarksLists(t *testing.T) {
	md := "| 계정 | 2024 | 2025 |\n|---|---|---|\n| " + strings.Repeat("아주 긴 계정 이름 ", 6) + "| 1,234,567 | 2,345,678 |\n| 영업이익 | 10 | 20 |\n\n1. 첫째\n> 인용한 대목"
	for _, limit := range []int{40, 60} {
		out := RenderWidth(md, false, limit)
		for _, l := range strings.Split(out, "\n") {
			if strings.HasPrefix(l, "┌") || strings.HasPrefix(l, "│") || strings.HasPrefix(l, "└") || strings.HasPrefix(l, "├") {
				if width(l) > limit {
					t.Errorf("한도 %d 를 넘는 줄(%d칸): %q", limit, width(l), l)
				}
			}
		}
		if !strings.Contains(out, "1,234,567") || !strings.Contains(out, "2,345,678") || !strings.Contains(out, "…") {
			t.Errorf("숫자는 자르지 않고 계정 이름을 줄여야 합니다:\n%s", out)
		}
		if !strings.Contains(out, "1. 첫째") || !strings.Contains(out, "│ 인용한 대목") {
			t.Errorf("번호 줄과 인용 줄:\n%s", out)
		}
	}
	if out := Render(md, false); strings.Contains(out, "…") {
		t.Errorf("한도가 없으면 줄이지 않습니다:\n%s", out)
	}
}

func TestShowShapesNotes(t *testing.T) {
	got := showText(style{}, "✓ 사내 자료 폴더를 정했습니다: /자료\n  이 폴더의 파일만 읽습니다.\n! 서버가 답하지 않았습니다\n· 바꾸지 않았습니다\n표 머리\n  들여 쓴 줄")
	want := "  ✓ 사내 자료 폴더를 정했습니다: /자료\n    이 폴더의 파일만 읽습니다.\n  ! 서버가 답하지 않았습니다\n  · 바꾸지 않았습니다\n  표 머리\n    들여 쓴 줄"
	if got != want {
		t.Errorf("알림 모양:\n%s\n원하는 모양:\n%s", got, want)
	}
	var out bytes.Buffer
	s := &Session{Out: &out}
	s.note(style{}, noteErr, "모르는 명령입니다")
	if out.String() != "  ! 모르는 명령입니다\n" {
		t.Errorf("%q", out.String())
	}
}

func TestLoginAsksPasswordAgain(t *testing.T) {
	run := func(input string, fail func(n int) error) (string, []string) {
		var out bytes.Buffer
		var tries []string
		acct := Account{}
		s := &Session{
			Version: "t", Out: &out, In: strings.NewReader(input),
			Canvas:  func() (string, string) { return "", "" },
			Command: func(string, []string) (string, bool) { return "", false },
			Explain: func(err error) string { return err.Error() },
			Account: func() Account { return acct },
			Login: func(emp, pw string) (string, error) {
				tries = append(tries, emp+"/"+pw)
				if err := fail(len(tries)); err != nil {
					return "", err
				}
				acct.LoggedIn, acct.User = true, "가나"
				return "✓ 가나 님, 로그인되었습니다.", nil
			},
			LoginIssue: func(err error) (bool, bool) { return err.Error() == "틀림", err.Error() == "연결 안 됨" },
		}
		if err := s.Run(false); err != nil {
			t.Fatal(err)
		}
		return out.String(), tries
	}
	wrong := errors.New("틀림")
	out, tries := run("/login\n0001\n하나\n둘\n셋\nexit\n", func(n int) error {
		if n < 3 {
			return wrong
		}
		return nil
	})
	if strings.Join(tries, ",") != "0001/하나,0001/둘,0001/셋" || !strings.Contains(out, "비밀번호를 다시 입력해 주세요") || !strings.Contains(out, "✓ 가나 님, 로그인되었습니다.") {
		t.Errorf("사번은 두고 비밀번호만 다시 물어야 합니다: %v\n%s", tries, out)
	}
	if _, tries := run("/login\n0001\n하나\n둘\n셋\n넷\nexit\n", func(int) error { return wrong }); len(tries) != loginTries {
		t.Errorf("세 번까지만 묻습니다: %v", tries)
	}
	if out, tries := run("/login\n0001\n하나\n\nexit\n", func(int) error { return wrong }); len(tries) != 1 || !strings.Contains(out, "로그인하지 않았습니다") {
		t.Errorf("Enter 만 치면 그만둡니다: %v\n%s", tries, out)
	}
	if out, tries := run("/login\n0001\n하나\nexit\n", func(int) error { return errors.New("연결 안 됨") }); len(tries) != 1 || !strings.Contains(out, "/status 로 확인합니다") || strings.Contains(out, "다시 입력해") {
		t.Errorf("연결 오류면 다시 묻지 않고 /status 를 알립니다: %v\n%s", tries, out)
	}
}

func TestAnswerBlockAndCitesTimeout(t *testing.T) {
	old := citeWait
	citeWait = 20 * time.Millisecond
	defer func() { citeWait = old }()
	var out bytes.Buffer
	s := &Session{
		Version: "t", User: "가나", In: strings.NewReader("2\n질문\nexit\n"), Out: &out,
		Canvas: func() (string, string) { return "7", "시험 페이지" },
		Ask: func(context.Context, string, string, func(agent.Event)) (agent.Result, error) {
			return agent.Result{Text: "영업이익은 10입니다 [doc:20#p11].\n둘째 줄", Model: "sonnet"}, nil
		},
		Cites: func(ctx context.Context, cites []Cite) []Evidence {
			<-ctx.Done() // 시간이 넘을 때까지 답하지 않는다
			return nil
		},
		Command: func(string, []string) (string, bool) { return "", false },
		Explain: func(err error) string { return err.Error() },
		View:    func() (string, error) { return "", nil },
	}
	if err := s.Run(false); err != nil {
		t.Fatal(err)
	}
	got := out.String()
	for _, want := range []string{
		"  → /view", "  ✦ 답\n  영업이익은 10입니다[1].\n  둘째 줄", "  ! 시간 안에 근거를 다 확인하지 못했습니다",
		"  근거\n    [1] 문서 20 · p11", "  · sonnet 모델이 답했습니다", "  · 페이지 화면은 터미널에서",
	} {
		if !strings.Contains(got, want) {
			t.Errorf("%q 가 없습니다:\n%s", want, got)
		}
	}
	if strings.Index(got, "시간 안에 근거를") > strings.Index(got, "  근거\n") {
		t.Error("확인하지 못했다는 줄은 근거 목록 앞에 와야 합니다")
	}
}

func TestFirstHintAndBoxAfterNewPage(t *testing.T) {
	in := Account{LoggedIn: true}
	if got := firstHint(in, true); got != "1–5 · / 명령" {
		t.Errorf("%q", got)
	}
	if got := firstHint(Account{LoggedIn: true, Dir: t.TempDir()}, false); got != "1–2 · / 명령" {
		t.Errorf("%q", got)
	}
	s := &Session{Canvas: func() (string, string) { return "7", "시험" }}
	if f := s.footer(newStyle(false), 80, "1–4 · / 명령"); !strings.HasSuffix(f, "1–4 · / 명령") {
		t.Errorf("%q", f)
	}
	var out bytes.Buffer
	homes := 0
	id := ""
	s = &Session{
		Version: "t", User: "가나", In: strings.NewReader("/new 새 검토\nexit\n"), Out: &out,
		Canvas: func() (string, string) { return id, "새 검토" },
		Ask: func(context.Context, string, string, func(agent.Event)) (agent.Result, error) {
			return agent.Result{}, nil
		},
		Command: func(string, []string) (string, bool) { return "", false },
		Explain: func(err error) string { return err.Error() },
		Home: func() Home {
			homes++
			if id == "" {
				return Home{Online: true}
			}
			return Home{Online: true, Canvas: &CanvasInfo{ID: id, Name: "새 검토", Kinds: map[string]int{}, With: 0}}
		},
		NewPage: func(name string, _ bool, _ string) (string, error) {
			id = "8"
			return "✓ 새 페이지를 만들었습니다: " + name, nil
		},
	}
	if err := s.Run(false); err != nil {
		t.Fatal(err)
	}
	got := out.String()
	if homes != 2 || strings.Count(got, "╭ 작업 중인 페이지") != 2 || !strings.Contains(got, "8  새 검토") || !strings.Contains(got, "  ✓ 새 페이지를 만들었습니다: 새 검토") {
		t.Errorf("새 페이지를 만든 뒤 상자를 다시 보여야 합니다(%d번 읽음):\n%s", homes, got)
	}
	if got := backText(Home{Canvas: &CanvasInfo{Kinds: map[string]int{"memo": 2, "table": 3}}}); got != "페이지 화면에서 돌아왔습니다 · 카드 5장" {
		t.Errorf("%q", got)
	}
	if got := backText(Home{Canvas: &CanvasInfo{}, Err: "x"}); strings.Contains(got, "카드") {
		t.Errorf("읽지 못했으면 카드 수를 말하지 않습니다: %q", got)
	}
}

func TestPickLinesFitOneRowEach(t *testing.T) {
	ed := &lineEditor{color: true}
	title := "사내 자료 폴더를 고릅니다. 에이전트가 이 폴더의 파일만 읽습니다. 어디에서 찾을까요? " + strings.Repeat("아주 긴 경로 ", 6)
	ed.hint = "↑↓ 고르기 · → 펼치기 · ← 위로 · Enter 정하기 · q 그만두기 " + strings.Repeat("덧붙인 안내 ", 6)
	pages := []Page{{ID: "1", Name: strings.Repeat("긴 페이지 이름 ", 10), Info: "메모 3"}, {ID: "2", Name: "짧은 이름"}}
	for _, w := range []int{40, 80, 110} {
		lines := ed.pickLines(title, pages, "2", 0, w)
		if len(lines) < len(pages)+2 {
			t.Fatalf("너비 %d: 줄 수 %d", w, len(lines))
		}
		// 고른 줄의 설명은 자르지 않는다(넘치면 아랫줄로 접는다)
		if !strings.Contains(visible(strings.Join(lines, "\n")), "메모 3") {
			t.Errorf("너비 %d: 고른 페이지의 설명이 잘렸습니다", w)
		}
		for _, l := range lines {
			// 줄 끝까지 채우면 터미널에 따라 줄이 넘어가므로 폭보다 좁아야 한다.
			if width(visible(l)) >= w {
				t.Errorf("너비 %d 에서 한 줄을 넘습니다(%d칸): %q", w, width(visible(l)), visible(l))
			}
		}
	}
}

func TestPageBoxKeepsCardsOfReadPageWhenOffline(t *testing.T) {
	s := &Session{Version: "t", User: "가나", Model: func() string { return "" }}
	// 내 컴퓨터 페이지는 telescope 에 닿지 않아도 읽힌다. 연결 실패를 알리면서 카드는 그대로 보인다.
	h := Home{
		Canvas: &CanvasInfo{ID: "L1a2b3c4d", Name: "사내 검토", Kinds: map[string]int{"memo": 2}, With: 0},
		Err:    "telescope 에 연결하지 못했습니다 · /status 로 확인합니다",
	}
	out := s.home(newStyle(false), h, 100)
	for _, want := range []string{"○ 가나 님", "telescope 에 연결하지", "메모 2"} {
		if !strings.Contains(out, want) {
			t.Errorf("%q 가 없습니다:\n%s", want, out)
		}
	}
	for _, bad := range []string{"연결됨", "카드 수를 읽지 못했습니다"} {
		if strings.Contains(out, bad) {
			t.Errorf("%q 가 보입니다:\n%s", bad, out)
		}
	}
}

func TestProgressHidesAsidesWithoutHangul(t *testing.T) {
	p := &progress{st: style{}, w: 80}
	p.say("Link the second table, then add the conclusion memo.")
	if p.sub != "" {
		t.Errorf("영어 혼잣말이 보입니다: %q", p.sub)
	}
	p.say("두 번째 표를 잇겠습니다.\nmore")
	if p.sub != "두 번째 표를 잇겠습니다." {
		t.Errorf("한국어 말: %q", p.sub)
	}
}
