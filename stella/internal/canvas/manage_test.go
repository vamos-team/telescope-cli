package canvas

import (
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"

	"stella/internal/api"
)

// pageServer 는 페이지 관리 경로(PATCH, PUT .../quarter, DELETE, GET, GET .../shares)만 받는 가짜 서버다.
// 모양은 telescope 의 CanvasController(rename, changeQuarter, delete)와 CanvasSummaryResponse 를 따른다.
type pageServer struct {
	mu     sync.Mutex
	role   string // 요청한 사람의 권한
	name   string
	quart  string
	gone   bool
	calls  []string         // "METHOD path"
	bodies []map[string]any // 받은 본문
}

func (p *pageServer) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	p.mu.Lock()
	defer p.mu.Unlock()
	p.calls = append(p.calls, r.Method+" "+r.URL.Path)
	var body map[string]any
	if b, _ := io.ReadAll(r.Body); len(b) > 0 {
		_ = json.Unmarshal(b, &body)
	}
	p.bodies = append(p.bodies, body)
	write := func(status int, data any, code, msg string) {
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(status)
		out := map[string]any{"data": data}
		if code != "" {
			out["error"] = map[string]any{"code": code, "message": msg}
		}
		_ = json.NewEncoder(w).Encode(out)
	}
	meta := func() map[string]any {
		return map[string]any{"id": 9, "name": p.name, "quarter": p.quart, "owner": map[string]any{"id": 1, "name": "가나다"},
			"myRole": p.role, "cardCount": 2, "createdSource": "web"}
	}
	if p.gone {
		write(404, nil, "C002", "ID 9번 캔버스를 찾을 수 없습니다.")
		return
	}
	switch {
	case r.Method == "GET" && r.URL.Path == "/api/v1/canvases/9":
		write(200, map[string]any{"meta": meta(), "cards": []any{map[string]any{"id": "a"}, map[string]any{"id": "b"}}, "links": []any{}}, "", "")
	case r.Method == "GET" && r.URL.Path == "/api/v1/canvases/9/shares":
		write(200, map[string]any{"ownerId": 1, "owner": map[string]any{"id": 1, "name": "가나다"},
			"members": []any{map[string]any{"userId": 2, "role": "edit"}, map[string]any{"userId": 3, "role": "view"}}}, "", "")
	case r.Method == "PATCH" && r.URL.Path == "/api/v1/canvases/9":
		if p.role == "view" {
			write(403, nil, "K002", "편집 권한이 없습니다.")
			return
		}
		p.name, _ = body["name"].(string)
		write(200, meta(), "", "")
	case r.Method == "PUT" && r.URL.Path == "/api/v1/canvases/9/quarter":
		if p.role != "owner" {
			write(403, nil, "K002", "소유자만 할 수 있습니다.")
			return
		}
		p.quart, _ = body["quarter"].(string)
		write(200, meta(), "", "")
	case r.Method == "DELETE" && r.URL.Path == "/api/v1/canvases/9":
		if p.role != "owner" {
			write(403, nil, "K002", "소유자만 할 수 있습니다.")
			return
		}
		p.gone = true
		w.WriteHeader(http.StatusNoContent) // 본문 없이 204
	default:
		write(404, nil, "C002", "없음")
	}
}

func manageEnv(t *testing.T, role string) (*User, *pageServer, Local, *string) {
	t.Helper()
	dir := t.TempDir()
	old := cacheDir
	cacheDir = func() (string, error) { return dir, nil }
	t.Cleanup(func() { cacheDir = old })
	ps := &pageServer{role: role, name: "검토 판", quart: "2026년 1분기"}
	srv := httptest.NewServer(ps)
	t.Cleanup(srv.Close)
	loc := Local{Dir: filepath.Join(dir, "pages")}
	cur := new(string)
	return ForUser(api.New(srv.URL, func() (string, error) { return "tok", nil }), loc), ps, loc, cur
}

func pagesOf(cur *string, name *string) Pages {
	return Pages{Current: func() (string, string) { return *cur, *name },
		Set: func(id, n string) error { *cur, *name = id, n; return nil }}
}

func TestInfoReadsRoleCardsAndMembers(t *testing.T) {
	u, _, _, _ := manageEnv(t, "owner")
	p, err := u.Info(t.Context(), "9")
	if err != nil {
		t.Fatal(err)
	}
	if p.Name != "검토 판" || p.Role != "owner" || !p.IsOwner() || p.Cards != 2 || p.Members != 2 || p.Owner != "가나다" || p.Local() {
		t.Fatalf("정보: %+v", p)
	}
}

func TestRenameQuarterDeleteServerShapes(t *testing.T) {
	u, ps, _, cur := manageEnv(t, "owner")
	name := "검토 판"
	*cur = "9"
	got, err := u.Rename(t.Context(), "9", "  3분기   실적 ", pagesOf(cur, &name))
	if err != nil || got != "3분기 실적" || name != "3분기 실적" {
		t.Fatalf("이름 바꾸기: %q %v (기억한 이름 %q)", got, err, name)
	}
	q, err := u.SetQuarter(t.Context(), "9", "2026 3")
	if err != nil || q != "2026년 3분기" {
		t.Fatalf("분기 바꾸기: %q %v", q, err)
	}
	// 지우기 전에 이 컴퓨터에 남은 캐시가 있으면 함께 지운다
	cache, _ := cachePath("9")
	_ = os.MkdirAll(filepath.Dir(cache), 0o700)
	_ = os.WriteFile(cache, []byte("{}"), 0o600)
	trash, err := u.Delete(t.Context(), "9", pagesOf(cur, &name))
	if err != nil || trash != "" {
		t.Fatalf("지우기: %q %v", trash, err)
	}
	if *cur != "" || name != "" {
		t.Fatalf("작업 중인 페이지를 비우지 않았습니다: %q %q", *cur, name)
	}
	if _, err := os.Stat(cache); !os.IsNotExist(err) {
		t.Fatalf("캐시가 남았습니다: %v", err)
	}
	want := []string{"PATCH /api/v1/canvases/9", "PUT /api/v1/canvases/9/quarter", "DELETE /api/v1/canvases/9"}
	if strings.Join(ps.calls, ",") != strings.Join(want, ",") {
		t.Fatalf("부른 경로: %v", ps.calls)
	}
	if ps.bodies[0]["name"] != "3분기 실적" || len(ps.bodies[0]) != 1 {
		t.Fatalf("이름 본문: %v", ps.bodies[0])
	}
	if ps.bodies[1]["quarter"] != "2026년 3분기" || len(ps.bodies[1]) != 1 {
		t.Fatalf("분기 본문: %v", ps.bodies[1])
	}
	if ps.bodies[2] != nil {
		t.Fatalf("지우기에 본문을 보냈습니다: %v", ps.bodies[2])
	}
}

func TestManageRejectsBeforeServer(t *testing.T) {
	u, ps, _, _ := manageEnv(t, "owner")
	if _, err := u.Rename(t.Context(), "9", "   ", Pages{}); err == nil {
		t.Fatal("빈 이름을 받았습니다")
	}
	if _, err := u.Rename(t.Context(), "9", strings.Repeat("가", 201), Pages{}); err == nil {
		t.Fatal("201자 이름을 받았습니다")
	}
	for _, q := range []string{"2026년 5분기", "2026Q3", "", "26년 1분기"} {
		if _, err := u.SetQuarter(t.Context(), "9", q); err == nil {
			t.Fatalf("잘못된 분기 %q 를 받았습니다", q)
		}
	}
	if len(ps.calls) != 0 {
		t.Fatalf("거절한 요청이 서버로 갔습니다: %v", ps.calls)
	}
}

func TestManageNotOwner(t *testing.T) {
	u, _, _, cur := manageEnv(t, "edit")
	name := "검토 판"
	*cur = "9"
	if _, err := u.Delete(t.Context(), "9", pagesOf(cur, &name)); err == nil || !strings.Contains(err.Error(), "만든 사람만") {
		t.Fatalf("편집 권한으로 지웠습니다: %v", err)
	}
	if *cur != "9" {
		t.Fatal("지우지 못했는데 작업 중인 페이지를 비웠습니다")
	}
	if _, err := u.SetQuarter(t.Context(), "9", "2026년 2분기"); err == nil || !strings.Contains(err.Error(), "만든 사람만") {
		t.Fatalf("편집 권한으로 분기를 바꿨습니다: %v", err)
	}
	if got, err := u.Rename(t.Context(), "9", "새 이름", Pages{}); err != nil || got != "새 이름" {
		t.Fatalf("편집 권한은 이름을 바꿀 수 있어야 합니다: %q %v", got, err)
	}
	v, _, _, _ := manageEnv(t, "view")
	if _, err := v.Rename(t.Context(), "9", "새 이름", Pages{}); err == nil || !strings.Contains(err.Error(), "보기 권한") {
		t.Fatalf("보기 권한으로 이름을 바꿨습니다: %v", err)
	}
}

func TestLocalPageManage(t *testing.T) {
	u, ps, loc, cur := manageEnv(t, "owner")
	d, err := loc.create("사내 검토", "2026년 1분기", nil)
	if err != nil {
		t.Fatal(err)
	}
	id := string(d.Meta.ID)
	if err := os.WriteFile(filepath.Join(loc.Dir, id+".seen.json"), []byte("{}"), 0o600); err != nil {
		t.Fatal(err)
	}
	name := "사내 검토"
	*cur = id
	if got, err := u.Rename(t.Context(), id, "사내 검토 2", pagesOf(cur, &name)); err != nil || got != "사내 검토 2" || name != "사내 검토 2" {
		t.Fatalf("이름: %q %v", got, err)
	}
	if _, err := u.SetQuarter(t.Context(), id, "2026년 4분기"); err != nil {
		t.Fatal(err)
	}
	p, err := u.Info(t.Context(), id)
	if err != nil || p.Name != "사내 검토 2" || p.Quarter != "2026년 4분기" || !p.IsOwner() || p.Members != 0 {
		t.Fatalf("정보: %+v %v", p, err)
	}

	// 다른 곳에서 잠근 동안에는 옮기지 않는다
	unlock, err := loc.lock(id)
	if err != nil {
		t.Fatal(err)
	}
	done := make(chan string, 1)
	go func() {
		tr, err := u.Delete(t.Context(), id, pagesOf(cur, &name))
		if err != nil {
			t.Error(err)
		}
		done <- tr
	}()
	select {
	case <-done:
		t.Fatal("잠금을 기다리지 않고 지웠습니다")
	default:
	}
	if _, err := os.Stat(loc.path(id)); err != nil {
		t.Fatal("잠근 동안 파일을 옮겼습니다")
	}
	unlock()
	trash := <-done
	if !strings.HasPrefix(trash, loc.TrashDir()+string(filepath.Separator)+id+"-") {
		t.Fatalf("휴지통 경로: %q", trash)
	}
	for _, f := range []string{id + ".json", id + ".seen.json"} {
		if _, err := os.Stat(filepath.Join(trash, f)); err != nil {
			t.Fatalf("휴지통에 %s 이 없습니다: %v", f, err)
		}
		if _, err := os.Stat(filepath.Join(loc.Dir, f)); !os.IsNotExist(err) {
			t.Fatalf("%s 이 남았습니다", f)
		}
	}
	if _, err := os.Stat(filepath.Join(loc.Dir, id+".lock")); !os.IsNotExist(err) {
		t.Fatal("잠금 파일이 남았습니다")
	}
	if *cur != "" || name != "" {
		t.Fatal("작업 중인 페이지를 비우지 않았습니다")
	}
	for _, s := range loc.list() {
		if string(s.ID) == id {
			t.Fatal("지운 페이지가 목록에 남았습니다")
		}
	}
	if len(ps.calls) != 0 {
		t.Fatalf("내 컴퓨터 페이지 조작이 서버로 갔습니다: %v", ps.calls)
	}
	if _, err := u.Delete(t.Context(), id, Pages{}); err == nil {
		t.Fatal("없는 페이지를 지웠습니다")
	}
}

// 다른 페이지를 지우면 작업 중인 페이지는 그대로 둔다.
func TestDeleteOtherPageKeepsWorking(t *testing.T) {
	u, _, _, cur := manageEnv(t, "owner")
	name := "다른 판"
	*cur = "12"
	if _, err := u.Delete(t.Context(), "9", pagesOf(cur, &name)); err != nil {
		t.Fatal(err)
	}
	if *cur != "12" || name != "다른 판" {
		t.Fatalf("작업 중인 페이지가 바뀌었습니다: %q %q", *cur, name)
	}
}

// 페이지 이름 바꾸기, 분기 바꾸기, 지우기는 사용자만 한다. 에이전트 도구 묶음에 그런 도구가 없어야 한다.
func TestAgentHasNoPageManageTools(t *testing.T) {
	for _, agent := range []bool{true, false} {
		for _, x := range Tools(nil, Local{}, Pages{Agent: agent}) {
			n := x.Name
			if strings.Contains(n, "rename") || strings.Contains(n, "quarter") || n == "delete_canvas" || n == "remove_canvas" ||
				(strings.Contains(n, "canvas") && (strings.Contains(n, "delete") || strings.Contains(n, "remove"))) {
				t.Errorf("페이지 관리 도구가 있습니다: %s", n)
			}
		}
	}
}

// Check 는 목록 대신 페이지를 직접 읽어 있는지 본다. 없거나 볼 수 없을 때만 gone 이고, 서버에 닿지 않으면 알 수 없다고 돌려준다.
func TestCheckPage(t *testing.T) {
	u, ps, loc, _ := manageEnv(t, "owner")
	name, gone, err := u.Check(t.Context(), "9")
	if err != nil || gone || name != "검토 판" {
		t.Fatalf("있는 페이지: %q %v %v", name, gone, err)
	}
	if _, gone, err := u.Check(t.Context(), "12"); err != nil || !gone {
		t.Fatalf("없는 페이지: %v %v", gone, err)
	}
	ps.gone = true
	if _, gone, _ := u.Check(t.Context(), "9"); !gone {
		t.Fatal("지운 페이지를 있다고 봤습니다")
	}
	d, err := loc.create("내 판", "", nil)
	if err != nil {
		t.Fatal(err)
	}
	id := string(d.Meta.ID)
	if name, gone, err := u.Check(t.Context(), id); err != nil || gone || name != "내 판" {
		t.Fatalf("내 컴퓨터 페이지: %q %v %v", name, gone, err)
	}
	if _, err := u.Delete(t.Context(), id, Pages{}); err != nil {
		t.Fatal(err)
	}
	if _, gone, err := u.Check(t.Context(), id); err != nil || !gone {
		t.Fatalf("휴지통으로 옮긴 페이지: %v %v", gone, err)
	}
	// 서버에 닿지 않으면 지웠다고 보지 않는다
	off := ForUser(api.New("http://127.0.0.1:1", func() (string, error) { return "tok", nil }), loc)
	if _, gone, err := off.Check(t.Context(), "9"); err == nil || gone {
		t.Fatalf("닿지 않는 서버: %v %v", gone, err)
	}
}

func TestCleanQuarterLoose(t *testing.T) {
	for in, want := range map[string]string{"2026년3분기": "2026년 3분기", "2026 3": "2026년 3분기", "2026년 3분기": "2026년 3분기", " 2026 3분기 ": "2026년 3분기"} {
		if got, err := CleanQuarter(in); err != nil || got != want {
			t.Errorf("%q: %q %v", in, got, err)
		}
	}
	for _, bad := range []string{"2026년 5분기", "3분기", "26 3"} {
		if _, err := CleanQuarter(bad); err == nil {
			t.Errorf("받았습니다: %q", bad)
		}
	}
}
