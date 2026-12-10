package canvas

import (
	"context"
	"crypto/rand"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"net"
	"net/http"
	"net/url"
	"regexp"
	"strings"
	"unicode/utf8"

	"stella/internal/api"
	"stella/internal/calc"
	"stella/internal/picked"

	"stella/internal/prose"
)

// newUUID 는 UUID v4 를 만든다.
func newUUID() (string, error) {
	var b [16]byte
	if _, err := rand.Read(b[:]); err != nil {
		return "", err
	}
	b[6] = b[6]&0x0f | 0x40
	b[8] = b[8]&0x3f | 0x80
	return fmt.Sprintf("%x-%x-%x-%x-%x", b[0:4], b[4:6], b[6:8], b[8:10], b[10:16]), nil
}

type event = map[string]any

// 카드를 새로 만드는 이벤트. 좌표(x, y)를 함께 보낸다.
var addTypes = map[string]bool{"add_card": true, "add_doc": true, "add_dash": true, "add_memo": true, "create_compare": true, "add_file": true, "add_analyst_view": true, "add_calc": true}

type eventsResponse struct {
	LastSeq           int64   `json:"lastSeq"`
	FirstChangedLayer *string `json:"firstChangedLayer"`
}

// 409 K003 응답의 data: 지금 서버에 저장된 글.
type textConflict struct {
	TargetID string  `json:"targetId"`
	Field    string  `json:"field"`
	Text     *string `json:"text"`
	Version  int     `json:"version"`
}

// postOnce 는 묶음을 한 번 보낸다. 응답을 받지 못했으면(연결 끊김, 시간 초과, 게이트웨이 오류)
// 같은 requestId 로 한 번 더 보낸다. 서버는 같은 requestId 를 처음 응답으로 답하므로 두 번 반영되지 않는다.
func (s *svc) postOnce(ctx context.Context, id string, events []event) (*eventsResponse, error) {
	if IsLocal(id) {
		return s.local.send(id, events)
	}
	for _, e := range events {
		// 사내 자료 카드는 파일 경로를 담으므로 서버 페이지로는 보내지 않는다.
		if t, _ := e["type"].(string); t == "add_file" {
			return nil, errors.New("사내 자료 카드는 내 컴퓨터 페이지에만 올릴 수 있습니다. telescope 페이지에는 올리지 않습니다")
		} else if t == "add_calc" {
			return nil, errors.New(errCalcServer)
		}
	}
	rid, err := newUUID()
	if err != nil {
		return nil, err
	}
	body := map[string]any{"requestId": rid, "events": events}
	out := &eventsResponse{}
	err = s.c.Do(ctx, http.MethodPost, base+"/"+id+"/events", nil, body, out)
	if err != nil && noAnswer(ctx, err) {
		out = &eventsResponse{}
		err = s.c.Do(ctx, http.MethodPost, base+"/"+id+"/events", nil, body, out)
	}
	return out, err
}

// noAnswer 는 서버가 요청을 반영했는지 알 수 없는 실패인지 본다.
func noAnswer(ctx context.Context, err error) bool {
	if ctx.Err() != nil {
		return false
	}
	var ae *api.Error
	if errors.As(err, &ae) {
		return ae.Code == "" && (ae.Status == http.StatusBadGateway || ae.Status == http.StatusServiceUnavailable || ae.Status == http.StatusGatewayTimeout)
	}
	var ne net.Error
	return errors.As(err, &ne)
}

// rebase 는 충돌한 글을 고치는 이벤트의 baseVersion 을 서버의 현재 판으로 맞춘다. 맞춘 것이 있으면 true.
func rebase(events []event, c textConflict) bool {
	hit := false
	for _, e := range events {
		t, _ := e["type"].(string)
		ok := false
		switch {
		case t == "edit_memo" && c.Field == "text", t == "set_card_memo" && c.Field == "memo":
			ok = strings.EqualFold(str(e, "cardId"), c.TargetID)
		case t == "set_link_memo" && c.Field == "memo":
			ok = strings.EqualFold(str(e, "linkId"), c.TargetID)
		}
		if ok {
			e["baseVersion"] = c.Version
			hit = true
		}
	}
	return hit
}

// post 는 이벤트 묶음을 보낸다. 글 버전 충돌(409 K003)이면 현재 판으로 맞춰 한 번만 다시 보낸다.
// 다시 보냈으면 retried 가 true 다.
func (s *svc) post(ctx context.Context, id string, events []event) (resp *eventsResponse, retried bool, err error) {
	resp, err = s.postOnce(ctx, id, events)
	if api.IsCode(err, "K003") {
		var ae *api.Error
		var c textConflict
		if errors.As(err, &ae) && json.Unmarshal(ae.Data, &c) == nil && c.TargetID != "" && rebase(events, c) {
			retried = true
			resp, err = s.postOnce(ctx, id, events)
		}
	}
	if err != nil {
		return nil, retried, explain(err)
	}
	if !resp.nothing(events) {
		s.applyOwn(id, events)
	}
	return resp, retried, nil
}

// nothing 은 서버가 묶음에서 아무것도 반영하지 않았는지 본다(대상이 이미 지워진 이벤트는 서버가 말없이 넘긴다).
// 이동(move_card)은 응답에 흔적이 남지 않아 판단하지 못하므로, 이동이 섞인 묶음은 반영된 것으로 본다.
func (r *eventsResponse) nothing(events []event) bool {
	if r.FirstChangedLayer != nil {
		return false
	}
	for _, e := range events {
		// 서버가 바뀐 층을 알려 주지 않는 이벤트(자리 옮기기, 애널리스트 의견 카드)는 반영된 것으로 본다
		if t, _ := e["type"].(string); t == "move_card" || t == "add_analyst_view" {
			return false
		}
	}
	return true
}

func result(id string, resp *eventsResponse, retried bool) map[string]any {
	out := map[string]any{"canvas_id": id, "last_seq": resp.LastSeq}
	if retried {
		out["note"] = "그사이 다른 곳에서 같은 글이 고쳐져서, 서버의 최신 글을 기준으로 한 번 다시 보냈습니다."
	}
	return out
}

var errGone = errors.New("바뀐 것이 없습니다. 대상이 이미 지워졌을 수 있으니 open_canvas 로 지금 상태를 확인해 주세요")

// 자동 배치 격자. 화면의 카드 크기를 서버가 알려 주지 않아 넉넉하게 잡는다.
const (
	gridX0, gridY0 = 40.0, 40.0
	cellW, cellH   = 440.0, 340.0
	gridCols       = 4
)

type point struct{ x, y float64 }

// freeSpot 은 있는 카드와 겹치지 않는 첫 격자 칸을 돌려준다.
func freeSpot(taken []point) point {
	for i := 0; i < 100000; i++ {
		p := point{gridX0 + float64(i%gridCols)*cellW, gridY0 + float64(i/gridCols)*cellH}
		free := true
		for _, t := range taken {
			if math.Abs(t.x-p.x) < cellW && math.Abs(t.y-p.y) < cellH {
				free = false
				break
			}
		}
		if free {
			return p
		}
	}
	return point{gridX0, gridY0}
}

// place 는 좌표가 빠진 카드 추가 이벤트에 빈자리를 채운다. 지금 페이지를 읽어 있는 카드를 피한다.
func (s *svc) place(ctx context.Context, id string, events []event) error {
	need := false
	for _, e := range events {
		t, _ := e["type"].(string)
		if addTypes[t] && (e["x"] == nil || e["y"] == nil) {
			need = true
		}
	}
	if !need {
		return nil
	}
	d, err := s.get(ctx, id)
	if err != nil {
		return err
	}
	taken := make([]point, 0, len(d.Cards)+len(events))
	for _, c := range d.Cards {
		taken = append(taken, point{num(c, "x"), num(c, "y")})
	}
	for _, e := range events {
		t, _ := e["type"].(string)
		if !addTypes[t] {
			continue
		}
		if e["x"] == nil || e["y"] == nil {
			p := freeSpot(taken)
			e["x"], e["y"] = p.x, p.y
		}
		x, _ := toFloat(e["x"])
		y, _ := toFloat(e["y"])
		taken = append(taken, point{x, y})
	}
	return nil
}

func toFloat(v any) (float64, bool) {
	switch n := v.(type) {
	case float64:
		return n, true
	case int:
		return float64(n), true
	case json.Number:
		f, err := n.Float64()
		return f, err == nil
	}
	return 0, false
}

type posIn struct {
	CanvasID flexID   `json:"canvas_id"`
	X        *float64 `json:"x"`
	Y        *float64 `json:"y"`
}

// addCard 는 카드 추가 이벤트 하나를 만들어 보내고 새 카드 번호와 자리를 돌려준다.
func (s *svc) addCard(ctx context.Context, in posIn, e event, extra ...event) (any, error) {
	id, err := s.canvasID(in.CanvasID)
	if err != nil {
		return nil, err
	}
	cid, err := newUUID()
	if err != nil {
		return nil, err
	}
	e["cardId"] = cid
	if in.X != nil && in.Y != nil {
		e["x"], e["y"] = *in.X, *in.Y
	}
	events := []event{e}
	for _, x := range extra {
		x["cardId"] = cid
		events = append(events, x)
	}
	if err := s.place(ctx, id, events); err != nil {
		return nil, err
	}
	resp, retried, err := s.post(ctx, id, events)
	if err != nil {
		return nil, err
	}
	out := result(id, resp, retried)
	out["card_id"], out["x"], out["y"] = cid, e["x"], e["y"]
	return out, nil
}

func needUUID(name, v string) error {
	if !uuidRe.MatchString(v) {
		return fmt.Errorf("%s 는 open_canvas 결과에 나온 ID(UUID)여야 합니다: %q", name, v)
	}
	return nil
}

func (s *svc) addTable(ctx context.Context, raw json.RawMessage) (any, error) {
	var in struct {
		posIn
		TableID   string `json:"table_id"`
		Rows      []int  `json:"rows"`
		Cols      []int  `json:"cols"`
		PeriodCol *int   `json:"period_col"`
	}
	if err := decode(raw, &in); err != nil {
		return nil, err
	}
	in.TableID = strings.TrimSpace(in.TableID)
	if in.TableID == "" {
		return nil, errors.New("table_id 를 넣어 주세요")
	}
	if IsDocTable(in.TableID) {
		return s.addDocTable(ctx, in.posIn, in.TableID, in.Rows, len(in.Cols) > 0 || in.PeriodCol != nil)
	}
	if len(in.Rows) == 0 || len(in.Cols) == 0 {
		return nil, errors.New("카드에 담을 행(rows)과 열(cols)을 하나 이상씩 넣어 주세요")
	}
	for _, n := range append(append([]int{}, in.Rows...), in.Cols...) {
		if n < 0 {
			return nil, errors.New("rows 와 cols 에는 0 이상의 번호만 넣을 수 있습니다")
		}
	}
	e := event{"type": "add_card", "tableId": in.TableID, "rows": in.Rows, "cols": in.Cols}
	var extra []event
	if in.PeriodCol != nil {
		ok := false
		for _, c := range in.Cols {
			ok = ok || c == *in.PeriodCol
		}
		if !ok {
			return nil, errors.New("period_col 은 cols 에 넣은 열 번호 가운데 하나여야 합니다")
		}
		extra = append(extra, event{"type": "select_period", "c": *in.PeriodCol})
	}
	return s.addCard(ctx, in.posIn, e, extra...)
}

// DocTableShown 은 화면(브라우저, /view)이 원문 표 카드에서 읽어 보이는 행 수다(get_document_table 의 maxRows 최댓값).
const DocTableShown = 200

// IsDocTable 은 원문 표(공시 원문·IR 자료 안의 표, get_document_table 로 읽는 표)의 번호인지 본다. 공시 표 번호에는 # 이 없다.
func IsDocTable(tableID string) bool { return strings.Contains(tableID, "#") }

const errDocTableServer = "원문 표(번호에 \"#\"이 든 표)는 telescope 웹 화면이 담지 못해 telescope 페이지에는 카드로 올리지 않습니다. " +
	"같은 숫자가 공시 표(get_filing_table)에 있으면 그 표를 올리고, 원문 표를 근거 카드로 두려면 사용자에게 /new 로 내 컴퓨터 페이지를 만들어 달라고 안내합니다"

// docTable 은 원문 표를 telescope 에서 읽는다(행은 글자 그대로의 칸 목록이고 첫 행이 머리다).
func (s *svc) docTable(ctx context.Context, id string) (title string, rows [][]string, err error) {
	var t struct {
		Title string     `json:"title"`
		Rows  [][]string `json:"rows"`
	}
	if err := s.c.Do(ctx, http.MethodGet, "/api/v1/filings/document-tables/"+url.PathEscape(id), nil, nil, &t); err != nil {
		return "", nil, explain(err)
	}
	return strings.TrimSpace(t.Title), t.Rows, nil
}

// addDocTable 은 원문 표를 내 컴퓨터 페이지에 카드로 올린다. rows 는 get_document_table 결과 행의 r 이다(표 전체에서의 행 번호, 0 은 머리 행).
func (s *svc) addDocTable(ctx context.Context, in posIn, tableID string, rows []int, gaveCols bool) (any, error) {
	id, err := s.canvasID(in.CanvasID)
	if err != nil {
		return nil, err
	}
	if !IsLocal(id) {
		return nil, errors.New(errDocTableServer)
	}
	if len(rows) == 0 {
		return nil, errors.New("원문 표에서 근거로 보일 행(rows)을 하나 이상 넣어 주세요. get_document_table 결과 행의 r(0 은 머리 행)입니다")
	}
	title, all, err := s.docTable(ctx, tableID)
	if err != nil {
		return nil, err
	}
	for _, r := range rows {
		if r == 0 {
			return nil, errors.New("rows 의 0 은 머리 행이라 고를 수 없습니다. 값이 있는 행의 r(1부터)을 넣어 주세요")
		}
		if r < 0 || r >= len(all) {
			return nil, fmt.Errorf("원문 표 %s 에는 %d번째 행이 없습니다(행은 0~%d). get_document_table 결과 행의 r 을 넣어 주세요", tableID, r, len(all)-1)
		}
		if r >= DocTableShown {
			return nil, fmt.Errorf("원문 표 카드는 앞의 %d행까지만 보여 %d번째 행을 칠할 수 없습니다. 그 값은 답에 원문 표 이름과 행·열 이름으로 적어 주세요", DocTableShown, r)
		}
	}
	out, err := s.addCard(ctx, in, event{"type": "add_card", "tableId": tableID, "rows": rows, "cols": []int{}})
	if err != nil {
		return nil, err
	}
	m := out.(map[string]any)
	var picked []string
	for _, r := range sortedSet(append([]int{}, rows...)) {
		if l := calc.DocRowLabel(all[0], all[r], 0); l != "" {
			picked = append(picked, fmt.Sprintf("%d행 %s", r, cut(l, 40)))
		}
	}
	note := "원문 표 카드로 올렸습니다(" + strings.TrimSpace("원문 표 "+title) + "; 고른 행: " + strings.Join(picked, ", ") + "). 표의 모든 열을 원문 글자 그대로 보이고 고른 행을 칠합니다. 값 하나를 짚으려면 mark_card 의 row 와 note 를 씁니다."
	if gaveCols {
		note += " 원문 표 카드는 모든 열을 보이므로 cols 와 period_col 은 쓰지 않았습니다."
	}
	m["note"] = note
	return m, nil
}

// newsIDRe 는 telescope 뉴스 문서 번호의 모양이다(NewsDocumentService 의 기사 키 규칙).
var newsIDRe = regexp.MustCompile(`^news:[0-9a-f]{16}$`)

func (s *svc) addDoc(ctx context.Context, raw json.RawMessage) (any, error) {
	var in struct {
		posIn
		DocID  flexID   `json:"doc_id"`
		Unit   string   `json:"unit"`
		Quotes []string `json:"quotes"`
	}
	if err := decode(raw, &in); err != nil {
		return nil, err
	}
	if in.DocID == "" {
		return nil, errors.New("doc_id 를 넣어 주세요")
	}
	if strings.TrimSpace(in.Unit) != "" || len(in.Quotes) > 0 {
		return s.addFocusedDoc(ctx, in.posIn, string(in.DocID), in.Unit, in.Quotes)
	}
	// 실시간 검색(search_live_news)으로 찾기만 한 기사는 telescope 에 없어 카드로 열리지 않는다. 먼저 있는지 본다.
	// 고른 기사(pick_live_news)는 판에 따라 곧바로 열리거나(적재 전 표시 pending, #768) 다음 적재 뒤에 열린다.
	// 뉴스 번호는 다른 조회 도구와 같이 소문자로 맞추고, 모양이 틀리면 서버에 묻지 않는다.
	if id := strings.ToLower(strings.TrimSpace(string(in.DocID))); strings.HasPrefix(id, "news:") {
		if !newsIDRe.MatchString(id) {
			return nil, errors.New("뉴스 문서 번호는 news: 뒤에 16자리 영문·숫자가 붙은 모양입니다(예: news:89e27b93c07f603a). list_documents 결과의 documentId 를 그대로 넣어 주세요")
		}
		in.DocID = flexID(id)
		err := s.c.Do(ctx, http.MethodGet, "/api/v1/documents/"+url.PathEscape(id), nil, nil, &struct{}{})
		if api.IsCode(err, "C002") {
			if picked.Has(id) {
				return nil, errors.New("고른 기사는 이 telescope 서버에서 다음 적재 뒤에 열려 아직 카드로 올릴 수 없습니다. 그때까지는 메모에 언론사, 날짜, 제목과 함께 적고, 적재 뒤에 다시 올려 주세요")
			}
			return nil, errors.New("telescope 에 없는 기사라 카드로 올릴 수 없습니다. 실시간 검색으로 찾은 기사라면 pick_live_news 로 먼저 고른 뒤 올리고, 흐름만 볼 기사라면 메모에 언론사, 날짜, 제목과 함께 적어 주세요")
		}
		if err != nil {
			return nil, explain(err)
		}
	}
	return s.addCard(ctx, in.posIn, event{"type": "add_doc", "docId": string(in.DocID)})
}

const (
	maxQuotes    = 5
	maxQuoteText = 300
)

// addFocusedDoc 은 문서 카드에 근거 대목(단위와 그 단위의 원문 구절)을 함께 담아 내 컴퓨터 페이지에 올린다.
// 구절마다 telescope 에서 그 단위를 읽어 글자 그대로 있는지 확인한다. 화면은 자동 요약 대신 그 대목을 칠해 보인다.
func (s *svc) addFocusedDoc(ctx context.Context, in posIn, docID, unit string, quotes []string) (any, error) {
	id, err := s.canvasID(in.CanvasID)
	if err != nil {
		return nil, err
	}
	if !IsLocal(id) {
		return nil, errors.New("telescope 페이지의 문서 카드는 문서 번호만 담아서 원문 대목(unit, quotes)을 함께 둘 수 없습니다. unit 과 quotes 를 빼고 올리고, 근거 대목은 답에 [doc:문서번호#단위번호] 로 붙입니다. 카드에서 대목을 칠해 보이려면 사용자에게 /new 로 내 컴퓨터 페이지를 만들어 달라고 안내합니다")
	}
	unit = normUnit(unit)
	if unit == "" {
		return nil, errors.New("quotes 를 넣으려면 그 구절이 있는 단위(unit, list_document_units 의 unitId)도 넣어 주세요")
	}
	var qs []string
	for _, q := range quotes {
		if q = strings.TrimSpace(q); q != "" {
			if utf8.RuneCountInString(q) > maxQuoteText {
				return nil, fmt.Errorf("quotes 의 구절은 %d자까지입니다. 근거가 되는 문장이나 표의 한 줄만 넣어 주세요", maxQuoteText)
			}
			qs = append(qs, q)
		}
	}
	if len(qs) > maxQuotes {
		return nil, fmt.Errorf("quotes 는 %d개까지입니다", maxQuotes)
	}
	body, where, err := s.unitBody(ctx, docID, unit)
	if err != nil {
		return nil, err
	}
	for _, q := range qs {
		if !hasPassage(body, q) {
			return nil, fmt.Errorf("\"%s\" 는 이 단위(%s)의 원문에 없습니다. get_document_unit 으로 읽은 글자 그대로 넣어 주세요. 원문 안의 표는 칸이 \" | \"로 이어진 한 줄로 적혀 있으니, 표의 숫자는 그 줄을 그대로 넣거나 원문 표 카드(get_document_table 의 표 번호를 add_table_card 에)로 올립니다", cut(q, 40), unit)
		}
	}
	e := event{"type": "add_doc", "docId": docID, "unit": unit, "where": where}
	if len(qs) > 0 {
		e["quotes"] = qs
	}
	out, err := s.addCard(ctx, in, e)
	if err != nil {
		return nil, err
	}
	m := out.(map[string]any)
	m["where"] = where
	if len(qs) == 0 {
		m["note"] = fmt.Sprintf("문서 카드에 근거 대목(%s)을 담았습니다. 칠할 구절이 없어 화면은 그 단위의 원문 앞부분을 보이고, 자동 요약은 그 아래에 따로 둡니다.", where)
	} else {
		m["note"] = fmt.Sprintf("문서 카드에 근거 대목(%s, 구절 %d개)을 담았습니다. 화면은 그 단위의 원문에서 구절 앞뒤를 칠해 보이고, 자동 요약은 그 아래에 따로 둡니다.", where, len(qs))
	}
	return m, nil
}

func (s *svc) addDash(ctx context.Context, raw json.RawMessage) (any, error) {
	var in struct {
		posIn
		Panel string `json:"panel"`
	}
	if err := decode(raw, &in); err != nil {
		return nil, err
	}
	if in.Panel == "" {
		return nil, errors.New("panel 을 넣어 주세요")
	}
	return s.addCard(ctx, in.posIn, event{"type": "add_dash", "panel": in.Panel})
}

func checkMemo(text string) error {
	if n := len([]rune(text)); n > maxMemoIn {
		return fmt.Errorf("메모가 너무 깁니다(%d자). %d자 안으로 줄여 주세요", n, maxMemoIn)
	}
	return nil
}

func (s *svc) addMemo(ctx context.Context, raw json.RawMessage) (any, error) {
	var in struct {
		posIn
		Text string `json:"text"`
	}
	if err := decode(raw, &in); err != nil {
		return nil, err
	}
	if strings.TrimSpace(in.Text) == "" {
		return nil, errors.New("메모에 적을 글(text)을 넣어 주세요")
	}
	in.Text = prose.Tidy(in.Text) // 뜻을 바꾸지 않는 범위에서 띄어쓰기와 번역투를 다듬는다
	if err := checkMemo(in.Text); err != nil {
		return nil, err
	}
	return s.addCard(ctx, in.posIn, event{"type": "add_memo", "text": in.Text})
}

func (s *svc) addCompare(ctx context.Context, raw json.RawMessage) (any, error) {
	var in struct {
		posIn
		Sources []string `json:"source_card_ids"`
		View    string   `json:"view"`
	}
	if err := decode(raw, &in); err != nil {
		return nil, err
	}
	if len(in.Sources) == 0 {
		return nil, errors.New("비교할 표 카드(source_card_ids)를 한 장 이상 넣어 주세요")
	}
	for _, x := range in.Sources {
		if err := needUUID("source_card_ids", x); err != nil {
			return nil, err
		}
	}
	if id, err := s.canvasID(in.CanvasID); err == nil && IsLocal(id) {
		d, err := s.get(ctx, id)
		if err != nil {
			return nil, err
		}
		for _, x := range in.Sources {
			if c := findCard(d, x); c != nil && IsDocTable(str(c, "tableId")) {
				return nil, errors.New("원문 표 카드는 비교 카드로 묶을 수 없습니다(계정 이름과 기간이 정리된 공시 표만 묶습니다). 원문 표의 값을 견주려면 calculate 나 add_calc_card 에서 doc_cell 로 계산합니다")
			}
		}
	}
	e := event{"type": "create_compare", "sources": in.Sources}
	switch in.View {
	case "", "compare":
	case "chart":
		e["view"] = "chart"
	default:
		return nil, errors.New("view 는 compare 또는 chart 여야 합니다")
	}
	return s.addCard(ctx, in.posIn, e)
}

func (s *svc) linkCards(ctx context.Context, raw json.RawMessage) (any, error) {
	var in struct {
		CanvasID flexID `json:"canvas_id"`
		Source   string `json:"source_card_id"`
		Target   string `json:"target_card_id"`
		Memo     string `json:"memo"`
	}
	if err := decode(raw, &in); err != nil {
		return nil, err
	}
	id, err := s.canvasID(in.CanvasID)
	if err != nil {
		return nil, err
	}
	if err := errors.Join(needUUID("source_card_id", in.Source), needUUID("target_card_id", in.Target), checkMemo(in.Memo)); err != nil {
		return nil, err
	}
	if strings.EqualFold(in.Source, in.Target) {
		return nil, errors.New("같은 카드끼리는 이을 수 없습니다")
	}
	lid, err := newUUID()
	if err != nil {
		return nil, err
	}
	events := []event{{"type": "add_link", "linkId": lid, "source": in.Source, "target": in.Target}}
	note := ""
	if !IsLocal(id) {
		d, err := s.get(ctx, id)
		if err != nil {
			return nil, err
		}
		for _, x := range []string{in.Source, in.Target} {
			if c := findCard(d, x); c != nil && IsStamp(str(c, "kind")) {
				return nil, errors.New(errStampLink)
			}
		}
		if strings.TrimSpace(in.Memo) != "" && touchesSummary(d, in.Source, in.Target) {
			return nil, errSummaryMemo
		}
		note = evidenceNote(d, "link", in.Source, in.Target)
	}
	if strings.TrimSpace(in.Memo) != "" {
		// 새 연결의 메모 판은 0 이다. 다르면 K003 처리에서 맞춘다.
		events = append(events, event{"type": "set_link_memo", "linkId": lid, "text": in.Memo, "baseVersion": 0})
	}
	resp, retried, err := s.post(ctx, id, events)
	if err != nil {
		return nil, err
	}
	if resp.nothing(events) {
		return nil, errors.New("카드를 잇지 못했습니다. 두 카드 가운데 이 페이지에 없는 것이 있습니다. open_canvas 로 card_id 를 다시 확인해 주세요")
	}
	out := result(id, resp, retried)
	out["link_id"] = lid
	if note != "" {
		out["note"] = note
	}
	return out, nil
}

// aiNoted 는 telescope 페이지에서 조작 전 페이지로 웹 AI 근거 선에 닿는지 보고, 조작 결과에 알림을 붙인다.
func (s *svc) aiNoted(ctx context.Context, canvas flexID, op, target string, do func() (any, error)) (any, error) {
	note := ""
	if id, err := s.canvasID(canvas); err == nil && !IsLocal(id) {
		if d, err := s.get(ctx, id); err == nil {
			note = evidenceNote(d, op, target, "")
		}
	}
	out, err := do()
	if err == nil && note != "" {
		if m, ok := out.(map[string]any); ok {
			m["note"] = note
		}
	}
	return out, err
}

// simple 은 대상 ID 하나만 받는 이벤트를 보낸다.
func (s *svc) simple(ctx context.Context, canvas flexID, e event, idField, idValue string) (any, error) {
	id, err := s.canvasID(canvas)
	if err != nil {
		return nil, err
	}
	if err := needUUID(idField, idValue); err != nil {
		return nil, err
	}
	events := []event{e}
	resp, retried, err := s.post(ctx, id, events)
	if err != nil {
		return nil, err
	}
	if resp.nothing(events) {
		return nil, errGone
	}
	return result(id, resp, retried), nil
}

func (s *svc) unlink(ctx context.Context, raw json.RawMessage) (any, error) {
	var in struct {
		CanvasID flexID `json:"canvas_id"`
		LinkID   string `json:"link_id"`
	}
	if err := decode(raw, &in); err != nil {
		return nil, err
	}
	return s.aiNoted(ctx, in.CanvasID, "unlink", in.LinkID, func() (any, error) {
		return s.simple(ctx, in.CanvasID, event{"type": "remove_link", "linkId": in.LinkID}, "link_id", in.LinkID)
	})
}

func (s *svc) removeCard(ctx context.Context, raw json.RawMessage) (any, error) {
	var in struct {
		CanvasID flexID `json:"canvas_id"`
		CardID   string `json:"card_id"`
	}
	if err := decode(raw, &in); err != nil {
		return nil, err
	}
	if id, err := s.canvasID(in.CanvasID); err == nil && !IsLocal(id) {
		d, err := s.get(ctx, id)
		if err != nil {
			return nil, err
		}
		if err := refuseStamp(d, in.CardID); err != nil {
			return nil, err
		}
	}
	return s.aiNoted(ctx, in.CanvasID, "remove", in.CardID, func() (any, error) {
		return s.simple(ctx, in.CanvasID, event{"type": "remove_card", "cardId": in.CardID}, "card_id", in.CardID)
	})
}

func (s *svc) moveCard(ctx context.Context, raw json.RawMessage) (any, error) {
	var in struct {
		posIn
		CardID string `json:"card_id"`
	}
	if err := decode(raw, &in); err != nil {
		return nil, err
	}
	if in.X == nil || in.Y == nil {
		return nil, errors.New("옮길 좌표 x 와 y 를 모두 넣어 주세요")
	}
	// 없는 카드를 옮기면 서버가 말없이 넘기므로 먼저 카드가 있는지 본다.
	if id, err := s.canvasID(in.CanvasID); err == nil && uuidRe.MatchString(in.CardID) {
		d, err := s.get(ctx, id)
		if err != nil {
			return nil, err
		}
		found := false
		for _, c := range d.Cards {
			found = found || strings.EqualFold(str(c, "id"), in.CardID)
		}
		if !found {
			return nil, errors.New("그 card_id 의 카드가 이 페이지에 없습니다. open_canvas 로 다시 확인해 주세요")
		}
		if err := refuseStamp(d, in.CardID); err != nil {
			return nil, err
		}
	}
	out, err := s.simple(ctx, in.CanvasID, event{"type": "move_card", "cardId": in.CardID, "x": *in.X, "y": *in.Y}, "card_id", in.CardID)
	if err != nil {
		return nil, err
	}
	m := out.(map[string]any)
	m["card_id"], m["x"], m["y"] = in.CardID, *in.X, *in.Y
	return m, nil
}

func (s *svc) updateMemo(ctx context.Context, raw json.RawMessage) (any, error) {
	var in struct {
		CanvasID flexID `json:"canvas_id"`
		TargetID string `json:"target_id"`
		Text     string `json:"text"`
	}
	if err := decode(raw, &in); err != nil {
		return nil, err
	}
	id, err := s.canvasID(in.CanvasID)
	if err != nil {
		return nil, err
	}
	in.Text = prose.Tidy(in.Text)
	if err := errors.Join(needUUID("target_id", in.TargetID), checkMemo(in.Text)); err != nil {
		return nil, err
	}
	d, err := s.get(ctx, id)
	if err != nil {
		return nil, err
	}
	e, kind, err := memoEvent(d, id, in.TargetID, in.Text)
	if err != nil {
		return nil, err
	}
	resp, retried, err := s.post(ctx, id, []event{e})
	if err != nil {
		return nil, err
	}
	if resp.nothing([]event{e}) {
		return nil, errGone
	}
	out := result(id, resp, retried)
	out["target_id"], out["updated"] = in.TargetID, kind
	if !IsLocal(id) {
		if n := evidenceNote(d, "memo", in.TargetID, ""); n != "" {
			out["note"] = n
		}
	}
	return out, nil
}

func (s *svc) sendRaw(ctx context.Context, raw json.RawMessage) (any, error) {
	var in struct {
		CanvasID flexID  `json:"canvas_id"`
		Events   []event `json:"events"`
	}
	if err := decode(raw, &in); err != nil {
		return nil, err
	}
	id, err := s.canvasID(in.CanvasID)
	if err != nil {
		return nil, err
	}
	if len(in.Events) == 0 || len(in.Events) > maxEvents {
		return nil, fmt.Errorf("이벤트는 1건 이상 %d건 이하로 넣어 주세요", maxEvents)
	}
	var made []map[string]any
	for i, e := range in.Events {
		t, _ := e["type"].(string)
		if e == nil || t == "" {
			return nil, fmt.Errorf("%d번째 이벤트에 type 이 없습니다", i+1)
		}
		if t == "add_file" {
			// 경로와 줄 범위를 확인하는 전용 도구로만 올린다.
			return nil, errors.New("사내 자료 카드는 add_internal_file_card 로 올려 주세요")
		}
		if t == "set_marks" {
			return nil, errors.New("강조는 mark_card 로 남겨 주세요")
		}
		if t == "add_calc" {
			// 계산해 보고 오류가 없을 때만 올리는 전용 도구로만 올린다. telescope 페이지에는 올리지 않는다.
			if !IsLocal(id) {
				return nil, errors.New(errCalcServer)
			}
			return nil, errors.New("계산 카드는 add_calc_card 로 올려 주세요")
		}
		if t == "add_stamp" {
			// 도장은 사용자가 웹 화면에서 찍는다. 서버는 토큰 사용자의 이름으로 남기므로 stella 가 보내면 사용자가 찍은 것처럼 보인다.
			return nil, errors.New(errStampAdd)
		}
		if t == "add_summary" || t == "update_summary" {
			// AI 정리 카드는 telescope 웹 화면이 만든다. 이 도구가 그 자리를 쓰지 않는다.
			return nil, errors.New("AI 정리 카드는 telescope 웹 화면에서만 만듭니다. 고른 카드를 요약하려면 add_summary_memo 로 같은 모양의 메모를 붙여 주세요")
		}
		if t == "add_analyst_view" || t == "update_analyst_view" {
			// 애널리스트 의견 카드는 서버에서 만든 실행 결과를 가리켜야 하므로 start_analyst_view 로만 올린다.
			return nil, errors.New("애널리스트 의견 카드는 직접 올리지 않습니다. 사용자가 만들어 달라고 하면 start_analyst_view 로 서버에서 만들어 올려 주세요")
		}
		if t == "add_card" && IsDocTable(str(e, "tableId")) {
			// 원문 표 카드는 행을 확인하는 전용 도구로만 올린다. telescope 페이지에는 올리지 않는다(웹 화면이 그리지 못한다).
			if !IsLocal(id) {
				return nil, errors.New(errDocTableServer)
			}
			return nil, errors.New("원문 표 카드는 add_table_card 로 올려 주세요(고른 행이 표에 있는지 확인합니다)")
		}
		if t == "add_doc" && (e["unit"] != nil || e["quotes"] != nil || e["where"] != nil) {
			// 근거 대목은 원문에 글자 그대로 있는지 확인하는 전용 도구로만 담는다.
			return nil, errors.New("근거 대목을 담은 문서 카드는 add_document_card 에 unit 과 quotes 를 넣어 올려 주세요(구절이 원문에 있는지 확인합니다)")
		}
		// 만든 사람은 telescope 서버처럼 정해 둔 값만 쓴다(내 컴퓨터 페이지는 질문 메모만 사용자 이름을 적는다)
		delete(e, "createdBy")
		field := ""
		if addTypes[t] {
			field = "cardId"
		} else if t == "add_link" {
			field = "linkId"
		}
		if field != "" && e[field] == nil {
			u, err := newUUID()
			if err != nil {
				return nil, err
			}
			e[field] = u
			made = append(made, map[string]any{"index": i, "type": t, field: u})
		}
	}
	if !IsLocal(id) {
		// 도장을 옮기거나 지우는 이벤트는 서버가 본인 도장이면 받아 주므로 여기서 거절한다.
		var touched []string
		for _, e := range in.Events {
			if t, _ := e["type"].(string); t == "move_card" || t == "remove_card" {
				if cid, _ := e["cardId"].(string); cid != "" {
					touched = append(touched, cid)
				}
			}
		}
		if len(touched) > 0 {
			d, err := s.get(ctx, id)
			if err != nil {
				return nil, err
			}
			if err := refuseStamp(d, touched...); err != nil {
				return nil, err
			}
		}
	} else {
		// 원문 표 카드의 행은 올릴 때만 확인하므로, 이벤트로 행을 더하거나 기간 열을 정하지 않는다.
		var rowEdits []string
		for _, e := range in.Events {
			if t, _ := e["type"].(string); t == "add_rows" || t == "select_period" {
				rowEdits = append(rowEdits, str(e, "cardId"))
			}
		}
		if len(rowEdits) > 0 {
			d, err := s.get(ctx, id)
			if err != nil {
				return nil, err
			}
			for _, cid := range rowEdits {
				if c := findCard(d, cid); c != nil && IsDocTable(str(c, "tableId")) {
					return nil, errors.New("원문 표 카드의 행은 이벤트로 바꾸지 않습니다. 다른 행을 보이려면 remove_card 로 지우고 add_table_card 로 다시 올리고, 값 하나를 짚으려면 mark_card 를 씁니다")
				}
			}
		}
	}
	if err := s.place(ctx, id, in.Events); err != nil {
		return nil, err
	}
	resp, retried, err := s.post(ctx, id, in.Events)
	if err != nil {
		return nil, err
	}
	out := result(id, resp, retried)
	out["sent"] = len(in.Events)
	if resp.nothing(in.Events) {
		out["applied"] = false
		out["note"] = "서버가 아무것도 바꾸지 않았습니다. 대상 카드나 연결이 이미 지워졌을 수 있습니다. open_canvas 로 지금 상태를 확인해 주세요."
	}
	if len(made) > 0 {
		out["generated_ids"] = made
	}
	return out, nil
}

func (s *svc) addFile(ctx context.Context, raw json.RawMessage) (any, error) {
	var in struct {
		posIn
		Path string `json:"path"`
		From int    `json:"from"`
		To   int    `json:"to"`
	}
	if err := decode(raw, &in); err != nil {
		return nil, err
	}
	id, err := s.canvasID(in.CanvasID)
	if err != nil {
		return nil, err
	}
	if !IsLocal(id) {
		return nil, errors.New("사내 자료 카드는 내 컴퓨터 페이지에만 올릴 수 있습니다. 사용자에게 /new 로 내 컴퓨터 페이지를 만들거나 /page 로 내 컴퓨터 페이지를 골라 달라고 알려 주세요")
	}
	if in.From < 0 || in.To < 0 || (in.To > 0 && in.From > in.To) {
		return nil, errors.New("from 과 to 는 1부터 세는 줄 번호이고, from 이 to 보다 클 수 없습니다")
	}
	text, err := readInternal(s.local.InternalDir, in.Path)
	if err != nil {
		return nil, err
	}
	lines := strings.Count(text, "\n") + 1
	if in.From > lines {
		return nil, fmt.Errorf("이 파일은 %d줄이라 %d번째 줄부터 담을 수 없습니다", lines, in.From)
	}
	e := event{"type": "add_file", "path": strings.TrimSpace(in.Path)}
	if in.From > 0 {
		e["from"] = in.From
	}
	if in.To > 0 {
		e["to"] = min(in.To, lines)
	}
	return s.addCard(ctx, in.posIn, e)
}

// webAINote 는 웹 AI 카드에 붙여 에이전트에게 알리는 말이다. telescope 웹 화면의 AI 가 만든 글이라 근거로 쓰지 않는다.
var webAINote = map[string]string{
	"summary":      "telescope 웹 화면의 요약 AI 가 만든 AI 정리 카드입니다(이 도구가 만든 것이 아닙니다). 근거로 인용하지 말고, 이어진 근거 카드를 직접 읽어 확인하세요.",
	"analyst_view": "telescope 의 애널리스트 Agent(예측모델 Jupeter 와 웹 AI)가 만든 투자의견 카드입니다. 글은 의견의 제목뿐이고, 투자의견과 목표가 방향의 확률은 get_analyst_view 로 읽습니다. 참고 의견일 뿐이니 근거로 인용하지 말고, 이어진 카드를 직접 읽어 확인하세요.",
}

// IsWebAI 는 telescope 웹 화면의 AI 가 만든 카드 종류인지 본다.
func IsWebAI(kind string) bool { return webAINote[kind] != "" }

// errSummaryMemo 는 telescope 가 웹 AI 카드에 닿은 선에 메모를 받지 않아서(#630, #657) 미리 알리는 말이다.
var errSummaryMemo = errors.New("웹 AI 카드(AI 정리, 애널리스트 의견)에 닿은 선에는 메모를 달 수 없습니다. 선만 잇거나, 상대 카드의 카드 메모로 적어 주세요")

// touchesSummary 는 두 카드 가운데 웹 AI 카드가 있는지 본다.
func touchesSummary(d *detail, a, b string) bool {
	for _, c := range d.Cards {
		id := str(c, "id")
		if IsWebAI(str(c, "kind")) && (strings.EqualFold(id, a) || strings.EqualFold(id, b)) {
			return true
		}
	}
	return false
}

// 웹 화면은 웹 AI 카드마다 근거(메모 없는 선으로 이어진 AI 가 아닌 카드와, 그중 비교·시각화 카드의 원본 표)를 기억해 두고,
// 그 범위의 카드나 선이 바뀌면 "근거 바뀜"을 보인다(telescope frontend summaryCard.ts 의 summarySources, evidenceScope,
// evidenceOf, evidenceLinkChanges). evidenceNote 는 같은 규칙으로, 조작 전 페이지(d)에서 이번 조작이 그 범위에 닿는지 본다.
const evidenceMsg = "웹 AI 카드(AI 정리, 애널리스트 의견)의 근거를 바꿨습니다. telescope 웹 화면에서는 그 카드에 \"근거 바뀜\"이 보일 수 있으니, 사용자에게 알려 주세요."

// isEvidenceLink 는 웹 AI 카드와 AI 가 아닌 카드를 잇는 메모 없는 선인지 본다.
func isEvidenceLink(kinds map[string]string, a, b string, memo *string) bool {
	if memo != nil && strings.TrimSpace(*memo) != "" {
		return false
	}
	ka, okA := kinds[strings.ToLower(a)]
	kb, okB := kinds[strings.ToLower(b)]
	return okA && okB && IsWebAI(ka) != IsWebAI(kb)
}

// evidenceScope 는 페이지의 모든 웹 AI 카드의 근거 범위(카드 ID, 소문자)와 카드 종류를 돌려준다.
func evidenceScope(d *detail) (scope map[string]bool, kinds map[string]string) {
	kinds = map[string]string{}
	byID := map[string]map[string]any{}
	for _, c := range d.Cards {
		id := strings.ToLower(str(c, "id"))
		kinds[id], byID[id] = str(c, "kind"), c
	}
	scope = map[string]bool{}
	for _, l := range d.Links {
		if !isEvidenceLink(kinds, l.Source, l.Target, l.Memo) {
			continue
		}
		src := strings.ToLower(l.Source)
		if IsWebAI(kinds[src]) {
			src = strings.ToLower(l.Target)
		}
		scope[src] = true
		if k := kinds[src]; k == "compare" || k == "chart" {
			if xs, ok := byID[src]["sources"].([]any); ok {
				for _, x := range xs {
					if sid, ok := x.(string); ok && kinds[strings.ToLower(sid)] != "" {
						scope[strings.ToLower(sid)] = true
					}
				}
			}
		}
	}
	return scope, kinds
}

// evidenceNote 는 조작(op: link, unlink, remove, memo)이 웹 AI 카드의 근거 범위에 닿으면 알림을 돌려준다. 해당 없으면 빈 글이다.
// link 는 a, b 를 잇는 것, unlink 는 선 a 를 끊는 것, remove 는 카드 a 를 지우는 것, memo 는 카드나 선 a 의 메모를 고치는 것이다.
func evidenceNote(d *detail, op, a, b string) string {
	if d == nil {
		return ""
	}
	scope, kinds := evidenceScope(d)
	a, b = strings.ToLower(a), strings.ToLower(b)
	hit := false
	switch op {
	case "link":
		already := false
		for _, l := range d.Links {
			s, t := strings.ToLower(l.Source), strings.ToLower(l.Target)
			already = already || ((s == a && t == b) || (s == b && t == a)) && isEvidenceLink(kinds, s, t, l.Memo)
		}
		hit = (isEvidenceLink(kinds, a, b, nil) && !already) || (scope[a] && scope[b])
	case "unlink":
		for _, l := range d.Links {
			if strings.EqualFold(l.ID, a) {
				hit = isEvidenceLink(kinds, l.Source, l.Target, l.Memo) || (scope[strings.ToLower(l.Source)] && scope[strings.ToLower(l.Target)])
			}
		}
	case "remove":
		hit = scope[a] // 웹 AI 카드 자신을 지우면 근거 바뀜을 보일 카드가 없다
	case "memo":
		hit = scope[a] // 카드 메모와 메모 카드의 본문은 근거 내용이다
		for _, l := range d.Links {
			if strings.EqualFold(l.ID, a) {
				hit = scope[strings.ToLower(l.Source)] && scope[strings.ToLower(l.Target)]
			}
		}
	}
	if !hit {
		return ""
	}
	return evidenceMsg
}

// memoEvent 는 카드나 연결 하나의 글을 고치는 이벤트를 만든다. 메모 카드는 본문, 다른 카드는 카드 메모, 연결은 선 메모다.
// kind 는 무엇을 고쳤는지 사람이 읽는 이름이다.
func memoEvent(d *detail, id, target, text string) (event, string, error) {
	for _, c := range d.Cards {
		if !strings.EqualFold(str(c, "id"), target) {
			continue
		}
		if IsStamp(str(c, "kind")) {
			return nil, "", errors.New("도장에는 메모를 달 수 없습니다. 도장 옆의 카드나 메모 카드에 적어 주세요")
		}
		if str(c, "kind") == "memo" {
			if strings.TrimSpace(text) == "" {
				return nil, "", errors.New("메모 카드의 글은 비울 수 없습니다. 메모를 없애려면 remove_card 를 써 주세요")
			}
			return event{"type": "edit_memo", "cardId": target, "text": text, "baseVersion": int(num(c, "textVersion"))}, "메모 카드 본문", nil
		}
		return event{"type": "set_card_memo", "cardId": target, "text": text, "baseVersion": int(num(c, "memoVersion"))}, "카드 메모", nil
	}
	for _, l := range d.Links {
		if strings.EqualFold(l.ID, target) {
			if strings.TrimSpace(text) != "" && !IsLocal(id) && touchesSummary(d, l.Source, l.Target) {
				return nil, "", errSummaryMemo
			}
			return event{"type": "set_link_memo", "linkId": target, "text": text, "baseVersion": l.MemoVersion}, "선 메모", nil
		}
	}
	return nil, "", errNoTarget
}

var errNoTarget = errors.New("그 ID 의 카드나 연결이 이 페이지에 없습니다. open_canvas 로 다시 확인해 주세요")
