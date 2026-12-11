// Package web 은 내 컴퓨터 페이지를 브라우저에서 보고 고치는 화면을 이 컴퓨터 안에서만 띄운다.
//
// 지키는 것:
//   - 127.0.0.1 에서만 듣는다. 주소의 Host 가 그 값과 다르면 받지 않는다(다른 이름으로 들어오는 요청을 막는다).
//   - 켤 때마다 새로 만드는 열쇠가 있어야 자료를 준다. 열쇠는 주소의 # 뒤에 실어 서버 기록에 남지 않게 하고,
//     화면은 요청 머리글(X-Stella-Key)로만 보낸다. 다른 사이트는 이 머리글을 붙여 보낼 수 없다.
//   - 화면은 이 서버가 준 파일만 쓴다(Content-Security-Policy). 밖에서 받아 오는 것이 없다.
//   - 사내 자료는 페이지의 사내 자료 카드가 가리키는 파일의 정한 줄만 읽어 준다.
//   - telescope 로그인 토큰은 화면으로 넘기지 않는다. 표와 문서는 stella 가 대신 읽어 넘긴다.
package web

import (
	"context"
	"crypto/rand"
	"crypto/subtle"
	"embed"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"regexp"
	"strings"
	"sync"
	"time"

	"stella/internal/calc"
	"stella/internal/canvas"
	"stella/internal/report"
)

//go:embed static
var static embed.FS

// Page 는 페이지를 읽고 고치는 쪽이다(canvas.User). 여기서 고친 것은 사용자가 고친 것으로 남아
// 에이전트가 canvas_changes 로 읽는다.
type Page interface {
	Read(ctx context.Context, id string) (map[string]any, error)
	Stamp(id string) string
	Move(ctx context.Context, id, cardID string, x, y float64) error
	Arrange(ctx context.Context, id string, places []canvas.Place) error
	AddMemo(ctx context.Context, id, text string, x, y *float64) (string, error)
	SetText(ctx context.Context, id, target, text string) error
	Link(ctx context.Context, id, source, target string) (string, error)
	Unlink(ctx context.Context, id, linkID string) error
	Remove(ctx context.Context, id, cardID string) error
	AddTableAt(ctx context.Context, id, tableID string, rows, cols []int, x, y *float64) (string, error)
	SetMarks(ctx context.Context, id, cardID, by, mode string, marks []map[string]any) error
	// AddCalc 는 계산 카드(비교, 시각화)를 올리고 from 의 카드마다 새 카드로 잇는다. 새 카드와 연결 번호를 돌려준다.
	AddCalc(ctx context.Context, id string, spec json.RawMessage, x, y *float64, from []string) (string, []string, error)
}

// Options 는 화면 하나를 띄우는 데 필요한 것이다.
type Options struct {
	ID       string // 내 컴퓨터 페이지 번호(L 로 시작)
	Page     Page
	Tool     func(ctx context.Context, name string, args map[string]any) (map[string]any, error) // telescope 조회 도구
	ReadFile func(dir, rel string) (string, error)                                               // 사내 자료 읽기(local.ReadText)
	Dir      func() string                                                                       // 지금 정해 둔 사내 자료 폴더. 대화 중 /folder 로 바뀔 수 있어 읽을 때마다 묻는다
	Explain  func(error) string
	Chart    func(ctx context.Context, req map[string]any) (*report.Spec, error) // telescope 가 계산한 그림 자료(대시보드 카드)
	// Calc 는 계산 카드의 규격을 계산한다(calc.Run 에 telescope 클라이언트를 물린 것). 비우면 계산 카드를 그리지 못한다.
	Calc func(ctx context.Context, sp *calc.Spec, o calc.Options) (*calc.Result, error)
	// CalcInternal 은 계산 카드의 사내 자료 값(파일 path 의 line 번째 줄)을 읽는다. 비우면 ReadFile 과 Dir 로 읽는다.
	CalcInternal func(path string, line int) (string, error)
}

// Server 는 띄운 화면이다.
type Server struct {
	URL  string // 브라우저로 여는 주소(열쇠 포함). 다른 사람에게 보이지 않게 한다
	o    Options
	key  string
	host string
	srv  *http.Server
	done chan struct{}

	mu    sync.Mutex
	cache map[string]cached
}

type cached struct {
	at  time.Time
	val map[string]any
	err error
}

const (
	maxBody   = 64 << 10
	fileLines = 400 // 사내 자료 카드에서 한 번에 보여 주는 줄 수
	cacheFor  = 2 * time.Minute
)

// Start 는 빈 포트에서 화면을 띄운다. 닫을 때까지 뒤에서 돈다.
func Start(o Options) (*Server, error) {
	if o.Page == nil || o.Tool == nil || o.ReadFile == nil || o.Dir == nil {
		return nil, errors.New("페이지 화면을 띄울 준비가 덜 되었습니다")
	}
	if o.Explain == nil {
		o.Explain = func(err error) string { return err.Error() }
	}
	b := make([]byte, 32)
	if _, err := rand.Read(b); err != nil {
		return nil, err
	}
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		return nil, fmt.Errorf("이 컴퓨터에서 화면을 띄우지 못했습니다: %w", err)
	}
	s := &Server{o: o, key: hex.EncodeToString(b), host: ln.Addr().String(), done: make(chan struct{}), cache: map[string]cached{}}
	s.URL = "http://" + s.host + "/#k=" + s.key
	s.srv = &http.Server{Handler: s, ReadHeaderTimeout: 10 * time.Second, ReadTimeout: 30 * time.Second, WriteTimeout: 60 * time.Second}
	go func() {
		_ = s.srv.Serve(ln)
		close(s.done)
	}()
	return s, nil
}

// Close 는 화면을 닫는다.
func (s *Server) Close() error {
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	return s.srv.Shutdown(ctx)
}

// Done 은 화면이 닫히면 닫히는 통로다.
func (s *Server) Done() <-chan struct{} { return s.done }

func (s *Server) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	h := w.Header()
	h.Set("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
	h.Set("X-Content-Type-Options", "nosniff")
	h.Set("X-Frame-Options", "DENY")
	h.Set("Referrer-Policy", "no-referrer")
	h.Set("Cache-Control", "no-store")
	if r.Host != s.host {
		http.Error(w, "forbidden", http.StatusForbidden)
		return
	}
	if !strings.HasPrefix(r.URL.Path, "/api/") {
		s.static(w, r)
		return
	}
	if !s.allowed(r) {
		writeJSON(w, http.StatusForbidden, map[string]any{"error": "이 화면을 열 권한이 없습니다. stella 에서 다시 열어 주세요"})
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 45*time.Second)
	defer cancel()
	var (
		out any
		err error
	)
	switch {
	case r.Method == http.MethodGet && r.URL.Path == "/api/page":
		out, err = s.page(ctx)
	case r.Method == http.MethodGet && r.URL.Path == "/api/stamp":
		out = map[string]any{"stamp": s.o.Page.Stamp(s.o.ID)}
	case r.Method == http.MethodGet && r.URL.Path == "/api/card":
		out, err = s.card(ctx, r.URL.Query().Get("id"), r.URL.Query().Get("unit"))
	case r.Method == http.MethodGet && r.URL.Path == "/api/search":
		out, err = s.search(ctx, r.URL.Query())
	case r.Method == http.MethodGet && r.URL.Path == "/api/table":
		out, err = s.tool(ctx, "get_filing_table", map[string]any{"tableId": r.URL.Query().Get("id"), "maxRows": 200})
	case r.Method == http.MethodGet && r.URL.Path == "/api/scope":
		// 회사 목록과 연도 범위는 화면에 적어 두지 않고 telescope 가 가진 것을 읽어 온다
		out, err = s.tool(ctx, "list_coverage", map[string]any{})
	case r.Method == http.MethodGet && r.URL.Path == "/api/metric-keys":
		out, err = s.tool(ctx, "list_metric_keys", map[string]any{})
	case r.Method == http.MethodGet && r.URL.Path == "/api/metrics":
		out, err = s.metrics(ctx, r.URL.Query())
	case r.Method == http.MethodPost && r.URL.Path == "/api/calc-preview":
		out, err = s.calcPreview(ctx, r)
	case r.Method == http.MethodPost && r.URL.Path == "/api/do":
		out, err = s.do(ctx, r)
	default:
		writeJSON(w, http.StatusNotFound, map[string]any{"error": "없는 요청입니다"})
		return
	}
	if err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]any{"error": s.o.Explain(err)})
		return
	}
	writeJSON(w, http.StatusOK, out)
}

// allowed 는 열쇠와 보낸 곳을 확인한다. 고치는 요청은 JSON 으로, 이 화면에서 보낸 것만 받는다.
func (s *Server) allowed(r *http.Request) bool {
	k := r.Header.Get("X-Stella-Key")
	if subtle.ConstantTimeCompare([]byte(k), []byte(s.key)) != 1 {
		return false
	}
	if o := r.Header.Get("Origin"); o != "" && o != "http://"+s.host {
		return false
	}
	if f := r.Header.Get("Sec-Fetch-Site"); f != "" && f != "same-origin" {
		return false
	}
	if r.Method == http.MethodPost && !strings.HasPrefix(r.Header.Get("Content-Type"), "application/json") {
		return false
	}
	return true
}

func (s *Server) static(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet && r.Method != http.MethodHead {
		http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
		return
	}
	files := map[string]string{"/": "static/index.html", "/app.js": "static/app.js", "/app.css": "static/app.css"}
	types := map[string]string{"/": "text/html; charset=utf-8", "/app.js": "text/javascript; charset=utf-8", "/app.css": "text/css; charset=utf-8"}
	name, ok := files[r.URL.Path]
	if !ok {
		http.NotFound(w, r)
		return
	}
	b, err := static.ReadFile(name)
	if err != nil {
		http.NotFound(w, r)
		return
	}
	w.Header().Set("Content-Type", types[r.URL.Path])
	_, _ = w.Write(b)
}

func writeJSON(w http.ResponseWriter, status int, v any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(v)
}

func (s *Server) page(ctx context.Context) (map[string]any, error) {
	st := s.o.Page.Stamp(s.o.ID) // 읽기 전에 잡는다. 읽는 사이에 바뀌면 화면이 다음 확인에서 다시 읽는다
	p, err := s.o.Page.Read(ctx, s.o.ID)
	if err != nil {
		return nil, err
	}
	return map[string]any{"page": p, "stamp": st}, nil
}

// findCard 는 페이지에서 카드 하나를 찾는다. 화면이 보낸 값으로 파일이나 표를 고르지 않고, 늘 페이지에 적힌 값을 쓴다.
func (s *Server) findCard(ctx context.Context, cardID string) (map[string]any, error) {
	p, err := s.o.Page.Read(ctx, s.o.ID)
	if err != nil {
		return nil, err
	}
	cards, _ := p["cards"].([]any)
	for _, c := range cards {
		m, _ := c.(map[string]any)
		if m != nil && strings.EqualFold(fmt.Sprint(m["card_id"]), cardID) {
			return m, nil
		}
	}
	return nil, errors.New("이 페이지에 그 카드가 없습니다. 다시 읽어 주세요")
}

// card 는 카드의 내용을 읽는다. 표와 문서는 telescope 에서, 사내 자료는 이 컴퓨터에서 읽는다.
func (s *Server) card(ctx context.Context, cardID, unit string) (map[string]any, error) {
	c, err := s.findCard(ctx, cardID)
	if err != nil {
		return nil, err
	}
	str := func(k string) string {
		if v, ok := c[k]; ok && v != nil {
			return fmt.Sprint(v)
		}
		return ""
	}
	switch str("kind") {
	case "table":
		if canvas.IsDocTable(str("table_id")) { // 원문 표: 글자 그대로의 표를 공시 표와 같은 모양으로 바꿔 넘긴다
			t, err := s.tool(ctx, "get_document_table", map[string]any{"tableId": str("table_id"), "maxRows": canvas.DocTableShown})
			if err != nil {
				return nil, err
			}
			return map[string]any{"table": report.DocTable(t)}, nil
		}
		t, err := s.tool(ctx, "get_filing_table", map[string]any{"tableId": str("table_id"), "maxRows": 200})
		if err != nil {
			return nil, err
		}
		return map[string]any{"table": t}, nil
	case "doc":
		d, err := s.tool(ctx, "get_document", map[string]any{"documentId": str("doc_id")})
		if err != nil {
			return nil, err
		}
		out := map[string]any{"doc": d}
		if u := str("unit"); u != "" {
			out["focus"] = s.focus(ctx, str("doc_id"), u, str("where"), c["quotes"])
		}
		return out, nil
	case "file":
		return s.file(str("path"), num(c["from"]), num(c["to"]))
	case "dash":
		return s.dash(ctx, str("panel"))
	case "compare", "chart":
		return s.compare(ctx, c, unit)
	case "calc":
		return s.calcCard(ctx, c)
	}
	return map[string]any{}, nil
}

const focusPages = 5 // 근거 대목을 찾으려고 읽는 단위 본문의 쪽 수(한 번에 2만 자)

// focus 는 문서 카드에 담긴 근거 대목을 그 단위의 원문에서 칠해 보일 토막으로 만든다. 읽지 못하면 그 까닭을 담는다.
// tableMarker 는 문서 단위의 글에서 표 자리를 가리키는 표시다. 예: [원문 표 ir:00159023:2021Q2#vp8-4-1]
var tableMarker = regexp.MustCompile(`\[원문 표 [^\]\s]+\]`)

func (s *Server) focus(ctx context.Context, docID, unit, where string, quotes any) map[string]any {
	var qs []string
	switch xs := quotes.(type) { // 페이지를 바로 읽으면 []string, JSON 을 거치면 []any 다
	case []string:
		qs = append(qs, xs...)
	case []any:
		for _, x := range xs {
			if q, ok := x.(string); ok && strings.TrimSpace(q) != "" {
				qs = append(qs, q)
			}
		}
	}
	out := map[string]any{"unit": unit, "where": where, "quotes": qs}
	var text strings.Builder
	start := 0
	for i := 0; i < focusPages; i++ {
		u, err := s.tool(ctx, "get_document_unit", map[string]any{"documentId": docID, "unitId": unit, "startChar": start, "maxChars": 20000})
		if err != nil {
			out["error"] = s.o.Explain(err)
			return out
		}
		if t, ok := u["text"].(string); ok {
			text.WriteString(t)
		}
		if i == 0 {
			if r, ok := u["reading"].(string); ok && r != "" {
				out["reading"] = "그림을 모델이 읽은 글이라 숫자는 원문과 맞춰 볼 필요가 있습니다."
			}
		}
		next, ok := u["nextStartChar"].(float64)
		if !ok || u["truncated"] != true {
			break
		}
		start = int(next)
	}
	pieces, missing := report.Excerpt(text.String(), qs)
	for i := range pieces { // 원문의 표 자리 표시는 번호를 빼고 보인다(칠한 구절은 원문 그대로 둔다)
		if !pieces[i].Mark {
			pieces[i].Text = tableMarker.ReplaceAllString(pieces[i].Text, "[원문 표]")
		}
	}
	out["pieces"] = pieces
	if len(missing) > 0 {
		out["missing"] = missing
	}
	return out
}

func (s *Server) tool(ctx context.Context, name string, args map[string]any) (map[string]any, error) {
	b, _ := json.Marshal(args)
	key := name + string(b)
	s.mu.Lock()
	if v, ok := s.cache[key]; ok && time.Since(v.at) < cacheFor {
		s.mu.Unlock()
		return v.val, v.err
	}
	s.mu.Unlock()
	val, err := s.o.Tool(ctx, name, args)
	if err == nil { // 실패는 남기지 않는다(다시 읽기로 곧바로 다시 해 볼 수 있게)
		s.mu.Lock()
		s.cache[key] = cached{at: time.Now(), val: val, err: err}
		s.mu.Unlock()
	}
	return val, err
}

// file 은 사내 자료 카드가 정한 줄을 줄 번호와 함께 읽는다. 정한 줄이 없으면 앞에서부터 fileLines 줄까지다.
func (s *Server) file(path string, from, to int) (map[string]any, error) {
	dir := s.o.Dir()
	if dir == "" {
		return nil, errors.New("사내 자료 폴더가 정해져 있지 않아 이 카드를 읽지 못합니다. /folder 로 폴더를 정해 주세요")
	}
	text, err := s.o.ReadFile(dir, path)
	if err != nil {
		return nil, err
	}
	all := strings.Split(strings.TrimRight(text, "\n"), "\n")
	if from < 1 {
		from = 1
	}
	if to < 1 || to > len(all) {
		to = len(all)
	}
	out := map[string]any{"path": path, "total": len(all), "from": from, "to": to}
	if from > len(all) {
		out["note"] = fmt.Sprintf("이 파일은 이제 %d줄이라 카드에 정한 %d번째 줄이 없습니다. 파일이 바뀌었을 수 있습니다.", len(all), from)
		out["to"] = from
		out["lines"] = []any{}
		return out, nil
	}
	if to-from+1 > fileLines {
		to = from + fileLines - 1
		out["note"] = fmt.Sprintf("정한 줄이 길어 %d줄까지만 보입니다.", fileLines)
	}
	lines := make([]map[string]any, 0, to-from+1)
	for i := from; i <= to; i++ {
		lines = append(lines, map[string]any{"n": i, "text": all[i-1]})
	}
	out["lines"] = lines
	return out, nil
}

func num(v any) int {
	switch x := v.(type) {
	case float64:
		return int(x)
	case int:
		return x
	case json.Number:
		n, _ := x.Int64()
		return int(n)
	}
	return 0
}

type doIn struct {
	Op     string           `json:"op"`
	Card   string           `json:"card"`
	Target string           `json:"target"`
	Source string           `json:"source"`
	Link   string           `json:"link"`
	Text   string           `json:"text"`
	X      *float64         `json:"x"`
	Y      *float64         `json:"y"`
	Places []canvas.Place   `json:"places"`
	Table  string           `json:"table"` // 올릴 공시 표 번호(조회 창)
	Rows   []int            `json:"rows"`
	Cols   []int            `json:"cols"`
	By     string           `json:"by"`    // 강조: user 또는 stella
	Marks  []map[string]any `json:"marks"` // 강조: 더하거나 뺄 강조
	Mode   string           `json:"mode"`  // 강조: add 또는 remove
	Spec   json.RawMessage  `json:"spec"`  // 계산 카드: 계산 규격
	From   []string         `json:"from"`  // 계산 카드: 새 카드로 이을 카드
}

// readBody 는 화면이 보낸 JSON 을 읽는다.
func readBody(r *http.Request, v any) error {
	b, err := io.ReadAll(io.LimitReader(r.Body, maxBody+1))
	if err != nil {
		return err
	}
	if len(b) > maxBody {
		return errors.New("보낸 내용이 너무 깁니다")
	}
	if err := json.Unmarshal(b, v); err != nil {
		return errors.New("보낸 내용을 읽지 못했습니다")
	}
	return nil
}

// do 는 화면에서 한 조작을 페이지에 반영한다.
func (s *Server) do(ctx context.Context, r *http.Request) (map[string]any, error) {
	var in doIn
	if err := readBody(r, &in); err != nil {
		return nil, err
	}
	p, id := s.o.Page, s.o.ID
	out := map[string]any{}
	var err error
	switch in.Op {
	case "move":
		if in.X == nil || in.Y == nil {
			return nil, errors.New("옮길 자리가 없습니다")
		}
		err = p.Move(ctx, id, in.Card, *in.X, *in.Y)
	case "arrange":
		err = p.Arrange(ctx, id, in.Places)
	case "memo":
		var cid string
		cid, err = p.AddMemo(ctx, id, in.Text, in.X, in.Y)
		out["card"] = cid
	case "text":
		err = p.SetText(ctx, id, in.Target, in.Text)
	case "link":
		var lid string
		lid, err = p.Link(ctx, id, in.Source, in.Target)
		out["link"] = lid
	case "unlink":
		err = p.Unlink(ctx, id, in.Link)
	case "remove":
		err = p.Remove(ctx, id, in.Card)
	case "marks":
		if in.By != "user" && in.By != "stella" {
			return nil, errors.New("누가 칠한 강조인지 알 수 없습니다")
		}
		if in.Mode != "add" && in.Mode != "remove" {
			return nil, errors.New("강조를 더할지 뺄지 알 수 없습니다")
		}
		err = p.SetMarks(ctx, id, in.Card, in.By, in.Mode, in.Marks)
	case "table":
		var cid string
		cid, err = p.AddTableAt(ctx, id, in.Table, in.Rows, in.Cols, in.X, in.Y)
		out["card"] = cid
	case "add_calc":
		var view map[string]any
		if view, err = s.tryCalc(ctx, in.Spec); err != nil {
			return nil, err
		}
		var cid string
		var links []string
		cid, links, err = p.AddCalc(ctx, id, in.Spec, in.X, in.Y, in.From)
		out["card"], out["card_id"], out["links"], out["calc"] = cid, cid, links, view
	default:
		return nil, errors.New("모르는 조작입니다")
	}
	if err != nil {
		return nil, err
	}
	out["stamp"] = p.Stamp(id)
	return out, nil
}
