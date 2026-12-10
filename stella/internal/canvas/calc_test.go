package canvas

import (
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

const calcSpec = `{"title":"목표 대비","vars":{"goal":{"number":1200000000000,"unit":"원","note":"내년 목표"},` +
	`"plan":{"internal":{"path":"계획.csv","line":2,"text":"1,000,000"},"unit":"백만원"}},` +
	`"rows":[{"name":"계획 대비 목표","expr":"goal / plan * 100","format":"percent"},{"name":"차이","expr":"goal - plan","format":"amount"}]}`

func fakeInternal(t *testing.T) {
	t.Helper()
	old := readInternal
	readInternal = func(dir, rel string) (string, error) {
		if rel != "계획.csv" {
			return "", errors.New("없음")
		}
		return "항목,금액\n매출,\"1,000,000\"\n", nil
	}
	t.Cleanup(func() { readInternal = old })
}

// 계산 카드는 내 컴퓨터 페이지에 규격만 저장되고, 서버로는 아무것도 가지 않는다.
func TestAddCalcCardLocal(t *testing.T) {
	e := setup(t)
	fakeInternal(t)
	e.run(t, "create_canvas", `{"name":"계산","where":"local"}`)
	memo := e.run(t, "add_memo", `{"text":"목표 검토"}`)
	out := e.run(t, "add_calc_card", `{"spec":`+calcSpec+`,"link_from":"`+memo["card_id"].(string)+`"}`)
	cid, _ := out["card_id"].(string)
	if !isV4(cid) || out["title"] != "목표 대비" || out["link_id"] == nil {
		t.Fatalf("결과: %v", out)
	}
	res, _ := out["result"].(map[string]any)
	rows, _ := res["rows"].([]any)
	if len(rows) != 2 {
		t.Fatalf("시험 계산 결과: %v", res)
	}
	cell := rows[0].(map[string]any)["cells"].([]any)[0].(map[string]any)
	if cell["display"] != "120.0%" && cell["display"] != "120%" {
		t.Errorf("계산 값: %v", cell)
	}
	if len(e.f.posts) != 0 {
		t.Fatalf("서버로 보냈습니다: %v", e.f.posts)
	}

	got := e.run(t, "open_canvas", `{}`)
	var cc map[string]any
	for _, c := range got["cards"].([]any) {
		if m := c.(map[string]any); m["kind"] == "calc" {
			cc = m
		}
	}
	sp, _ := cc["spec"].(map[string]any)
	if cc == nil || cc["title"] != "목표 대비" || sp == nil || sp["vars"] == nil || len(sp["rows"].([]any)) != 2 {
		t.Fatalf("열기의 계산 카드: %v", cc)
	}
	links := got["links"].([]any)
	if len(links) != 1 || links[0].(map[string]any)["source_card_id"] != memo["card_id"] || links[0].(map[string]any)["target_card_id"] != cid {
		t.Fatalf("연결: %v", links)
	}
	// 파일에는 규격만 있고 계산 결과(값)는 없다.
	b, _ := os.ReadFile(filepath.Join(e.local.Dir, e.current+".json"))
	if !strings.Contains(string(b), `"kind": "calc"`) || strings.Contains(string(b), "display") || strings.Contains(string(b), "120.0%") {
		t.Fatalf("페이지 파일: %s", b)
	}

	// 에이전트가 올린 카드는 canvas_changes 에 남이 고친 것으로 나오지 않는다.
	ch := e.run(t, "canvas_changes", `{}`)
	if ch["changed"] != false {
		t.Fatalf("달라진 것: %v", ch)
	}
	// 다른 곳(페이지 화면)에서 지우면 계산 카드 이름으로 알린다.
	if err := ForUser(nil, e.local).Remove(t.Context(), e.current, cid); err != nil {
		t.Fatal(err)
	}
	ch = e.run(t, "canvas_changes", `{}`)
	if s := strings.Join(toStrings(ch["changes"]), "\n"); !strings.Contains(s, "카드 삭제: 계산 카드 목표 대비") {
		t.Fatalf("달라진 것: %s", s)
	}
}

// 계산이 안 되는 규격, telescope 페이지, 직접 보낸 이벤트는 받지 않는다.
func TestAddCalcCardRefusals(t *testing.T) {
	e := setup(t)
	fakeInternal(t)
	e.current = "7"
	if _, err := e.call("add_calc_card", `{"spec":`+calcSpec+`}`); err == nil || !strings.Contains(err.Error(), "계산 카드는 내 컴퓨터 페이지에만 올립니다") {
		t.Fatalf("telescope 페이지: %v", err)
	}
	if _, err := e.call("send_canvas_events", `{"events":[{"type":"add_calc","spec":`+calcSpec+`}]}`); err == nil || !strings.Contains(err.Error(), "내 컴퓨터 페이지에만") {
		t.Fatalf("telescope 페이지 이벤트: %v", err)
	}
	if len(e.f.posts) != 0 {
		t.Fatalf("서버로 보냈습니다: %v", e.f.posts)
	}

	e.run(t, "create_canvas", `{"name":"계산","where":"local"}`)
	if _, err := e.call("send_canvas_events", `{"events":[{"type":"add_calc","spec":`+calcSpec+`}]}`); err == nil || !strings.Contains(err.Error(), "add_calc_card") {
		t.Fatalf("직접 보낸 이벤트: %v", err)
	}
	if _, err := e.call("add_calc_card", `{"spec":{"vars":{"a":{"number":1,"note":"x"}},"rows":[{"name":"r","expr":"a + rev2"}]}}`); err == nil || !strings.Contains(err.Error(), "rev2") {
		t.Fatalf("없는 이름: %v", err)
	}
	// 사내 자료의 글이 그 줄에 없으면 계산이 안 되어 올리지 않는다.
	bad := strings.Replace(calcSpec, `"text":"1,000,000"`, `"text":"2,000,000"`, 1)
	if _, err := e.call("add_calc_card", `{"spec":`+bad+`}`); err == nil || !strings.Contains(err.Error(), "카드를 올리지 않았습니다") {
		t.Fatalf("계산 오류: %v", err)
	}
	if _, err := e.call("add_calc_card", `{"spec":`+calcSpec+`,"link_from":"`+cardA+`"}`); err == nil || !strings.Contains(err.Error(), "link_from") {
		t.Fatalf("없는 카드에서 잇기: %v", err)
	}
	if got := e.run(t, "open_canvas", `{}`); got["card_count"] != float64(0) {
		t.Fatalf("실패한 카드가 남았습니다: %v", got)
	}
	// 깨진 규격의 이벤트는 페이지 파일에도 들어가지 않는다.
	if _, err := applyLocal(&detail{}, event{"type": "add_calc", "cardId": cardA, "spec": map[string]any{"rows": []any{}}}); err == nil {
		t.Fatal("깨진 규격을 받았습니다")
	}
}

// 사내 자료 줄 읽기는 read_internal_file 과 같은 줄 번호를 쓴다.
func TestInternalLine(t *testing.T) {
	fakeInternal(t)
	if InternalLine("") != nil {
		t.Fatal("폴더가 없으면 nil 이어야 합니다")
	}
	got, err := InternalLine("/x")("계획.csv", 2)
	if err != nil || got != `매출,"1,000,000"` {
		t.Fatalf("%q %v", got, err)
	}
	if _, err := InternalLine("/x")("계획.csv", 9); err == nil {
		t.Fatal("없는 줄")
	}
}

// 페이지 화면에서 사용자가 만든 계산 카드는 사용자가 고친 것으로 canvas_changes 에 나오고, 고른 카드마다 이어진다.
func TestUserAddCalc(t *testing.T) {
	e := setup(t)
	fakeInternal(t)
	id := e.run(t, "create_canvas", `{"name":"비교","where":"local"}`)["canvas_id"].(string)
	a := e.run(t, "add_memo", `{"text":"가"}`)["card_id"].(string)
	b := e.run(t, "add_memo", `{"text":"나"}`)["card_id"].(string)
	e.run(t, "open_canvas", `{}`) // 기준선

	u := ForUser(nil, e.local)
	ctx := t.Context()
	x, y := 300.0, 200.0
	cid, links, err := u.AddCalc(ctx, id, []byte(calcSpec), &x, &y, []string{a, b, a})
	if err != nil {
		t.Fatal(err)
	}
	if !isV4(cid) || len(links) != 2 {
		t.Fatalf("카드 %q 연결 %v", cid, links)
	}
	p, err := u.Read(ctx, id)
	if err != nil {
		t.Fatal(err)
	}
	var cc map[string]any
	for _, c := range p["cards"].([]any) {
		if m := c.(map[string]any); m["card_id"] == cid {
			cc = m
		}
	}
	if cc == nil || cc["kind"] != "calc" || cc["title"] != "목표 대비" || cc["x"] != 300.0 {
		t.Fatalf("계산 카드: %v", cc)
	}
	got := map[string]bool{}
	for _, l := range p["links"].([]any) {
		m := l.(map[string]any)
		if m["target_card_id"] == cid {
			got[m["source_card_id"].(string)] = true
		}
	}
	if !got[a] || !got[b] {
		t.Fatalf("연결: %v", p["links"])
	}
	e.reload()
	ch := e.run(t, "canvas_changes", `{}`) // 에이전트가 올린 것은 나오지 않으므로, 나오면 사용자가 고친 것이다
	lines := strings.Join(toStrings(ch["changes"]), "\n")
	if ch["changed"] != true || !strings.Contains(lines, "카드 추가: 계산 카드 목표 대비") || strings.Count(lines, "연결 추가:") != 2 {
		t.Fatalf("canvas_changes:\n%s", lines)
	}
	if len(e.f.posts) != 0 {
		t.Fatalf("서버로 보냈습니다: %v", e.f.posts)
	}

	// 깨진 규격, 없는 카드, telescope 페이지는 받지 않는다.
	if _, _, err := u.AddCalc(ctx, id, []byte(`{"vars":{},"rows":[]}`), nil, nil, nil); err == nil {
		t.Error("깨진 규격을 받았습니다")
	}
	if _, _, err := u.AddCalc(ctx, id, []byte(calcSpec), nil, nil, []string{"6f1c2b9e-1111-4222-8333-444455556666"}); err == nil {
		t.Error("없는 카드에 이었습니다")
	}
	if _, _, err := u.AddCalc(ctx, "123", []byte(calcSpec), nil, nil, nil); err == nil {
		t.Error("telescope 페이지에 올렸습니다")
	}
}
