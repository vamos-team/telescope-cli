package canvas

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"unicode/utf8"
)

// 강조: 내 컴퓨터 페이지의 카드에 "여기를 눈여겨봐 주세요" 표시를 남긴다.
// 표의 행(row), 사내 자료의 줄(line), 카드에 보이는 낱말이나 구절(text), 문서 원문의 대목(text + unit)을
// 형광펜(mark)이나 굵게(bold)로 칠한다. 사용자(user)가 칠한 것과 에이전트(stella)가 짚은 것을 따로 둔다.
// telescope 페이지에는 이런 표시를 담을 자리가 없어 내 컴퓨터 페이지에서만 된다.

const (
	maxMarks    = 100 // 한 카드에 한 사람이 남기는 강조 수
	maxMarkText = 300
	maxMarkNote = 300
)

type markIn struct {
	Row   *int   `json:"row"`
	Line  *int   `json:"line"`
	Text  string `json:"text"`
	Unit  string `json:"unit"`
	Where string `json:"where"`
	Style string `json:"style"`
	Note  string `json:"note"`
}

func (m markIn) key() string {
	switch {
	case m.Row != nil:
		return fmt.Sprintf("r%d", *m.Row)
	case m.Line != nil:
		return fmt.Sprintf("l%d", *m.Line)
	}
	return "t" + normUnit(m.Unit) + "\x00" + strings.TrimSpace(m.Text)
}

// normUnit 은 문서 단위 번호를 "p11" 모양으로 맞춘다("22#p11", " p11" 도 같은 단위로 본다).
func normUnit(u string) string {
	u = strings.TrimSpace(u)
	if i := strings.LastIndex(u, "#"); i >= 0 {
		u = u[i+1:]
	}
	return strings.TrimSpace(u)
}

// readMarks 는 이벤트나 카드에 담긴 강조 목록을 읽는다.
func readMarks(raw any) ([]markIn, error) {
	if raw == nil {
		return nil, nil
	}
	b, err := json.Marshal(raw)
	if err != nil {
		return nil, err
	}
	var out []markIn
	if err := json.Unmarshal(b, &out); err != nil {
		return nil, errors.New("강조 목록을 읽지 못했습니다. [{\"row\":3}, {\"text\":\"영업이익\"}] 모양으로 넣어 주세요")
	}
	return out, nil
}

// cleanMarks 는 카드 c 에 남길 강조를 확인하고 저장할 모양으로 바꾼다. 같은 자리를 가리키는 것은 뒤의 것이 이긴다.
func cleanMarks(c map[string]any, raw any, who string) ([]any, error) {
	in, err := readMarks(raw)
	if err != nil {
		return nil, err
	}
	kind := str(c, "kind")
	seen := map[string]int{}
	var out []any
	for i, m := range in {
		n := 0
		if m.Row != nil {
			n++
		}
		if m.Line != nil {
			n++
		}
		m.Text = strings.TrimSpace(m.Text)
		if m.Text != "" {
			n++
		}
		if n != 1 {
			return nil, fmt.Errorf("%d번째 강조에는 row, line, text 가운데 하나만 넣어 주세요", i+1)
		}
		st := m.Style
		if st == "" {
			st = "mark"
		}
		if st != "mark" && st != "bold" {
			return nil, fmt.Errorf("%d번째 강조의 style 은 mark(형광펜) 또는 bold(굵게)입니다", i+1)
		}
		v := map[string]any{"style": st, "by": who}
		switch {
		case m.Row != nil:
			if kind != "table" {
				return nil, fmt.Errorf("%d번째 강조: 행(row)은 표 카드(공시 표, 원문 표)에만 칠할 수 있습니다", i+1)
			}
			if *m.Row < 0 {
				return nil, fmt.Errorf("%d번째 강조의 row 는 0 이상이어야 합니다", i+1)
			}
			v["row"] = *m.Row
		case m.Line != nil:
			if kind != "file" {
				return nil, fmt.Errorf("%d번째 강조: 줄(line)은 사내 자료 카드에만 칠할 수 있습니다", i+1)
			}
			if *m.Line < 1 {
				return nil, fmt.Errorf("%d번째 강조의 line 은 1 이상이어야 합니다", i+1)
			}
			v["line"] = *m.Line
		default:
			if utf8.RuneCountInString(m.Text) > maxMarkText {
				return nil, fmt.Errorf("%d번째 강조의 글은 %d자까지입니다", i+1, maxMarkText)
			}
			v["text"] = m.Text
			if u := normUnit(m.Unit); u != "" {
				if kind != "doc" {
					return nil, fmt.Errorf("%d번째 강조: 원문 대목(unit)은 문서 카드에만 남길 수 있습니다", i+1)
				}
				v["unit"] = cut(u, 40)
				if w := strings.TrimSpace(m.Where); w != "" {
					v["where"] = cut(w, 120)
				}
			}
		}
		if note := strings.TrimSpace(m.Note); note != "" {
			if utf8.RuneCountInString(note) > maxMarkNote {
				return nil, fmt.Errorf("%d번째 강조의 note 는 %d자까지입니다", i+1, maxMarkNote)
			}
			v["note"] = note
		}
		k := m.key()
		if j, ok := seen[k]; ok {
			out[j] = v
			continue
		}
		seen[k] = len(out)
		out = append(out, v)
	}
	if len(out) > maxMarks {
		return nil, fmt.Errorf("한 카드에 남기는 강조는 %d개까지입니다", maxMarks)
	}
	return out, nil
}

// setMarks 는 카드 c 에서 who 가 남긴 강조를 marks 로 바꾼다(다른 사람의 강조는 그대로 둔다).
func setMarks(c map[string]any, who string, marks []any) {
	var keep []any
	if xs, ok := c["marks"].([]any); ok {
		for _, x := range xs {
			if m, ok := x.(map[string]any); ok && str(m, "by") != who {
				keep = append(keep, m)
			}
		}
	}
	keep = append(keep, marks...)
	if len(keep) == 0 {
		delete(c, "marks")
	} else {
		c["marks"] = keep
	}
}

// applyMarks 는 set_marks 이벤트를 카드에 반영한다. mode 가 add 면 그 사람의 강조에 더하고(같은 자리는 새 것이 이김),
// remove 면 marks 와 같은 자리를 가리키는 강조를 빼고, 비었거나 replace 면 marks 로 바꾼다.
// 더하기와 빼기를 페이지 잠금 안에서 하므로, 화면과 에이전트가 거의 같은 때 칠해도 서로의 것을 지우지 않는다.
func applyMarks(d *detail, e event) (bool, error) {
	c := findCard(d, str(e, "cardId"))
	if c == nil {
		return false, nil
	}
	who := str(e, "by")
	if who != "user" && who != "stella" {
		return false, errors.New("set_marks 의 by 는 user 또는 stella 여야 합니다")
	}
	var cur []any
	if xs, ok := c["marks"].([]any); ok {
		for _, x := range xs {
			if m, ok := x.(map[string]any); ok && str(m, "by") == who {
				cur = append(cur, m)
			}
		}
	}
	list := e["marks"]
	switch str(e, "mode") {
	case "", "replace":
	case "add":
		in, err := readMarks(list)
		if err != nil {
			return false, err
		}
		all := make([]any, 0, len(cur)+len(in))
		all = append(all, cur...)
		for _, m := range in {
			all = append(all, m)
		}
		list = all
	case "remove":
		in, err := readMarks(list)
		if err != nil {
			return false, err
		}
		drop := map[string]bool{}
		for _, m := range in {
			drop[m.key()] = true
		}
		keep := []any{}
		for _, x := range cur {
			if !drop[mm2in(x.(map[string]any)).key()] {
				keep = append(keep, x)
			}
		}
		list = keep
	default:
		return false, errors.New("set_marks 의 mode 는 add, remove, replace 가운데 하나입니다")
	}
	marks, err := cleanMarks(c, list, who)
	if err != nil {
		return false, err
	}
	before, _ := json.Marshal(c["marks"])
	setMarks(c, who, marks)
	after, _ := json.Marshal(c["marks"])
	return string(before) != string(after), nil
}

// marksView 는 open_canvas 에 보일 강조 목록이다.
func marksView(c map[string]any) []map[string]any {
	xs, _ := c["marks"].([]any)
	var out []map[string]any
	for _, x := range xs {
		m, ok := x.(map[string]any)
		if !ok {
			continue
		}
		v := map[string]any{}
		for _, k := range []string{"row", "line", "text", "unit", "where", "style", "note"} {
			if m[k] != nil && m[k] != "" {
				v[k] = m[k]
			}
		}
		if str(m, "by") == "stella" {
			v["by"] = "stella(에이전트)"
		} else {
			v["by"] = "사용자"
		}
		out = append(out, v)
	}
	return out
}

func (s *svc) markCard(ctx context.Context, raw json.RawMessage) (any, error) {
	var in struct {
		CanvasID flexID   `json:"canvas_id"`
		CardID   string   `json:"card_id"`
		Marks    []markIn `json:"marks"`
		Replace  bool     `json:"replace"`
		Clear    bool     `json:"clear"`
	}
	if err := decode(raw, &in); err != nil {
		return nil, err
	}
	id, err := s.canvasID(in.CanvasID)
	if err != nil {
		return nil, err
	}
	if !IsLocal(id) {
		return nil, errors.New("강조 표시는 내 컴퓨터 페이지(번호가 L 로 시작)에서만 남길 수 있습니다. telescope 페이지에는 담을 자리가 없으니, 답이나 보고서에서 근거로 짚어 주세요")
	}
	if err := needUUID("card_id", in.CardID); err != nil {
		return nil, err
	}
	if !in.Clear && len(in.Marks) == 0 {
		return nil, errors.New("칠할 곳을 marks 에 하나 이상 넣어 주세요. 에이전트가 남긴 강조를 모두 지우려면 clear 를 true 로 넣습니다")
	}
	d, err := s.get(ctx, id)
	if err != nil {
		return nil, err
	}
	c := findCard(d, in.CardID)
	if c == nil {
		return nil, errGone
	}
	// 문서 원문의 대목은 telescope 에서 그 단위를 읽어 글자 그대로 있는지 확인한다.
	for i := range in.Marks {
		m := &in.Marks[i]
		if strings.TrimSpace(m.Unit) == "" {
			continue
		}
		if str(c, "kind") != "doc" {
			return nil, fmt.Errorf("%d번째 강조: 원문 대목(unit)은 문서 카드에만 남길 수 있습니다", i+1)
		}
		where, err := s.checkPassage(ctx, str(c, "docId"), m.Unit, m.Text)
		if err != nil {
			return nil, fmt.Errorf("%d번째 강조: %v", i+1, err)
		}
		m.Where = where
	}
	var list []markIn
	mode := "add" // 더하기는 페이지 잠금 안에서 지금 강조에 더한다(읽은 뒤 사용자가 바꾼 것을 덮지 않게)
	if in.Clear || in.Replace {
		mode = "replace"
	}
	if !in.Clear {
		list = in.Marks
	}
	marks, err := cleanMarks(c, list, "stella") // 보내기 전에 확인한다(카드 종류, 글 길이 등)
	if err != nil {
		return nil, err
	}
	events := []event{{"type": "set_marks", "cardId": in.CardID, "by": "stella", "mode": mode, "marks": marks}}
	prev := ""
	if snap := s.recall(id); snap != nil {
		prev = sameForm(snap.Cards[strings.ToLower(in.CardID)].Props)
	}
	resp, retried, err := s.post(ctx, id, events)
	if err != nil {
		return nil, err
	}
	n := s.knowMarks(ctx, id, in.CardID, prev, events[0])
	out := result(id, resp, retried)
	out["card_id"] = in.CardID
	out["stella_marks"] = n
	if resp.nothing(events) {
		out["note"] = "바뀐 것이 없습니다. 같은 강조가 이미 있습니다."
	} else {
		out["note"] = "사용자는 브라우저 화면(대화 화면의 /open, 터미널의 stella page open)에서 칠한 곳과 note 를 봅니다. 사용자가 칠한 강조는 그대로 두었습니다."
	}
	return out, nil
}

func mm2in(m map[string]any) markIn {
	var v markIn
	if f, ok := toFloat(m["row"]); ok {
		n := int(f)
		v.Row = &n
	}
	if f, ok := toFloat(m["line"]); ok {
		n := int(f)
		v.Line = &n
	}
	v.Text, v.Unit, v.Where, v.Style, v.Note = str(m, "text"), str(m, "unit"), str(m, "where"), str(m, "style"), str(m, "note")
	return v
}

// checkPassage 는 문서의 한 단위에 text 가 글자 그대로 있는지 보고, 그 단위가 어디인지(제목과 쪽) 돌려준다.
func (s *svc) checkPassage(ctx context.Context, docID, unit, text string) (string, error) {
	text = strings.TrimSpace(text)
	if strings.TrimSpace(unit) == "" || text == "" {
		if _, err := strconv.ParseInt(docID, 10, 64); err != nil {
			return "", errNoPassage
		}
		return "", errors.New("원문 대목에는 unit 과 text 를 함께 넣어 주세요")
	}
	body, where, err := s.unitBody(ctx, docID, unit)
	if err != nil {
		return "", err
	}
	if !hasPassage(body, text) {
		return "", fmt.Errorf("\"%s\" 는 이 단위(%s)의 원문에 없습니다. get_document_unit 으로 읽은 글자 그대로 넣어 주세요", cut(text, 40), normUnit(unit))
	}
	return where, nil
}

var errNoPassage = errors.New("이 문서는 telescope 에 원문 대목이 없어(뉴스 등) 대목을 짚을 수 없습니다. 낱말만 text 로 칠해 주세요")

// unitBody 는 문서의 한 단위를 읽어 판독 표시를 뗀 본문과, 그 단위가 어디인지(쪽과 제목)를 돌려준다.
func (s *svc) unitBody(ctx context.Context, docID, unit string) (body, where string, err error) {
	n, err := strconv.ParseInt(strings.TrimSpace(docID), 10, 64)
	if err != nil || n <= 0 {
		return "", "", errNoPassage
	}
	unit = normUnit(unit)
	if unit == "" {
		return "", "", errors.New("unit 을 넣어 주세요")
	}
	var u struct {
		Title string `json:"title"`
		Page  *int   `json:"page"`
		Text  string `json:"text"`
	}
	if err := s.c.Do(ctx, http.MethodGet, fmt.Sprintf("/api/v1/documents/%d/units/%s", n, url.PathEscape(unit)), nil, nil, &u); err != nil {
		return "", "", explain(err)
	}
	body = strings.ReplaceAll(u.Text, vlmMark+" ", "")
	body = strings.ReplaceAll(body, vlmMark, "")
	where = strings.TrimSpace(u.Title)
	if u.Page != nil {
		where = strings.TrimSpace(fmt.Sprintf("%d쪽 %s", *u.Page, where))
	}
	if where == "" {
		where = unit
	}
	return body, where, nil
}

// hasPassage 는 본문에 text 가 글자 그대로 있는지 본다. 줄바꿈과 겹친 빈칸의 차이는 봐준다.
func hasPassage(body, text string) bool {
	return strings.Contains(body, text) || strings.Contains(squash(body), squash(text))
}

// vlmMark 는 그림을 모델이 읽어 적은 글에 telescope 가 붙인 표시다.
const vlmMark = "[VLM 판독, 확인 필요]"

// squash 는 줄바꿈과 겹친 빈칸을 한 칸으로 줄인다(원문이 줄을 바꿔 적힌 대목도 찾도록).
func squash(s string) string { return strings.Join(strings.Fields(s), " ") }

// knowMarks 는 에이전트가 방금 한 강조 조작을 비교 기준에도 똑같이 적용하고, 카드에 남은 에이전트의 강조 수를 돌려준다.
// 기준(prev)에 같은 조작을 적용해야, 그 전후에 사용자가 같은 카드에서 칠하거나 에이전트의 강조를 지운 것을
// canvas_changes 가 그대로 알릴 수 있다. 기준이 없거나 이미 "모름"이면 그대로 둔다.
func (s *svc) knowMarks(ctx context.Context, id, cardID, prev string, e event) int {
	d, err := s.get(ctx, id)
	if err != nil {
		return 0
	}
	c := findCard(d, cardID)
	if c == nil {
		return 0
	}
	n := 0
	if xs, ok := c["marks"].([]any); ok {
		for _, x := range xs {
			if m, ok := x.(map[string]any); ok && str(m, "by") == "stella" {
				n++
			}
		}
	}
	var base map[string]any
	if prev == "" || prev == ownProps || json.Unmarshal([]byte(prev), &base) != nil {
		return n
	}
	snap := s.recall(id)
	if snap == nil {
		return n
	}
	cid := strings.ToLower(cardID)
	sc, ok := snap.Cards[cid]
	if !ok {
		return n
	}
	base["id"], base["kind"] = cardID, str(c, "kind")
	if _, err := applyMarks(&detail{Cards: []map[string]any{base}}, e); err != nil {
		return n
	}
	sc.Props = propsOf(base)
	snap.Cards[cid] = sc
	s.remember(snap)
	return n
}
