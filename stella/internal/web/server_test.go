package web

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"regexp"
	"strings"
	"testing"

	"stella/internal/canvas"
)

type fakePage struct {
	cards []any
	did   []string
	stamp string
}

func (f *fakePage) Read(ctx context.Context, id string) (map[string]any, error) {
	return map[string]any{"canvas": map[string]any{"canvas_id": id, "name": "시험"}, "cards": f.cards, "links": []any{}}, nil
}
func (f *fakePage) Stamp(id string) string { return f.stamp }
func (f *fakePage) Move(ctx context.Context, id, card string, x, y float64) error {
	f.did = append(f.did, "move "+card)
	return nil
}
func (f *fakePage) Arrange(ctx context.Context, id string, ps []canvas.Place) error {
	f.did = append(f.did, fmt.Sprintf("arrange %d", len(ps)))
	return nil
}
func (f *fakePage) AddMemo(ctx context.Context, id, text string, x, y *float64) (string, error) {
	f.did = append(f.did, "memo "+text)
	return "c-new", nil
}
func (f *fakePage) SetText(ctx context.Context, id, target, text string) error {
	f.did = append(f.did, "text "+target+" "+text)
	return nil
}
func (f *fakePage) Link(ctx context.Context, id, a, b string) (string, error) {
	f.did = append(f.did, "link "+a+" "+b)
	return "l-new", nil
}
func (f *fakePage) Unlink(ctx context.Context, id, l string) error {
	f.did = append(f.did, "unlink "+l)
	return nil
}
func (f *fakePage) Remove(ctx context.Context, id, c string) error {
	f.did = append(f.did, "remove "+c)
	return nil
}
func (f *fakePage) AddTableAt(ctx context.Context, id, table string, rows, cols []int, x, y *float64) (string, error) {
	f.did = append(f.did, fmt.Sprintf("table %s %v %v", table, rows, cols))
	return "c-new", nil
}
func (f *fakePage) SetMarks(ctx context.Context, id, card, by, mode string, marks []map[string]any) error {
	f.did = append(f.did, fmt.Sprintf("marks %s %s %s %d", card, by, mode, len(marks)))
	return nil
}

func (f *fakePage) AddCalc(ctx context.Context, id string, spec json.RawMessage, x, y *float64, from []string) (string, []string, error) {
	f.did = append(f.did, fmt.Sprintf("calc %v %v", len(spec) > 0, from))
	links := make([]string, len(from))
	for i := range from {
		links[i] = fmt.Sprintf("l-%d", i)
	}
	return "c-calc-new", links, nil
}

func start(t *testing.T) (*Server, *fakePage, *[]string) {
	t.Helper()
	f := &fakePage{stamp: "s1", cards: []any{
		map[string]any{"card_id": "c-file", "kind": "file", "path": "계획.txt", "from": 2.0, "to": 3.0},
		map[string]any{"card_id": "c-table", "kind": "table", "table_id": "77"},
	}}
	var read []string
	s, err := Start(Options{ID: "L12345678", Page: f,
		Tool: func(ctx context.Context, name string, args map[string]any) (map[string]any, error) {
			b, _ := json.Marshal(args)
			read = append(read, name+string(b))
			return map[string]any{"title": "손익계산서"}, nil
		},
		Dir: func() string { return "/사내" },
		ReadFile: func(dir, rel string) (string, error) {
			read = append(read, dir+"|"+rel)
			if rel != "계획.txt" {
				return "", errors.New("없음")
			}
			return "첫째\n둘째\n셋째\n넷째\n", nil
		},
	})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { s.Close() })
	return s, f, &read
}

func base(s *Server) string { return "http://" + s.host }

func call(t *testing.T, s *Server, method, path, body string, hdr map[string]string) (int, map[string]any) {
	t.Helper()
	var rd io.Reader
	if body != "" {
		rd = strings.NewReader(body)
	}
	req, _ := http.NewRequest(method, base(s)+path, rd)
	for k, v := range hdr {
		if k == "Host" {
			req.Host = v
			continue
		}
		req.Header.Set(k, v)
	}
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	var m map[string]any
	_ = json.NewDecoder(resp.Body).Decode(&m)
	return resp.StatusCode, m
}

func TestURLHasKeyInFragment(t *testing.T) {
	s, _, _ := start(t)
	if !strings.HasPrefix(s.URL, "http://127.0.0.1:") || !strings.Contains(s.URL, "/#k="+s.key) || len(s.key) != 64 {
		t.Errorf("주소: %s", s.URL)
	}
}

func TestRejects(t *testing.T) {
	s, f, _ := start(t)
	key := map[string]string{"X-Stella-Key": s.key}
	cases := []struct {
		name string
		hdr  map[string]string
	}{
		{"열쇠 없음", nil},
		{"틀린 열쇠", map[string]string{"X-Stella-Key": strings.Repeat("0", 64)}},
		{"다른 사이트", map[string]string{"X-Stella-Key": s.key, "Origin": "https://evil.example"}},
		{"다른 사이트 표시", map[string]string{"X-Stella-Key": s.key, "Sec-Fetch-Site": "cross-site"}},
		{"다른 이름", map[string]string{"X-Stella-Key": s.key, "Host": "evil.example:80"}},
	}
	for _, c := range cases {
		if code, _ := call(t, s, "GET", "/api/page", "", c.hdr); code != http.StatusForbidden {
			t.Errorf("%s: %d", c.name, code)
		}
	}
	// 고치는 요청은 JSON 이어야 한다(폼으로 보내는 요청을 막는다)
	if code, _ := call(t, s, "POST", "/api/do", `{"op":"remove","card":"c-file"}`, map[string]string{"X-Stella-Key": s.key, "Content-Type": "text/plain"}); code != http.StatusForbidden {
		t.Errorf("JSON 아닌 POST: %d", code)
	}
	if len(f.did) != 0 {
		t.Errorf("막아야 할 요청이 반영됨: %v", f.did)
	}
	if code, m := call(t, s, "GET", "/api/page", "", key); code != 200 || m["stamp"] != "s1" {
		t.Errorf("정상 요청: %d %v", code, m)
	}
}

func TestStaticHeaders(t *testing.T) {
	s, _, _ := start(t)
	for _, p := range []string{"/", "/app.js", "/app.css"} {
		resp, err := http.Get(base(s) + p)
		if err != nil {
			t.Fatal(err)
		}
		resp.Body.Close()
		if resp.StatusCode != 200 || !strings.Contains(resp.Header.Get("Content-Security-Policy"), "default-src 'none'") || resp.Header.Get("X-Frame-Options") != "DENY" {
			t.Errorf("%s: %d %v", p, resp.StatusCode, resp.Header)
		}
	}
	if resp, _ := http.Get(base(s) + "/../server.go"); resp.StatusCode != 404 {
		t.Errorf("없는 파일: %d", resp.StatusCode)
	}
}

// 화면 스크립트가 $("id") 로 찾는 요소가 모두 화면 틀에 있는지 본다(머리줄과 띠를 옮겨도 빠진 것이 없게).
func TestStaticIDs(t *testing.T) {
	js, err := static.ReadFile("static/app.js")
	if err != nil {
		t.Fatal(err)
	}
	page, err := static.ReadFile("static/index.html")
	if err != nil {
		t.Fatal(err)
	}
	ids := regexp.MustCompile(`\$\("([A-Za-z0-9_-]+)"\)`).FindAllStringSubmatch(string(js), -1)
	if len(ids) == 0 {
		t.Fatal("스크립트에서 찾는 요소가 없습니다")
	}
	for _, m := range ids {
		if !strings.Contains(string(page), `id="`+m[1]+`"`) {
			t.Errorf("index.html 에 id=%q 가 없습니다", m[1])
		}
	}
}

func TestCardContent(t *testing.T) {
	s, _, read := start(t)
	key := map[string]string{"X-Stella-Key": s.key}
	code, m := call(t, s, "GET", "/api/card?id=c-file", "", key)
	if code != 200 {
		t.Fatalf("%d %v", code, m)
	}
	lines, _ := m["lines"].([]any)
	if len(lines) != 2 || lines[0].(map[string]any)["text"] != "둘째" || m["total"] != 4.0 {
		t.Errorf("정한 줄만 읽어야 합니다: %v", m)
	}
	// 화면이 경로를 정할 수 없다: 페이지에 없는 카드는 읽지 않는다
	if code, _ := call(t, s, "GET", "/api/card?id=../../etc/passwd", "", key); code != 400 {
		t.Errorf("없는 카드: %d", code)
	}
	code, m = call(t, s, "GET", "/api/card?id=c-table", "", key)
	if code != 200 || m["table"] == nil {
		t.Errorf("표: %d %v", code, m)
	}
	call(t, s, "GET", "/api/card?id=c-table", "", key) // 같은 표는 다시 부르지 않는다
	n := 0
	for _, r := range *read {
		if strings.HasPrefix(r, "get_filing_table") {
			n++
		}
	}
	if n != 1 || (*read)[0] != "/사내|계획.txt" {
		t.Errorf("읽은 것: %v", *read)
	}
}

func TestDo(t *testing.T) {
	s, f, _ := start(t)
	h := map[string]string{"X-Stella-Key": s.key, "Content-Type": "application/json", "Origin": base(s)}
	for _, b := range []string{
		`{"op":"move","card":"c-file","x":10,"y":20}`,
		`{"op":"memo","text":"확인할 것"}`,
		`{"op":"text","target":"c-table","text":"메모"}`,
		`{"op":"link","source":"c-file","target":"c-table"}`,
		`{"op":"unlink","link":"l-1"}`,
		`{"op":"remove","card":"c-file"}`,
		`{"op":"arrange","places":[{"card":"c-file","x":1,"y":2},{"card":"c-table","x":3,"y":4}]}`,
	} {
		if code, m := call(t, s, "POST", "/api/do", b, h); code != 200 || m["stamp"] != "s1" {
			t.Errorf("%s: %d %v", b, code, m)
		}
	}
	want := "move c-file,memo 확인할 것,text c-table 메모,link c-file c-table,unlink l-1,remove c-file,arrange 2"
	if got := strings.Join(f.did, ","); got != want {
		t.Errorf("\n got %s\nwant %s", got, want)
	}
	for _, b := range []string{`{"op":"move","card":"c-file"}`, `{"op":"drop"}`, `not json`} {
		if code, _ := call(t, s, "POST", "/api/do", b, h); code != 400 {
			t.Errorf("%s: %d", b, code)
		}
	}
	big := `{"op":"memo","text":"` + strings.Repeat("가", maxBody) + `"}`
	if code, _ := call(t, s, "POST", "/api/do", big, h); code != 400 {
		t.Errorf("긴 요청: %d", code)
	}
}

// 실패한 조회는 남기지 않아 다시 읽기로 곧바로 다시 해 볼 수 있고, 사내 자료 폴더는 읽을 때마다 새로 묻는다.
func TestNoStickyFailureAndCurrentDir(t *testing.T) {
	f := &fakePage{stamp: "s", cards: []any{
		map[string]any{"card_id": "c-table", "kind": "table", "table_id": "77"},
		map[string]any{"card_id": "c-file", "kind": "file", "path": "계획.txt", "from": 9.0, "to": 12.0},
	}}
	fail, dir := true, "/옛폴더"
	var dirs []string
	s, err := Start(Options{ID: "L12345678", Page: f, Dir: func() string { return dir },
		Tool: func(ctx context.Context, name string, args map[string]any) (map[string]any, error) {
			if fail {
				return nil, errors.New("잠시 실패")
			}
			return map[string]any{"title": "표"}, nil
		},
		ReadFile: func(d, rel string) (string, error) { dirs = append(dirs, d); return "하나\n둘\n", nil },
	})
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()
	key := map[string]string{"X-Stella-Key": s.key}
	if code, _ := call(t, s, "GET", "/api/card?id=c-table", "", key); code != 400 {
		t.Fatalf("첫 실패: %d", code)
	}
	fail = false
	if code, m := call(t, s, "GET", "/api/card?id=c-table", "", key); code != 200 || m["table"] == nil {
		t.Errorf("다시 읽기: %d %v", code, m)
	}
	_, m := call(t, s, "GET", "/api/card?id=c-file", "", key)
	if m["to"] != 9.0 || len(m["lines"].([]any)) != 0 {
		t.Errorf("짧아진 파일: %v", m)
	}
	dir = ""
	if code, _ := call(t, s, "GET", "/api/card?id=c-file", "", key); code != 400 {
		t.Errorf("폴더를 지운 뒤에는 읽지 않아야 합니다: %d", code)
	}
	if len(dirs) != 1 || dirs[0] != "/옛폴더" {
		t.Errorf("읽은 폴더: %v", dirs)
	}
}
