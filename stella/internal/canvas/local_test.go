package canvas

import (
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// 내 컴퓨터 페이지를 만들고 카드, 메모, 사내 자료 카드, 연결을 올리면 파일에만 저장되고 서버로는 보내지 않는다.
func TestLocalPageLifecycle(t *testing.T) {
	e := setup(t)
	old := readInternal
	readInternal = func(dir, rel string) (string, error) {
		if rel != "재무/계획.xlsx" {
			return "", errors.New("없음")
		}
		return "## 시트: 손익\n항목\t2026\n매출\t43500\n마케팅비\t7830", nil
	}
	t.Cleanup(func() { readInternal = old })

	out := e.run(t, "create_canvas", `{"name":"사내 검토","where":"local"}`)
	id, _ := out["canvas_id"].(string)
	if !IsLocal(id) || e.current != id || out["where"] != "내 컴퓨터" {
		t.Fatalf("만들기: %v (current %q)", out, e.current)
	}
	memo := e.run(t, "add_memo", `{"text":"우리 마케팅비 7,830억"}`)
	table := e.run(t, "add_table_card", `{"table_id":"T1","rows":[0,4],"cols":[1,2]}`)
	file := e.run(t, "add_internal_file_card", `{"path":"재무/계획.xlsx","from":2,"to":99}`)
	if file["to"] != nil || file["card_id"] == nil {
		t.Logf("file: %v", file)
	}
	e.run(t, "link_cards", `{"source_card_id":"`+memo["card_id"].(string)+`","target_card_id":"`+file["card_id"].(string)+`","memo":"계획 근거"}`)
	e.run(t, "link_cards", `{"source_card_id":"`+memo["card_id"].(string)+`","target_card_id":"`+table["card_id"].(string)+`"}`)
	if len(e.f.posts) != 0 {
		t.Fatalf("내 컴퓨터 페이지의 조작이 서버로 갔습니다: %v", e.f.posts)
	}

	got := e.run(t, "open_canvas", `{}`)
	cards := got["cards"].([]any)
	if len(cards) != 3 || len(got["links"].([]any)) != 2 {
		t.Fatalf("열기: %v", got)
	}
	var fc map[string]any
	for _, c := range cards {
		if m := c.(map[string]any); m["kind"] == "file" {
			fc = m
		}
	}
	if fc == nil || fc["path"] != "재무/계획.xlsx" || fc["from"] != float64(2) || fc["to"] != float64(4) {
		t.Fatalf("사내 자료 카드: %v", fc)
	}

	// 다른 프로세스(페이지 화면)에서 고친 것도 다음 canvas_changes 에 나온다.
	u := ForUser(nil, e.local)
	if err := u.Remove(t.Context(), id, table["card_id"].(string)); err != nil {
		t.Fatal(err)
	}
	e.reload()
	ch := e.run(t, "canvas_changes", `{}`)
	lines := strings.Join(toStrings(ch["changes"]), "\n")
	if !strings.Contains(lines, "카드 삭제: 공시 표 카드 T1") || !strings.Contains(lines, "연결 삭제") {
		t.Fatalf("달라진 것: %v", ch)
	}

	// 기준선과 페이지는 페이지 폴더에만 있고, 서버 캐시 폴더에는 없다.
	if _, err := os.Stat(filepath.Join(e.local.Dir, id+".json")); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(filepath.Join(e.local.Dir, id+".seen.json")); err != nil {
		t.Fatal(err)
	}
	if b, _ := os.ReadFile(filepath.Join(filepath.Dir(e.local.Dir), "stella", "canvas-"+id+".json")); len(b) > 0 {
		t.Fatal("캐시 폴더에 내 컴퓨터 페이지의 상태가 남았습니다")
	}

	// 목록에는 두 곳의 페이지가 함께, 있는 곳과 함께 나온다.
	l := e.run(t, "list_canvases", `{}`)
	cv := l["canvases"].([]any)
	if len(cv) != 2 || cv[0].(map[string]any)["canvas_id"] != id || cv[1].(map[string]any)["where"] != "telescope" {
		t.Fatalf("목록: %v", l)
	}
}

func TestLocalPageRefusals(t *testing.T) {
	e := setup(t)
	readInternal = func(dir, rel string) (string, error) { return "한 줄", nil }
	t.Cleanup(func() { readInternal = func(dir, rel string) (string, error) { return "", nil } })

	// 서버 페이지에는 사내 자료 카드를 올리지 않는다(도구와 원본 이벤트 모두).
	e.current = "7"
	if _, err := e.call("add_internal_file_card", `{"path":"a.txt"}`); err == nil || !strings.Contains(err.Error(), "내 컴퓨터 페이지에만") {
		t.Fatalf("서버 페이지 사내 자료 카드: %v", err)
	}
	if _, err := e.call("send_canvas_events", `{"events":[{"type":"add_file","path":"a.txt"}]}`); err == nil {
		t.Fatal("서버로 add_file 이 나갔습니다")
	}
	if len(e.f.posts) != 0 {
		t.Fatalf("서버로 보냈습니다: %v", e.f.posts)
	}

	out := e.run(t, "create_canvas", `{"where":"local"}`)
	id := out["canvas_id"].(string)
	for name, args := range map[string]string{"share_canvas": `{"user_id":3,"role":"edit"}`, "list_canvas_members": `{}`} {
		if _, err := e.call(name, args); err == nil || !strings.Contains(err.Error(), "내 컴퓨터 페이지") {
			t.Errorf("%s: %v", name, err)
		}
	}
	if _, err := e.call("send_canvas_events", `{"events":[{"type":"edit_cell","cardId":"`+cardA+`","r":1,"c":1,"value":3}]}`); err == nil {
		t.Error("칸 값 고치기를 막지 않았습니다")
	}
	if _, err := e.call("add_internal_file_card", `{"path":"a.txt","from":3}`); err == nil {
		t.Error("파일보다 긴 줄 범위를 막지 않았습니다")
	}
	if _, err := e.call("open_canvas", `{"canvas_id":"L00000000"}`); err == nil {
		t.Error("없는 내 컴퓨터 페이지를 열었습니다")
	}
	if e.current != id {
		t.Errorf("지금 페이지가 바뀌었습니다: %q", e.current)
	}
}

// 서버 페이지에서 카드와 연결을 한 번 복사해 온다. 서버로는 아무것도 보내지 않는다.
func TestLocalPageImport(t *testing.T) {
	e := setup(t)
	memo := "공개 메모"
	e.f.cards = []map[string]any{
		{"id": cardA, "kind": "table", "x": 40.0, "y": 40.0, "tableId": "T9", "rows": []any{1.0}, "cols": []any{0.0}, "createdBy": map[string]any{"id": 1}},
		{"id": memoC, "kind": "memo", "x": 480.0, "y": 40.0, "text": "검토 의견", "textVersion": 3.0, "createdBy": map[string]any{"id": 7.0, "name": "가나"}},
	}
	e.f.links = []map[string]any{{"id": linkL, "source": memoC, "target": cardA, "memo": memo}}
	out := e.run(t, "create_canvas", `{"where":"local","from_canvas_id":"7"}`)
	if out["name"] != "검토 판 (내 컴퓨터)" || out["card_count"] != float64(2) || !strings.Contains(out["note"].(string), "카드 2장과 연결 1개") {
		t.Fatalf("가져오기: %v", out)
	}
	got := e.run(t, "open_canvas", `{}`)
	if len(got["cards"].([]any)) != 2 || len(got["links"].([]any)) != 1 {
		t.Fatalf("가져온 페이지: %v", got)
	}
	// 만든 사람은 이름만 가져온다
	if d, _ := e.local.load(out["canvas_id"].(string)); d == nil || findCard(d, memoC)["createdBy"].(map[string]any)["name"] != "가나" || findCard(d, memoC)["createdBy"].(map[string]any)["id"] != nil {
		t.Errorf("만든 사람: %v", d)
	}
	if len(e.f.posts) != 0 {
		t.Fatal("가져오면서 서버에 무언가를 보냈습니다")
	}
	if _, err := e.call("create_canvas", `{"quarter":"2026년 1분기","from_canvas_id":"7"}`); err == nil {
		t.Error("서버 페이지 만들기에 from_canvas_id 를 받았습니다")
	}
}

func toStrings(v any) []string {
	xs, _ := v.([]any)
	out := make([]string, 0, len(xs))
	for _, x := range xs {
		s, _ := x.(string)
		out = append(out, s)
	}
	return out
}

// 페이지 화면과 보고서는 User.Read 의 값을 JSON 을 거치지 않고 쓴다. 줄 범위도 다른 숫자처럼 float64 여야 한다.
func TestUserReadFileRange(t *testing.T) {
	e := setup(t)
	readInternal = func(dir, rel string) (string, error) { return "a\nb\nc", nil }
	t.Cleanup(func() { readInternal = func(dir, rel string) (string, error) { return "", nil } })
	id := e.run(t, "create_canvas", `{"where":"local"}`)["canvas_id"].(string)
	e.run(t, "add_internal_file_card", `{"path":"x.txt","from":2,"to":3}`)
	d, err := ForUser(nil, e.local).Read(t.Context(), id)
	if err != nil {
		t.Fatal(err)
	}
	c := d["cards"].([]any)[0].(map[string]any)
	if f, _ := c["from"].(float64); f != 2 {
		t.Fatalf("from = %#v", c["from"])
	}
	if d["canvas"].(map[string]any)["where"] != "내 컴퓨터" {
		t.Fatalf("where = %v", d["canvas"])
	}
}

// 검토에서 찾은 것: 서버와 같은 규칙으로 막고, 서버 목록이 빠지면 알린다.
func TestLocalPageServerRules(t *testing.T) {
	e := setup(t)
	if _, err := e.call("create_canvas", `{"name":"사내 계획","quarter":"2026년 1분기","where":"Local"}`); err == nil || e.f.created != nil {
		t.Fatalf("잘못 적은 where 로 서버에 만들었습니다: %v %v", err, e.f.created)
	}
	e.run(t, "create_canvas", `{"where":"local"}`)
	tb := e.run(t, "add_table_card", `{"table_id":"T1","rows":[4,0,4],"cols":[3,1]}`)
	memo := e.run(t, "add_memo", `{"text":"메모"}`)
	tid, mid := tb["card_id"].(string), memo["card_id"].(string)
	e.run(t, "send_canvas_events", `{"events":[{"type":"add_rows","cardId":"`+tid+`","rows":[2,0]}]}`)
	got := e.run(t, "open_canvas", `{}`)
	for _, c := range got["cards"].([]any) {
		m := c.(map[string]any)
		if m["card_id"] == tid {
			rows, _ := json.Marshal(m["rows"])
			cols, _ := json.Marshal(m["cols"])
			if string(rows) != "[0,2,4]" || string(cols) != "[1,3]" || m["period_col"] != float64(1) {
				t.Errorf("행과 열 = %s %s %v", rows, cols, m["period_col"])
			}
		}
	}
	for _, ev := range []string{
		`{"type":"edit_memo","cardId":"` + tid + `","text":"x"}`,
		`{"type":"set_card_memo","cardId":"` + mid + `","text":"x"}`,
		`{"type":"select_period","cardId":"` + mid + `","c":1}`,
		`{"type":"add_memo","cardId":"` + tid + `","text":"x"}`,
		`{"type":"add_link","linkId":"` + linkL + `","source":"` + tid + `","target":"` + tid + `"}`,
		`{"type":"add_file","path":"a.txt"}`,
	} {
		if _, err := e.call("send_canvas_events", `{"events":[`+ev+`]}`); err == nil {
			t.Errorf("막지 않았습니다: %s", ev)
		}
	}
	// 하나라도 못 하면 묶음 전체를 반영하지 않는다.
	if _, err := e.call("send_canvas_events", `{"events":[{"type":"move_card","cardId":"`+tid+`","x":999,"y":999},{"type":"edit_cell","cardId":"`+tid+`"}]}`); err == nil {
		t.Fatal("칸 값 고치기를 막지 않았습니다")
	}
	for _, c := range e.run(t, "open_canvas", `{}`)["cards"].([]any) {
		if m := c.(map[string]any); m["x"] == float64(999) {
			t.Error("실패한 묶음의 앞 조작이 반영되었습니다")
		}
	}
	// 서버 목록을 받지 못하면 server_error 로 알린다(목록에 없다고 작업 중인 페이지를 지우지 않게).
	e.url = "http://127.0.0.1:1"
	e.reload()
	l := e.run(t, "list_canvases", `{}`)
	if l["server_error"] == nil || len(l["canvases"].([]any)) != 1 {
		t.Errorf("서버 실패: %v", l)
	}
}

// 브라우저 화면에서 하는 조작(옮기기, 메모, 글 고치기, 잇기, 끊기)은 파일에만 저장되고 다음 canvas_changes 에 나온다.
func TestUserEditsLocalPage(t *testing.T) {
	e := setup(t)
	id := e.run(t, "create_canvas", `{"name":"화면 시험","where":"local"}`)["canvas_id"].(string)
	table := e.run(t, "add_table_card", `{"table_id":"T1","rows":[0],"cols":[1]}`)["card_id"].(string)
	e.run(t, "open_canvas", `{}`) // 기준선

	u := ForUser(nil, e.local)
	ctx := t.Context()
	st := u.Stamp(id)
	x, y := 500.0, 40.0
	memo, err := u.AddMemo(ctx, id, "브라우저에서 쓴 메모", &x, &y)
	if err != nil {
		t.Fatal(err)
	}
	if u.Stamp(id) == st || st == "" {
		t.Errorf("고친 뒤 표시가 바뀌어야 합니다: %q", st)
	}
	if err := u.Move(ctx, id, table, 120, 80); err != nil {
		t.Fatal(err)
	}
	if err := u.SetText(ctx, id, memo, "고친 메모"); err != nil {
		t.Fatal(err)
	}
	if err := u.SetText(ctx, id, table, "표에 붙인 메모"); err != nil {
		t.Fatal(err)
	}
	if err := u.SetText(ctx, id, memo, "  "); err == nil {
		t.Error("메모 카드의 글을 비우면 안 됩니다")
	}
	link, err := u.Link(ctx, id, memo, table)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := u.Link(ctx, id, memo, memo); err == nil {
		t.Error("같은 카드끼리 이으면 안 됩니다")
	}
	if err := u.SetText(ctx, id, link, "근거"); err != nil {
		t.Fatal(err)
	}
	p, err := u.Read(ctx, id)
	if err != nil {
		t.Fatal(err)
	}
	var tc map[string]any
	for _, c := range p["cards"].([]any) {
		if m := c.(map[string]any); m["card_id"] == table {
			tc = m
		}
	}
	if tc["x"] != float64(120) || tc["memo"] != "표에 붙인 메모" || p["links"].([]any)[0].(map[string]any)["memo"] != "근거" {
		t.Fatalf("읽기: %v", p)
	}
	e.reload()
	lines := strings.Join(toStrings(e.run(t, "canvas_changes", `{}`)["changes"]), "\n")
	for _, want := range []string{"고친 메모", "표에 붙인 메모", "근거"} {
		if !strings.Contains(lines, want) {
			t.Errorf("canvas_changes 에 %q 가 없습니다:\n%s", want, lines)
		}
	}
	if err := u.Unlink(ctx, id, link); err != nil {
		t.Fatal(err)
	}
	if len(e.f.posts) != 0 {
		t.Fatalf("서버로 보냈습니다: %v", e.f.posts)
	}
}

// 정리 단추로 여러 장을 한꺼번에 옮기면 canvas_changes 에는 한 줄로 나오고, 몇 장만 옮기면 하나씩 나온다.
func TestArrangeCollapsesMoves(t *testing.T) {
	e := setup(t)
	id := e.run(t, "create_canvas", `{"name":"정리 시험","where":"local"}`)["canvas_id"].(string)
	var ids []string
	for i := 0; i < 5; i++ {
		ids = append(ids, e.run(t, "add_memo", `{"text":"메모`+string(rune('가'+i))+`"}`)["card_id"].(string))
	}
	e.run(t, "open_canvas", `{}`)
	u := ForUser(nil, e.local)
	var ps []Place
	for i, c := range ids {
		ps = append(ps, Place{Card: c, X: float64(1000 + i*10), Y: 7})
	}
	if err := u.Arrange(t.Context(), id, ps); err != nil {
		t.Fatal(err)
	}
	if err := u.SetText(t.Context(), id, ids[0], "고친 메모"); err != nil {
		t.Fatal(err)
	}
	e.reload()
	ch := toStrings(e.run(t, "canvas_changes", `{}`)["changes"])
	all := strings.Join(ch, "\n")
	if len(ch) != 2 || !strings.Contains(all, "카드 5장의 자리가 바뀌었습니다") || !strings.Contains(all, "메모 카드") || !strings.Contains(all, "고친 메모") || strings.Contains(all, "카드 이동:") {
		t.Fatalf("달라진 것: %v", ch)
	}
	if err := u.Arrange(t.Context(), id, ps[:2]); err != nil { // 같은 자리 → 바뀐 것이 없다
		t.Logf("같은 자리: %v", err)
	}
	if err := u.Move(t.Context(), id, ids[1], 5, 5); err != nil {
		t.Fatal(err)
	}
	e.reload()
	if ch := toStrings(e.run(t, "canvas_changes", `{}`)["changes"]); len(ch) != 1 || !strings.HasPrefix(ch[0], "카드 이동:") {
		t.Fatalf("한 장 옮김: %v", ch)
	}
}

// 내 컴퓨터 페이지를 복사하면 카드의 강조(mark_card)도 함께 옮긴다.
func TestLocalCopyKeepsMarks(t *testing.T) {
	loc := Local{Dir: filepath.Join(t.TempDir(), "pages")}
	from := &detail{Cards: []map[string]any{{"id": "a", "kind": "table", "tableId": "x#t1", "docTable": true,
		"rows": []any{1.0}, "marks": []any{map[string]any{"row": 1.0, "by": "stella"}}}}}
	d, err := loc.create("복사", "", from)
	if err != nil {
		t.Fatal(err)
	}
	if ms, _ := d.Cards[0]["marks"].([]any); len(ms) != 1 {
		t.Fatalf("강조가 빠졌습니다: %v", d.Cards[0])
	}
}
