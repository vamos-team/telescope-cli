package canvas

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"

	"stella/internal/api"
	"stella/internal/picked"
	"stella/internal/tool"
)

const (
	cardA = "11111111-1111-4111-8111-111111111111"
	cardB = "22222222-2222-4222-8222-222222222222"
	memoC = "33333333-3333-4333-8333-333333333333"
	linkL = "44444444-4444-4444-8444-444444444444"
)

// fake 는 페이지 서비스의 가짜 서버다.
type fake struct {
	mu         sync.Mutex
	t          *testing.T
	cards      []map[string]any
	links      []map[string]any
	applyLinks bool   // 받은 add_link 를 페이지에 남긴다
	goneCard   string // applyLinks 일 때 이 카드에 닿는 선은 그사이 지워진 것처럼 건너뛴다
	activities []map[string]any
	lastSeq    int
	posts      []map[string]any // 받은 이벤트 묶음
	conflict   map[string]any   // 다음 이벤트 요청에 한 번 돌려줄 K003 data
	failCode   string           // 이벤트 요청을 이 코드로 거절
	lastQuery  string
	drop       bool // 다음 이벤트 요청은 받은 뒤 답 없이 연결을 끊는다
	ignore     bool // 이벤트를 반영하지 않은 것처럼 답한다(대상이 이미 없음)
	noActs     bool // 활동 기록 요청을 실패시킨다
	created    map[string]any
	// 애널리스트 의견
	analystStarts []map[string]any // 받은 시작 요청
	jobStatus     []string         // 작업 조회마다 앞에서부터 하나씩 돌려준다(마지막 값은 계속)
	analystResult map[string]any   // 실행 21 의 result
	analystFail   string           // 시작 요청을 이 코드로 거절
	analystCanvas int              // 실행 21 이 만들어진 페이지(0 이면 7)
	jobFail       string           // 작업 조회를 이 코드로 거절
	// 원문 표와 문서 단위(경로 → data)
	docData map[string]any
}

func (f *fake) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if r.Header.Get("Authorization") != "Bearer tok" {
		f.t.Errorf("인증 헤더가 없습니다: %s", r.URL.Path)
	}
	if !strings.HasPrefix(r.URL.Path, "/api/v1/canvases") && !strings.HasPrefix(r.URL.Path, "/api/v1/documents/") &&
		!strings.HasPrefix(r.URL.Path, "/api/v1/filings/document-tables/") &&
		!strings.HasPrefix(r.URL.Path, "/api/v1/analyst-views") && !strings.HasPrefix(r.URL.Path, "/api/v1/jobs/") && r.URL.Path != "/api/v1/companies" {
		f.t.Errorf("공개 페이지 API 밖의 경로를 불렀습니다: %s", r.URL.Path)
	}
	write := func(status int, data any, code string) {
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(status)
		body := map[string]any{"data": data}
		if code != "" {
			body["error"] = map[string]any{"code": code, "message": "서버 메시지"}
		}
		_ = json.NewEncoder(w).Encode(body)
	}
	if r.URL.Path == "/api/v1/companies" { // 회사 목록(telescope 가 정한 순서)
		write(200, []map[string]any{
			{"shortName": "SKT", "name": "SK텔레콤", "listed": true},
			{"shortName": "KT", "name": "케이티", "listed": true},
			{"shortName": "LGU+", "name": "LG유플러스", "listed": true},
		}, "")
		return
	}
	meta := map[string]any{"id": 7, "name": "검토 판", "quarter": "2026년 1분기", "owner": map[string]any{"id": 1, "name": "가나다"},
		"myRole": "edit", "updatedAt": "2026-03-01T10:00:00", "updatedBy": map[string]any{"id": 1, "name": "가나다"}, "cardCount": len(f.cards)}
	switch {
	case r.Method == "GET" && r.URL.Path == "/api/v1/canvases":
		f.lastQuery = r.URL.RawQuery
		write(200, []any{meta}, "")
	case r.Method == "POST" && r.URL.Path == "/api/v1/canvases":
		b, _ := io.ReadAll(r.Body)
		_ = json.Unmarshal(b, &f.created)
		write(201, meta, "")
	case r.Method == "GET" && r.URL.Path == "/api/v1/canvases/7":
		write(200, map[string]any{"meta": meta, "cards": f.cards, "links": f.links, "lastSeq": f.lastSeq, "warnings": []string{}}, "")
	case r.Method == "GET" && r.URL.Path == "/api/v1/canvases/7/activities":
		if f.noActs {
			write(500, nil, "")
			return
		}
		write(200, f.activities, "")
	case r.Method == "POST" && r.URL.Path == "/api/v1/canvases/7/events":
		var body map[string]any
		b, _ := io.ReadAll(r.Body)
		_ = json.Unmarshal(b, &body)
		f.posts = append(f.posts, body)
		if f.applyLinks {
			evs, _ := body["events"].([]any)
			for _, x := range evs {
				ev, _ := x.(map[string]any)
				if ev["type"] == "add_link" && ev["target"] != f.goneCard {
					f.links = append(f.links, map[string]any{"id": ev["linkId"], "source": ev["source"], "target": ev["target"]})
				}
			}
		}
		if f.drop {
			f.drop = false
			if hj, ok := w.(http.Hijacker); ok {
				if conn, _, err := hj.Hijack(); err == nil {
					conn.Close()
				}
			}
			return
		}
		if f.failCode != "" {
			write(403, nil, f.failCode)
			return
		}
		if f.ignore {
			write(200, map[string]any{"lastSeq": f.lastSeq, "firstChangedLayer": nil, "textVersions": map[string]any{}}, "")
			return
		}
		if f.conflict != nil {
			c := f.conflict
			f.conflict = nil
			write(409, c, "K003")
			return
		}
		f.lastSeq++
		write(200, map[string]any{"lastSeq": f.lastSeq, "firstChangedLayer": "L2_workspace", "textVersions": map[string]any{}}, "")
	case r.Method == "POST" && r.URL.Path == "/api/v1/analyst-views":
		var body map[string]any
		b, _ := io.ReadAll(r.Body)
		_ = json.Unmarshal(b, &body)
		f.analystStarts = append(f.analystStarts, body)
		if f.analystFail != "" {
			write(400, nil, f.analystFail)
			return
		}
		write(202, map[string]any{"jobId": 31, "analystViewId": 21}, "")
	case r.Method == "GET" && r.URL.Path == "/api/v1/jobs/31" && f.jobFail != "":
		write(500, nil, f.jobFail)
	case r.Method == "GET" && r.URL.Path == "/api/v1/jobs/31":
		st := "RUNNING"
		if len(f.jobStatus) > 0 {
			st = f.jobStatus[0]
			if len(f.jobStatus) > 1 {
				f.jobStatus = f.jobStatus[1:]
			}
		}
		msg := any(nil)
		if st == "FAILED" {
			msg = "모델 서버가 응답하지 않습니다"
		}
		write(200, map[string]any{"id": 31, "jobType": "ANALYST_VIEW", "status": st, "errorMessage": msg}, "")
	case r.Method == "GET" && r.URL.Path == "/api/v1/analyst-views/21":
		cv := 7
		if f.analystCanvas != 0 {
			cv = f.analystCanvas
		}
		write(200, map[string]any{"id": 21, "canvasId": cv, "jobId": 31, "status": "SUCCEEDED", "asOfDate": "2026-03-31", "company": "SKT",
			"createdSource": "stela", "result": f.analystResult}, "")
	case r.Method == "GET" && f.docData[r.URL.Path] != nil:
		write(200, f.docData[r.URL.Path], "")
	case r.Method == "GET" && r.URL.Path == "/api/v1/documents/news:89e27b93c07f603a": // 적재된 기사
		write(200, map[string]any{"id": "news:89e27b93c07f603a", "kind": "news", "title": "기사"}, "")
	default:
		write(404, nil, "C002")
	}
}

type env struct {
	confirm func(ctx context.Context, what, page string, texts []string) error // 글을 쓰기 전에 묻는 곳. nil 이면 묻지 않는다
	local   Local
	f       *fake
	tools   map[string]tool.Tool
	current string
	name    string // 작업 중인 페이지의 이름
	agent   bool   // 에이전트에게 주는 묶음으로 만든다
	url     string
}

func setup(t *testing.T) *env {
	t.Helper()
	dir := t.TempDir()
	old := cacheDir
	cacheDir = func() (string, error) { return dir, nil }
	oldPicked := picked.Dir
	picked.Dir = func() (string, error) { return dir, nil }
	t.Cleanup(func() { cacheDir = old; picked.Dir = oldPicked })
	f := &fake{t: t}
	srv := httptest.NewServer(f)
	t.Cleanup(srv.Close)
	e := &env{f: f, url: srv.URL, local: Local{Dir: filepath.Join(dir, "pages"), InternalDir: dir}}
	e.reload()
	return e
}

// reload 는 프로세스가 새로 뜬 것처럼 도구 묶음을 다시 만든다.
func (e *env) reload() {
	c := api.New(e.url, func() (string, error) { return "tok", nil })
	e.tools = map[string]tool.Tool{}
	pages := Pages{Current: func() (string, string) { return e.current, e.name },
		Set: func(id, name string) error { e.current, e.name = id, name; return nil }, Agent: e.agent, Confirm: e.confirm}
	for _, x := range Tools(c, e.local, pages) {
		e.tools[x.Name] = x
	}
}

func (e *env) run(t *testing.T, name, args string) map[string]any {
	t.Helper()
	out, err := e.call(name, args)
	if err != nil {
		t.Fatalf("%s: %v", name, err)
	}
	return out
}

func (e *env) call(name, args string) (map[string]any, error) {
	v, err := e.tools[name].Run(context.Background(), json.RawMessage(args))
	if err != nil {
		return nil, err
	}
	b, _ := json.Marshal(v)
	var out map[string]any
	_ = json.Unmarshal(b, &out)
	return out, nil
}

func (e *env) lastEvents(t *testing.T) []map[string]any {
	t.Helper()
	if len(e.f.posts) == 0 {
		t.Fatal("이벤트 요청이 없습니다")
	}
	p := e.f.posts[len(e.f.posts)-1]
	if id, _ := p["requestId"].(string); !isV4(id) {
		t.Errorf("requestId 가 UUID v4 가 아닙니다: %q", id)
	}
	var out []map[string]any
	for _, x := range p["events"].([]any) {
		out = append(out, x.(map[string]any))
	}
	return out
}

func isV4(s string) bool {
	return uuidRe.MatchString(s) && s[14] == '4' && strings.ContainsRune("89ab", rune(s[19]))
}

func TestToolShapes(t *testing.T) {
	e := setup(t)
	want := []string{"list_canvases", "create_canvas", "open_canvas", "add_table_card", "add_document_card", "add_dashboard_card",
		"add_memo", "add_question_memo", "add_summary_memo", "add_internal_file_card", "add_calc_card", "create_compare_card", "link_cards", "unlink_cards", "move_card", "remove_card", "update_memo", "mark_card",
		"send_canvas_events", "canvas_changes", "get_analyst_view", "start_analyst_view", "find_people", "list_canvas_members", "share_canvas"}
	if len(e.tools) != len(want) {
		t.Fatalf("도구 수 %d, 기대 %d", len(e.tools), len(want))
	}
	for _, n := range want {
		x, ok := e.tools[n]
		if !ok || x.Description == "" || x.Schema["type"] != "object" || x.Run == nil {
			t.Errorf("도구 %s 의 모양이 올바르지 않습니다", n)
		}
	}
	if !strings.Contains(e.tools["add_memo"].Description, "사내 자료의 내용을 적지 않습니다") {
		t.Error("add_memo 설명에 사내 자료 주의가 없습니다")
	}
}

func TestListCreateOpen(t *testing.T) {
	e := setup(t)
	out := e.run(t, "list_canvases", `{"filter":"mine"}`)
	if e.f.lastQuery != "filter=mine" {
		t.Errorf("query = %q", e.f.lastQuery)
	}
	if got := out["canvases"].([]any)[0].(map[string]any)["canvas_id"]; got != "7" {
		t.Errorf("canvas_id = %v", got)
	}
	if _, err := e.call("list_canvases", `{"filter":"x"}`); err == nil {
		t.Error("잘못된 filter 를 받았습니다")
	}
	if _, err := e.call("create_canvas", `{"quarter":"2026Q1"}`); err == nil {
		t.Error("잘못된 분기 모양을 받았습니다")
	}
	e.run(t, "create_canvas", `{"name":"새 판","quarter":"2026년 1분기","editor_ids":[3]}`)
	if e.f.created["quarter"] != "2026년 1분기" || e.f.created["editorIds"].([]any)[0] != float64(3) || e.current != "7" {
		t.Errorf("create 요청 %v, current %q", e.f.created, e.current)
	}

	e.current = ""
	if _, err := e.call("open_canvas", `{}`); err == nil {
		t.Error("페이지 번호 없이 열렸습니다")
	}
	e.f.cards = []map[string]any{
		{"id": cardA, "kind": "table", "x": 40, "y": 40, "tableId": "T-1", "rows": []int{1, 2}, "cols": []int{0}, "vcol": 0,
			"memo": nil, "memoVersion": 0, "createdBy": map[string]any{"id": 1, "name": "가나다"}},
		{"id": memoC, "kind": "memo", "x": 480, "y": 40, "text": strings.Repeat("가", 600), "textVersion": 1},
	}
	e.f.links = []map[string]any{{"id": linkL, "source": memoC, "target": cardA, "memo": "근거", "memoVersion": 1}}
	e.f.lastSeq = 5
	out = e.run(t, "open_canvas", `{"canvas_id":7}`)
	if e.current != "7" || out["last_seq"] != float64(5) {
		t.Errorf("current %q, out %v", e.current, out["last_seq"])
	}
	cards := out["cards"].([]any)
	if cards[0].(map[string]any)["table_id"] != "T-1" || cards[0].(map[string]any)["created_by"] != "가나다" {
		t.Errorf("표 카드 %v", cards[0])
	}
	if text := cards[1].(map[string]any)["text"].(string); !strings.Contains(text, "앞 500자만") {
		t.Errorf("긴 메모가 잘렸다는 표시가 없습니다: %d자", len([]rune(text)))
	}
	if out["links"].([]any)[0].(map[string]any)["memo"] != "근거" {
		t.Errorf("links %v", out["links"])
	}
}

func TestAddCardsPlacement(t *testing.T) {
	e := setup(t)
	e.current = "7"
	e.f.cards = []map[string]any{{"id": cardA, "kind": "table", "x": 40, "y": 40}, {"id": cardB, "kind": "doc", "x": 500, "y": 60}}

	out := e.run(t, "add_memo", `{"text":"공개 자료로 확인한 생각"}`)
	ev := e.lastEvents(t)[0]
	if ev["type"] != "add_memo" || ev["text"] != "공개 자료로 확인한 생각" || !isV4(ev["cardId"].(string)) || ev["cardId"] != out["card_id"] {
		t.Errorf("이벤트 %v", ev)
	}
	x, y := ev["x"].(float64), ev["y"].(float64)
	for _, c := range e.f.cards {
		dx, dy := x-float64(c["x"].(int)), y-float64(c["y"].(int))
		if dx > -cellW && dx < cellW && dy > -cellH && dy < cellH {
			t.Errorf("새 카드 (%v, %v) 가 있는 카드와 겹칩니다", x, y)
		}
	}

	e.run(t, "add_table_card", `{"table_id":"T-9","rows":[3,1],"cols":[0,2],"period_col":2,"x":10,"y":20}`)
	evs := e.lastEvents(t)
	if len(evs) != 2 || evs[0]["type"] != "add_card" || evs[0]["tableId"] != "T-9" || evs[0]["x"] != float64(10) ||
		evs[1]["type"] != "select_period" || evs[1]["c"] != float64(2) || evs[1]["cardId"] != evs[0]["cardId"] {
		t.Errorf("표 카드 이벤트 %v", evs)
	}
	e.run(t, "add_document_card", `{"doc_id":12}`)
	if ev := e.lastEvents(t)[0]; ev["type"] != "add_doc" || ev["docId"] != "12" {
		t.Errorf("문서 카드 이벤트 %v", ev)
	}
	// 적재되지 않은 기사(가짜 서버에서 404 C002)는 카드로 올리지 않는다.
	n := len(e.f.posts)
	if _, err := e.call("add_document_card", `{"doc_id":"news:00112233aabbccdd"}`); err == nil || !strings.Contains(err.Error(), "pick_live_news") {
		t.Errorf("적재 전 기사 = %v", err)
	}
	// 고른 기사인데 이 서버에서는 아직 열리지 않으면(main 판) 다음 적재 뒤에 열린다고 알린다
	picked.Remember("news:00112233aabbccdd")
	if _, err := e.call("add_document_card", `{"doc_id":"news:00112233AABBCCDD"}`); err == nil || !strings.Contains(err.Error(), "다음 적재 뒤에") {
		t.Errorf("고른 기사 = %v", err)
	}
	if _, err := e.call("add_document_card", `{"doc_id":"news:12"}`); err == nil || !strings.Contains(err.Error(), "16자리") {
		t.Errorf("모양이 틀린 기사 번호 = %v", err)
	}
	if len(e.f.posts) != n {
		t.Error("적재 전 기사 카드를 보냈습니다")
	}
	// 적재된 기사는 대문자로 넣어도 소문자 번호로 올린다.
	e.run(t, "add_document_card", `{"doc_id":"NEWS:89E27B93C07F603A"}`)
	if ev := e.lastEvents(t)[0]; ev["docId"] != "news:89e27b93c07f603a" {
		t.Errorf("기사 카드 번호 = %v", ev["docId"])
	}
	e.run(t, "add_dashboard_card", `{"panel":"kpis"}`)
	if ev := e.lastEvents(t)[0]; ev["type"] != "add_dash" || ev["panel"] != "kpis" {
		t.Errorf("대시보드 이벤트 %v", ev)
	}
	e.run(t, "create_compare_card", `{"source_card_ids":["`+cardA+`"],"view":"chart"}`)
	if ev := e.lastEvents(t)[0]; ev["type"] != "create_compare" || ev["view"] != "chart" || ev["sources"].([]any)[0] != cardA {
		t.Errorf("비교 이벤트 %v", ev)
	}
	out = e.run(t, "link_cards", `{"source_card_id":"`+cardA+`","target_card_id":"`+cardB+`","memo":"같은 항목"}`)
	evs = e.lastEvents(t)
	if evs[0]["type"] != "add_link" || evs[0]["linkId"] != out["link_id"] || evs[0]["source"] != cardA || evs[0]["target"] != cardB ||
		evs[1]["type"] != "set_link_memo" || evs[1]["baseVersion"] != float64(0) || evs[1]["linkId"] != evs[0]["linkId"] {
		t.Errorf("연결 이벤트 %v", evs)
	}
	e.run(t, "move_card", `{"card_id":"`+cardA+`","x":900,"y":100}`)
	if ev := e.lastEvents(t)[0]; ev["type"] != "move_card" || ev["x"] != float64(900) {
		t.Errorf("이동 이벤트 %v", ev)
	}
	e.run(t, "remove_card", `{"card_id":"`+cardB+`"}`)
	if ev := e.lastEvents(t)[0]; ev["type"] != "remove_card" || ev["cardId"] != cardB {
		t.Errorf("삭제 이벤트 %v", ev)
	}
	e.run(t, "unlink_cards", `{"link_id":"`+linkL+`"}`)
	if ev := e.lastEvents(t)[0]; ev["type"] != "remove_link" || ev["linkId"] != linkL {
		t.Errorf("연결 삭제 이벤트 %v", ev)
	}
	if _, err := e.call("remove_card", `{"card_id":"abc"}`); err == nil {
		t.Error("UUID 가 아닌 card_id 를 받았습니다")
	}
}

func TestFreeSpot(t *testing.T) {
	var taken []point
	for i := 0; i < 9; i++ {
		p := freeSpot(taken)
		for _, q := range taken {
			if p == q {
				t.Fatalf("같은 자리를 두 번 냈습니다: %v", p)
			}
		}
		taken = append(taken, p)
	}
	if taken[4].y <= taken[0].y {
		t.Errorf("한 줄이 차면 다음 줄로 내려가야 합니다: %v", taken)
	}
}

func TestUpdateMemoConflictRetry(t *testing.T) {
	e := setup(t)
	e.current = "7"
	e.f.cards = []map[string]any{
		{"id": cardA, "kind": "table", "x": 0, "y": 0, "memo": "예전", "memoVersion": 2},
		{"id": memoC, "kind": "memo", "x": 0, "y": 400, "text": "처음", "textVersion": 3},
	}
	e.f.links = []map[string]any{{"id": linkL, "source": memoC, "target": cardA, "memo": nil, "memoVersion": 4}}

	e.f.conflict = map[string]any{"targetId": memoC, "field": "text", "text": "남이 고친 글", "version": 5}
	out := e.run(t, "update_memo", `{"target_id":"`+memoC+`","text":"새 글"}`)
	if len(e.f.posts) != 2 {
		t.Fatalf("충돌 뒤 한 번 다시 보내야 합니다: %d번 보냄", len(e.f.posts))
	}
	first := e.f.posts[0]["events"].([]any)[0].(map[string]any)
	second := e.f.posts[1]["events"].([]any)[0].(map[string]any)
	if first["type"] != "edit_memo" || first["baseVersion"] != float64(3) || second["baseVersion"] != float64(5) || second["text"] != "새 글" {
		t.Errorf("first %v second %v", first, second)
	}
	if e.f.posts[0]["requestId"] == e.f.posts[1]["requestId"] {
		t.Error("다시 보낼 때 requestId 를 새로 만들어야 합니다")
	}
	if out["note"] == nil {
		t.Error("다시 보냈다는 안내가 없습니다")
	}

	e.run(t, "update_memo", `{"target_id":"`+cardA+`","text":"카드 메모"}`)
	if ev := e.lastEvents(t)[0]; ev["type"] != "set_card_memo" || ev["baseVersion"] != float64(2) {
		t.Errorf("카드 메모 이벤트 %v", ev)
	}
	e.run(t, "update_memo", `{"target_id":"`+linkL+`","text":"선 메모"}`)
	if ev := e.lastEvents(t)[0]; ev["type"] != "set_link_memo" || ev["linkId"] != linkL || ev["baseVersion"] != float64(4) {
		t.Errorf("선 메모 이벤트 %v", ev)
	}
	if _, err := e.call("update_memo", `{"target_id":"`+cardB+`","text":"x"}`); err == nil {
		t.Error("없는 대상을 받았습니다")
	}

	// 다시 보내도 충돌이면 오류로 끝난다.
	n := len(e.f.posts)
	e.f.conflict = map[string]any{"targetId": cardB, "field": "memo", "text": nil, "version": 9}
	_, err := e.call("update_memo", `{"target_id":"`+memoC+`","text":"또"}`)
	if err == nil || !strings.Contains(err.Error(), "K003") || len(e.f.posts) != n+1 {
		t.Errorf("맞출 대상이 없으면 다시 보내지 않고 K003 을 알려야 합니다: %v", err)
	}
}

func TestServerErrorKeepsCode(t *testing.T) {
	e := setup(t)
	e.current = "7"
	e.f.cards = []map[string]any{{"id": cardA, "kind": "table", "x": 0, "y": 0}}
	e.f.failCode = "K002"
	_, err := e.call("move_card", `{"card_id":"`+cardA+`","x":1,"y":2}`)
	if err == nil || !strings.Contains(err.Error(), "K002") || !strings.Contains(err.Error(), "권한") {
		t.Errorf("err = %v", err)
	}
	if _, err := e.call("open_canvas", `{"canvas_id":"99"}`); err == nil || !strings.Contains(err.Error(), "C002") {
		t.Errorf("err = %v", err)
	}
	if _, err := e.call("open_canvas", `{"canvas_id":"../x"}`); err == nil {
		t.Error("숫자가 아닌 페이지 번호를 받았습니다")
	}
}

func TestSendRawEvents(t *testing.T) {
	e := setup(t)
	e.current = "7"
	out := e.run(t, "send_canvas_events", `{"events":[{"type":"add_memo","text":"하나"},{"type":"add_memo","text":"둘"},{"type":"select_period","cardId":"`+cardA+`","c":1}]}`)
	evs := e.lastEvents(t)
	if !isV4(evs[0]["cardId"].(string)) || evs[0]["cardId"] == evs[1]["cardId"] || evs[2]["cardId"] != cardA {
		t.Errorf("이벤트 %v", evs)
	}
	if evs[0]["x"] == evs[1]["x"] && evs[0]["y"] == evs[1]["y"] {
		t.Error("한 묶음의 새 카드 두 장이 같은 자리에 놓였습니다")
	}
	if len(out["generated_ids"].([]any)) != 2 {
		t.Errorf("generated_ids %v", out["generated_ids"])
	}
	if _, err := e.call("send_canvas_events", `{"events":[]}`); err == nil {
		t.Error("빈 묶음을 받았습니다")
	}
	if _, err := e.call("send_canvas_events", `{"events":[{"cardId":"x"}]}`); err == nil {
		t.Error("type 없는 이벤트를 받았습니다")
	}
}

func TestCanvasChanges(t *testing.T) {
	e := setup(t)
	e.current = "7"
	e.f.cards = []map[string]any{
		{"id": cardA, "kind": "table", "x": 40, "y": 40, "tableId": "T-1", "rows": []int{1}, "memo": nil},
		{"id": cardB, "kind": "doc", "x": 480, "y": 40, "docId": "12"},
	}
	e.f.links = []map[string]any{{"id": linkL, "source": cardA, "target": cardB, "memo": nil, "memoVersion": 0}}
	e.f.activities = []map[string]any{{"author": map[string]any{"id": 1, "name": "가나다"}, "text": "자료를 올림", "cardId": cardB, "createdAt": "2026-03-01T09:00:00"}}

	out := e.run(t, "canvas_changes", `{}`)
	if out["first_read"] != true {
		t.Fatalf("처음 읽을 때는 기준만 저장해야 합니다: %v", out)
	}
	out = e.run(t, "canvas_changes", `{}`)
	if out["changed"] != false || len(out["changes"].([]any)) != 0 {
		t.Fatalf("달라진 것이 없어야 합니다: %v", out)
	}

	// stella 가 직접 한 일은 달라진 것으로 알리지 않는다.
	own := e.run(t, "add_memo", `{"text":"내 메모","x":40,"y":800}`)
	ownID := own["card_id"].(string)
	e.f.cards = append(e.f.cards, map[string]any{"id": ownID, "kind": "memo", "x": 40, "y": 800, "text": "내 메모", "textVersion": 1})
	out = e.run(t, "canvas_changes", `{}`)
	if out["changed"] != false {
		t.Fatalf("내가 만든 메모가 달라진 것으로 나왔습니다: %v", out["changes"])
	}

	// 다른 사람이 화면에서 고친다: 표 이동·행 추가·카드 메모, 문서 카드 삭제(연결도 사라짐), 새 메모와 새 연결.
	e.f.cards = []map[string]any{
		{"id": cardA, "kind": "table", "x": 900, "y": 40, "tableId": "T-1", "rows": []int{1, 2}, "memo": "확인 필요", "memoBy": map[string]any{"id": 2, "name": "라마바"}},
		{"id": ownID, "kind": "memo", "x": 40, "y": 800, "text": "내 메모", "textVersion": 1},
		{"id": memoC, "kind": "memo", "x": 40, "y": 400, "text": "새로 남긴 생각", "createdBy": map[string]any{"id": 2, "name": "라마바"}},
	}
	e.f.links = []map[string]any{{"id": "55555555-5555-4555-8555-555555555555", "source": memoC, "target": cardA, "memo": "근거", "memoBy": map[string]any{"id": 2, "name": "라마바"}}}
	e.f.activities = append([]map[string]any{
		{"author": map[string]any{"id": 2, "name": "라마바"}, "text": "카드를 지움", "cardId": cardB, "createdAt": "2026-03-02T11:00:00.123"},
	}, e.f.activities...)

	e.reload() // 프로세스가 바뀌어도 파일에서 이어 읽는다
	out = e.run(t, "canvas_changes", `{"canvas_id":"7"}`)
	all := ""
	for _, l := range out["changes"].([]any) {
		all += l.(string) + "\n"
	}
	for _, want := range []string{
		"카드 이동: 공시 표 카드 T-1 [" + cardA + "] (40, 40) → (900, 40)",
		"카드 메모 추가: 공시 표 카드 T-1", "확인 필요",
		"카드 내용 변경: 공시 표 카드 T-1",
		"카드 추가: 메모 카드 \"새로 남긴 생각\" [" + memoC + "] (40, 400) · 라마바", "글: 새로 남긴 생각",
		"카드 삭제: 자료 카드 12 [" + cardB + "] · 라마바",
		"연결 추가: 메모 카드", "선 메모: 근거",
		"연결 삭제: 공시 표 카드 T-1 [" + cardA + "] → 자료 카드 12 [" + cardB + "](지워짐)",
	} {
		if !strings.Contains(all, want) {
			t.Errorf("달라진 것 목록에 %q 이(가) 없습니다:\n%s", want, all)
		}
	}
	if strings.Contains(all, ownID) {
		t.Errorf("바뀌지 않은 내 메모가 목록에 있습니다:\n%s", all)
	}
	acts, _ := out["activities"].([]any)
	if len(acts) != 1 || !strings.Contains(acts[0].(string), "라마바: 카드를 지움") {
		t.Errorf("기준 뒤의 활동만 보여야 합니다: %v", acts)
	}
	if out = e.run(t, "canvas_changes", `{}`); out["changed"] != false {
		t.Errorf("읽고 나면 지금 상태가 기준이어야 합니다: %v", out["changes"])
	}
}

// 응답을 받지 못하면 같은 requestId 로 한 번 더 보낸다(서버가 두 번 반영하지 않게).
func TestResendSameRequestID(t *testing.T) {
	e := setup(t)
	e.current = "7"
	e.f.drop = true
	e.run(t, "add_memo", `{"text":"한 번만","x":1,"y":2}`)
	if len(e.f.posts) != 2 || e.f.posts[0]["requestId"] != e.f.posts[1]["requestId"] {
		t.Fatalf("같은 requestId 로 두 번 보내야 합니다: %v", e.f.posts)
	}
	a := e.f.posts[0]["events"].([]any)[0].(map[string]any)["cardId"]
	b := e.f.posts[1]["events"].([]any)[0].(map[string]any)["cardId"]
	if a != b {
		t.Errorf("다시 보낼 때 cardId 가 바뀌었습니다: %v, %v", a, b)
	}
}

// 서버가 말없이 넘긴 조작은 성공으로 알리지 않는다.
func TestNothingApplied(t *testing.T) {
	e := setup(t)
	e.current = "7"
	e.f.cards = []map[string]any{{"id": cardA, "kind": "table", "x": 0, "y": 0}}
	e.run(t, "open_canvas", `{}`)
	e.f.ignore = true
	if _, err := e.call("link_cards", `{"source_card_id":"`+cardA+`","target_card_id":"`+cardB+`"}`); err == nil {
		t.Error("없는 카드와 이었는데 성공으로 알렸습니다")
	}
	if _, err := e.call("remove_card", `{"card_id":"`+cardA+`"}`); err == nil {
		t.Error("지워지지 않았는데 성공으로 알렸습니다")
	}
	n := len(e.f.posts)
	if _, err := e.call("move_card", `{"card_id":"`+cardB+`","x":1,"y":2}`); err == nil || len(e.f.posts) != n {
		t.Errorf("없는 카드는 옮기기 전에 알려야 합니다: %v", err)
	}
	out := e.run(t, "send_canvas_events", `{"events":[{"type":"revert_card","cardId":"`+cardB+`"}]}`)
	if out["applied"] != false {
		t.Errorf("반영되지 않았다는 표시가 없습니다: %v", out)
	}
	// 반영되지 않은 삭제를 기억에 넣지 않았으므로 달라진 것도 없다.
	e.f.ignore = false
	if out := e.run(t, "canvas_changes", `{}`); out["changed"] != false {
		t.Errorf("반영되지 않은 조작이 달라진 것으로 나왔습니다: %v", out["changes"])
	}
	for _, bad := range []string{`{"table_id":"T","rows":[],"cols":[0]}`, `{"table_id":"T","rows":[1],"cols":[0],"period_col":3}`} {
		if _, err := e.call("add_table_card", bad); err == nil {
			t.Errorf("잘못된 표 카드 입력을 받았습니다: %s", bad)
		}
	}
}

// 다른 서버에서 읽은 같은 번호의 기록과 섞지 않고, 활동 기록을 못 읽었으면 예전 활동을 새것으로 알리지 않는다.
func TestCacheServerAndActivityFailure(t *testing.T) {
	e := setup(t)
	e.current = "7"
	e.f.cards = []map[string]any{{"id": cardA, "kind": "table", "x": 0, "y": 0}}
	e.f.activities = []map[string]any{{"author": map[string]any{"id": 1, "name": "가나다"}, "text": "공시 표를 올림", "cardId": cardA, "createdAt": "2026-03-01T09:00:00"}}
	e.f.noActs = true
	e.run(t, "open_canvas", `{}`)
	e.f.noActs = false
	e.reload()
	out := e.run(t, "canvas_changes", `{}`)
	if out["first_read"] == true || out["activities"] != nil || out["activity_note"] == nil {
		t.Errorf("기준을 모르는 활동을 새것으로 알렸습니다: %v", out)
	}

	other := httptest.NewServer(e.f)
	t.Cleanup(other.Close)
	e.url = other.URL
	e.reload()
	if out := e.run(t, "canvas_changes", `{}`); out["first_read"] != true {
		t.Errorf("다른 서버의 기록을 기준으로 썼습니다: %v", out)
	}
}

// 서버가 카드에 새 칸(만든 곳, 카드 구성 번호)을 더해도 내용이 바뀐 것으로 알리지 않는다.
// 예전 방식으로 저장해 둔 기준(모르는 필드까지 담은 것)과 견줄 때도 마찬가지다.
func TestCanvasChangesIgnoresFieldsTheServerAdds(t *testing.T) {
	e := setup(t)
	e.current = "7"
	e.f.cards = []map[string]any{
		{"id": cardA, "kind": "table", "x": 40, "y": 40, "tableId": "T-1", "rows": []int{1, 2}, "cols": []int{0}, "vcol": nil, "memo": nil},
		{"id": cardB, "kind": "doc", "x": 480, "y": 40, "docId": "12"},
	}
	if out := e.run(t, "canvas_changes", `{}`); out["first_read"] != true {
		t.Fatalf("처음 읽을 때는 기준만 저장해야 합니다: %v", out)
	}
	// 1) 서버가 새 칸을 싣기 시작한다.
	for _, c := range e.f.cards {
		c["createdSource"], c["cardPlanRunId"] = "web", nil
	}
	if out := e.run(t, "canvas_changes", `{}`); out["changed"] != false {
		t.Fatalf("새 칸만 생겼는데 달라졌다고 알렸습니다: %v", out["changes"])
	}

	// 2) 예전 stella 가 저장한 기준: props 에 모르는 필드까지 들어 있다. 두 가지 모양 모두 견딘다.
	path, err := cachePath("7")
	if err != nil {
		t.Fatal(err)
	}
	for name, props := range map[string]string{
		"새 칸이 생기기 전": `{"cols":[0],"rows":[1,2],"tableId":"T-1","vcol":null}`,
		"새 칸이 생긴 뒤":  `{"cardPlanRunId":null,"cols":[0],"createdSource":"web","rows":[1,2],"tableId":"T-1","vcol":null}`,
	} {
		raw, err := os.ReadFile(path)
		if err != nil {
			t.Fatal(err)
		}
		var snap snapshot
		if err := json.Unmarshal(raw, &snap); err != nil {
			t.Fatal(err)
		}
		c, ok := snap.Cards[cardA]
		if !ok {
			t.Fatalf("기준에 카드가 없습니다: %s", raw)
		}
		c.Props = props
		snap.Cards[cardA] = c
		b, _ := json.Marshal(snap)
		if err := os.WriteFile(path, b, 0o600); err != nil {
			t.Fatal(err)
		}
		e.reload() // 프로세스가 새로 떠서 파일의 기준을 읽는다
		if out := e.run(t, "canvas_changes", `{}`); out["changed"] != false || out["first_read"] == true {
			t.Errorf("%s 저장한 기준: 처음 읽기 %v, 달라진 것 %v", name, out["first_read"], out["changes"])
		}
	}

	// 3) 정말 내용이 바뀐 것은 여전히 알린다.
	e.f.cards[0]["rows"] = []int{1, 2, 3}
	out := e.run(t, "canvas_changes", `{}`)
	if out["changed"] != true || !strings.Contains(fmt.Sprint(out["changes"]), "카드 내용 변경") {
		t.Errorf("행이 바뀐 것을 알리지 않았습니다: %v", out)
	}
}

// 웹 stella 의 AI 정리 카드(kind summary)는 알아보게 표시하고, 그 카드에 닿은 선의 메모와 정리 이벤트는 보내기 전에 막는다(#630).
func TestWebSummaryCards(t *testing.T) {
	e := setup(t)
	e.current = "7"
	e.f.cards = []map[string]any{{"id": cardA, "kind": "summary", "x": 0, "y": 0, "text": "정리 제목\n본문"}, {"id": cardB, "kind": "table", "x": 500, "y": 0}}
	e.f.links = []map[string]any{{"id": linkL, "source": cardA, "target": cardB, "memo": nil, "memoVersion": 0}}
	out := e.run(t, "open_canvas", `{}`)
	if c := out["cards"].([]any)[0].(map[string]any); c["note"] == nil || c["kind"] != "summary" {
		t.Errorf("정리 카드 = %v", c)
	}
	n := len(e.f.posts)
	if _, err := e.call("link_cards", `{"source_card_id":"`+cardB+`","target_card_id":"`+cardA+`","memo":"근거"}`); err == nil || !strings.Contains(err.Error(), "AI 정리") {
		t.Errorf("정리 카드 선 메모: %v", err)
	}
	if _, err := e.call("update_memo", `{"target_id":"`+linkL+`","text":"근거"}`); err == nil {
		t.Error("정리 카드에 닿은 선의 메모를 막지 않았습니다")
	}
	for _, typ := range []string{"add_summary", "update_summary"} {
		if _, err := e.call("send_canvas_events", `{"events":[{"type":"`+typ+`","cardId":"`+cardA+`"}]}`); err == nil {
			t.Errorf("%s 를 막지 않았습니다", typ)
		}
	}
	if len(e.f.posts) != n {
		t.Errorf("막아야 할 요청을 보냈습니다: %d건", len(e.f.posts)-n)
	}
	// 메모 없이 잇기와 선 메모 지우기는 된다. 웹 AI 카드의 근거 선을 바꾸면 "근거 바뀜" 안내가 붙는다.
	// 이미 근거 선으로 이어진 두 카드를 다시 이어도 웹의 근거는 그대로라 안내하지 않는다.
	if out := e.run(t, "link_cards", `{"source_card_id":"`+cardB+`","target_card_id":"`+cardA+`"}`); out["note"] != nil {
		t.Errorf("겹친 잇기에 안내가 붙었습니다: %v", out)
	}
	e.run(t, "update_memo", `{"target_id":"`+linkL+`","text":""}`)
	if out := e.run(t, "unlink_cards", `{"link_id":"`+linkL+`"}`); !strings.Contains(fmt.Sprint(out["note"]), "근거 바뀜") {
		t.Errorf("끊기 안내가 없습니다: %v", out)
	}
	// 근거 카드의 카드 메모를 고치면 웹은 근거 바뀜을 보인다.
	if out := e.run(t, "update_memo", `{"target_id":"`+cardB+`","text":"주의"}`); !strings.Contains(fmt.Sprint(out["note"]), "근거 바뀜") {
		t.Errorf("카드 메모 안내가 없습니다: %v", out)
	}
	// 선이 없을 때 새로 이으면 근거가 바뀐다. 웹 AI 카드 자신을 지울 때는 안내하지 않는다.
	e.f.links = nil
	if out := e.run(t, "link_cards", `{"source_card_id":"`+cardB+`","target_card_id":"`+cardA+`"}`); !strings.Contains(fmt.Sprint(out["note"]), "근거 바뀜") {
		t.Errorf("잇기 안내가 없습니다: %v", out)
	}
	if out := e.run(t, "remove_card", `{"card_id":"`+cardA+`"}`); out["note"] != nil {
		t.Errorf("웹 AI 카드를 지울 때 안내가 붙었습니다: %v", out)
	}
}

// 애널리스트 Agent 카드(kind analyst_view, #657)도 웹 AI 카드로 다룬다.
func TestWebAnalystCards(t *testing.T) {
	e := setup(t)
	e.current = "7"
	e.f.cards = []map[string]any{{"id": cardA, "kind": "analyst_view", "analystViewRunId": 3, "x": 0, "y": 0, "text": "SKT 보유 의견"}, {"id": cardB, "kind": "table", "x": 500, "y": 0}}
	e.f.links = []map[string]any{{"id": linkL, "source": cardB, "target": cardA, "memo": nil, "memoVersion": 0}}
	out := e.run(t, "open_canvas", `{}`)
	if c := out["cards"].([]any)[0].(map[string]any); !strings.Contains(fmt.Sprint(c["note"]), "애널리스트") {
		t.Errorf("의견 카드 = %v", c)
	}
	n := len(e.f.posts)
	if _, err := e.call("link_cards", `{"source_card_id":"`+cardB+`","target_card_id":"`+cardA+`","memo":"근거"}`); err == nil {
		t.Error("의견 카드에 닿은 선의 메모를 막지 않았습니다")
	}
	if _, err := e.call("update_memo", `{"target_id":"`+linkL+`","text":"근거"}`); err == nil {
		t.Error("의견 카드에 닿은 선의 메모를 막지 않았습니다")
	}
	for _, typ := range []string{"add_analyst_view", "update_analyst_view"} {
		if _, err := e.call("send_canvas_events", `{"events":[{"type":"`+typ+`","cardId":"`+cardA+`"}]}`); err == nil {
			t.Errorf("%s 를 막지 않았습니다", typ)
		}
	}
	if len(e.f.posts) != n {
		t.Errorf("막아야 할 요청을 보냈습니다: %d건", len(e.f.posts)-n)
	}
	// 근거 카드를 지우면 안내가 붙는다. 이어지지 않은 카드는 안내가 없다.
	if out := e.run(t, "remove_card", `{"card_id":"`+cardB+`"}`); !strings.Contains(fmt.Sprint(out["note"]), "근거 바뀜") {
		t.Errorf("지우기 안내가 없습니다: %v", out)
	}
	// 웹에서 의견 카드를 다시 만들면 사용자의 메모 수정이 아니라 웹 AI 카드를 다시 만든 것으로 알린다.
	e.run(t, "canvas_changes", `{}`)
	e.f.cards[0]["text"] = "SKT 매수 의견"
	ch := strings.Join(toStrings(e.run(t, "canvas_changes", `{}`)["changes"]), "\n")
	if !strings.Contains(ch, "웹 AI 카드 다시 만듦") || strings.Contains(ch, "메모 수정") {
		t.Errorf("다시 만듦 알림 = %s", ch)
	}
}

// evidenceNote 는 웹 화면의 근거 범위 규칙(summaryCard.ts)을 따른다.
func TestEvidenceNoteFollowsWebRules(t *testing.T) {
	memo := "메모"
	d := &detail{
		Cards: []map[string]any{
			{"id": "S", "kind": "summary"}, {"id": "V", "kind": "analyst_view"},
			{"id": "C", "kind": "compare", "sources": []any{"T"}}, {"id": "T", "kind": "table"}, {"id": "M", "kind": "memo"}, {"id": "X", "kind": "doc"},
		},
		Links: []link{{ID: "l1", Source: "C", Target: "S"}, {ID: "l2", Source: "X", Target: "S", Memo: &memo}, {ID: "l3", Source: "S", Target: "V"}},
	}
	for _, c := range []struct {
		op, a, b string
		want     bool
	}{
		{"remove", "T", "", true},   // 근거인 비교 카드의 원본 표
		{"remove", "X", "", false},  // 메모 있는 선은 근거가 아니다
		{"remove", "S", "", false},  // 웹 AI 카드 자신
		{"link", "S", "V", false},   // AI 카드끼리는 근거가 아니다
		{"link", "M", "T", false},   // 범위 밖 카드와의 선
		{"link", "C", "T", true},    // 근거 범위 안의 두 카드를 잇는 선
		{"link", "M", "V", true},    // 새 근거
		{"unlink", "l1", "", true},  // 근거 선
		{"unlink", "l3", "", false}, // AI 카드끼리의 선
		{"memo", "T", "", true},     // 근거 범위 카드의 카드 메모
		{"memo", "X", "", false},
	} {
		if got := evidenceNote(d, c.op, c.a, c.b) != ""; got != c.want {
			t.Errorf("%s %s %s = %v, 기대 %v", c.op, c.a, c.b, got, c.want)
		}
	}
}
