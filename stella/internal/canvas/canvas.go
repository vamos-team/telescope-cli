// Package canvas 는 telescope 페이지 서비스의 공개 API(/api/v1/canvases)를 부르는 도구 묶음이다.
// 실시간 구독은 쓰지 않고, 읽기(GET)와 이벤트 묶음 보내기(POST .../events)만 쓴다.
package canvas

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/url"
	"regexp"
	"strings"
	"sync"

	"stella/internal/api"
	"stella/internal/tool"
)

const (
	base         = "/api/v1/canvases"
	maxCards     = 200  // 한 번에 돌려주는 카드·연결 수
	maxText      = 500  // 메모 글 한 건의 최대 글자 수
	maxEvents    = 500  // 서버가 한 묶음에 받는 이벤트 수
	maxChanges   = 100  // 달라진 것 목록의 최대 줄 수
	maxMemoIn    = 4000 // 메모로 보낼 수 있는 글자 수(stella 쪽 제한)
	manyMoves    = 4    // 이만큼 넘게 자리만 바뀌면 canvas_changes 에서 한 줄로 줄인다
	maxArrange   = 300  // 한 번에 다시 놓을 수 있는 카드 수(화면은 이보다 많으면 나눠 보낸다)
	maxMovedList = 20   // 자리가 바뀐 카드를 한 줄로 줄일 때 이름을 보이는 수
)

// 서버 응답의 사람. 이름·부서는 없을 수 있다.
type userRef struct {
	ID   int64  `json:"id"`
	Name string `json:"name,omitempty"`
	Dept string `json:"dept,omitempty"`
}

// 페이지 목록 한 줄이자 열기 응답의 meta.
type summary struct {
	ID        flexID   `json:"id"` // 서버 페이지는 숫자, 내 컴퓨터 페이지는 L 로 시작하는 글
	Name      string   `json:"name"`
	Quarter   string   `json:"quarter"`
	Owner     *userRef `json:"owner"`
	MyRole    string   `json:"myRole"`
	UpdatedAt string   `json:"updatedAt"`
	UpdatedBy *userRef `json:"updatedBy"`
	CardCount int64    `json:"cardCount"`
}

type link struct {
	ID          string   `json:"id"`
	Source      string   `json:"source"`
	Target      string   `json:"target"`
	Memo        *string  `json:"memo"`
	MemoVersion int      `json:"memoVersion"`
	MemoBy      *userRef `json:"memoBy"`
}

// 페이지 열기 응답. 카드는 종류마다 필드가 달라 map 으로 받는다.
type detail struct {
	Meta     summary          `json:"meta"`
	Cards    []map[string]any `json:"cards"`
	Links    []link           `json:"links"`
	LastSeq  int64            `json:"lastSeq"`
	Warnings []string         `json:"warnings"`
}

type activity struct {
	Author    *userRef `json:"author"`
	Text      string   `json:"text"`
	CardID    *string  `json:"cardId"`
	CreatedAt string   `json:"createdAt"`
}

type svc struct {
	c     *api.Client
	local Local
	pages Pages

	mu    sync.Mutex
	seen  map[string]*snapshot // 마지막으로 읽은 상태(페이지 번호별)
	asked map[int]string       // 이번 실행에서 질문 메모에 붙인 질문의 차례 → 그 메모의 주제
}

// flexID 는 글이나 숫자로 온 페이지 번호를 받는다.
type flexID string

func (f *flexID) UnmarshalJSON(b []byte) error {
	s := strings.TrimSpace(string(b))
	if s == "null" {
		return nil
	}
	if strings.HasPrefix(s, `"`) {
		var v string
		if err := json.Unmarshal(b, &v); err != nil {
			return err
		}
		s = strings.TrimSpace(v)
	}
	*f = flexID(s)
	return nil
}

var (
	digits = regexp.MustCompile(`^[1-9][0-9]*$`)
	uuidRe = regexp.MustCompile(`^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$`)
)

// canvasID 는 입력의 번호, 없으면 작업 중인 페이지 번호를 돌려준다.
func (s *svc) canvasID(given flexID) (string, error) {
	id := strings.TrimSpace(string(given))
	if id == "" {
		id, _ = s.cur()
	}
	if id == "" {
		return "", errors.New(noWorking)
	}
	if !digits.MatchString(id) && !IsLocal(id) {
		return "", fmt.Errorf("페이지 번호는 숫자(telescope 페이지)이거나 L 로 시작하는 번호(내 컴퓨터 페이지)여야 합니다: %q", id)
	}
	return id, nil
}

func (s *svc) get(ctx context.Context, id string) (*detail, error) {
	if IsLocal(id) {
		return s.local.load(id)
	}
	d := &detail{}
	if err := s.c.Do(ctx, http.MethodGet, base+"/"+id, nil, nil, d); err != nil {
		return nil, explain(err)
	}
	return d, nil
}

// activities 는 활동 기록(최근 순)을 읽는다. 실패해도 다른 일을 막지 않도록 ok 만 false 로 돌려준다.
func (s *svc) activities(ctx context.Context, id string) (out []activity, ok bool) {
	if IsLocal(id) {
		return nil, true // 내 컴퓨터 페이지는 나만 고치므로 활동 기록이 없다
	}
	if err := s.c.Do(ctx, http.MethodGet, base+"/"+id+"/activities", nil, nil, &out); err != nil {
		return nil, false
	}
	return out, true
}

// explain 은 서버 실패를 한국어 한 줄로 바꾼다. 오류 코드는 남긴다.
func explain(err error) error {
	if err == nil || errors.Is(err, api.ErrNotLoggedIn) {
		return err
	}
	var e *api.Error
	if !errors.As(err, &e) {
		return err
	}
	msg := ""
	switch e.Code {
	case "K001":
		msg = "이 페이지를 볼 권한이 없습니다"
	case "K002":
		msg = "이 페이지를 고칠 권한이 없습니다(보기 권한만 있습니다)"
	case "K003":
		msg = "다른 곳에서 같은 글을 먼저 고쳤습니다. open_canvas 로 지금 글을 확인한 뒤 다시 시도해 주세요"
	case "K004":
		msg = "다른 사람이 단 메모는 고치거나 지울 수 없습니다"
	case "K005":
		msg = "다른 사람이 찍은 도장은 옮기거나 지울 수 없습니다"
	case "C001":
		msg = "보낸 값이 올바르지 않습니다"
		if e.Message != "" {
			msg += ": " + e.Message
		}
	case "C002":
		msg = "페이지나 대상을 찾을 수 없습니다"
	case "A002", "A003":
		msg = "로그인이 만료되었습니다. stella login 을 다시 실행해 주세요"
	case "A007", "A008", "A009":
		// 계정 상태 문제는 다시 해도 풀리지 않는다(#590 뒤로 모든 보호 API가 이 코드를 낸다).
		msg = "telescope 계정을 지금 쓸 수 없습니다: " + strings.TrimRight(e.Message, ".") + ". 다시 시도하지 말고 사용자에게 이 내용을 알려 주세요"
	}
	if msg == "" {
		switch {
		case e.Status == http.StatusTooManyRequests:
			msg = "요청이 너무 많습니다. 잠시 뒤에 다시 시도해 주세요"
		case e.Message != "":
			msg = e.Message
		default:
			msg = fmt.Sprintf("서버가 요청을 처리하지 못했습니다(HTTP %d)", e.Status)
		}
	}
	code := e.Code
	if code == "" {
		code = fmt.Sprintf("HTTP %d", e.Status)
	}
	return fmt.Errorf("%s (%s)", msg, code)
}

// cut 은 글을 n 글자로 줄이고 잘렸으면 알린다.
func cut(s string, n int) string {
	r := []rune(s)
	if len(r) <= n {
		return s
	}
	return string(r[:n]) + fmt.Sprintf("…(전체 %d자 가운데 앞 %d자만 보였습니다)", len(r), n)
}

func str(m map[string]any, k string) string {
	v, _ := m[k].(string)
	return v
}

func num(m map[string]any, k string) float64 {
	v, _ := m[k].(float64)
	return v
}

func person(u *userRef) string {
	if u == nil {
		return ""
	}
	if u.Name != "" {
		return u.Name
	}
	return fmt.Sprintf("사용자 %d", u.ID)
}

// personOf 는 카드 map 안의 사람 값(createdBy, memoBy)을 이름으로 바꾼다.
func personOf(v any) string {
	m, ok := v.(map[string]any)
	if !ok {
		return ""
	}
	if n := str(m, "name"); n != "" {
		return n
	}
	if id, ok := m["id"].(float64); ok {
		return fmt.Sprintf("사용자 %d", int64(id))
	}
	return ""
}

func summaryView(m summary) map[string]any {
	return map[string]any{
		"canvas_id": string(m.ID), "where": Where(string(m.ID)), "name": m.Name, "quarter": m.Quarter, "owner": person(m.Owner),
		"my_role": m.MyRole, "updated_at": m.UpdatedAt, "updated_by": person(m.UpdatedBy), "card_count": m.CardCount,
	}
}

// cardView 는 카드 하나를 에이전트가 읽기 쉬운 모양으로 줄인다.
func cardView(c map[string]any) map[string]any { return cardViewN(c, maxText) }

// cardViewN 은 메모 글을 n 자까지 담는다.
func cardViewN(c map[string]any, n int) map[string]any {
	v := map[string]any{"card_id": str(c, "id"), "kind": str(c, "kind"), "x": num(c, "x"), "y": num(c, "y")}
	for from, to := range map[string]string{"tableId": "table_id", "docId": "doc_id", "panel": "panel", "path": "path"} {
		if s := str(c, from); s != "" {
			v[to] = s
		}
	}
	for _, k := range []string{"rows", "cols", "sources"} {
		if xs, ok := c[k].([]any); ok {
			if len(xs) > 50 {
				v[k+"_count"] = len(xs)
				xs = xs[:50]
			}
			v[k] = xs
		}
	}
	for _, k := range []string{"from", "to"} { // 사내 자료 카드의 줄 범위. 다른 숫자처럼 float64 로 둔다(JSON 으로 읽은 모양과 같게)
		if f, ok := toFloat(c[k]); ok && f > 0 {
			v[k] = f
		}
	}
	if p, ok := c["vcol"]; ok && p != nil {
		v["period_col"] = p
	}
	if str(c, "kind") == "table" && IsDocTable(str(c, "tableId")) {
		v["table_source"] = "원문 표"
		v["note"] = "원문 표 카드입니다. get_document_table 로 읽고, rows 는 그 결과 행의 r(표 전체에서의 행 번호)입니다."
	}
	if str(c, "kind") == "doc" && str(c, "unit") != "" { // 근거 대목을 담은 문서 카드
		v["unit"] = str(c, "unit")
		if w := str(c, "where"); w != "" {
			v["where"] = w
		}
		if qs := strs(c["quotes"]); len(qs) > 0 {
			v["quotes"] = qs
		}
	}
	if str(c, "kind") == "calc" { // 계산 카드는 규격만 담는다. 값은 볼 때마다 calculate 와 같은 길로 다시 계산한다
		v["title"] = str(c, "title")
		if sp, ok := c["spec"].(map[string]any); ok {
			v["spec"] = sp
		}
	}
	if e, ok := c["edits"].(map[string]any); ok && len(e) > 0 {
		v["edited_cells"] = len(e)
	}
	if n := webAINote[str(c, "kind")]; n != "" {
		v["note"] = n
	}
	if IsStamp(str(c, "kind")) {
		v["stamp"] = str(c, "stamp")
		v["stamp_name"] = StampName(str(c, "stamp"))
		v["note"] = stampNote
	}
	if r := runOf(c); r > 0 && str(c, "kind") == "analyst_view" {
		v["run_id"] = r
	}
	if t := str(c, "text"); t != "" {
		v["text"] = cut(t, n)
	}
	if t := str(c, "memo"); t != "" {
		v["memo"] = cut(t, n)
		if by := personOf(c["memoBy"]); by != "" {
			v["memo_by"] = by
		}
	}
	if by := personOf(c["createdBy"]); by != "" {
		v["created_by"] = by
	}
	if ms := marksView(c); len(ms) > 0 {
		v["marks"] = ms
	}
	return v
}

func (s *svc) list(ctx context.Context, raw json.RawMessage) (any, error) {
	var in struct {
		Filter string `json:"filter"`
	}
	if err := decode(raw, &in); err != nil {
		return nil, err
	}
	if in.Filter == "" {
		in.Filter = "all"
	}
	if in.Filter != "all" && in.Filter != "mine" && in.Filter != "shared" {
		return nil, errors.New("filter 는 all, mine, shared 가운데 하나여야 합니다")
	}
	var xs []summary
	var notes []string
	out := map[string]any{}
	if err := s.c.Do(ctx, http.MethodGet, base, url.Values{"filter": {in.Filter}}, nil, &xs); err != nil {
		if s.local.Dir == "" {
			return nil, explain(err)
		}
		// 내 컴퓨터 페이지는 보여 주되, 서버 목록이 빠졌다는 것을 부르는 쪽이 알 수 있게 남긴다.
		// (목록에 없다고 작업 중인 telescope 페이지를 지우지 않게 하기 위해서다)
		out["server_error"] = explain(err).Error()
		notes = append(notes, "telescope 페이지 목록을 받지 못했습니다: "+explain(err).Error())
	}
	total := len(xs)
	if len(xs) > maxCards {
		notes = append(notes, fmt.Sprintf("telescope 페이지가 %d개라서 최근에 고친 %d개만 보였습니다.", len(xs), maxCards))
		xs = xs[:maxCards]
	}
	if in.Filter != "shared" {
		mine := s.local.list()
		total += len(mine)
		xs = append(mine, xs...)
	}
	out["total"] = total
	if len(notes) > 0 {
		out["note"] = strings.Join(notes, " ")
	}
	views := make([]map[string]any, 0, len(xs))
	for _, x := range xs {
		views = append(views, summaryView(x))
	}
	out["canvases"] = views
	if id, _ := s.cur(); id != "" {
		out["current_canvas_id"] = id
	}
	return out, nil
}

var quarterRe = regexp.MustCompile(`^\d{4}년 [1-4]분기$`)

func (s *svc) create(ctx context.Context, raw json.RawMessage) (any, error) {
	var in struct {
		Name      string  `json:"name"`
		Quarter   string  `json:"quarter"`
		EditorIDs []int64 `json:"editor_ids"`
		Where     string  `json:"where"`
		From      flexID  `json:"from_canvas_id"`
	}
	if err := decode(raw, &in); err != nil {
		return nil, err
	}
	if s.pages.Agent {
		// 작업 중인 페이지는 사용자만 바꾼다. 에이전트는 페이지가 없을 때만, 어디에 만들지 밝혀서 만든다
		if cur, name := s.cur(); cur != "" {
			return nil, fmt.Errorf("작업 중인 페이지 %s가 있어 새 페이지를 만들지 않았습니다. 새 페이지는 사용자가 /new 로 만듭니다. 새 페이지가 필요하면 사용자에게 /new 로 만들어 달라고 알려 주세요", Label(cur, name))
		}
		if w := strings.TrimSpace(in.Where); w != "telescope" && w != "local" {
			return nil, errors.New("where 에 telescope(서버 페이지) 또는 local(내 컴퓨터 페이지)을 넣어 주세요. 어디에 만들지 밝혀야 만듭니다")
		}
	}
	if s.pages.Agent && strings.TrimSpace(in.Where) == "telescope" {
		if err := s.confirm(ctx, "create_canvas", "새 telescope 페이지", raw); err != nil {
			return nil, err
		}
	}
	switch strings.TrimSpace(in.Where) {
	case "local":
		return s.createLocal(ctx, in.Name, in.Quarter, string(in.From))
	case "", "telescope":
	default:
		// 잘못 적은 값으로 서버에 만들지 않는다. 이름에 사내 자료가 들어 있을 수 있다.
		return nil, fmt.Errorf("where 는 telescope 또는 local 이어야 합니다: %q", in.Where)
	}
	if in.From != "" {
		return nil, errors.New("from_canvas_id 는 내 컴퓨터 페이지를 만들 때(where 가 local)만 씁니다")
	}
	if !quarterRe.MatchString(in.Quarter) {
		return nil, errors.New(`quarter 는 "2026년 1분기" 같은 모양이어야 합니다`)
	}
	if len([]rune(in.Name)) > 200 {
		return nil, errors.New("페이지 이름은 200자를 넘을 수 없습니다")
	}
	body := map[string]any{"name": in.Name, "quarter": in.Quarter}
	if len(in.EditorIDs) > 0 {
		body["editorIds"] = in.EditorIDs
	}
	var m summary
	if err := s.c.Do(ctx, http.MethodPost, base, nil, body, &m); err != nil {
		return nil, explain(err)
	}
	id := string(m.ID)
	out := summaryView(m)
	s.remember(&snapshot{CanvasID: id, Name: m.Name, ReadAt: now(), Cards: map[string]snapCard{}, Links: map[string]snapLink{}})
	if err := s.setCur(id, m.Name); err != nil {
		out["note"] = "페이지는 만들었지만 작업 중인 페이지로 저장하지 못했습니다: " + err.Error()
	} else {
		out["note"] = "새 페이지를 만들고 작업 중인 페이지로 정했습니다."
	}
	return out, nil
}

// createLocal 은 내 컴퓨터 페이지를 만든다. from 이 있으면 그 페이지의 카드와 연결을 한 번 복사해 온다.
func (s *svc) createLocal(ctx context.Context, name, quarter, from string) (any, error) {
	if quarter != "" && !quarterRe.MatchString(quarter) {
		return nil, errors.New(`quarter 는 "2026년 1분기" 같은 모양이어야 합니다`)
	}
	if len([]rune(name)) > 200 {
		return nil, errors.New("페이지 이름은 200자를 넘을 수 없습니다")
	}
	var src *detail
	if from != "" {
		if !digits.MatchString(from) && !IsLocal(from) {
			return nil, fmt.Errorf("from_canvas_id 가 페이지 번호가 아닙니다: %q", from)
		}
		d, err := s.get(ctx, from)
		if err != nil {
			return nil, err
		}
		src = d
		if strings.TrimSpace(name) == "" {
			name = d.Meta.Name + " (내 컴퓨터)"
		}
	}
	d, err := s.local.create(name, quarter, src)
	if err != nil {
		return nil, err
	}
	id := string(d.Meta.ID)
	out := summaryView(d.Meta)
	out["card_count"] = len(d.Cards)
	snap := snapshotOf(id, d)
	s.remember(snap)
	notes := []string{"내 컴퓨터 페이지를 만들고 작업 중인 페이지로 정했습니다. 이 페이지는 사용자 컴퓨터에만 저장되고 telescope 서버로 보내지 않습니다."}
	notes = append(notes, d.Warnings...)
	if src != nil {
		notes = append(notes, fmt.Sprintf("페이지 %s 에서 카드 %d장과 연결 %d개를 복사해 왔습니다. 원래 페이지는 그대로입니다.", from, len(d.Cards), len(d.Links)))
	}
	if err := s.setCur(id, d.Meta.Name); err != nil {
		notes = append(notes, "작업 중인 페이지로 저장하지 못했습니다: "+err.Error())
	}
	out["note"] = strings.Join(notes, " ")
	return out, nil
}

func (s *svc) open(ctx context.Context, raw json.RawMessage) (any, error) {
	var in struct {
		CanvasID flexID `json:"canvas_id"`
	}
	if err := decode(raw, &in); err != nil {
		return nil, err
	}
	id, err := s.canvasID(in.CanvasID)
	if err != nil {
		return nil, err
	}
	d, err := s.get(ctx, id)
	if err != nil {
		return nil, err
	}
	snap := snapshotOf(id, d)
	acts, actsOK := s.activities(ctx, id)
	snap.ActivityMark, snap.NoActivities = newestActivity(acts), !actsOK
	s.remember(snap)

	out := map[string]any{"canvas": summaryView(d.Meta), "last_seq": d.LastSeq, "card_count": len(d.Cards), "link_count": len(d.Links)}
	var notes []string
	cards := d.Cards
	if len(cards) > maxCards {
		notes = append(notes, fmt.Sprintf("카드가 %d장이라서 앞의 %d장만 보였습니다.", len(cards), maxCards))
		cards = cards[:maxCards]
	}
	cv := make([]map[string]any, 0, len(cards))
	for _, c := range cards {
		cv = append(cv, cardView(c))
	}
	out["cards"] = cv
	links := d.Links
	if len(links) > maxCards {
		notes = append(notes, fmt.Sprintf("연결이 %d개라서 앞의 %d개만 보였습니다.", len(links), maxCards))
		links = links[:maxCards]
	}
	lv := make([]map[string]any, 0, len(links))
	for _, l := range links {
		v := map[string]any{"link_id": l.ID, "source_card_id": l.Source, "target_card_id": l.Target}
		if l.Memo != nil && *l.Memo != "" {
			v["memo"] = cut(*l.Memo, maxText)
			if by := person(l.MemoBy); by != "" {
				v["memo_by"] = by
			}
		}
		lv = append(lv, v)
	}
	out["links"] = lv
	if len(d.Warnings) > 0 {
		out["warnings"] = d.Warnings
	}
	// 작업 중인 페이지는 사용자만 바꾼다. 정해진 페이지가 없을 때만 연 페이지로 정한다
	switch cur, name := s.cur(); {
	case cur == id:
		if _, saved := s.pages.Current(); saved != d.Meta.Name && d.Meta.Name != "" {
			_ = s.setCur(id, d.Meta.Name) // 이름을 모르거나 바뀌었으면 채운다(질문마다 붙는 알림이 이 이름을 쓴다)
		}
	case cur != "":
		notes = append(notes, fmt.Sprintf("이 페이지는 읽기만 했습니다. 작업 중인 페이지는 그대로 %s이고, 카드와 메모는 그 페이지에만 올립니다. 이 페이지에 올려야 하면 사용자에게 /page 로 작업 중인 페이지를 바꿔 달라고 알려 주세요.", Label(cur, name)))
		out["working_page"] = Label(cur, name)
	default:
		if err := s.setCur(id, d.Meta.Name); err != nil {
			notes = append(notes, "작업 중인 페이지로 저장하지 못했습니다: "+err.Error())
		} else {
			notes = append(notes, "작업 중인 페이지가 없어 이 페이지를 작업 중인 페이지로 정했습니다.")
			out["working_page"] = Label(id, d.Meta.Name)
		}
	}
	if len(notes) > 0 {
		out["note"] = strings.Join(notes, " ")
	}
	return out, nil
}

func decode(raw json.RawMessage, v any) error {
	if len(strings.TrimSpace(string(raw))) == 0 {
		return nil
	}
	if err := json.Unmarshal(raw, v); err != nil {
		return fmt.Errorf("입력을 읽지 못했습니다: %v", err)
	}
	return nil
}

const canvasIDDesc = "페이지 번호입니다. telescope 페이지는 숫자, 내 컴퓨터 페이지는 L 로 시작합니다(예: L7f3a9c12). 비우면 작업 중인 페이지를 씁니다. 카드와 메모를 올리고 고치는 도구는 작업 중인 페이지에만 씁니다."

// 메모 도구의 사내 자료 안내. 페이지가 어디에 있느냐에 따라 다르다.
const privacyNote = "telescope 페이지(번호가 숫자)의 글은 서버에 저장되고 함께 쓰는 사람 모두에게 보이므로 사내 자료의 내용을 적지 않습니다. " +
	"내 컴퓨터 페이지(번호가 L 로 시작)는 사용자 컴퓨터에만 저장되므로 사내 자료의 내용을 적어도 됩니다."

func withCanvas(props map[string]any) map[string]any {
	props["canvas_id"] = tool.Prop("string", canvasIDDesc)
	return props
}

func withPos(props map[string]any) map[string]any {
	props["x"] = tool.Prop("number", "카드를 둘 가로 좌표입니다. x 와 y 를 모두 비우면 다른 카드와 겹치지 않는 빈자리에 자동으로 놓습니다. 하나만 넣으면 쓰지 않고 자동으로 놓습니다.")
	props["y"] = tool.Prop("number", "카드를 둘 세로 좌표입니다. x 와 함께 넣습니다.")
	return withCanvas(props)
}

func arrayOf(kind, description string) map[string]any {
	p := tool.Prop("array", description)
	p["items"] = map[string]any{"type": kind}
	return p
}

// Tools 는 페이지 도구 묶음을 돌려준다. loc 은 내 컴퓨터 페이지를 둘 곳이고, p 는 작업 중인 페이지를 읽고 정하는 곳이다.
// p.Agent 가 참이면(에이전트에게 주는 묶음) 쓰는 도구를 작업 중인 페이지에만 쓰게 감싼다.
func Tools(c *api.Client, loc Local, p Pages) []tool.Tool {
	s := &svc{c: c, local: loc, pages: p, seen: map[string]*snapshot{}}
	out := []tool.Tool{
		{
			Name: "list_canvases",
			Description: "내가 볼 수 있는 페이지 목록을 보여 줍니다. 내 컴퓨터 페이지를 먼저, 그다음 telescope 페이지를 최근에 고친 순서로 보여 줍니다. " +
				"페이지마다 번호(canvas_id), 있는 곳(where: 내 컴퓨터 또는 telescope), 이름, 분기, 소유자, 내 권한(owner·edit·view), 카드 수를 돌려줍니다. " +
				"페이지 번호를 모를 때 먼저 부르고, 이어서 open_canvas 로 엽니다.",
			Schema: tool.Object(map[string]any{
				"filter": map[string]any{"type": "string", "enum": []string{"all", "mine", "shared"},
					"description": "all 은 전체(기본값), mine 은 내가 만든 것, shared 는 초대받은 것만 보여 줍니다."},
			}),
			Run: s.list,
		},
		{
			Name: "create_canvas",
			Description: "작업 중인 페이지가 없을 때만 새 페이지를 만들고 작업 중인 페이지로 정합니다. 작업 중인 페이지가 있으면 만들지 않습니다(새 페이지는 사용자가 /new 로 만듭니다). " +
				"where 에 어디에 만들지 꼭 넣습니다. telescope 면 서버에 만들고 만든 사람이 소유자가 됩니다. 이때 이름은 서버에 저장되므로 사내 자료의 내용을 적지 않습니다. " +
				"local 이면 사용자 컴퓨터에만 저장되는 내 컴퓨터 페이지를 만듭니다. " +
				"from_canvas_id 를 넣으면 그 페이지의 카드와 연결을 한 번 복사해 와서 시작합니다(원래 페이지는 바뀌지 않고, 이후 서로 맞춰지지 않습니다). " +
				"돌려주는 canvas_id 로 바로 카드 추가 도구(add_table_card, add_memo 등)를 부를 수 있습니다.",
			Schema: tool.Object(map[string]any{
				"name":       tool.Prop("string", "페이지 이름입니다(200자까지). 비우면 \"제목 없는 페이지\"가 됩니다."),
				"quarter":    tool.Prop("string", "페이지가 다루는 분기입니다. \"2026년 1분기\" 모양으로 적습니다. telescope 페이지에는 반드시 넣고, 내 컴퓨터 페이지에는 비워도 됩니다."),
				"editor_ids": arrayOf("integer", "편집 권한으로 바로 초대할 사용자의 숫자 ID 목록입니다(telescope 페이지만). 비우면 나만 씁니다."),
				"where": map[string]any{"type": "string", "enum": []string{"telescope", "local"},
					"description": "telescope 는 서버 페이지, local 은 내 컴퓨터 페이지입니다. 꼭 넣습니다."},
				"from_canvas_id": tool.Prop("string", "내 컴퓨터 페이지를 만들 때 카드와 연결을 복사해 올 페이지 번호입니다. 비우면 빈 페이지로 시작합니다."),
			}, "where"),
			Run: s.create,
		},
		{
			Name: "open_canvas",
			Description: "페이지 하나를 열어 카드, 연결, 메모를 읽습니다. 다른 페이지를 열어도 작업 중인 페이지는 바뀌지 않고(읽기만 합니다), 작업 중인 페이지가 없을 때만 연 페이지가 작업 중인 페이지가 됩니다. " +
				"카드마다 card_id, 종류(table 공시 표, doc 자료, dash 대시보드, memo 메모, compare 비교, chart 시각화, file 사내 자료, calc 계산(내 컴퓨터 페이지만, title 과 계산 규격 spec), summary 웹 AI 정리, analyst_view 애널리스트 의견(모델 기반 참고 의견), stamp 사용자가 찍은 반응 도장(stamp_name 이 도장 이름)), 좌표, 메모 글을 돌려주고, " +
				"summary 와 analyst_view 카드는 telescope 웹 화면의 AI 가 만든 카드(AI 정리, 예측 모델의 투자의견)입니다. 이 도구와는 따로 만든 것이라 근거로 인용하지 않고, 필요하면 그 카드가 이어진 근거 카드를 직접 읽어 확인합니다. " +
				"stamp 카드는 근거가 아니고 잇거나 메모를 달 수 없습니다. \"수정 필요\", \"검토 요청\" 같은 도장은 가까운 카드를 다시 살펴볼 신호로 읽습니다. " +
				"연결마다 link_id 와 양 끝 카드를 돌려줍니다. 긴 메모는 앞부분만 보여 줍니다. " +
				"다른 도구에 넣을 card_id 와 link_id 는 여기서 얻습니다. 이때 읽은 상태가 canvas_changes 의 비교 기준이 됩니다.",
			Schema: tool.Object(withCanvas(map[string]any{})),
			Run:    s.open,
		},
		{
			Name: "add_table_card",
			Description: "표를 페이지에 카드로 올립니다. 공시 표는 표 번호와, 그 표에서 보여 줄 행·열을 넣습니다. " +
				"번호에 \"#\"이 든 원문 표(공시 원문·IR 자료 안의 표, get_document_table 로 읽은 표)는 내 컴퓨터 페이지에만 올리고, rows 에 get_document_table 결과 행의 r(표 전체에서의 행 번호, 0 은 머리 행이라 1부터)을 넣습니다. 원문 표 카드는 모든 열을 원문 글자 그대로 보이고 고른 행을 칠하며, cols 는 쓰지 않습니다. telescope 페이지에는 원문 표를 올리지 않습니다. " +
				"새 카드의 card_id 와 놓인 좌표를 돌려줍니다. 이어서 link_cards 로 다른 카드와 잇거나 create_compare_card 로 공시 표끼리 비교할 수 있습니다.",
			Schema: tool.Object(withPos(map[string]any{
				"table_id":   tool.Prop("string", "표 번호입니다. 공시 표 검색 결과의 tableId, 또는 원문 표의 번호(get_document_table 의 tableId, \"#\" 포함)를 그대로 넣습니다."),
				"rows":       arrayOf("integer", "카드에 담을 행 번호 목록입니다(하나 이상). 공시 표는 get_filing_table 의 각 행에 있는 r 값, 원문 표는 get_document_table 의 각 행에 있는 r 값(1부터)을 넣습니다."),
				"cols":       arrayOf("integer", "공시 표에서 카드에 담을 열 번호 목록입니다(공시 표는 하나 이상). 표의 cols 배열에서 0부터 센 순번입니다. 원문 표는 비웁니다."),
				"period_col": tool.Prop("integer", "공시 표에서 처음에 골라 둘 기간 열 번호입니다. cols 에 넣은 번호 가운데 하나여야 합니다. 비우면 cols 가운데 가장 작은 번호가 됩니다."),
			}), "table_id", "rows"),
			Run: s.addTable,
		},
		{
			Name: "add_document_card",
			Description: "IR 자료, 공시 원문, 뉴스 같은 문서를 페이지에 카드로 올립니다. " +
				"내 컴퓨터 페이지에서는 unit 과 quotes 로 근거 대목을 함께 담을 수 있습니다. 구절마다 그 단위의 원문에 글자 그대로 있는지 확인하고, 화면은 자동 요약 대신 그 단위의 원문에서 구절 앞뒤를 칠해 보입니다(자동 요약은 아래에 따로 둡니다). " +
				"문서에서 읽은 사실과 숫자를 페이지에 올릴 때는 이렇게 근거 대목을 담습니다. 원문 안의 표는 칸이 \" | \"로 이어진 한 줄로 적혀 있어, 표의 숫자는 원문 표 카드(add_table_card)로 올리는 편이 읽기 쉽습니다. " +
				"telescope 페이지의 문서 카드는 문서 번호만 담으므로 unit 과 quotes 를 넣으면 거절합니다. " +
				"새 카드의 card_id 와 놓인 좌표를 돌려줍니다.",
			Schema: tool.Object(withPos(map[string]any{
				"doc_id": tool.Prop("string", "문서 번호입니다. 문서 검색 결과의 id 를 글자 그대로 넣습니다."),
				"unit":   tool.Prop("string", "근거 대목이 있는 단위 번호입니다(list_document_units 의 unitId, 예: p11, s24). 내 컴퓨터 페이지에서만 씁니다."),
				"quotes": arrayOf("string", "그 단위의 원문에 글자 그대로 있는 근거 구절입니다(5개까지, 구절마다 300자까지). get_document_unit 으로 읽은 글을 고치지 않고 넣습니다."),
			}), "doc_id"),
			Run: s.addDoc,
		},
		{
			Name: "add_dashboard_card",
			Description: "대시보드의 그림 한 칸을 페이지에 카드로 올립니다. 그림의 숫자는 telescope 가 계산합니다. " +
				"panel 은 v2:종류:회사:기간:기준:단위 모양입니다. 종류는 kpis(요약 지표), perf_combo(매출·영업이익과 영업이익률), margin_lines(영업이익률·순이익률), " +
				"growth_rev_op(매출·영업이익 성장률), stab_ratios(부채비율·유동비율), bs_le(부채와 자본), cf_act(현금흐름과 FCF), capex_combo(CapEx와 감가상각비), peer_opm(3사 영업이익률 순위), yoy_heat(주요 지표 전년 대비 증감)이고, " +
				"회사는 list_coverage 의 catalog 에 있는 상장사의 회사 키(peer_opm 은 칠해 보일 회사), 기간은 y(연간) 또는 q(분기), 기준은 consolidated(연결) 또는 separate(별도), 단위는 eok(억원), bil(십억원), tril(조원)입니다. " +
				"kpis, stab_ratios, bs_le, cf_act, capex_combo, peer_opm, yoy_heat 은 연간으로만 그려지니 기간에 y 를 넣습니다. 예: v2:perf_combo:KT:q:consolidated:eok. " +
				"새 카드의 card_id 와 놓인 좌표를 돌려줍니다.",
			Schema: tool.Object(withPos(map[string]any{
				"panel": tool.Prop("string", "대시보드 칸의 이름입니다. v2:종류:회사:기간:기준:단위 모양으로 넣습니다. 예: v2:cf_act:SKT:y:consolidated:eok"),
			}), "panel"),
			Run: s.addDash,
		},
		{
			Name: "add_memo",
			Description: "페이지에 메모 카드를 새로 만듭니다. 분석을 올릴 때 결론 메모는 하나만, 3~5줄로 근거 카드에도 보이는 숫자와 사실만 적고 그 근거 카드와 잇습니다. 대화의 답을 그대로 옮겨 붙이지 않고, 긴 메모는 사용자가 부탁할 때만 씁니다. 메모는 적은 글자 그대로 보이니 표, #, ** 같은 기호 없이 짧은 줄과 \"- \"로 씁니다. " + privacyNote + " " +
				"새 메모의 card_id 와 놓인 좌표를 돌려줍니다. 메모를 근거 카드와 이으려면 이어서 link_cards 를 부릅니다.",
			Schema: tool.Object(withPos(map[string]any{
				"text": tool.Prop("string", "메모에 적을 글입니다(4000자까지). telescope 페이지면 사내 자료의 내용은 적지 않습니다."),
			}), "text"),
			Run: s.addMemo,
		},
		{
			Name: "add_question_memo",
			Description: "사용자의 질문으로 분석을 시작해 페이지에 카드를 올릴 때, 그 묶음의 맨 앞에 질문 메모를 만듭니다. " +
				"메모 첫 줄에는 질문의 주제를 한 줄로 줄여 적습니다. question_turn 을 주면 그 차례에 사용자가 친 질문이 주제 아래에 글자 그대로 붙습니다(질문은 도구가 넣으니 옮겨 적지 않습니다). 비우면 주제만 남습니다. " +
				"메모는 사용자 이름으로 남고, telescope 웹의 AI 카드 구성처럼 시작 카드들의 왼쪽에 놓여 시작 카드와 선으로 이어집니다. " +
				"시작 카드는 묶음 안에서 다른 카드로부터 들어오는 선이 없는 카드입니다(보통 문서나 처음 올린 표). 비교 카드처럼 다른 카드를 거쳐 이어지는 카드는 넣지 않습니다. " +
				"분석 질문 하나에 한 번만 부르고, 같은 주제의 메모가 이미 있으면 새로 만들지 않고 그 메모와 잇습니다. 한 차례의 질문을 주제가 다른 두 메모에 붙이면 거절합니다. " +
				"이번 메시지가 \"페이지에 올려 줘\", \"캔버스에 표현해 줄래?\"처럼 앞의 답을 올려 달라는 말이면 그 말을 질문으로 붙이지 않고, 원래 질문의 차례를 넣거나 비웁니다. " +
				"telescope 페이지에서 그 질문에 사내 자료의 내용이 섞였으면 question_turn 을 비워 주제만 남기고, 주제에도 사내 자료의 내용을 적지 않습니다. " +
				"새 메모의 card_id, 좌표, 적힌 글, 만든 선의 link_ids 를 돌려줍니다.",
			Schema: tool.Object(withPos(map[string]any{
				"topic":         tool.Prop("string", "질문의 주제를 함축한 한 줄입니다(80자까지). 비슷한 질문끼리 묶여 보이게 회사, 기간, 대상을 담습니다. 예: SKT 2025년 영업이익 감소 원인"),
				"card_ids":      arrayOf("string", "질문 메모와 이을 시작 카드의 card_id 목록입니다. 카드를 먼저 올린 뒤 부르면 그 카드들의 왼쪽에 놓입니다. 비우면 잇지 않습니다."),
				"question_turn": tool.Prop("integer", "주제 아래에 붙일 질문이 몇 번째 앞 메시지인지입니다. 이 대화에서 사용자가 보낸 메시지를 거꾸로 세어 0 은 이번 메시지, 1 은 바로 앞 메시지입니다(최근 6개까지). 그 분석을 처음 물은 메시지를 고릅니다. 어느 질문인지 분명하지 않으면 비워 주제만 남깁니다."),
			}), "topic"),
			Run: s.addQuestion,
		},
		{
			Name: "add_summary_memo",
			Description: "사용자가 페이지의 카드를 골라 \"정리해 줘\", \"요약해 줘\"라고 하면, 에이전트가 그 카드를 읽고 쓴 요약을 telescope 웹 화면의 AI 요약 카드와 같은 모양의 메모로 붙입니다. " +
				"메모는 첫 줄 \"stella 요약 · 제목\", 묶음(회사)별 개조식 사실, \"AI 해석\", 근거 카드 수와 기준 분기 순서로 이 도구가 짜고, 근거 카드마다 메모로 선을 잇습니다. 웹 화면의 AI 요약은 부르지 않습니다. " +
				"points 에는 카드에서 읽은 사실만 한 줄에 하나씩, 서술어 없이 명사·숫자로 끝나게 씁니다(예: \"2025년 연결 영업수익 282,441.6억원, 2024년 대비 6.9% 증가\"). 원인 단정, 판정, 전망, 권고는 쓰지 않습니다. group 에 회사 이름(SKT, KT, LGU+)을 넣으면 그 회사 묶음 아래에 놓이고, 회사 간 비교는 \"비교\", 문서에서 읽은 사실은 \"문서\"로 묶습니다. 회사 묶음 안의 줄에는 회사 이름을 다시 쓰지 않습니다. " +
				"interpretation 에는 카드끼리 이어 본 해석을 0~3개, 항목마다 \"~습니다\"체 1~2문장으로 씁니다(회사·기간 간 움직임이 같은지 엇갈리는지, 문서가 밝힌 원인과 수치의 연결). 권고, 투자의견, 스스로의 전망은 쓰지 않습니다. " +
				"숫자는 도구로 읽은 값만 쓰고, 비율과 증감은 calculate 의 display 를 그대로 씁니다. 근거 표시([…])와 **, == 는 메모에 그대로 보이므로 넣지 않습니다(넣어도 지웁니다). " +
				"웹 AI 카드와 도장은 근거가 아니라 card_ids 에서 빼고 잇습니다. " + privacyNote + " " +
				"새 메모의 card_id, 좌표, 적힌 글, 만든 선의 link_ids 를 돌려줍니다.",
			Schema: tool.Object(withPos(map[string]any{
				"title": tool.Prop("string", "요약의 제목입니다. 24자 안의 한 줄로, 회사와 계정·주제를 담습니다. 예: SKT 감가상각비·영업이익 요약"),
				"points": map[string]any{"type": "array", "description": "요약 본문의 사실 목록입니다(30줄까지). 한 항목이 메모의 한 줄입니다.",
					"items": map[string]any{"type": "object", "properties": map[string]any{
						"group": tool.Prop("string", "묶음 이름입니다. 회사 이름(예: SKT)이나 \"비교\", \"문서\"를 넣습니다. 비우면 묶음 없이 맨 앞에 둡니다."),
						"text":  tool.Prop("string", "사실 한 줄입니다(300자까지). 서술어 없이 명사·숫자로 끝냅니다."),
					}, "required": []string{"text"}}},
				"interpretation": arrayOf("string", "AI 해석 항목입니다(0~3개, 항목마다 \"~습니다\"체 1~2문장). 덧붙일 해석이 없으면 비웁니다."),
				"card_ids":       arrayOf("string", "요약한 카드의 card_id 목록입니다(50장까지). 메모가 이 카드들과 선으로 이어지고, 이 카드들의 오른쪽에 놓입니다."),
			}), "title", "points", "card_ids"),
			Run: s.addSummaryMemo,
		},
		{
			Name: "add_internal_file_card",
			Description: "사내 자료 폴더의 파일을 내 컴퓨터 페이지에 카드로 올립니다. 내 컴퓨터 페이지(번호가 L 로 시작)에서만 되고, telescope 페이지에는 올리지 않습니다. " +
				"카드에는 파일 경로와 줄 범위만 담기고, 내용은 볼 때마다 파일에서 읽습니다. 줄 번호는 read_internal_file 로 읽은 글의 줄 번호입니다(엑셀은 시트 제목 줄을 포함해 한 행이 한 줄). " +
				"새 카드의 card_id 를 돌려주니, 이어서 link_cards 로 메모나 공시 카드와 이을 수 있습니다.",
			Schema: tool.Object(withPos(map[string]any{
				"path": tool.Prop("string", "사내 자료 폴더 안의 상대 경로입니다. list_internal_files 나 search_internal_files 가 돌려준 path 를 그대로 넣습니다."),
				"from": tool.Prop("integer", "카드에 보일 첫 줄 번호입니다(1부터). 비우면 처음부터 보입니다."),
				"to":   tool.Prop("integer", "카드에 보일 마지막 줄 번호입니다. 비우면 끝까지 보입니다."),
			}), "path"),
			Run: s.addFile,
		},
		{
			Name: "add_calc_card",
			Description: "calculate 와 같은 계산 규격(spec)을 내 컴퓨터 페이지(번호가 L 로 시작)에 계산 카드로 올립니다. 카드에는 규격만 저장되고, 볼 때마다 출처에서 값을 다시 읽어 계산해 그림, 표, 식, 계산에 쓴 값을 보입니다. telescope 값은 새로 적재되면 따라 바뀌지만, 사내 자료 값은 적어 둔 숫자가 그 줄에 그대로 있는지 확인하므로 파일의 숫자가 바뀌면 새 값으로 셈하지 않고 줄이 바뀌었다고 알립니다(그때는 다시 계산해 새 카드를 올립니다). " +
				"올리기 전에 한 번 계산해 보고, 오류가 있으면 올리지 않습니다. 사내 자료 값(internal)을 쓸 수 있어 telescope 페이지에는 올리지 않습니다(telescope 페이지에서는 create_compare_card 를 씁니다). " +
				"카드 제목은 spec 의 title 입니다. link_from 에 카드 번호를 넣으면 그 카드에서 새 계산 카드로 선을 잇습니다. " +
				"새 카드의 card_id, 좌표, 이번에 계산한 결과(result)를 돌려줍니다. 답에 숫자를 쓸 때는 result 의 display 를 그대로 씁니다.",
			Schema: tool.Object(withPos(map[string]any{
				"spec":      calcTool(),
				"link_from": tool.Prop("string", "새 계산 카드와 이을 카드의 card_id 입니다(선은 이 카드에서 계산 카드로 갑니다). 비우면 잇지 않습니다."),
			}), "spec"),
			Run: s.addCalc,
		},
		{
			Name: "create_compare_card",
			Description: "페이지에 있는 공시 표 카드 여러 장을 묶어 비교 카드나 시각화 카드를 만듭니다. " +
				"원본은 표 카드(kind 가 table)만 됩니다. 표가 아닌 카드나 이미 지워진 카드는 서버가 원본에서 뺍니다. " +
				"새 카드의 card_id 와 놓인 좌표를 돌려줍니다.",
			Schema: tool.Object(withPos(map[string]any{
				"source_card_ids": arrayOf("string", "비교할 표 카드의 card_id 목록입니다. open_canvas 나 add_table_card 결과에서 얻습니다."),
				"view": map[string]any{"type": "string", "enum": []string{"compare", "chart"},
					"description": "compare 는 비교 표(기본값), chart 는 시각화 카드를 만듭니다."},
			}), "source_card_ids"),
			Run: s.addCompare,
		},
		{
			Name: "link_cards",
			Description: "페이지의 카드 두 장을 선으로 잇습니다. 선에 짧은 메모를 함께 달 수 있습니다. " +
				"두 카드가 모두 이 페이지에 있어야 합니다. 새 연결의 link_id 를 돌려줍니다. 선 메모도 " + privacyNote,
			Schema: tool.Object(withCanvas(map[string]any{
				"source_card_id": tool.Prop("string", "선이 시작하는 카드의 card_id 입니다."),
				"target_card_id": tool.Prop("string", "선이 닿는 카드의 card_id 입니다. 시작 카드와 달라야 합니다."),
				"memo":           tool.Prop("string", "선에 달 메모입니다. 비우면 메모 없이 잇습니다."),
			}), "source_card_id", "target_card_id"),
			Run: s.linkCards,
		},
		{
			Name:        "unlink_cards",
			Description: "카드 사이의 연결 하나를 끊습니다. 다른 사람이 메모를 단 연결은 끊을 수 없습니다.",
			Schema: tool.Object(withCanvas(map[string]any{
				"link_id": tool.Prop("string", "끊을 연결의 link_id 입니다. open_canvas 결과의 links 에서 얻습니다."),
			}), "link_id"),
			Run: s.unlink,
		},
		{
			Name:        "move_card",
			Description: "카드를 페이지의 다른 자리로 옮깁니다. 옮긴 뒤의 좌표를 돌려줍니다.",
			Schema: tool.Object(withCanvas(map[string]any{
				"card_id": tool.Prop("string", "옮길 카드의 card_id 입니다."),
				"x":       tool.Prop("number", "옮길 가로 좌표입니다."),
				"y":       tool.Prop("number", "옮길 세로 좌표입니다."),
			}), "card_id", "x", "y"),
			Run: s.moveCard,
		},
		{
			Name: "remove_card",
			Description: "페이지에서 카드 한 장을 지웁니다. 그 카드에 닿은 연결도 함께 사라지고 되돌릴 수 없으니, 사용자가 지우라고 했을 때만 부릅니다. " +
				"다른 사람이 만든 메모 카드나 다른 사람의 메모가 달린 카드는 지울 수 없습니다.",
			Schema: tool.Object(withCanvas(map[string]any{
				"card_id": tool.Prop("string", "지울 카드의 card_id 입니다."),
			}), "card_id"),
			Run: s.removeCard,
		},
		{
			Name: "update_memo",
			Description: "이미 있는 메모의 글을 고칩니다. 대상에 따라 알맞게 처리합니다: 메모 카드면 본문을, 다른 종류의 카드면 그 카드에 붙은 메모를, 연결이면 선 메모를 고칩니다. " +
				"글을 비워 보내면 카드 메모와 선 메모는 지워집니다. 메모는 단 사람만 고칠 수 있습니다. " +
				privacyNote,
			Schema: tool.Object(withCanvas(map[string]any{
				"target_id": tool.Prop("string", "고칠 대상의 card_id 또는 link_id 입니다. open_canvas 결과에서 얻습니다."),
				"text":      tool.Prop("string", "새 글 전체입니다(4000자까지). 기존 글에 덧붙이려면 기존 글까지 포함해 넣습니다."),
			}), "target_id", "text"),
			Run: s.updateMemo,
		},
		{
			Name: "mark_card",
			Description: "내 컴퓨터 페이지(번호가 L 로 시작)의 카드에서 사용자가 눈여겨봐야 할 곳을 형광펜이나 굵게로 칠합니다. 근거가 된 값의 행, 주의해서 볼 낱말, IR 자료나 공시 원문의 대목, 사내 자료의 줄을 짚을 때 씁니다. " +
				"칠한 곳은 브라우저 화면(대화 화면의 /open, 터미널의 stella page open)의 카드 맛보기와 펼친 내용에 함께 보이고, note 는 그 곳에 마우스를 올리면 보입니다. " +
				"marks 의 한 항목에는 row(공시 표 카드의 행 번호 r, 원문 표 카드는 get_document_table 행의 r), line(사내 자료 카드의 줄 번호), text(카드에 보이는 낱말이나 구절) 가운데 하나를 넣습니다. " +
				"문서 카드에서 원문의 대목을 짚으려면 text 에 원문 글자 그대로의 구절을, unit 에 get_document_unit 으로 읽은 단위 번호(예: p11)를 넣습니다. 원문에 없는 구절은 받지 않습니다. " +
				"기본은 에이전트가 전에 남긴 강조에 더하고, replace 가 true 면 에이전트의 강조를 이것으로 바꾸고, clear 가 true 면 에이전트의 강조를 모두 지웁니다. 사용자가 칠한 강조는 건드리지 않습니다. " +
				"telescope 페이지에는 강조를 담을 자리가 없어 되지 않습니다. 사용자가 칠한 강조는 open_canvas 의 marks 와 canvas_changes 로 읽습니다.",
			Schema: tool.Object(withCanvas(map[string]any{
				"card_id": tool.Prop("string", "칠할 카드의 card_id 입니다."),
				"marks": map[string]any{"type": "array", "description": "칠할 곳의 목록입니다(카드 하나에 100개까지).",
					"items": map[string]any{"type": "object", "properties": map[string]any{
						"row":   tool.Prop("integer", "표 카드에서 칠할 행 번호입니다. 공시 표와 원문 표 모두 표를 읽은 결과 행의 r 입니다."),
						"line":  tool.Prop("integer", "사내 자료 카드에서 칠할 줄 번호입니다(1부터)."),
						"text":  tool.Prop("string", "칠할 낱말이나 구절입니다(300자까지). 카드 제목, 메모, 표의 계정 이름과 칸, 문서 요약과 근거 대목, 사내 자료 글에서 같은 글자를 모두 칠합니다. 근거가 된 값 하나(예: 115,000)를 짚을 때도 씁니다."),
						"unit":  tool.Prop("string", "문서 카드에서 원문 대목을 짚을 때 그 대목이 있는 단위 번호입니다(예: p11, s20)."),
						"style": map[string]any{"type": "string", "enum": []string{"mark", "bold"}, "description": "mark 는 형광펜(기본), bold 는 굵게입니다."},
						"note":  tool.Prop("string", "왜 봐야 하는지 짧게 적습니다(300자까지). 칠한 곳에 마우스를 올리면 보입니다."),
					}}},
				"replace": tool.Prop("boolean", "true 면 에이전트가 이 카드에 남긴 강조를 marks 로 바꿉니다. 기본은 더합니다."),
				"clear":   tool.Prop("boolean", "true 면 에이전트가 이 카드에 남긴 강조를 모두 지웁니다. 이때 marks 는 비웁니다."),
			}), "card_id"),
			Run: s.markCard,
		},
		{
			Name: "send_canvas_events",
			Description: "다른 페이지 도구로 할 수 없는 조작을 서버 이벤트 그대로 보냅니다. 한 묶음은 모두 반영되거나 모두 반영되지 않습니다(최대 500건). " +
				"이벤트마다 type 과 그 종류의 필드를 camelCase 로 적습니다. 카드를 만드는 이벤트에서 cardId, x, y 를 비우거나 add_link 에서 linkId 를 비우면 자동으로 채웁니다. " +
				"쓸 수 있는 종류와 필드: " +
				"add_rows{cardId, rows:[행 번호]} 표 카드에 행 추가, remove_row{cardId, r} 행 하나 빼기, " +
				"select_period{cardId, c} 기간 열 고르기, sort_card{cardId, key, desc} 정렬(key 가 null 이면 정렬 해제), " +
				"edit_cell{cardId, r, c, value} 칸 값 고치기(value 는 숫자 또는 null), revert_card{cardId} 고친 값 모두 되돌리기, " +
				"confirm_mapping{conceptId, company, cells:[...], accepted} 계정 대응 확정(true)·거부(false)·취소(null), " +
				"clear_cards{} 카드와 연결 모두 지우기(되돌릴 수 없습니다), " +
				"그리고 전용 도구가 있는 add_card{cardId, tableId, rows, cols, x, y}, add_doc{cardId, docId, x, y}, add_dash{cardId, panel, x, y}, " +
				"add_memo{cardId, text, x, y}, create_compare{cardId, sources, view, x, y}, add_link{linkId, source, target}, remove_link{linkId}, " +
				"remove_card{cardId}, move_card{cardId, x, y}, edit_memo{cardId, text, baseVersion}, set_card_memo{cardId, text, baseVersion}, set_link_memo{linkId, text, baseVersion}. " +
				"이미 지워진 카드나 연결을 가리키는 이벤트는 서버가 오류 없이 건너뜁니다. " +
				"자동으로 채운 ID 와 반영 뒤의 마지막 이벤트 번호를 돌려주고, 아무것도 바뀌지 않았으면 applied 를 false 로 알려 줍니다.",
			Schema: tool.Object(withCanvas(map[string]any{
				"events": arrayOf("object", "보낼 이벤트 목록입니다. 예: [{\"type\":\"select_period\",\"cardId\":\"...\",\"c\":2}]"),
			}), "events"),
			Run: s.sendRaw,
		},
		{
			Name: "canvas_changes",
			Description: "마지막으로 페이지를 읽은 뒤에 달라진 것을 사람이 읽기 쉬운 목록으로 보여 줍니다. " +
				"추가되거나 지워지거나 옮겨진 카드, 새 메모와 그 글, 고쳐진 메모, 새로 생기거나 끊긴 연결을 알려 주고, 알 수 있으면 누가 했는지도 함께 적습니다. " +
				"사용자가 화면에서 페이지를 고친 뒤 무엇이 바뀌었는지 확인할 때 부릅니다. 부르고 나면 지금 상태가 다음 비교의 기준이 됩니다. " +
				"이전에 읽은 적이 없으면 지금 상태를 기준으로 저장하고 그 사실을 알려 줍니다.",
			Schema: tool.Object(withCanvas(map[string]any{})),
			Run:    s.changes,
		},
	}
	out = append(out, analystTools(s)...)
	out = append(out, shareTools(s)...)
	if p.Agent {
		for i := range out {
			out[i] = s.guard(out[i])
		}
	}
	return out
}
