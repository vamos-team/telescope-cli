package view

import (
	"context"
	"strings"
	"testing"
	"time"
)

func TestMemoIndexGolden(t *testing.T) {
	// 브라우저 화면(app.js)도 같은 값을 내야 한다.
	for id, want := range map[string]int{
		"11111111-1111-4111-8111-111111111111":  3,
		"22222222-2222-4222-8222-222222222222":  1,
		"33333333-3333-4333-8333-333333333333":  3,
		"11111111-1111-4111-8111-111111111111 ": MemoIndex("11111111-1111-4111-8111-111111111111 "),
	} {
		if got := MemoIndex(id); got != want {
			t.Errorf("MemoIndex(%q) = %d, 바라는 값 %d", id, got, want)
		}
	}
	if MemoIndex("ABCDEF") != MemoIndex("abcdef") {
		t.Error("대소문자에 따라 색이 달라지면 안 됩니다")
	}
}

func TestMemoColorsSkipTakenAndNearestMemo(t *testing.T) {
	a, b, c := "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222", "33333333-3333-4333-8333-333333333333"
	kinds := map[string]string{a: "memo", b: "memo", c: "memo",
		"t1": "table", "t2": "table", "d1": "doc", "ai": "summary", "x": "doc", "lone": "table"}
	links := [][2]string{
		{a, "t1"}, {"t1", "d1"}, // a 에서 한 선, 두 선
		{"d1", b},            // b 에서도 d1 까지 한 선: b 가 더 가깝다
		{c, "t2"}, {"t2", a}, // t2 는 a, c 에서 똑같이 한 선: id 가 앞선 a
		{a, "ai"}, {"ai", "x"}, // 웹 AI 카드 너머로는 가지 않는다
	}
	got := MemoColors(kinds, links)
	want := map[string]int{a: 3, b: 1, c: 4, "t1": 3, "d1": 1, "t2": 3, "ai": 3}
	for id, w := range want {
		if g, ok := got[id]; !ok || g != w {
			t.Errorf("%s: %d(%v), 바라는 값 %d", id, g, ok, w)
		}
	}
	for _, id := range []string{"x", "lone"} {
		if _, ok := got[id]; ok {
			t.Errorf("%s 는 어느 메모에도 닿지 않아 색이 없어야 합니다", id)
		}
	}
	// 메모가 8개를 넘으면 겹침을 피하지 않는다.
	many := map[string]string{}
	for i := 0; i < 9; i++ {
		many[string(rune('a'+i))] = "memo"
	}
	for id, i := range MemoColors(many, nil) {
		if i != MemoIndex(id) {
			t.Errorf("메모 9개일 때 %s = %d, 바라는 값 %d", id, i, MemoIndex(id))
		}
	}
}

func TestKindsTable(t *testing.T) {
	for key, want := range map[string][2]string{
		"memo": {"메모", "메모"}, "table": {"공시 표", "표"}, "doc": {"문서", "문서"}, "file": {"사내 자료", "사내"},
		"compare": {"비교", "비교"}, "chart": {"시각화", "그림"}, "dash": {"지표", "지표"}, "calc": {"계산", "계산"},
		"summary": {"웹 AI 정리", "AI정리"}, "analyst_view": {"애널리스트 의견(모델)", "AI의견"},
	} {
		k := KindOf(key)
		if k.Name != want[0] || k.Short != want[1] || width(k.Short) > 6 {
			t.Errorf("%s = %+v", key, k)
		}
	}
	if KindOf("new").Name != "new" {
		t.Error("모르는 종류는 받은 글을 이름으로 씁니다")
	}
}

func TestListShowsMemoBarAndKindColor(t *testing.T) {
	f := sample()
	m := newModel(f.source(), true)
	m.reload("")
	ls := m.listLines(60, 10)
	bar := "\033[38;5;" // 메모 색
	if !strings.HasPrefix(ls[0], bar) || !strings.HasPrefix(ls[1], bar) {
		t.Errorf("메모 줄과 묶인 카드 줄 앞에 ▍ 가 없습니다: %q", ls[:2])
	}
	if !strings.Contains(ls[1], KindOf("table").Color+"표") {
		t.Errorf("종류 칸이 칠해지지 않았습니다: %q", ls[1])
	}
	if strings.HasPrefix(ls[3], bar) {
		t.Errorf("메모에 이어지지 않은 카드에는 색이 없어야 합니다: %q", ls[3])
	}
	// 색을 끄면 그리지 않고 칸만 맞춘다.
	m.color = false
	for _, l := range m.listLines(60, 10) {
		if strings.Contains(l, "▍") || strings.Contains(l, "\033") {
			t.Errorf("색을 끈 줄 = %q", l)
		}
	}
}

func TestHintsFollowCardKind(t *testing.T) {
	m, _ := open(t)
	keys(m, "down") // 표 카드
	h := plain(m.hintLine(200))
	if !strings.Contains(h, "t 표 전체") || strings.Contains(h, "f 문서") {
		t.Errorf("표 카드 안내 = %q", h)
	}
	keys(m, "down") // 문서 카드
	h = plain(m.hintLine(200))
	if !strings.Contains(h, "f 문서 안 찾기") || strings.Contains(h, "t 표") {
		t.Errorf("문서 카드 안내 = %q", h)
	}
	for _, w := range []int{80, 60} {
		h = plain(m.hintLine(w))
		if width(h) > w || !strings.Contains(h, "? 도움말") || !strings.Contains(h, "q 대화로") || strings.Contains(h, "r 다시") {
			t.Errorf("%d칸 안내 = %q", w, h)
		}
	}
	if strings.Contains(plain(m.hintLine(200)), "g ") {
		t.Error("g/G 대신 Home/End 를 안내합니다")
	}
	keys(m, "?")
	if s := screen(m, 100, 30); !strings.Contains(s, "글쇠 안내") || !strings.Contains(s, "Home End") {
		t.Errorf("도움말:\n%s", s)
	}
	keys(m, "x")
	if m.mode != modeList || m.done {
		t.Error("도움말은 아무 글쇠로 닫히고 화면은 남습니다")
	}
}

func TestEscTwiceToLeave(t *testing.T) {
	m, _ := open(t)
	now := time.Unix(1000, 0)
	m.now = func() time.Time { return now }
	keys(m, "esc")
	if m.done || !strings.Contains(m.status, "q 를 누르면 대화로 돌아갑니다") {
		t.Fatalf("첫 Esc: done=%v %q", m.done, m.status)
	}
	now = now.Add(2 * time.Second)
	keys(m, "esc")
	if m.done {
		t.Fatal("시간이 지난 뒤의 Esc 는 다시 처음부터 셉니다")
	}
	now = now.Add(time.Second)
	keys(m, "esc")
	if !m.done {
		t.Error("잠깐 안에 두 번 누르면 닫힙니다")
	}
	m, _ = open(t)
	keys(m, "q")
	if !m.done {
		t.Error("q 는 바로 닫습니다")
	}
}

func TestAddedCardIsSelected(t *testing.T) {
	m, f := open(t)
	src := f.source()
	src.AddTable = func(_ context.Context, id string, rows, cols []int) error {
		f.cards = append(f.cards, map[string]any{"card_id": "new", "kind": "table", "table_id": id, "x": 0.0, "y": 0.0})
		return nil
	}
	m.src = src
	keys(m, "/")
	typeText(m, "충당부채")
	keys(m, "enter")
	if c := m.current(); c == nil || c.id != "new" {
		t.Fatalf("새 카드에 서지 않았습니다: %+v", c)
	}
	if m.statusKind != stOK || m.status != "표를 올렸습니다. Esc 로 목록에서 볼 수 있습니다." {
		t.Errorf("알림 = %s %q", m.statusKind, m.status)
	}
	if s := screen(m, 120, 24); !strings.Contains(s, "✓ 올림") {
		t.Errorf("이미 올린 결과에 표시가 없습니다:\n%s", s)
	}
	// 이미 올린 결과는 한 번 묻고 올린다.
	n := len(f.cards)
	keys(m, "enter")
	if len(f.cards) != n || !strings.Contains(m.status, "한 번 더 Enter") {
		t.Fatalf("묻지 않고 올렸습니다: %q", m.status)
	}
	keys(m, "enter")
	if len(f.cards) != n+1 {
		t.Error("두 번째 Enter 에 올려야 합니다")
	}
	keys(m, "esc")
	if m.mode != modeList || m.status == "" {
		t.Errorf("Esc 뒤에도 올렸다는 알림이 보여야 합니다: %q", m.status)
	}
}

func TestReloadKeepsContentUntilNewArrives(t *testing.T) {
	m, f := open(t)
	keys(m, "down")
	var jobs []func() func()
	m.run = func(job func() func()) { jobs = append(jobs, job) }
	keys(m, "r")
	if s := screen(m, 120, 24); !strings.Contains(s, "가나전자 기타영업비용") || !strings.Contains(s, "불러오는 중") {
		t.Errorf("다시 읽는 동안 예전 제목이 보여야 합니다:\n%s", s)
	}
	before := len(f.tools)
	for len(jobs) > 0 {
		j := jobs[0]
		jobs = jobs[1:]
		j()()
	}
	if len(f.tools) == before {
		t.Error("받아 둔 내용도 새로 받아야 합니다")
	}
	if c := m.current(); c == nil || c.id != "t1" || m.statusKind != stOK || m.status != "다시 읽었습니다." {
		t.Errorf("고른 카드 %v, 알림 %q", c, m.status)
	}
	if len(m.stale) != 0 {
		t.Errorf("다시 받을 것이 남았습니다: %v", m.stale)
	}
}

func TestStatusKindsAndAutoClear(t *testing.T) {
	m, _ := open(t)
	var timers []func()
	m.after = func(_ time.Duration, f func()) { timers = append(timers, f) }
	m.setStatus(stOK, "첫 알림")
	m.setStatus(stInfo, "둘째 알림")
	timers[0]() // 먼저 건 시계는 다음 알림을 지우지 않는다
	if m.status != "둘째 알림" {
		t.Fatalf("알림 = %q", m.status)
	}
	timers[1]()
	if m.status != "" {
		t.Errorf("알림이 지워지지 않았습니다: %q", m.status)
	}
	m.setStatus(stErr, "연결하지 못했습니다")
	if len(timers) != 2 {
		t.Error("오류는 저절로 지우지 않습니다")
	}
	m.color = true
	if l := m.statusLine(60); !strings.Contains(l, errCol) || !strings.Contains(plain(l), "! 연결하지 못했습니다") {
		t.Errorf("오류 줄 = %q", l)
	}
	keys(m, "down")
	if m.status != "" {
		t.Error("오류는 다음 글쇠에서 지웁니다")
	}
	m.setStatus(stOK, "지웠습니다")
	if l := m.statusLine(60); !strings.Contains(l, okColor+"✓") || width(plain(l)) != 60 {
		t.Errorf("해낸 일 줄 = %q", l)
	}
}

func TestSpinnerAndElapsed(t *testing.T) {
	m, _ := open(t)
	now := time.Unix(1000, 0)
	m.now = func() time.Time { return now }
	m.begin()
	m.anim, m.spin = true, 2
	if s := screen(m, 100, 10); !strings.Contains(s, spinFrames[2]+" 불러오는 중") {
		t.Errorf("회전 표시가 없습니다:\n%s", s)
	}
	now = now.Add(4 * time.Second)
	if s := screen(m, 100, 10); !strings.Contains(s, "4초") {
		t.Errorf("걸린 시간이 없습니다:\n%s", s)
	}
	now = now.Add(8 * time.Second)
	m.anim = false
	if s := screen(m, 100, 10); !strings.Contains(s, "… 불러오는 중 · 12초 · q 로 나갈 수 있습니다") {
		t.Errorf("멈추는 방법이 없습니다:\n%s", s)
	}
	m.end()
	if s := screen(m, 100, 10); strings.Contains(s, "불러오는 중") {
		t.Errorf("다 끝났는데 기다림이 보입니다:\n%s", s)
	}
}

func TestDeleteConfirmSaysWhatHappens(t *testing.T) {
	m, f := open(t)
	keys(m, "d") // 메모, 이어진 카드 1개, telescope 페이지
	for _, want := range []string{"「[결론] 비용이 늘었…」 카드를 지울까요?", "(y 지우기 · n·Esc 그만두기)", "이어진 카드 1개는 남고 묶음에서 빠집니다", "함께 쓰는 사람에게도 지워집니다"} {
		if !strings.Contains(m.status, want) {
			t.Errorf("물음에 %q 가 없습니다: %q", want, m.status)
		}
	}
	keys(m, "down") // 방향키는 그만두면서 옮기기도 한다
	if m.mode != modeList || len(f.removed) != 0 || m.current().id != "t1" {
		t.Errorf("mode=%d removed=%v sel=%s", m.mode, f.removed, m.current().id)
	}
	m.local = true
	keys(m, "d")
	if strings.Contains(m.status, "함께 쓰는") || strings.Contains(m.status, "이어진 카드") {
		t.Errorf("내 컴퓨터 페이지의 표 카드 물음 = %q", m.status)
	}
	keys(m, "esc")
	if m.done || m.mode != modeList || len(f.removed) != 0 {
		t.Error("Esc 는 지우기만 그만둡니다")
	}
}

func TestFindJumpsToResult(t *testing.T) {
	m, _ := open(t)
	keys(m, "down", "down", "f")
	typeText(m, "보상")
	keys(m, "enter")
	if !m.detail || m.status != "1군데에서 찾았습니다." || m.statusKind != stOK {
		t.Fatalf("detail=%v 알림=%q", m.detail, m.status)
	}
	f := m.frame(120, 8)
	// 머리줄 다음 첫 줄은 그 위 한 줄, 둘째 줄이 "찾은 낱말:" 이다.
	if r := plain(f[2]); !strings.Contains(r, "찾은 낱말: 보상") {
		t.Errorf("찾은 곳으로 가지 않았습니다:\n%s", strings.Join(f, "\n"))
	}
}

func TestDetailFocusIsVisible(t *testing.T) {
	m, _ := open(t)
	keys(m, "down", "enter")
	s := screen(m, 120, 20)
	if !strings.Contains(s, "▸ ") || !strings.Contains(s, "공시 표  가나전자") {
		t.Errorf("내용 칸 제목:\n%s", s)
	}
	m.color = true
	if s := screen(m, 120, 20); !strings.Contains(s, accent+" │ ") {
		t.Error("내용 칸에 있으면 구분선을 칠합니다")
	}
	m.color = false
	if s := screen(m, 60, 12); !strings.Contains(s, "← 목록 · 표 「가나전자") {
		t.Errorf("좁은 화면에 돌아갈 곳이 없습니다:\n%s", s)
	}
}

func TestWholeTableIsPerCardAndLocalHints(t *testing.T) {
	m, _ := open(t)
	keys(m, "down", "t")
	if !m.whole["t1"] {
		t.Fatal("t 가 듣지 않습니다")
	}
	m.cards["t2"] = &card{id: "t2", kind: "table", tableID: "T1", rows: []int{0}}
	if m.whole["t2"] {
		t.Error("다른 표 카드는 그대로입니다")
	}
	m.local = true
	m.cards["c1"] = &card{id: "c1", kind: "compare"}
	m.order = append(m.order, "c1")
	m.build()
	for i, r := range m.rows {
		if r.cardID == "c1" {
			m.sel = i
		}
	}
	if s := screen(m, 120, 20); !strings.Contains(s, "o 를 눌러 브라우저에서") {
		t.Errorf("내 컴퓨터 페이지에도 브라우저 안내가 보여야 합니다:\n%s", s)
	}
}

func TestEveryLineFitsWithColor(t *testing.T) {
	f := sample()
	m := newModel(f.source(), true)
	m.reload("")
	m.anim = true
	for _, size := range [][2]int{{120, 30}, {80, 12}, {60, 10}, {40, 8}} {
		for _, step := range []string{"", "down", "enter", "esc", "d", "n", "?", "x", "/"} {
			if step != "" {
				keys(m, step)
			}
			for _, l := range m.frame(size[0], size[1]) {
				if width(plain(l)) > size[0] {
					t.Errorf("%v %q: 줄이 넘칩니다(%d칸): %q", size, step, width(plain(l)), plain(l))
				}
			}
		}
		keys(m, "esc")
	}
}

// selectCard 는 목록에서 그 카드가 있는 줄을 고른다.
func selectCard(t *testing.T, m *model, id string) {
	t.Helper()
	for i, r := range m.rows {
		if r.cardID == id && r.head == "" {
			m.sel = i
			return
		}
	}
	t.Fatalf("목록에 %s 가 없습니다", id)
}

func runAll(jobs *[]func() func()) {
	for len(*jobs) > 0 {
		j := (*jobs)[0]
		*jobs = (*jobs)[1:]
		j()()
	}
}

func TestDeleteConfirmKeepsTheAskedCard(t *testing.T) {
	m, f := open(t)
	selectCard(t, m, "d2")
	var jobs []func() func()
	m.run = func(job func() func()) { jobs = append(jobs, job) }
	// 올리기가 끝나기 전에 d 를 누르고, 그 뒤에 올리기가 끝나 다시 읽는다.
	m.markNew()
	m.change("문서를 올렸습니다.", "", func(context.Context) error {
		f.cards = append(f.cards, map[string]any{"card_id": "new", "kind": "doc", "doc_id": "30", "x": 0.0, "y": 0.0})
		return nil
	})
	keys(m, "d")
	ask := m.status
	runAll(&jobs)
	if m.mode != modeConfirm || m.status != ask || m.current() == nil || m.current().id != "d2" {
		t.Fatalf("다시 읽은 뒤 mode=%d 알림=%q 고른 카드=%v", m.mode, m.status, m.current())
	}
	m.run = func(job func() func()) { job()() }
	keys(m, "y")
	if len(f.removed) != 1 || f.removed[0] != "d2" {
		t.Errorf("물은 카드가 아닌 것을 지웠습니다: %v", f.removed)
	}

	// 묻는 동안 그 카드가 페이지에서 빠지면 묻기를 그만둔다.
	m, f = open(t)
	selectCard(t, m, "d2")
	keys(m, "d")
	f.cards = f.cards[:2]
	f.cards = append(f.cards, sample().cards[3])
	m.reloadThen("", "다시 읽었습니다.")
	if m.mode != modeList || !strings.Contains(m.status, "지우지 않았습니다") {
		t.Fatalf("mode=%d 알림=%q", m.mode, m.status)
	}
	keys(m, "y")
	if len(f.removed) != 0 {
		t.Errorf("묻기를 그만둔 뒤 y 로 지웠습니다: %v", f.removed)
	}

	// 다른 알림이 물음을 가리면 묻기를 그만둔다.
	m, f = open(t)
	keys(m, "d")
	m.setStatus(stErr, "연결하지 못했습니다")
	keys(m, "y")
	if m.mode != modeList || len(f.removed) != 0 {
		t.Errorf("물음이 가려진 뒤 y 로 지웠습니다: mode=%d %v", m.mode, f.removed)
	}
}

func TestLateFindDoesNotTakeOverScreen(t *testing.T) {
	for _, tc := range []struct {
		name string
		then func(m *model)
	}{
		{"찾기를 연 뒤", func(m *model) { keys(m, "/") }},
		{"다른 카드로 옮긴 뒤", func(m *model) { keys(m, "up") }},
	} {
		m, _ := open(t)
		selectCard(t, m, "d1")
		var jobs []func() func()
		m.run = func(job func() func()) { jobs = append(jobs, job) }
		keys(m, "f")
		typeText(m, "보상")
		keys(m, "enter")
		tc.then(m)
		mode := m.mode
		runAll(&jobs)
		if m.detail || m.jump || m.mode != mode || m.found["20"] == nil {
			t.Errorf("%s: detail=%v jump=%v mode=%d found=%v", tc.name, m.detail, m.jump, m.mode, m.found["20"] != nil)
		}
		if mode == modeSearch {
			m.run = func(job func() func()) { job()() }
			typeText(m, "충")
			if string(m.query) != "충" {
				t.Errorf("찾기 칸에 글자가 들어가지 않습니다: %q", string(m.query))
			}
		}
	}
}

func TestEscHintClearsWithWindow(t *testing.T) {
	m, _ := open(t)
	var timers []func()
	var waits []time.Duration
	m.after = func(d time.Duration, f func()) { timers, waits = append(timers, f), append(waits, d) }
	keys(m, "esc")
	if len(timers) == 0 || waits[len(waits)-1] != escAgain {
		t.Fatalf("Esc 안내를 지울 시계가 없습니다: %v", waits)
	}
	timers[len(timers)-1]()
	if m.status != "" {
		t.Errorf("한 번 더 누를 때가 지났는데 안내가 남았습니다: %q", m.status)
	}
}

func TestHelpAndWaitNameKeysThatWork(t *testing.T) {
	m, _ := open(t)
	var group string
	found := 0
	for _, l := range m.helpLines(100) {
		p := strings.TrimSpace(plain(l))
		if !strings.HasPrefix(plain(l), "  ") {
			group = p
			continue
		}
		if strings.HasPrefix(p, "?") {
			found++
			if group != "목록에서" && group != "내용 칸에서" {
				t.Errorf("? 는 %q 묶음에 있으면 안 됩니다", group)
			}
		}
	}
	if found != 2 {
		t.Errorf("? 안내가 %d번 보입니다(목록과 내용 칸에 하나씩)", found)
	}
	now := time.Unix(1000, 0)
	m.now = func() time.Time { return now }
	m.begin()
	now = now.Add(12 * time.Second)
	if !strings.Contains(m.waitText(), "q 로 나갈 수 있습니다") {
		t.Errorf("목록의 기다림 = %q", m.waitText())
	}
	m.mode = modeSearch
	if w := m.waitText(); !strings.Contains(w, "Ctrl-C 로 나갈 수 있습니다") || strings.Contains(w, "q 로") {
		t.Errorf("찾기 중 기다림 = %q", w)
	}
}

func TestAskAboutAnalystCardSaysModel(t *testing.T) {
	m, _ := open(t)
	m.cards["ai"] = &card{id: "ai", kind: "analyst_view", text: "매수"}
	m.order = append(m.order, "ai")
	m.build()
	selectCard(t, m, "ai")
	keys(m, "a")
	typeText(m, "믿을 만한가요")
	keys(m, "enter")
	if !strings.Contains(m.ask, "애널리스트 의견(모델) 카드") {
		t.Errorf("질문에 모델 표시가 없습니다: %q", m.ask)
	}
}
