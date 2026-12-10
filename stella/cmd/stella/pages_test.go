package main

import (
	"bufio"
	"bytes"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"

	"stella/internal/api"
	"stella/internal/canvas"
)

// pageSrv 는 페이지 9 하나만 있는 가짜 서버다(GET, GET .../shares, PATCH, PUT .../quarter, DELETE).
type pageSrv struct {
	mu    sync.Mutex
	role  string
	calls []string
}

func (p *pageSrv) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	p.mu.Lock()
	defer p.mu.Unlock()
	p.calls = append(p.calls, r.Method+" "+r.URL.Path)
	ok := func(data any) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{"data": data})
	}
	meta := map[string]any{"id": 9, "name": "검토 판", "quarter": "2026년 1분기", "owner": map[string]any{"id": 1, "name": "가나다"}, "myRole": p.role, "cardCount": 3}
	switch r.Method + " " + r.URL.Path {
	case "GET /api/v1/canvases/9":
		ok(map[string]any{"meta": meta, "cards": []any{map[string]any{"id": "a"}, map[string]any{"id": "b"}, map[string]any{"id": "c"}}, "links": []any{}})
	case "GET /api/v1/canvases/9/shares":
		ok(map[string]any{"ownerId": 1, "owner": map[string]any{"id": 1}, "members": []any{map[string]any{"userId": 2, "role": "edit"}}})
	case "PATCH /api/v1/canvases/9", "PUT /api/v1/canvases/9/quarter":
		var body map[string]any
		_ = json.NewDecoder(r.Body).Decode(&body)
		for k, v := range body { // 받은 이름이나 분기를 그대로 돌려준다
			meta[k] = v
		}
		ok(meta)
	case "DELETE /api/v1/canvases/9":
		w.WriteHeader(http.StatusNoContent)
	default:
		w.WriteHeader(404)
	}
}

func (p *pageSrv) deleted() bool {
	for _, c := range p.calls {
		if strings.HasPrefix(c, "DELETE") {
			return true
		}
	}
	return false
}

func newPageCmd(t *testing.T, role, input string, tty bool) (*pageCmd, *pageSrv, *bytes.Buffer, *string) {
	t.Helper()
	ps := &pageSrv{role: role}
	srv := httptest.NewServer(ps)
	t.Cleanup(srv.Close)
	loc := canvas.Local{Dir: filepath.Join(t.TempDir(), "pages")}
	cur := new(string)
	*cur = "9"
	name := "검토 판"
	out := &bytes.Buffer{}
	pc := &pageCmd{
		user:  canvas.ForUser(api.New(srv.URL, func() (string, error) { return "tok", nil }), loc),
		loc:   loc,
		pages: canvas.Pages{Current: func() (string, string) { return *cur, name }, Set: func(id, n string) error { *cur, name = id, n; return nil }},
		list:  []map[string]any{{"canvas_id": "9", "name": "검토 판"}, {"canvas_id": "12", "name": "실적 메모"}},
		out:   out, in: bufio.NewReader(strings.NewReader(input)), tty: tty,
	}
	return pc, ps, out, cur
}

func TestPageDeleteTypedName(t *testing.T) {
	// 이름이 다르면 지우지 않는다
	pc, ps, out, cur := newPageCmd(t, "owner", "검토\n", true)
	if err := pc.remove([]string{"검토"}); err != nil {
		t.Fatal(err)
	}
	for _, want := range []string{"「검토 판」 telescope 페이지 9번 · 2026년 1분기", "카드 3장 · 함께 쓰는 사람 1명", "되돌릴 수 없습니다", "이름이 달라 지우지 않았습니다"} {
		if !strings.Contains(out.String(), want) {
			t.Fatalf("%q 가 없습니다:\n%s", want, out.String())
		}
	}
	if ps.deleted() || *cur != "9" {
		t.Fatal("이름이 달랐는데 지웠습니다")
	}
	// 그대로 입력하면 지우고, 작업 중인 페이지였으면 비운다
	pc, ps, out, cur = newPageCmd(t, "owner", "검토 판\n", true)
	if err := pc.remove([]string{"9"}); err != nil {
		t.Fatal(err)
	}
	if !ps.deleted() || *cur != "" || !strings.Contains(out.String(), "작업 중이던 페이지라 비웠습니다") {
		t.Fatalf("지우기: %v %q\n%s", ps.calls, *cur, out.String())
	}
}

func TestPageDeleteNeedsYesWithoutTerminal(t *testing.T) {
	pc, ps, _, _ := newPageCmd(t, "owner", "검토 판\n", false)
	if err := pc.remove([]string{"9"}); err == nil || !strings.Contains(err.Error(), "--yes") {
		t.Fatalf("터미널이 아닌데 지웠습니다: %v", err)
	}
	if ps.deleted() {
		t.Fatal("서버에 지우기를 보냈습니다")
	}
	pc, ps, _, _ = newPageCmd(t, "owner", "", false)
	if err := pc.remove([]string{"9", "--yes"}); err != nil || !ps.deleted() {
		t.Fatalf("--yes 로 지우지 못했습니다: %v %v", err, ps.calls)
	}
}

func TestPageOwnerOnly(t *testing.T) {
	pc, ps, _, _ := newPageCmd(t, "edit", "검토 판\n", true)
	err := pc.remove([]string{"9", "--yes"})
	if err == nil || !strings.Contains(err.Error(), "가나다 님이 만든 페이지라 지울 수 없습니다") {
		t.Fatalf("편집 권한으로 지웠습니다: %v", err)
	}
	if err := pc.quarter([]string{"9", "2026년", "3분기"}); err == nil || !strings.Contains(err.Error(), "분기를 바꿀 수 없습니다") {
		t.Fatalf("편집 권한으로 분기를 바꿨습니다: %v", err)
	}
	if err := pc.rename([]string{"9", "새", "이름"}); err != nil {
		t.Fatalf("편집 권한은 이름을 바꿀 수 있어야 합니다: %v", err)
	}
	for _, c := range ps.calls {
		if strings.HasPrefix(c, "DELETE") || strings.HasPrefix(c, "PUT") {
			t.Fatalf("소유자가 아닌데 서버로 보냈습니다: %v", ps.calls)
		}
	}
	v, vs, _, _ := newPageCmd(t, "view", "", true)
	if err := v.rename([]string{"9", "새 이름"}); err == nil || !strings.Contains(err.Error(), "보기 권한만") {
		t.Fatalf("보기 권한으로 이름을 바꿨습니다: %v", err)
	}
	for _, c := range vs.calls {
		if strings.HasPrefix(c, "PATCH") {
			t.Fatal("보기 권한인데 서버로 보냈습니다")
		}
	}
}

func TestPageRenameAndQuarter(t *testing.T) {
	pc, ps, out, _ := newPageCmd(t, "owner", "", true)
	if err := pc.rename([]string{"검토"}); err == nil {
		t.Fatal("새 이름 없이 받았습니다")
	}
	if err := pc.rename([]string{"9", "3분기", "실적"}); err != nil {
		t.Fatal(err)
	}
	if err := pc.quarter([]string{"9", "2026년", "3분기"}); err != nil {
		t.Fatal(err)
	}
	if err := pc.quarter([]string{"9", "2026년", "7분기"}); err == nil {
		t.Fatal("잘못된 분기를 받았습니다")
	}
	if !strings.Contains(out.String(), "「검토 판」 → 「3분기 실적」") || !strings.Contains(out.String(), "2026년 1분기 → 2026년 3분기") {
		t.Fatalf("안내:\n%s", out.String())
	}
	want := []string{"GET /api/v1/canvases/9", "GET /api/v1/canvases/9/shares", "PATCH /api/v1/canvases/9",
		"GET /api/v1/canvases/9", "GET /api/v1/canvases/9/shares", "PUT /api/v1/canvases/9/quarter"}
	if strings.Join(ps.calls, ",") != strings.Join(want, ",") {
		t.Fatalf("부른 경로: %v", ps.calls)
	}
}

func TestPageDeleteLocalMovesToTrash(t *testing.T) {
	pc, ps, out, cur := newPageCmd(t, "owner", "사내 검토\n", true)
	created, err := (&pageCmdLocal{pc}).create(t, "사내 검토")
	if err != nil {
		t.Fatal(err)
	}
	*cur = created
	pc.list = append(pc.list, map[string]any{"canvas_id": created, "name": "사내 검토"})
	if err := pc.remove([]string{"사내"}); err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(out.String(), "휴지통 폴더로 옮깁니다("+pc.loc.TrashDir()+")") || !strings.Contains(out.String(), "휴지통 폴더로 옮겼습니다: "+pc.loc.TrashDir()) {
		t.Fatalf("안내:\n%s", out.String())
	}
	if _, err := os.Stat(filepath.Join(pc.loc.Dir, created+".json")); !os.IsNotExist(err) {
		t.Fatal("페이지 파일이 남았습니다")
	}
	if *cur != "" || len(ps.calls) != 0 {
		t.Fatalf("작업 중 %q, 서버 호출 %v", *cur, ps.calls)
	}
}

// pageCmdLocal 은 시험에서 내 컴퓨터 페이지를 만드는 도우미다(create_canvas 도구를 부른다).
type pageCmdLocal struct{ pc *pageCmd }

func (l *pageCmdLocal) create(t *testing.T, name string) (string, error) {
	t.Helper()
	var id string
	pages := canvas.Pages{Current: func() (string, string) { return "", "" }, Set: func(x, _ string) error { id = x; return nil }}
	for _, x := range canvas.Tools(nil, l.pc.loc, pages) {
		if x.Name == "create_canvas" {
			if _, err := x.Run(t.Context(), json.RawMessage(`{"name":"`+name+`","where":"local"}`)); err != nil {
				return "", err
			}
		}
	}
	return id, nil
}
