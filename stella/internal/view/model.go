package view

import (
	"context"
	"fmt"
	"sort"
	"strings"
	"time"
)

// Source 는 화면이 쓰는 데이터와 조작이다. 모두 telescope 의 공개 API 를 거친다.
type Source struct {
	// Canvas 는 페이지를 open_canvas 와 같은 모양으로 읽는다.
	Canvas func(ctx context.Context) (map[string]any, error)
	// Tool 은 조회 도구(get_filing_table, search_filing_tables, list_documents, get_document, find_in_document)를 부른다.
	Tool     func(ctx context.Context, name string, args map[string]any) (map[string]any, error)
	AddTable func(ctx context.Context, tableID string, rows, cols []int) error
	AddDoc   func(ctx context.Context, docID string) error
	Remove   func(ctx context.Context, cardID string) error
	// Explain 은 오류를 사용자에게 보일 한 줄로 바꾼다.
	Explain func(error) string
}

type card struct {
	id, kind       string
	tableID, docID string
	panel, text    string
	path           string // 사내 자료 카드의 파일 경로(내 컴퓨터 페이지)
	from, to       int    // 사내 자료 카드의 줄 범위. 0 이면 처음부터, 끝까지
	by             string
	rows, cols     []int
	sources        []string
	x, y           float64
}

type link struct{ id, a, b, memo string }

// row 는 왼쪽 목록의 한 줄이다. head 가 있으면 고를 수 없는 제목 줄이다.
type row struct {
	head   string
	cardID string
	indent int
}

// hit 는 검색 결과 한 건이다.
type hit struct {
	table bool
	id    string // 표 번호 또는 문서 번호
	label string
	rows  []int // 검색어에 맞은 행 번호(표)
}

const (
	modeList = iota
	modeSearch
	modeInput   // 아래 줄에서 한 줄을 받는 중 (질문, 문서 안에서 찾기)
	modeConfirm // 지울지 묻는 중
)

type model struct {
	whole bool // 표 카드에서 표 전체를 보이고 고른 행을 칠한다
	local bool // 내 컴퓨터 페이지다(브라우저 화면은 이 컴퓨터 안에서만 뜨고, 사내 자료 카드가 있을 수 있다)
	src   Source
	name  string // "177번 이름"
	cards map[string]*card
	order []string // 서버가 준 카드 순서
	links []link
	rows  []row
	sel   int
	top   int // 목록에서 맨 위에 보이는 줄

	meta    map[string]map[string]any // "t:표번호", "d:문서번호" 로 받아 둔 내용
	loading map[string]bool
	found   map[string]map[string]any // 문서 번호별 "문서 안에서 찾기" 결과

	mode       int
	detail     bool // 오른쪽(내용)을 움직이는 중
	dtop       int  // 내용에서 맨 위에 보이는 줄
	input      []rune
	inputKind  string // "ask" 또는 "find"
	query      []rune
	querySeq   int
	hits       []hit
	hsel       int
	searching  bool
	status     string
	busy       int
	loaded     bool
	ask        string
	done       bool
	open       bool // 브라우저로 열어 달라는 요청
	jump       bool // 찾기 결과의 표에서 낱말에 맞은 행으로 한 번 옮겨 달라는 요청
	dirty      bool
	color      bool
	lastDetail []string // 방금 그린 내용의 줄 수를 알기 위해 둔다

	// run 은 오래 걸리는 일을 화면 밖에서 돌리고, 끝나면 돌려받은 함수를 화면 쪽에서 실행한다.
	run func(job func() func())
	// later 는 잠깐 뒤에 f 를 화면 쪽에서 실행한다(검색어 입력이 멈추기를 기다릴 때).
	later func(d time.Duration, f func())
}

func newModel(src Source, color bool) *model {
	m := &model{src: src, color: color, cards: map[string]*card{}, meta: map[string]map[string]any{},
		loading: map[string]bool{}, found: map[string]map[string]any{}, dirty: true}
	// 따로 정해 주지 않으면 그 자리에서 바로 돌린다(시험에서 쓴다).
	m.run = func(job func() func()) { job()() }
	m.later = func(_ time.Duration, f func()) { f() }
	if m.src.Explain == nil {
		m.src.Explain = func(err error) string { return err.Error() }
	}
	return m
}

func ctx() (context.Context, context.CancelFunc) {
	return context.WithTimeout(context.Background(), 40*time.Second)
}

// ---- 읽어 오기 ----

func str(m map[string]any, k string) string {
	switch v := m[k].(type) {
	case string:
		return v
	case float64:
		return fmt.Sprint(int64(v))
	case nil:
		return ""
	default:
		return fmt.Sprint(v)
	}
}

func ints(v any) []int {
	xs, _ := v.([]any)
	out := make([]int, 0, len(xs))
	for _, x := range xs {
		if f, ok := x.(float64); ok {
			out = append(out, int(f))
		}
	}
	return out
}

func list(v any) []map[string]any {
	xs, _ := v.([]any)
	out := make([]map[string]any, 0, len(xs))
	for _, x := range xs {
		if m, ok := x.(map[string]any); ok {
			out = append(out, m)
		}
	}
	return out
}

// reload 는 페이지를 다시 읽는다. keep 은 다시 읽은 뒤에도 고르고 있을 카드다.
func (m *model) reload(keep string) {
	m.busy++
	m.dirty = true
	m.run(func() func() {
		c, cancel := ctx()
		defer cancel()
		data, err := m.src.Canvas(c)
		return func() {
			m.busy--
			m.dirty = true
			if err != nil {
				m.status = m.src.Explain(err)
				m.loaded = true
				return
			}
			m.apply(data, keep)
		}
	})
}

func (m *model) apply(data map[string]any, keep string) {
	m.loaded = true
	if cv, ok := data["canvas"].(map[string]any); ok {
		m.name = str(cv, "canvas_id") + "번 " + str(cv, "name")
		if str(cv, "where") == "내 컴퓨터" {
			m.local = true
			m.name = str(cv, "name") + " (내 컴퓨터)"
		}
	}
	m.cards, m.order, m.links = map[string]*card{}, nil, nil
	for _, c := range list(data["cards"]) {
		k := &card{id: str(c, "card_id"), kind: str(c, "kind"), tableID: str(c, "table_id"), docID: str(c, "doc_id"),
			panel: str(c, "panel"), text: str(c, "text"), by: str(c, "created_by"), rows: ints(c["rows"]), cols: ints(c["cols"]),
			path: str(c, "path")}
		if f, ok := c["from"].(float64); ok {
			k.from = int(f)
		}
		if f, ok := c["to"].(float64); ok {
			k.to = int(f)
		}
		k.x, _ = c["x"].(float64)
		k.y, _ = c["y"].(float64)
		srcs, _ := c["sources"].([]any)
		for _, s := range srcs {
			if id, ok := s.(string); ok {
				k.sources = append(k.sources, id)
			}
		}
		if k.id == "" {
			continue
		}
		m.cards[k.id] = k
		m.order = append(m.order, k.id)
	}
	for _, l := range list(data["links"]) {
		m.links = append(m.links, link{str(l, "link_id"), str(l, "source_card_id"), str(l, "target_card_id"), str(l, "memo")})
	}
	m.build()
	m.sel = m.firstCard()
	for i, r := range m.rows {
		if keep != "" && r.cardID == keep {
			m.sel = i
			break
		}
	}
	for _, id := range m.order {
		m.fetch(m.cards[id])
	}
}

// neighbors 는 카드에 선으로 이어진 카드들이다.
func (m *model) neighbors(id string) []string {
	var out []string
	seen := map[string]bool{}
	for _, l := range m.links {
		other := ""
		switch id {
		case l.a:
			other = l.b
		case l.b:
			other = l.a
		}
		if other != "" && m.cards[other] != nil && !seen[other] {
			seen[other] = true
			out = append(out, other)
		}
	}
	return out
}

// reach 는 메모에서 선을 따라 닿는 카드들이다. 웹 카드 구성처럼 메모 → 표 → 비교로 한 줄기로 이은 카드도 그 메모 아래에 묶는다.
// 다른 메모와 웹 AI 카드에서는 더 따라가지 않는다(그 카드 자체는 넣는다). 가까운 카드부터 놓는다.
func (m *model) reach(memo string) []string {
	seen := map[string]bool{memo: true}
	var out []string
	queue := []string{memo}
	for len(queue) > 0 {
		id := queue[0]
		queue = queue[1:]
		for _, n := range m.neighbors(id) {
			if seen[n] {
				continue
			}
			seen[n] = true
			out = append(out, n)
			if k := m.cards[n].kind; k != "memo" && k != "summary" && k != "analyst_view" {
				queue = append(queue, n)
			}
		}
	}
	return out
}

// build 는 왼쪽 목록을 만든다. 메모마다 그 메모에서 선을 따라 닿는 카드를 아래에 묶고, 어느 메모에도 이어지지 않은 카드는 끝에 모은다.
func (m *model) build() {
	m.rows = nil
	var memos []string
	for _, id := range m.order {
		if m.cards[id].kind == "memo" {
			memos = append(memos, id)
		}
	}
	sort.SliceStable(memos, func(i, j int) bool {
		a, b := m.cards[memos[i]], m.cards[memos[j]]
		if a.y != b.y {
			return a.y < b.y
		}
		return a.x < b.x
	})
	linked := map[string]bool{}
	for _, id := range memos {
		m.rows = append(m.rows, row{cardID: id})
		ns := m.reach(id)
		sort.SliceStable(ns, func(i, j int) bool {
			return m.cards[ns[i]].kind != "memo" && m.cards[ns[j]].kind == "memo"
		})
		for _, n := range ns {
			linked[n] = true
			m.rows = append(m.rows, row{cardID: n, indent: 1})
		}
	}
	var rest []string
	for _, id := range m.order {
		if m.cards[id].kind != "memo" && !linked[id] {
			rest = append(rest, id)
		}
	}
	if len(rest) > 0 {
		head := "메모에 이어지지 않은 카드"
		if len(memos) == 0 {
			head = "카드"
		}
		m.rows = append(m.rows, row{head: head})
		for _, id := range rest {
			m.rows = append(m.rows, row{cardID: id})
		}
	}
}

func (m *model) firstCard() int {
	for i, r := range m.rows {
		if r.head == "" {
			return i
		}
	}
	return 0
}

func (m *model) current() *card {
	if m.sel < 0 || m.sel >= len(m.rows) {
		return nil
	}
	return m.cards[m.rows[m.sel].cardID]
}

// fetch 는 카드의 제목과 내용을 받아 둔다. 한 번 받은 것은 다시 받지 않는다.
func (m *model) fetch(c *card) {
	switch c.kind {
	case "table":
		m.fetchTable(c.tableID)
	case "doc":
		m.fetchDoc(c.docID)
	case "file":
		m.get("f:"+c.path, "read_internal_file", map[string]any{"path": c.path, "max_chars": 100000})
	}
}

func (m *model) fetchTable(id string) {
	m.get("t:"+id, "get_filing_table", map[string]any{"tableId": id, "maxRows": 200})
}

func (m *model) fetchDoc(id string) {
	m.get("d:"+id, "get_document", map[string]any{"documentId": id})
}

func (m *model) get(key, tool string, args map[string]any) {
	if key == "t:" || key == "d:" || key == "f:" || m.meta[key] != nil || m.loading[key] {
		return
	}
	m.loading[key] = true
	m.run(func() func() {
		c, cancel := ctx()
		defer cancel()
		res, err := m.src.Tool(c, tool, args)
		return func() {
			delete(m.loading, key)
			if err != nil {
				res = map[string]any{"error": m.src.Explain(err)}
			}
			m.meta[key] = res
			m.dirty = true
		}
	})
}

// ---- 이름 ----

var kindName = map[string]string{"memo": "메모", "table": "표", "doc": "문서", "compare": "비교", "chart": "시각화", "dash": "지표", "file": "사내 자료", "summary": "웹 AI 정리", "analyst_view": "애널리스트 의견(모델)"}

func year(s string) string {
	if len(s) >= 4 {
		return s[:4]
	}
	return s
}

// when 은 기간의 끝 날짜를 짧게 적는다. 12월 말이면 연도만, 아니면 "2025.6" 처럼 달까지 적는다.
func when(p string) string {
	if len(p) < 7 {
		return p
	}
	if p[5:7] == "12" {
		return p[:4]
	}
	return p[:4] + "." + strings.TrimLeft(p[5:7], "0")
}

func tableTitle(t map[string]any, id string) string {
	if t == nil || t["error"] != nil {
		return id
	}
	s := strings.TrimSpace(str(t, "company") + " " + str(t, "title"))
	var extra []string
	if n := str(t, "noteNo"); n != "" {
		extra = append(extra, "주석 "+n)
	}
	if b := str(t, "basis"); b != "" {
		extra = append(extra, b)
	}
	if p := str(t, "period"); p != "" {
		extra = append(extra, when(p))
	}
	if len(extra) > 0 {
		s += " (" + strings.Join(extra, ", ") + ")"
	}
	return s
}

func docTitle(d map[string]any, id string) string {
	if d == nil || d["error"] != nil {
		return id + "번 문서"
	}
	if str(d, "kind") == "ir" { // IR 자료는 제목에 회사 이름이 이미 있다
		return str(d, "title")
	}
	if str(d, "kind") == "news" {
		return strings.TrimSpace("뉴스 · " + str(d, "publisher") + " " + str(d, "title"))
	}
	return strings.TrimSpace(str(d, "company") + " " + str(d, "title"))
}

func (m *model) title(c *card) string {
	switch c.kind {
	case "memo", "summary", "analyst_view":
		for _, l := range strings.Split(c.text, "\n") {
			if l = strings.TrimSpace(l); l != "" {
				return l
			}
		}
		return "(빈 메모)"
	case "table":
		return tableTitle(m.meta["t:"+c.tableID], c.tableID)
	case "doc":
		return docTitle(m.meta["d:"+c.docID], c.docID)
	case "compare", "chart":
		return fmt.Sprintf("표 %d장을 묶은 카드", len(c.sources))
	case "dash":
		return c.panel
	case "file":
		return c.path + LineRange(c.from, c.to)
	}
	return c.kind
}

// LineRange 는 사내 자료 카드의 줄 범위를 " (12~40줄)" 모양으로 적는다. 범위가 없으면 빈 글이다.
func LineRange(from, to int) string {
	switch {
	case from > 0 && to > 0:
		return fmt.Sprintf(" (%d~%d줄)", from, to)
	case from > 0:
		return fmt.Sprintf(" (%d줄부터)", from)
	case to > 0:
		return fmt.Sprintf(" (%d줄까지)", to)
	}
	return ""
}

func (m *model) label(c *card) string {
	k := kindName[c.kind]
	switch c.kind { // 목록의 종류 칸(6칸)에 다 들어가지 않는 이름은 줄인다
	case "file":
		k = "사내"
	case "summary":
		k = "AI정리"
	case "analyst_view":
		k = "AI의견"
	}
	if k == "" {
		k = c.kind
	}
	return fit(k, 6) + " " + m.title(c)
}

// ---- 조작 ----

func (m *model) move(d int) {
	if len(m.rows) == 0 {
		return
	}
	i := m.sel
	for {
		i += d
		if i < 0 || i >= len(m.rows) {
			return
		}
		if m.rows[i].head == "" {
			break
		}
	}
	m.sel, m.dtop = i, 0
	if c := m.current(); c != nil {
		m.fetch(c)
	}
}

func (m *model) moveHit(d int) {
	if n := m.hsel + d; n >= 0 && n < len(m.hits) {
		m.hsel, m.dtop, m.jump = n, 0, true
		m.preview()
	}
}

// preview 는 고른 검색 결과의 내용을 받아 둔다.
func (m *model) preview() {
	if m.hsel >= len(m.hits) {
		return
	}
	if h := m.hits[m.hsel]; h.table {
		m.fetchTable(h.id)
	} else {
		m.fetchDoc(h.id)
	}
}

func (m *model) setQuery(q []rune) {
	m.query = q
	m.querySeq++
	seq := m.querySeq
	text := strings.TrimSpace(string(q))
	if text == "" {
		m.hits, m.hsel, m.searching = nil, 0, false
		return
	}
	m.searching = true
	m.later(300*time.Millisecond, func() {
		if seq != m.querySeq {
			return
		}
		m.run(func() func() {
			c, cancel := ctx()
			defer cancel()
			type res struct {
				v   map[string]any
				err error
			}
			docs := make(chan res, 1)
			go func() {
				v, err := m.src.Tool(c, "list_documents", map[string]any{"q": text, "limit": 12})
				docs <- res{v, err}
			}()
			tables, terr := m.src.Tool(c, "search_filing_tables", map[string]any{"q": text, "limit": 12})
			d := <-docs
			return func() {
				if seq != m.querySeq {
					return
				}
				m.searching, m.dirty = false, true
				m.hits, m.hsel, m.dtop, m.jump = nil, 0, 0, true
				for _, t := range list(tables["tables"]) {
					// 결과는 같은 제목이 여럿이라, 서로 다른 부분(회사, 기간, 연결·별도)을 앞에 둔다.
					label := strings.Join(strings.Fields(str(t, "company")+" "+when(str(t, "period"))+" "+str(t, "basis")), " ") + " · " + str(t, "title")
					h := hit{table: true, id: str(t, "tableId"), label: label}
					for _, x := range list(t["hits"]) {
						if r, ok := x["r"].(float64); ok {
							h.rows = append(h.rows, int(r))
						}
					}
					m.hits = append(m.hits, h)
				}
				for _, x := range list(d.v["documents"]) {
					label := docTitle(x, str(x, "documentId"))
					if dt := str(x, "date"); dt != "" {
						label += " (" + dt + ")"
					}
					m.hits = append(m.hits, hit{id: str(x, "documentId"), label: label})
				}
				switch {
				case terr != nil && d.err != nil:
					m.status = m.src.Explain(terr)
				case len(m.hits) == 0:
					m.status = "맞는 표나 문서가 없습니다. 다른 낱말로 찾아 보세요."
				default:
					m.status = ""
					m.preview()
				}
			}
		})
	})
}

// add 는 고른 검색 결과를 페이지에 올린다.
func (m *model) add() {
	if m.hsel >= len(m.hits) {
		return
	}
	h := m.hits[m.hsel]
	if !h.table {
		m.change("문서를 올렸습니다: "+h.label, "", func(c context.Context) error { return m.src.AddDoc(c, h.id) })
		return
	}
	t := m.meta["t:"+h.id]
	if t == nil || t["error"] != nil {
		m.status = "표를 아직 불러오는 중입니다. 잠시 뒤에 다시 눌러 주세요."
		return
	}
	// 열은 모두 담고, 행은 검색어에 맞은 행을 담는다. 맞은 행을 모르면 앞에서부터 담는다.
	var cols []int
	names, _ := t["cols"].([]any)
	for i := range names {
		cols = append(cols, i)
	}
	if len(cols) == 0 {
		m.status = "이 표는 열을 알 수 없어 올리지 못했습니다."
		return
	}
	rows := h.rows
	if len(rows) == 0 {
		for _, r := range list(t["rows"]) {
			if n, ok := r["r"].(float64); ok && len(rows) < 12 {
				rows = append(rows, int(n))
			}
		}
	}
	m.change("표를 올렸습니다: "+h.label, "", func(c context.Context) error { return m.src.AddTable(c, h.id, rows, cols) })
}

// change 는 페이지를 바꾸는 일을 하고, 끝나면 다시 읽는다.
func (m *model) change(okText, keep string, do func(context.Context) error) {
	m.busy++
	m.dirty = true
	m.run(func() func() {
		c, cancel := ctx()
		defer cancel()
		err := do(c)
		return func() {
			m.busy--
			m.dirty = true
			if err != nil {
				m.status = m.src.Explain(err)
				return
			}
			m.reload(keep)
			m.status = okText
		}
	})
}

func (m *model) find(docID, words string) {
	m.busy++
	m.status = "문서 안에서 찾는 중입니다…"
	m.run(func() func() {
		c, cancel := ctx()
		defer cancel()
		res, err := m.src.Tool(c, "find_in_document", map[string]any{"documentId": docID, "q": words})
		return func() {
			m.busy--
			m.dirty = true
			if err != nil {
				m.status = m.src.Explain(err)
				return
			}
			m.found[docID] = res
			m.status, m.dtop = "", 0
		}
	})
}

// jamo 는 한글 입력 상태에서 누른 글쇠를 같은 자리의 영문 글쇠로 바꾼다. 명령 글쇠가 한글 상태에서도 듣게 한다.
var jamo = map[rune]rune{'ㅂ': 'q', 'ㅇ': 'd', 'ㅁ': 'a', 'ㄹ': 'f', 'ㄱ': 'r', 'ㅐ': 'o', 'ㅓ': 'j', 'ㅏ': 'k', 'ㅛ': 'y', 'ㅜ': 'n', 'ㅎ': 'g', 'ㅅ': 't'}

// Key 는 눌린 글쇠 하나다. 글자는 R 에, 그 밖의 글쇠는 Name 에 담는다.
type Key struct {
	Name string
	R    rune
}

func (m *model) key(k Key) {
	m.dirty = true
	if k.Name == "ctrl-c" {
		m.done = true
		return
	}
	switch m.mode {
	case modeConfirm:
		m.mode = modeList
		if r := k.R; r == 'y' || r == 'Y' || jamo[r] == 'y' {
			if c := m.current(); c != nil {
				id, name := c.id, m.title(c)
				// 지운 뒤에는 바로 윗줄의 카드를 고른다.
				keep := ""
				for i := m.sel - 1; i >= 0 && keep == ""; i-- {
					keep = m.rows[i].cardID
				}
				m.change("지웠습니다: "+name, keep, func(c context.Context) error { return m.src.Remove(c, id) })
			}
			return
		}
		m.status = "지우지 않았습니다."
	case modeInput:
		m.keyInput(k)
	case modeSearch:
		m.keySearch(k)
	default:
		m.keyList(k)
	}
}

func edit(buf []rune, k Key) ([]rune, bool) {
	switch {
	case k.Name == "backspace":
		if len(buf) > 0 {
			return buf[:len(buf)-1], true
		}
		return buf, true
	case k.Name == "ctrl-u":
		return nil, true
	case k.Name == "" && k.R >= 0x20:
		return append(buf, k.R), true
	}
	return buf, false
}

func (m *model) keyInput(k Key) {
	switch k.Name {
	case "esc":
		m.mode, m.input = modeList, nil
		return
	case "enter":
		text := strings.TrimSpace(string(m.input))
		m.mode, m.input = modeList, nil
		c := m.current()
		if text == "" || c == nil {
			return
		}
		if m.inputKind == "find" {
			m.find(c.docID, text)
			return
		}
		m.ask = fmt.Sprintf("페이지의 %s 카드 「%s」(card_id %s)를 기준으로 답해 주세요."+askSep+"%s", kindName[c.kind], m.title(c), c.id, text)
		m.done = true
		return
	}
	m.input, _ = edit(m.input, k)
}

func (m *model) keySearch(k Key) {
	if m.detail {
		switch k.Name {
		case "up":
			m.dtop--
		case "down":
			m.dtop++
		case "pgup":
			m.dtop -= 10
		case "pgdn":
			m.dtop += 10
		case "esc", "tab", "left":
			m.detail = false
		case "enter":
			m.add()
		}
		return
	}
	switch k.Name {
	case "esc":
		m.mode, m.status = modeList, ""
		m.dtop = 0
	case "up":
		m.moveHit(-1)
	case "down":
		m.moveHit(1)
	case "tab", "right":
		m.detail = len(m.hits) > 0
	case "enter":
		m.add()
	default:
		if q, ok := edit(m.query, k); ok {
			m.setQuery(q)
		}
	}
}

func (m *model) keyList(k Key) {
	r := k.R
	if j, ok := jamo[r]; ok {
		r = j
	}
	if m.detail {
		switch {
		case k.Name == "up" || r == 'k':
			m.dtop--
			return
		case k.Name == "down" || r == 'j':
			m.dtop++
			return
		case k.Name == "pgup":
			m.dtop -= 10
			return
		case k.Name == "pgdn" || r == ' ':
			m.dtop += 10
			return
		case k.Name == "esc" || k.Name == "left" || k.Name == "tab":
			m.detail = false
			return
		}
	}
	switch {
	case k.Name == "up" || r == 'k':
		m.move(-1)
	case k.Name == "down" || r == 'j':
		m.move(1)
	case k.Name == "pgup":
		for i := 0; i < 10; i++ {
			m.move(-1)
		}
	case k.Name == "pgdn":
		for i := 0; i < 10; i++ {
			m.move(1)
		}
	case k.Name == "home" || r == 'g':
		m.sel, m.dtop = m.firstCard(), 0
	case k.Name == "end" || k.R == 'G':
		for i := len(m.rows) - 1; i >= 0; i-- {
			if m.rows[i].head == "" {
				m.sel, m.dtop = i, 0
				m.fetch(m.cards[m.rows[i].cardID])
				break
			}
		}
	case k.Name == "enter" || k.Name == "right" || k.Name == "tab":
		m.detail = m.current() != nil
	case k.Name == "esc" || r == 'q':
		m.done = true
	case r == '/':
		m.mode, m.detail, m.dtop, m.status = modeSearch, false, 0, ""
		if len(m.hits) > 0 {
			m.preview()
		}
	case r == 'r':
		keep := ""
		if c := m.current(); c != nil {
			keep = c.id
		}
		m.meta, m.found = map[string]map[string]any{}, map[string]map[string]any{}
		m.reload(keep)
		m.status = "다시 읽었습니다."
	case r == 't':
		if c := m.current(); c != nil && c.kind == "table" {
			m.whole, m.dtop = !m.whole, 0
		} else {
			m.status = "표 카드를 고른 뒤에 누르면 표 전체에서 고른 행이 어디에 있는지 봅니다."
		}
	case r == 'o':
		m.open = true
	case r == 'd':
		if c := m.current(); c != nil {
			m.mode = modeConfirm
		}
	case r == 'a':
		if m.current() != nil {
			m.mode, m.inputKind, m.input = modeInput, "ask", nil
		}
	case r == 'f':
		if c := m.current(); c != nil && c.kind == "doc" {
			m.mode, m.inputKind, m.input = modeInput, "find", nil
		} else {
			m.status = "문서 카드를 고른 뒤에 누르면 그 문서 안에서 낱말을 찾습니다."
		}
	}
}

// askSep 는 카드를 골라 물을 때 안내 문장과 사용자가 친 글을 가르는 자리다. 사용자의 글은 한 줄이다.
const askSep = "\n질문: "

// Question 은 페이지 화면이 돌려준 물음에서 사용자가 직접 친 글만 꺼낸다.
// 페이지 화면에서 온 물음이 아니면 받은 글을 그대로 돌려준다.
func Question(ask string) string {
	if strings.HasPrefix(ask, "페이지의 ") {
		if i := strings.LastIndex(ask, askSep); i >= 0 {
			return strings.TrimSpace(ask[i+len(askSep):])
		}
	}
	return ask
}
