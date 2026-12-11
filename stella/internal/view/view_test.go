package view

import (
	"context"
	"errors"
	"strings"
	"sync"
	"testing"
)

// fakeSrc 는 가짜 페이지와 조회 결과다. 회사와 숫자는 지어낸 것이다.
type fakeSrc struct {
	cards   []any
	links   []any
	tools   []string
	added   []string
	removed []string
	mu      sync.Mutex // 찾기는 표와 문서를 동시에 부른다
}

func (f *fakeSrc) source() Source {
	return Source{
		Canvas: func(context.Context) (map[string]any, error) {
			return map[string]any{"canvas": map[string]any{"canvas_id": "9", "name": "시험 페이지"}, "cards": f.cards, "links": f.links}, nil
		},
		Tool: func(_ context.Context, name string, args map[string]any) (map[string]any, error) {
			f.mu.Lock()
			f.tools = append(f.tools, name)
			f.mu.Unlock()
			switch name {
			case "get_filing_table":
				return map[string]any{"company": "가나전자", "title": "기타영업비용", "noteNo": "28", "basis": "연결", "period": "2025-12-31", "unit": "원",
					"cols": []any{"당기", "전기"}, "colPeriods": []any{map[string]any{"end": "2025-12-31"}, map[string]any{"end": "2024-12-31"}},
					"rows": []any{
						map[string]any{"r": 0.0, "label": "공시금액 > 기타영업비용", "depth": 1.0, "values": []any{1864195000000.0, 1659121000000.0}},
						map[string]any{"r": 1.0, "label": "공시금액 > 통신비", "depth": 2.0, "values": []any{32294000000.0, nil}},
						map[string]any{"r": 2.0, "label": "공시금액 > 수도광열비", "depth": 2.0, "values": []any{591507000000.0, 547204000000.0}},
					}}, nil
			case "get_document":
				return map[string]any{"company": "가나전자", "title": "2025년 2분기 실적발표", "kind": "ir", "date": "2025-08-06"}, nil
			case "search_filing_tables":
				return map[string]any{"tables": []any{map[string]any{"tableId": "T9", "company": "다라통신", "title": "충당부채", "basis": "연결", "period": "2025-12-31",
					"hits": []any{map[string]any{"r": 2.0, "label": "충당부채"}}}}}, nil
			case "list_documents":
				return map[string]any{"documents": []any{map[string]any{"documentId": 49.0, "company": "다라통신", "title": "사업보고서", "date": "2026-03-01"}}}, nil
			case "find_in_document":
				return map[string]any{"words": []any{"보상"}, "hits": []any{map[string]any{"unitId": "p11", "page": 11.0, "lines": []any{"- 보상 프로그램 100억 원"}}}}, nil
			}
			return nil, errors.New("모르는 도구")
		},
		AddTable: func(_ context.Context, id string, rows, cols []int) error {
			f.added = append(f.added, "표 "+id+" 행 "+strings.Trim(strings.Join(strings.Fields(strings.Trim(strings.ReplaceAll(strings.Join([]string{itoa(rows), itoa(cols)}, "|"), ",", " "), "[]")), " "), " "))
			return nil
		},
		AddDoc: func(_ context.Context, id string) error { f.added = append(f.added, "문서 "+id); return nil },
		Remove: func(_ context.Context, id string) error {
			f.removed = append(f.removed, id)
			for i, c := range f.cards {
				if c.(map[string]any)["card_id"] == id {
					f.cards = append(f.cards[:i], f.cards[i+1:]...)
					break
				}
			}
			return nil
		},
	}
}

func itoa(xs []int) string {
	s := make([]string, len(xs))
	for i, x := range xs {
		s[i] = string(rune('0' + x))
	}
	return strings.Join(s, ",")
}

func sample() *fakeSrc {
	return &fakeSrc{
		cards: []any{
			map[string]any{"card_id": "t1", "kind": "table", "table_id": "T1", "rows": []any{0.0, 2.0}, "cols": []any{0.0, 1.0}, "x": 0.0, "y": 0.0},
			map[string]any{"card_id": "d1", "kind": "doc", "doc_id": "20", "x": 0.0, "y": 0.0},
			map[string]any{"card_id": "d2", "kind": "doc", "doc_id": "21", "x": 0.0, "y": 0.0},
			map[string]any{"card_id": "m1", "kind": "memo", "text": "[결론] 비용이 늘었습니다\n둘째 줄", "created_by": "홍길동", "x": 0.0, "y": 10.0},
		},
		links: []any{map[string]any{"link_id": "l1", "source_card_id": "m1", "target_card_id": "t1", "memo": "근거"}},
	}
}

func open(t *testing.T) (*model, *fakeSrc) {
	t.Helper()
	f := sample()
	m := newModel(f.source(), false)
	m.reload("")
	return m, f
}

func screen(m *model, w, h int) string { return strings.Join(m.frame(w, h), "\n") }

func keys(m *model, names ...string) {
	for _, n := range names {
		if len([]rune(n)) == 1 {
			m.key(Key{R: []rune(n)[0]})
		} else {
			m.key(Key{Name: n})
		}
	}
}

func typeText(m *model, s string) {
	for _, r := range s {
		m.key(Key{R: r})
	}
}

func TestListFollowsChainsFromMemo(t *testing.T) {
	m, _ := open(t)
	// 웹 카드 구성처럼 메모 → 표 → 문서로 한 줄기로 이으면 줄기 끝의 카드도 그 메모 아래에 묶는다.
	// 웹 AI 카드에서는 더 따라가지 않는다.
	m.cards["ai"] = &card{id: "ai", kind: "analyst_view", text: "의견"}
	m.order = append(m.order, "ai")
	m.links = append(m.links, link{id: "l2", a: "t1", b: "d1"}, link{id: "l3", a: "d1", b: "ai"}, link{id: "l4", a: "ai", b: "d2"})
	m.build()
	var got []string
	for _, r := range m.rows {
		if r.head != "" {
			got = append(got, "#"+r.head)
		} else {
			got = append(got, strings.Repeat(">", r.indent)+r.cardID)
		}
	}
	if strings.Join(got, " ") != "m1 >t1 >d1 >ai #메모에 이어지지 않은 카드 d2" {
		t.Fatalf("줄기 묶음 = %v", got)
	}
}

func TestListGroupsCardsUnderMemo(t *testing.T) {
	m, _ := open(t)
	var got []string
	for _, r := range m.rows {
		if r.head != "" {
			got = append(got, "#"+r.head)
		} else {
			got = append(got, strings.Repeat(">", r.indent)+r.cardID)
		}
	}
	if strings.Join(got, " ") != "m1 >t1 #메모에 이어지지 않은 카드 d1 d2" {
		t.Fatalf("목록 = %v", got)
	}
	s := screen(m, 130, 20)
	for _, want := range []string{"[9번 시험 페이지]", "카드 4 · 연결 1", "▸ 메모   [결론] 비용이 늘었습니다", "└ 표     가나전자 기타영업비용 (주석 28",
		"문서   2025년 2분기 실적발표", "만든 사람: 홍길동", "둘째 줄", "이어진 카드:"} {
		if !strings.Contains(s, want) {
			t.Errorf("화면에 %q 가 없습니다:\n%s", want, s)
		}
	}
}

func TestEveryLineFitsTheScreen(t *testing.T) {
	m, _ := open(t)
	for _, size := range [][2]int{{120, 30}, {76, 12}, {60, 10}, {40, 8}} {
		for _, step := range []string{"", "down", "enter", "esc", "/"} {
			if step != "" {
				keys(m, step)
			}
			f := m.frame(size[0], size[1])
			if len(f) != size[1] {
				t.Errorf("%v: 줄 수 %d", size, len(f))
			}
			for _, l := range f {
				if width(plain(l)) > size[0] {
					t.Errorf("%v: 줄이 넘칩니다(%d칸): %q", size, width(plain(l)), l)
				}
			}
		}
		keys(m, "esc")
	}
}

func TestTableCardShowsOnlyItsRowsInEokwon(t *testing.T) {
	m, _ := open(t)
	keys(m, "down") // 메모 아래의 표 카드
	s := screen(m, 120, 24)
	for _, want := range []string{"단위: 억원 (반올림)", "당기 2025", "전기 2024", "18,642", "16,591", "수도광열비", "5,915"} {
		if !strings.Contains(s, want) {
			t.Errorf("표에 %q 가 없습니다:\n%s", want, s)
		}
	}
	if strings.Contains(s, "통신비") {
		t.Errorf("카드에 담지 않은 행이 보입니다:\n%s", s)
	}
}

func TestNumbers(t *testing.T) {
	if got := comma(-1234567); got != "-1,234,567" {
		t.Error(got)
	}
	if d, u := scale("원", []float64{5e9}); d != 1 || u != "원" {
		t.Error("작은 금액은 바꾸지 않는다", d, u)
	}
	if d, _ := scale("백만원", []float64{5e12}); d != 1 {
		t.Error("원이 아닌 단위는 바꾸지 않는다")
	}
	if got := number(1.6, 1); got != "1.60" {
		t.Error(got)
	}
	if got := number(-52250000000, 1e8); got != "-523" && got != "-522" {
		t.Error(got)
	}
}

func TestSearchAddsToCanvas(t *testing.T) {
	m, f := open(t)
	keys(m, "/")
	typeText(m, "충당부채")
	s := screen(m, 120, 24)
	for _, want := range []string{"찾기: 충당부채", "▸ 표     다라통신 2025 연결 · 충당부채", "문서   다라통신 사업보고서 (2026-03-01)", "▸   수도광열비"} {
		if !strings.Contains(s, want) {
			t.Errorf("찾기 화면에 %q 가 없습니다:\n%s", want, s)
		}
	}
	keys(m, "enter")
	if len(f.added) != 1 || !strings.HasPrefix(f.added[0], "표 T9 행 2|0 1") {
		t.Errorf("올린 것 = %q", f.added)
	}
	if !strings.Contains(m.status, "표를 올렸습니다") {
		t.Errorf("안내 = %q", m.status)
	}
	keys(m, "down", "enter")
	if len(f.added) != 2 || f.added[1] != "문서 49" {
		t.Errorf("올린 것 = %q", f.added)
	}
	keys(m, "backspace", "backspace", "backspace", "backspace")
	if len(m.hits) != 0 {
		t.Errorf("낱말을 지우면 결과도 비운다: %v", m.hits)
	}
	keys(m, "esc")
	if m.mode != modeList || m.done {
		t.Errorf("Esc 는 찾기만 닫는다")
	}
}

func TestDeleteAsksFirst(t *testing.T) {
	m, f := open(t)
	keys(m, "down", "d")
	if !strings.Contains(screen(m, 100, 12), "지울까요") {
		t.Error("지우기 전에 묻지 않았다")
	}
	keys(m, "n")
	if len(f.removed) != 0 {
		t.Fatalf("y 가 아닌데 지웠다: %v", f.removed)
	}
	keys(m, "ㅇ", "ㅛ") // 한글 입력 상태에서 d, y
	if len(f.removed) != 1 || f.removed[0] != "t1" || m.cards["t1"] != nil {
		t.Errorf("지운 것 = %v", f.removed)
	}
}

func TestAskAboutCard(t *testing.T) {
	m, _ := open(t)
	keys(m, "down", "a")
	typeText(m, "왜 늘었나요")
	if s := screen(m, 100, 12); !strings.Contains(s, "에 묻기: 왜 늘었나요") || !strings.Contains(s, "Enter 대화에서 답 받기(이 화면은 닫힙니다)") {
		t.Error("입력 줄이 보이지 않는다")
	}
	keys(m, "enter")
	if !m.done || !strings.Contains(m.ask, "「가나전자 기타영업비용 (주석 28, 연결, 2025)」") || !strings.Contains(m.ask, "card_id t1") ||
		!strings.HasSuffix(m.ask, "왜 늘었나요") {
		t.Errorf("질문 = %q", m.ask)
	}
}

func TestFindInDocumentCard(t *testing.T) {
	m, f := open(t)
	keys(m, "f")
	if !strings.Contains(m.status, "문서 카드를 고른 뒤") {
		t.Errorf("메모에서 f: %q", m.status)
	}
	keys(m, "down", "down", "f")
	typeText(m, "보상")
	keys(m, "enter")
	if f.tools[len(f.tools)-1] != "find_in_document" {
		t.Fatalf("부른 도구 = %v", f.tools)
	}
	s := screen(m, 120, 24)
	if !strings.Contains(s, "■ 11쪽") || !strings.Contains(s, "· - 보상 프로그램 100억 원") {
		t.Errorf("찾은 내용이 보이지 않는다:\n%s", s)
	}
}

func TestParseKeys(t *testing.T) {
	ks, rest := parse([]byte("a\x1b[A\x1b[6~\r한\x7f\x1b"))
	var got []string
	for _, k := range ks {
		if k.Name != "" {
			got = append(got, k.Name)
		} else {
			got = append(got, string(k.R))
		}
	}
	if strings.Join(got, " ") != "a up pgdn enter 한 backspace esc" || rest != nil {
		t.Errorf("%v %q", got, rest)
	}
	// 한글 한 글자가 둘로 나뉘어 와도 잃지 않는다.
	b := []byte("한")
	ks, rest = parse(b[:2])
	if len(ks) != 0 || len(rest) != 2 {
		t.Fatalf("%v %q", ks, rest)
	}
	if ks, _ = parse(append(rest, b[2:]...)); len(ks) != 1 || ks[0].R != '한' {
		t.Errorf("%v", ks)
	}
	if ks, rest = parse([]byte("\x1b[")); len(ks) != 0 || string(rest) != "\x1b[" {
		t.Errorf("덜 온 화살표: %v %q", ks, rest)
	}
}

func TestEmptyCanvasAndError(t *testing.T) {
	f := &fakeSrc{}
	m := newModel(f.source(), false)
	m.reload("")
	if s := screen(m, 100, 10); !strings.Contains(s, "아직 카드가 없습니다") {
		t.Errorf("빈 페이지:\n%s", s)
	}
	keys(m, "down", "enter", "d", "a") // 고를 것이 없어도 멈추지 않는다
	src := f.source()
	src.Canvas = func(context.Context) (map[string]any, error) { return nil, errors.New("연결하지 못했습니다") }
	m = newModel(src, false)
	m.reload("")
	if s := screen(m, 100, 10); !strings.Contains(s, "연결하지 못했습니다") {
		t.Errorf("오류:\n%s", s)
	}
}

func TestHighlights(t *testing.T) {
	if got := markWords("보상 프로그램과 과징금, 보상", []string{"보상", "과징금"}, true); got != hilite+"보상"+reset+" 프로그램과 "+hilite+"과징금"+reset+", "+hilite+"보상"+reset {
		t.Errorf("칠한 줄 = %q", got)
	}
	if got := markWords("보상 프로그램", []string{"보상"}, false); got != "보상 프로그램" {
		t.Errorf("색이 없을 때 = %q", got)
	}
	tbl := map[string]any{"unit": "원", "cols": []any{"당기"}, "rows": []any{
		map[string]any{"r": 0.0, "label": "영업수익", "values": []any{1000.0}},
		map[string]any{"r": 1.0, "label": "영업이익", "values": []any{200.0}},
	}}
	// 표 전체를 보이면서 근거가 되는 행만 칠한다. 앞의 ▸ 는 색 밖에 둔다.
	lines := tableLines(tbl, nil, nil, []int{1}, 60, true)
	marked, plainRows := 0, 0
	for _, l := range lines {
		switch {
		case strings.HasPrefix(l, "▸ "+hilite) && strings.Contains(l, "영업이익") && strings.HasSuffix(l, reset):
			marked++
		case strings.Contains(l, "영업수익") && !strings.Contains(l, hilite):
			plainRows++
		}
	}
	if marked != 1 || plainRows != 1 {
		t.Errorf("칠한 줄 %d, 그대로인 줄 %d: %q", marked, plainRows, lines)
	}
	for _, l := range tableLines(tbl, nil, nil, []int{1}, 60, false) {
		if strings.Contains(l, "\033") {
			t.Errorf("색이 없어야 하는 줄 = %q", l)
		}
	}
}

func TestFileCardLines(t *testing.T) {
	f := map[string]any{"content": "## 시트: 손익\n항목\t2026\n매출\t43500\n마케팅비\t7830\n"}
	got := strings.Join(fileLines(f, 2, 3, 60, false), "\n")
	if !strings.Contains(got, "   2 항목  2026") || !strings.Contains(got, "   3 매출  43500") || strings.Contains(got, "마케팅비") {
		t.Errorf("줄 범위:\n%s", got)
	}
	if got := strings.Join(fileLines(f, 9, 0, 60, false), ""); !strings.Contains(got, "이제 4줄") {
		t.Errorf("범위 밖: %s", got)
	}
	if got := strings.Join(fileLines(map[string]any{"error": "없음"}, 0, 0, 60, false), ""); !strings.Contains(got, "읽지 못했습니다") {
		t.Errorf("오류: %s", got)
	}
	if LineRange(2, 4) != " (2~4줄)" || LineRange(0, 0) != "" || LineRange(3, 0) != " (3줄부터)" {
		t.Error("LineRange")
	}
}

func TestPerShareRowsKeepUnit(t *testing.T) {
	for _, l := range []string{"기본주당순이익", "희석 주당 이익", "EPS", "발행주식수", "유통 주식 수", "부채비율(%)", "유효이자율"} {
		if !perShare(l) {
			t.Errorf("%q 는 단위를 바꾸지 않을 행입니다", l)
		}
	}
	for _, l := range []string{"영업수익", "보통주 당기순이익", "지배기업 소유주 당기순이익", "환율변동효과", "우선주당기순이익"} {
		if perShare(l) {
			t.Errorf("%q 는 금액 행입니다", l)
		}
	}
}

// 도장(#763)은 이름으로 보이고, 반응 표시라 근거가 아니라고 알린다.
func TestStampCard(t *testing.T) {
	m, _ := open(t)
	m.cards["s1"] = &card{id: "s1", kind: "stamp", stamp: "수정 필요"}
	m.order = append(m.order, "s1")
	m.build()
	if KindOf("stamp").Name != "도장" || m.title(m.cards["s1"]) != "수정 필요" {
		t.Fatalf("도장 이름 = %q, %q", KindOf("stamp").Name, m.title(m.cards["s1"]))
	}
	for i, r := range m.rows {
		if r.cardID == "s1" {
			m.sel = i
		}
	}
	got := strings.Join(m.detailLines(80), "\n")
	if !strings.Contains(got, "도장  수정 필요") || !strings.Contains(got, "반응 도장") {
		t.Errorf("도장 내용 = %s", got)
	}
}

// 칸 너비를 넘는 안내 줄은 접어서 화면 틀을 밀지 않게 한다. 흐린 줄은 접은 뒤에도 흐리다.
func TestFitLinesWrapsLongLines(t *testing.T) {
	m := &model{color: true}
	long := "열 3개 가운데 앞의 2개만 보입니다. 창을 넓히면 더 보입니다."
	out := m.fitLines([]string{"짧은 줄", long, dim + long + reset}, 40)
	if out[0] != "짧은 줄" || len(out) < 5 {
		t.Fatalf("접은 결과 = %q", out)
	}
	for _, l := range out {
		if width(plain(l)) > 40 {
			t.Errorf("줄이 칸을 넘습니다(%d칸): %q", width(plain(l)), l)
		}
	}
	if !strings.HasPrefix(out[len(out)-1], dim) {
		t.Errorf("흐린 줄을 접은 뒤 색이 빠졌습니다: %q", out[len(out)-1])
	}
	if got := strings.Join(m.fitLines([]string{long}, 200), ""); got != long {
		t.Errorf("들어가는 줄을 건드렸습니다: %q", got)
	}
}
