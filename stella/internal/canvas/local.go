package canvas

// 내 컴퓨터 페이지: 서버로 보내지 않고 사용자 컴퓨터의 파일 하나로 두는 페이지다.
// 번호는 L 과 16진수 8자리(예: L7f3a9c12)라서 서버 페이지 번호(숫자)와 겹치지 않는다.
// 모양은 서버의 페이지 응답(detail)과 같게 두어, 읽기와 화면과 보고서가 같은 길을 쓴다.
// 공시 표와 문서 카드는 번호만 담고 내용은 볼 때마다 telescope 에서 읽는다.
// 사내 자료 카드(kind file)는 사내 자료 폴더 안의 파일 경로와 줄 범위만 담는다.

import (
	"crypto/rand"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
	"time"

	"stella/internal/local"
)

// readInternal 은 사내 자료 폴더 안의 파일을 읽는다. 시험에서 바꿔 끼운다.
var readInternal = local.ReadText

// Local 은 내 컴퓨터 페이지를 둘 곳이다. Dir 이 비면 내 컴퓨터 페이지를 쓰지 않는다.
type Local struct {
	Dir         string // 페이지 파일을 두는 폴더(설정 폴더 아래 pages)
	InternalDir string // 사내 자료 폴더. 사내 자료 카드의 경로를 확인할 때 쓴다
	User        string // 로그인한 사용자 이름. 질문 메모의 만든 사람으로 적는다
	// CalcInternal 은 계산 카드의 사내 자료 값(internal)을 읽는다(파일 path 의 line 번째 줄). 비우면 InternalDir 에서 읽는다.
	CalcInternal func(path string, line int) (string, error)
}

var localRe = regexp.MustCompile(`^L[0-9a-f]{8}$`)

// IsLocal 은 내 컴퓨터 페이지의 번호인지 본다.
func IsLocal(id string) bool { return localRe.MatchString(id) }

// Where 는 페이지가 있는 곳을 사람이 읽는 말로 돌려준다.
func Where(id string) string {
	if IsLocal(id) {
		return "내 컴퓨터"
	}
	return "telescope"
}

const errNoLocal = "내 컴퓨터 페이지를 둘 폴더를 정하지 못했습니다"

func newLocalID() (string, error) {
	var b [4]byte
	if _, err := rand.Read(b[:]); err != nil {
		return "", err
	}
	return fmt.Sprintf("L%x", b[:]), nil
}

func (l Local) path(id string) string { return filepath.Join(l.Dir, id+".json") }

// load 는 내 컴퓨터 페이지 하나를 읽는다.
func (l Local) load(id string) (*detail, error) {
	if l.Dir == "" {
		return nil, errors.New(errNoLocal)
	}
	b, err := os.ReadFile(l.path(id))
	if os.IsNotExist(err) {
		return nil, fmt.Errorf("내 컴퓨터 페이지 %s 을(를) 찾지 못했습니다. list_canvases 로 번호를 확인해 주세요", id)
	}
	if err != nil {
		return nil, fmt.Errorf("내 컴퓨터 페이지 %s 을(를) 읽지 못했습니다: %v", id, err)
	}
	d := &detail{}
	if err := json.Unmarshal(b, d); err != nil {
		return nil, fmt.Errorf("내 컴퓨터 페이지 %s 의 파일이 깨졌습니다: %v", id, err)
	}
	if d.Cards == nil {
		d.Cards = []map[string]any{}
	}
	if d.Links == nil {
		d.Links = []link{}
	}
	d.Meta.ID = flexID(id)
	d.Meta.MyRole = "owner"
	d.Meta.CardCount = int64(len(d.Cards))
	return d, nil
}

// save 는 임시 파일에 쓴 뒤 바꿔 끼운다. 다른 사람은 읽지 못하게 둔다.
func (l Local) save(d *detail) error {
	if l.Dir == "" {
		return errors.New(errNoLocal)
	}
	if err := os.MkdirAll(l.Dir, 0o700); err != nil {
		return fmt.Errorf("내 컴퓨터 페이지 폴더를 만들지 못했습니다: %v", err)
	}
	d.Meta.UpdatedAt = time.Now().Format("2006-01-02T15:04:05")
	d.Meta.CardCount = int64(len(d.Cards))
	warn := d.Warnings // 만들 때 한 번 알리는 말이라 파일에는 두지 않는다
	d.Warnings = nil
	b, err := json.MarshalIndent(d, "", " ")
	d.Warnings = warn
	if err != nil {
		return err
	}
	p := l.path(string(d.Meta.ID))
	tmp := p + ".tmp"
	if err := os.WriteFile(tmp, b, 0o600); err != nil {
		return fmt.Errorf("내 컴퓨터 페이지를 저장하지 못했습니다: %v", err)
	}
	return os.Rename(tmp, p)
}

// lock 은 같은 페이지를 두 곳(대화 화면의 에이전트와 페이지 화면)에서 동시에 고치지 않게 잠근다.
// 표준 라이브러리만 쓰려고 잠금 파일을 만든다. 잠금 파일에는 임의의 표를 적어, 풀 때 내 잠금일 때만 지운다.
// 30초 넘게 남은 잠금은 주인이 죽은 것으로 보고, 다른 이름으로 옮긴 뒤 지운다(옮기기는 한 곳만 성공한다).
func (l Local) lock(id string) (func(), error) {
	if err := os.MkdirAll(l.Dir, 0o700); err != nil {
		return nil, err
	}
	p := filepath.Join(l.Dir, id+".lock")
	tok, err := newUUID()
	if err != nil {
		return nil, err
	}
	for i := 0; i < 100; i++ {
		f, err := os.OpenFile(p, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0o600)
		if err == nil {
			_, werr := f.WriteString(tok)
			f.Close()
			if werr != nil {
				_ = os.Remove(p)
				return nil, werr
			}
			return func() {
				if b, err := os.ReadFile(p); err == nil && string(b) == tok {
					_ = os.Remove(p)
				}
			}, nil
		}
		if st, e := os.Stat(p); e == nil && time.Since(st.ModTime()) > 30*time.Second {
			stale := p + ".stale." + tok
			if os.Rename(p, stale) == nil {
				_ = os.Remove(stale)
			}
			continue
		}
		time.Sleep(30 * time.Millisecond)
	}
	return nil, errors.New("다른 곳에서 이 페이지를 고치는 중입니다. 잠시 뒤에 다시 시도해 주세요")
}

// create 는 빈 내 컴퓨터 페이지를 만든다. from 이 있으면 그 페이지의 카드와 연결을 한 번 복사해 온다.
func (l Local) create(name, quarter string, from *detail) (*detail, error) {
	if l.Dir == "" {
		return nil, errors.New(errNoLocal)
	}
	id, err := newLocalID()
	if err != nil {
		return nil, err
	}
	if strings.TrimSpace(name) == "" {
		name = "제목 없는 페이지"
	}
	d := &detail{Meta: summary{ID: flexID(id), Name: name, Quarter: quarter, MyRole: "owner"},
		Cards: []map[string]any{}, Links: []link{}}
	if from != nil {
		if d.Meta.Quarter == "" {
			d.Meta.Quarter = from.Meta.Quarter
		}
		skipped := map[string]bool{}
		for _, c := range from.Cards {
			if IsStamp(str(c, "kind")) {
				// 도장은 telescope 웹 화면의 반응 표시라 내 컴퓨터 페이지에는 가져오지 않는다
				skipped[strings.ToLower(str(c, "id"))] = true
				continue
			}
			if e, ok := c["edits"].(map[string]any); (ok && len(e) > 0) || c["sort"] != nil {
				d.Warnings = append(d.Warnings, "표 카드의 고친 값과 정렬은 복사하지 않았습니다: "+str(c, "tableId"))
			}
			n := map[string]any{}
			for _, k := range []string{"id", "kind", "x", "y", "tableId", "rows", "cols", "vcol", "docId", "panel",
				"text", "memo", "sources", "path", "from", "to", "summaryRunId", "analystViewRunId", "title", "spec", "docTable", "unit", "where", "quotes", "marks"} {
				if v, ok := c[k]; ok && v != nil {
					n[k] = v
				}
			}
			if who := personOf(c["createdBy"]); who != "" {
				n["createdBy"] = map[string]any{"name": who} // 이름만 가져온다(서버의 사용자 번호는 두지 않는다)
			}
			d.Cards = append(d.Cards, n)
		}
		if len(skipped) > 0 {
			d.Warnings = append(d.Warnings, fmt.Sprintf("도장 %d개는 telescope 웹 화면의 반응 표시라 복사하지 않았습니다.", len(skipped)))
		}
		for _, x := range from.Links {
			if skipped[strings.ToLower(x.Source)] || skipped[strings.ToLower(x.Target)] {
				continue
			}
			d.Links = append(d.Links, link{ID: x.ID, Source: x.Source, Target: x.Target, Memo: x.Memo})
		}
	}
	return d, l.save(d)
}

// list 는 내 컴퓨터 페이지 목록을 최근에 고친 순서로 돌려준다.
func (l Local) list() []summary {
	if l.Dir == "" {
		return nil
	}
	ents, err := os.ReadDir(l.Dir)
	if err != nil {
		return nil
	}
	var out []summary
	for _, e := range ents {
		id, ok := strings.CutSuffix(e.Name(), ".json")
		if !ok || !IsLocal(id) {
			continue
		}
		if d, err := l.load(id); err == nil {
			out = append(out, d.Meta)
		}
	}
	sort.SliceStable(out, func(i, j int) bool { return out[i].UpdatedAt > out[j].UpdatedAt })
	return out
}

// send 는 이벤트 묶음을 내 컴퓨터 페이지에 반영한다. 하나라도 못 하는 것이 있으면 아무것도 바꾸지 않는다.
func (l Local) send(id string, events []event) (*eventsResponse, error) {
	unlock, err := l.lock(id)
	if err != nil {
		return nil, err
	}
	defer unlock()
	d, err := l.load(id)
	if err != nil {
		return nil, err
	}
	changed := false
	for i, e := range events {
		ok, err := applyLocal(d, e)
		if err != nil {
			return nil, fmt.Errorf("%d번째 조작: %v", i+1, err)
		}
		changed = changed || ok
	}
	out := &eventsResponse{LastSeq: d.LastSeq}
	if !changed {
		return out, nil
	}
	d.LastSeq++
	if err := l.save(d); err != nil {
		return nil, err
	}
	layer := "local"
	out.LastSeq, out.FirstChangedLayer = d.LastSeq, &layer
	return out, nil
}

func findCard(d *detail, id string) map[string]any {
	for _, c := range d.Cards {
		if strings.EqualFold(str(c, "id"), id) {
			return c
		}
	}
	return nil
}

// ints 는 JSON 에서 읽었거나(float64 목록) 코드에서 만든(int 목록) 번호 목록을 정수 목록으로 바꾼다.
func ints(v any) []int {
	switch xs := v.(type) {
	case []int:
		return append([]int{}, xs...)
	case []any:
		out := make([]int, 0, len(xs))
		for _, x := range xs {
			if f, ok := toFloat(x); ok {
				out = append(out, int(f))
			}
		}
		return out
	}
	return nil
}

func strs(v any) []string {
	switch xs := v.(type) {
	case []string:
		return append([]string{}, xs...)
	case []any:
		out := make([]string, 0, len(xs))
		for _, x := range xs {
			if s, ok := x.(string); ok {
				out = append(out, s)
			}
		}
		return out
	}
	return nil
}

// applyLocal 은 이벤트 하나를 페이지에 반영한다. 바뀐 것이 있으면 true 다.
// 서버와 같이, 이미 지워진 대상을 가리키는 이벤트는 오류 없이 넘긴다.
func applyLocal(d *detail, e event) (bool, error) {
	t, _ := e["type"].(string)
	cid := str(e, "cardId")
	lid := str(e, "linkId")
	x, _ := toFloat(e["x"])
	y, _ := toFloat(e["y"])
	add := func(c map[string]any) (bool, error) {
		if cid == "" {
			return false, errors.New("cardId 가 없습니다")
		}
		if findCard(d, cid) != nil || findLink(d, cid) {
			return false, fmt.Errorf("이미 있는 ID 입니다: %s", cid)
		}
		c["id"], c["x"], c["y"] = cid, x, y
		d.Cards = append(d.Cards, c)
		return true, nil
	}
	switch t {
	case "add_card":
		cols := sortedSet(ints(e["cols"]))
		c := map[string]any{"kind": "table", "tableId": str(e, "tableId"), "rows": sortedSet(ints(e["rows"])), "cols": cols}
		if IsDocTable(str(e, "tableId")) {
			c["docTable"] = true // 원문 표 카드. 표는 get_document_table 로 읽고, rows 는 원문 표의 행 번호 r(표 전체에서의 순번)이다
		} else if len(cols) > 0 {
			c["vcol"] = slicesMin(cols)
		}
		return add(c)
	case "add_doc":
		c := map[string]any{"kind": "doc", "docId": str(e, "docId")}
		if u := str(e, "unit"); u != "" { // 근거 대목: 단위와 그 단위의 원문 구절(올릴 때 확인했다)
			c["unit"] = u
			if w := str(e, "where"); w != "" {
				c["where"] = w
			}
			if qs := strs(e["quotes"]); len(qs) > 0 {
				c["quotes"] = qs
			}
		}
		return add(c)
	case "add_dash":
		return add(map[string]any{"kind": "dash", "panel": str(e, "panel")})
	case "add_memo":
		c := map[string]any{"kind": "memo", "text": str(e, "text")}
		if n := personOf(e["createdBy"]); n != "" {
			c["createdBy"] = map[string]any{"name": n}
		}
		return add(c)
	case "add_file":
		c := map[string]any{"kind": "file", "path": str(e, "path")}
		for _, k := range []string{"from", "to"} {
			if f, ok := toFloat(e[k]); ok && f > 0 {
				c[k] = int(f)
			}
		}
		return add(c)
	case "add_calc":
		c, err := localCalc(e)
		if err != nil {
			return false, fmt.Errorf("계산 카드: %v", err)
		}
		return add(c)
	case "create_compare":
		var src []string
		for _, s := range strs(e["sources"]) {
			if c := findCard(d, s); c != nil && str(c, "kind") == "table" && !IsDocTable(str(c, "tableId")) {
				src = append(src, str(c, "id"))
			}
		}
		kind := "compare"
		if str(e, "view") == "chart" {
			kind = "chart"
		}
		return add(map[string]any{"kind": kind, "sources": src})
	case "move_card":
		c := findCard(d, cid)
		if c == nil {
			return false, nil
		}
		c["x"], c["y"] = x, y
		return true, nil
	case "remove_card":
		if findCard(d, cid) == nil {
			return false, nil
		}
		removeCard(d, cid)
		return true, nil
	case "clear_cards":
		changed := len(d.Cards) > 0 || len(d.Links) > 0
		d.Cards, d.Links = []map[string]any{}, []link{}
		return changed, nil
	case "edit_memo":
		c := findCard(d, cid)
		if c == nil {
			return false, nil
		}
		if str(c, "kind") != "memo" {
			return false, errors.New("edit_memo 는 메모 카드에만 쓸 수 있습니다. 다른 카드의 메모는 set_card_memo 로 고칩니다")
		}
		c["text"] = str(e, "text")
		return true, nil
	case "set_card_memo":
		c := findCard(d, cid)
		if c == nil {
			return false, nil
		}
		if str(c, "kind") == "memo" {
			return false, errors.New("메모 카드의 글은 edit_memo 로 고칩니다")
		}
		if strings.TrimSpace(str(e, "text")) == "" {
			delete(c, "memo")
		} else {
			c["memo"] = str(e, "text")
		}
		return true, nil
	case "select_period":
		c := findCard(d, cid)
		if c == nil {
			return false, nil
		}
		if str(c, "kind") != "table" {
			return false, errors.New("select_period 는 공시 표 카드에만 쓸 수 있습니다")
		}
		f, ok := toFloat(e["c"])
		if !ok {
			return false, errors.New("select_period 에 c 가 없습니다")
		}
		c["vcol"] = int(f)
		return true, nil
	case "add_rows":
		c := findCard(d, cid)
		if c == nil {
			return false, nil
		}
		if str(c, "kind") != "table" {
			return false, errors.New("add_rows 는 공시 표 카드에만 쓸 수 있습니다")
		}
		c["rows"] = sortedSet(append(ints(c["rows"]), ints(e["rows"])...))
		return true, nil
	case "remove_row":
		c := findCard(d, cid)
		f, ok := toFloat(e["r"])
		if c == nil || !ok {
			return false, nil
		}
		if str(c, "kind") != "table" {
			return false, errors.New("remove_row 는 공시 표 카드에만 쓸 수 있습니다")
		}
		rows := []int{}
		for _, r := range ints(c["rows"]) {
			if r != int(f) {
				rows = append(rows, r)
			}
		}
		c["rows"] = rows
		return true, nil
	case "add_link":
		src, dst := str(e, "source"), str(e, "target")
		if lid == "" || strings.EqualFold(src, dst) {
			return false, errors.New("연결에는 linkId 와 서로 다른 두 카드가 있어야 합니다")
		}
		if findLink(d, lid) || findCard(d, lid) != nil {
			return false, fmt.Errorf("이미 있는 ID 입니다: %s", lid)
		}
		if findCard(d, src) == nil || findCard(d, dst) == nil {
			return false, nil
		}
		d.Links = append(d.Links, link{ID: lid, Source: src, Target: dst})
		return true, nil
	case "set_link_memo":
		for i := range d.Links {
			if strings.EqualFold(d.Links[i].ID, lid) {
				text := str(e, "text")
				if strings.TrimSpace(text) == "" {
					d.Links[i].Memo = nil
				} else {
					d.Links[i].Memo = &text
				}
				return true, nil
			}
		}
		return false, nil
	case "remove_link":
		for i := range d.Links {
			if strings.EqualFold(d.Links[i].ID, lid) {
				d.Links = append(d.Links[:i], d.Links[i+1:]...)
				return true, nil
			}
		}
		return false, nil
	case "set_marks":
		return applyMarks(d, e)
	case "sort_card", "edit_cell", "revert_card", "confirm_mapping":
		return false, fmt.Errorf("내 컴퓨터 페이지에서는 %s 를 할 수 없습니다(표 정렬, 칸 값 고치기, 계정 대응 확정은 telescope 페이지에서만 됩니다)", t)
	}
	return false, fmt.Errorf("알 수 없는 조작입니다: %q", t)
}

// removeCard 는 카드와 그 카드에 닿은 연결을 지우고, 비교 카드의 원본 목록에서도 뺀다.
func removeCard(d *detail, cid string) {
	cards := d.Cards[:0]
	for _, c := range d.Cards {
		if !strings.EqualFold(str(c, "id"), cid) {
			cards = append(cards, c)
		}
	}
	d.Cards = cards
	links := d.Links[:0]
	for _, l := range d.Links {
		if !strings.EqualFold(l.Source, cid) && !strings.EqualFold(l.Target, cid) {
			links = append(links, l)
		}
	}
	d.Links = links
	for _, c := range d.Cards {
		if k := str(c, "kind"); k == "compare" || k == "chart" {
			var src []string
			for _, s := range strs(c["sources"]) {
				if !strings.EqualFold(s, cid) {
					src = append(src, s)
				}
			}
			c["sources"] = src
		}
	}
}

func findLink(d *detail, id string) bool {
	for _, l := range d.Links {
		if strings.EqualFold(l.ID, id) {
			return true
		}
	}
	return false
}

// sortedSet 은 번호 목록을 정렬하고 겹친 것을 뺀다. 서버도 행과 열을 이렇게 둔다.
func sortedSet(xs []int) []int {
	sort.Ints(xs)
	out := []int{}
	for i, x := range xs {
		if i == 0 || x != xs[i-1] {
			out = append(out, x)
		}
	}
	return out
}

func slicesMin(xs []int) int {
	m := xs[0]
	for _, x := range xs[1:] {
		m = min(m, x)
	}
	return m
}

// serverOnly 는 내 컴퓨터 페이지에 맞지 않는 도구(공유)를 막는다.
func serverOnly(id string) error {
	if IsLocal(id) {
		return errors.New("내 컴퓨터 페이지는 이 컴퓨터에만 있어 다른 사람과 함께 쓸 수 없습니다. 공유는 telescope 페이지에서만 됩니다")
	}
	return nil
}
