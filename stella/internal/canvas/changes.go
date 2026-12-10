package canvas

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"time"
)

// snapshot 은 마지막으로 읽은 페이지 상태다. canvas_changes 가 지금 상태와 견준다.
type snapshot struct {
	Server       string              `json:"server"` // 읽어 온 서버 주소. 다른 서버의 같은 번호와 섞이지 않게 한다
	CanvasID     string              `json:"canvas_id"`
	Name         string              `json:"name"`
	LastSeq      int64               `json:"last_seq"`
	ReadAt       string              `json:"read_at"`
	ActivityMark string              `json:"activity_mark"` // 읽을 때 가장 최근이던 활동의 시각
	NoActivities bool                `json:"no_activities"` // 읽을 때 활동 기록을 받지 못했다(기준 시각을 모른다)
	Cards        map[string]snapCard `json:"cards"`
	Links        map[string]snapLink `json:"links"`
}

type snapCard struct {
	Kind  string  `json:"kind"`
	X     float64 `json:"x"`
	Y     float64 `json:"y"`
	Label string  `json:"label"` // 표 번호, 문서 번호, 대시보드 칸 이름
	Text  string  `json:"text"`  // 메모 카드 본문
	Memo  string  `json:"memo"`  // 카드에 붙은 메모
	Props string  `json:"props"` // 나머지 내용(행, 열, 고친 값, 원본 목록 등)
	By    string  `json:"by"`    // 만든 사람
}

type snapLink struct {
	Source string `json:"source"`
	Target string `json:"target"`
	Memo   string `json:"memo"`
}

// 시험에서 바꿔 끼울 수 있게 변수로 둔다.
var cacheDir = os.UserCacheDir

func now() string { return time.Now().UTC().Format(time.RFC3339) }

// snapPath 는 마지막으로 읽은 상태를 둘 파일이다. 내 컴퓨터 페이지는 메모에 사내 자료가 들어갈 수 있어
// 캐시 폴더가 아니라 페이지 파일 옆에 둔다.
func (s *svc) snapPath(id string) (string, error) {
	if IsLocal(id) {
		if s.local.Dir == "" {
			return "", errors.New(errNoLocal)
		}
		return filepath.Join(s.local.Dir, id+".seen.json"), nil
	}
	return cachePath(id)
}

// origin 은 상태를 읽어 온 곳이다. 다른 서버의 같은 번호와 섞이지 않게 한다.
func (s *svc) origin(id string) string {
	if IsLocal(id) {
		return "local"
	}
	return s.c.BaseURL
}

func cachePath(id string) (string, error) {
	dir, err := cacheDir()
	if err != nil {
		return "", err
	}
	return filepath.Join(dir, "stella", "canvas-"+id+".json"), nil
}

// contentProps 는 카드의 내용으로 견주는 필드다(행, 열, 고른 기간, 고친 값, 정렬, 원본 목록 등).
// 아는 필드만 본다. 서버가 카드에 새 칸을 더해도(만든 곳 createdSource, 카드 구성 번호 cardPlanRunId 등)
// 내용이 바뀐 것으로 잘못 알리지 않게 하기 위해서다.
var contentProps = []string{"tableId", "docId", "panel", "rows", "cols", "vcol", "edits", "sort", "sources", "path", "from", "to", "marks", "spec", "stamp", "unit", "quotes"}

// propsOf 는 카드에서 내용 필드만 골라 한 줄로 만든다. 값이 없는 필드는 뺀다.
func propsOf(c map[string]any) string {
	rest := map[string]any{}
	for _, k := range contentProps {
		if v, ok := c[k]; ok && v != nil {
			rest[k] = v
		}
	}
	b, _ := json.Marshal(rest)
	return string(b)
}

// sameForm 은 예전에 저장해 둔 props 를 지금 방식으로 맞춘다. 예전에는 모르는 필드까지 모두 담았기 때문에,
// 그대로 견주면 서버가 칸을 더한 것만으로 모든 카드가 달라진 것처럼 보인다.
func sameForm(props string) string {
	if props == "" || props == ownProps {
		return props
	}
	var m map[string]any
	if json.Unmarshal([]byte(props), &m) != nil {
		return props
	}
	return propsOf(m)
}

func snapshotOf(id string, d *detail) *snapshot {
	s := &snapshot{CanvasID: id, Name: d.Meta.Name, LastSeq: d.LastSeq, ReadAt: now(),
		Cards: map[string]snapCard{}, Links: map[string]snapLink{}}
	for _, c := range d.Cards {
		props := propsOf(c)
		label := str(c, "tableId")
		if label == "" {
			label = str(c, "docId")
		}
		if label == "" {
			label = str(c, "panel")
		}
		if label == "" {
			label = str(c, "path")
		}
		if label == "" && str(c, "kind") == "calc" {
			label = str(c, "title")
		}
		if label == "" && IsStamp(str(c, "kind")) {
			label = "\"" + StampName(str(c, "stamp")) + "\""
		}
		s.Cards[strings.ToLower(str(c, "id"))] = snapCard{Kind: str(c, "kind"), X: num(c, "x"), Y: num(c, "y"), Label: label,
			Text: str(c, "text"), Memo: str(c, "memo"), Props: props, By: personOf(c["createdBy"])}
	}
	for _, l := range d.Links {
		memo := ""
		if l.Memo != nil {
			memo = *l.Memo
		}
		s.Links[strings.ToLower(l.ID)] = snapLink{Source: strings.ToLower(l.Source), Target: strings.ToLower(l.Target), Memo: memo}
	}
	return s
}

// remember 는 읽은 상태를 메모리와 파일에 둔다. 파일 쓰기 실패는 넘어간다(메모리에는 남는다).
func (s *svc) remember(snap *snapshot) {
	snap.Server = s.origin(snap.CanvasID)
	s.mu.Lock()
	s.seen[snap.CanvasID] = snap
	s.mu.Unlock()
	p, err := s.snapPath(snap.CanvasID)
	if err != nil {
		return
	}
	b, err := json.Marshal(snap)
	if err != nil || os.MkdirAll(filepath.Dir(p), 0o700) != nil {
		return
	}
	tmp := p + ".tmp"
	if os.WriteFile(tmp, b, 0o600) == nil {
		_ = os.Rename(tmp, p)
	}
}

// recall 은 이전에 읽은 상태를 메모리, 없으면 파일에서 찾는다.
func (s *svc) recall(id string) *snapshot {
	s.mu.Lock()
	snap := s.seen[id]
	s.mu.Unlock()
	if snap != nil {
		return snap
	}
	p, err := s.snapPath(id)
	if err != nil {
		return nil
	}
	b, err := os.ReadFile(p)
	if err != nil {
		return nil
	}
	snap = &snapshot{}
	if json.Unmarshal(b, snap) != nil || snap.CanvasID != id || snap.Server != s.origin(id) {
		return nil
	}
	if snap.Cards == nil {
		snap.Cards = map[string]snapCard{}
	}
	if snap.Links == nil {
		snap.Links = map[string]snapLink{}
	}
	return snap
}

// applyOwn 은 stella 가 방금 보낸 이벤트를 기억한 상태에 반영한다.
// 그래야 canvas_changes 가 stella 자신이 한 일을 남이 바꾼 것처럼 알리지 않는다.
func (s *svc) applyOwn(id string, events []event) {
	old := s.recall(id)
	if old == nil {
		return
	}
	snap := *old
	snap.Cards = map[string]snapCard{}
	for k, v := range old.Cards {
		snap.Cards[k] = v
	}
	snap.Links = map[string]snapLink{}
	for k, v := range old.Links {
		snap.Links[k] = v
	}
	for _, e := range events {
		t, _ := e["type"].(string)
		cid := strings.ToLower(str(e, "cardId"))
		lid := strings.ToLower(str(e, "linkId"))
		x, _ := toFloat(e["x"])
		y, _ := toFloat(e["y"])
		switch t {
		case "add_card":
			snap.Cards[cid] = snapCard{Kind: "table", X: x, Y: y, Label: str(e, "tableId"), Props: ownProps}
		case "add_doc":
			snap.Cards[cid] = snapCard{Kind: "doc", X: x, Y: y, Label: str(e, "docId"), Props: ownProps}
		case "add_dash":
			snap.Cards[cid] = snapCard{Kind: "dash", X: x, Y: y, Label: str(e, "panel"), Props: ownProps}
		case "add_memo":
			snap.Cards[cid] = snapCard{Kind: "memo", X: x, Y: y, Text: str(e, "text"), Props: ownProps}
		case "add_analyst_view":
			snap.Cards[cid] = snapCard{Kind: "analyst_view", X: x, Y: y, Text: str(e, "text"), Props: ownProps}
		case "add_file":
			snap.Cards[cid] = snapCard{Kind: "file", X: x, Y: y, Label: str(e, "path"), Props: ownProps}
		case "add_calc":
			snap.Cards[cid] = snapCard{Kind: "calc", X: x, Y: y, Label: str(e, "title"), Props: ownProps}
		case "create_compare":
			kind := "compare"
			if str(e, "view") == "chart" {
				kind = "chart"
			}
			snap.Cards[cid] = snapCard{Kind: kind, X: x, Y: y, Props: ownProps}
		case "move_card":
			if c, ok := snap.Cards[cid]; ok {
				c.X, c.Y = x, y
				snap.Cards[cid] = c
			}
		case "edit_memo":
			if c, ok := snap.Cards[cid]; ok {
				c.Text = str(e, "text")
				snap.Cards[cid] = c
			}
		case "set_card_memo":
			if c, ok := snap.Cards[cid]; ok {
				c.Memo = strings.TrimSpace(str(e, "text"))
				if c.Memo != "" {
					c.Memo = str(e, "text")
				}
				snap.Cards[cid] = c
			}
		case "add_rows", "remove_row", "select_period", "sort_card", "edit_cell", "revert_card", "set_marks":
			if c, ok := snap.Cards[cid]; ok {
				c.Props = ownProps
				snap.Cards[cid] = c
			}
		case "remove_card":
			delete(snap.Cards, cid)
			for k, l := range snap.Links {
				if l.Source == cid || l.Target == cid {
					delete(snap.Links, k)
				}
			}
			for k, c := range snap.Cards {
				if c.Kind == "compare" || c.Kind == "chart" {
					c.Props = ownProps
					snap.Cards[k] = c
				}
			}
		case "clear_cards":
			snap.Cards = map[string]snapCard{}
			snap.Links = map[string]snapLink{}
		case "add_link":
			src, dst := strings.ToLower(str(e, "source")), strings.ToLower(str(e, "target"))
			_, a := snap.Cards[src]
			_, b := snap.Cards[dst]
			if a && b {
				snap.Links[lid] = snapLink{Source: src, Target: dst}
			}
		case "set_link_memo":
			if l, ok := snap.Links[lid]; ok {
				l.Memo = str(e, "text")
				if strings.TrimSpace(l.Memo) == "" {
					l.Memo = ""
				}
				snap.Links[lid] = l
			}
		case "remove_link":
			delete(snap.Links, lid)
		}
	}
	s.remember(&snap)
}

// ownProps 는 stella 가 직접 바꿔 서버가 정리한 내용을 아직 모르는 카드의 표시다. 이런 카드는 내용 변경으로 알리지 않는다.
const ownProps = "?"

var kindName = map[string]string{"table": "공시 표 카드", "doc": "자료 카드", "dash": "대시보드 카드",
	"memo": "메모 카드", "compare": "비교 카드", "chart": "시각화 카드", "file": "사내 자료 카드", "calc": "계산 카드",
	"summary": "웹 AI 정리 카드", "analyst_view": "애널리스트 의견 카드(모델 기반 참고 의견)", "stamp": "도장"}

func describe(id string, c snapCard) string {
	name := kindName[c.Kind]
	if c.Kind == "table" && IsDocTable(c.Label) {
		name = "원문 표 카드"
	}
	if name == "" {
		name = c.Kind + " 카드"
	}
	switch {
	case c.Label != "":
		name += " " + c.Label
	case c.Kind == "memo" && c.Text != "":
		r := []rune(strings.Join(strings.Fields(c.Text), " "))
		if len(r) > 30 {
			r = append(r[:30], '…')
		}
		name += " \"" + string(r) + "\""
	}
	return name + " [" + id + "]"
}

func parseTime(s string) (time.Time, bool) {
	for _, layout := range []string{"2006-01-02T15:04:05", "2006-01-02T15:04", time.RFC3339Nano} {
		if t, err := time.Parse(layout, s); err == nil {
			return t, true
		}
	}
	return time.Time{}, false
}

// after 는 활동 시각 a 가 기준 mark 보다 뒤인지 본다. 기준이 없으면 모두 새것으로 본다.
func after(a, mark string) bool {
	if mark == "" {
		return true
	}
	ta, ok1 := parseTime(a)
	tm, ok2 := parseTime(mark)
	if ok1 && ok2 {
		return ta.After(tm)
	}
	return a > mark
}

func newestActivity(xs []activity) string {
	best := ""
	for _, a := range xs {
		if best == "" || after(a.CreatedAt, best) {
			best = a.CreatedAt
		}
	}
	return best
}

func pos(x, y float64) string { return fmt.Sprintf("(%.0f, %.0f)", x, y) }

func by(name string) string {
	if name == "" {
		return ""
	}
	return " · " + name
}

func (s *svc) changes(ctx context.Context, raw json.RawMessage) (any, error) {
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
	acts, actsOK := s.activities(ctx, id)
	cur := snapshotOf(id, d)
	cur.ActivityMark, cur.NoActivities = newestActivity(acts), !actsOK
	old := s.recall(id)
	s.remember(cur)

	out := map[string]any{"canvas_id": id, "name": d.Meta.Name, "last_seq": d.LastSeq,
		"card_count": len(cur.Cards), "link_count": len(cur.Links)}
	if old == nil {
		out["first_read"] = true
		out["changed"] = false
		out["note"] = "이 페이지를 이전에 읽은 기록이 없어서 지금 상태를 기준으로 저장했습니다. 다음에 부르면 이때부터 달라진 것을 알려 드립니다. 지금 내용은 open_canvas 로 볼 수 있습니다."
		return out, nil
	}
	out["since"] = old.ReadAt

	// 기준 뒤에 생긴 활동. 카드별로 가장 최근 것을 누가 했는지 찾는 데 쓴다.
	// 이전에 읽을 때 활동 기록을 받지 못했으면 어디부터가 새 활동인지 몰라 쓰지 않는다.
	var fresh []activity
	for _, a := range acts {
		if !old.NoActivities && after(a.CreatedAt, old.ActivityMark) {
			fresh = append(fresh, a)
		}
	}
	if !actsOK || old.NoActivities {
		out["activity_note"] = "활동 기록을 읽지 못해서 누가 바꿨는지는 일부만 알 수 있습니다."
	}
	who := func(cardID, text string) string {
		for _, a := range fresh { // 최근 순
			if a.CardID != nil && strings.EqualFold(*a.CardID, cardID) && (text == "" || a.Text == text) {
				return person(a.Author)
			}
		}
		return ""
	}
	// 누가 달았는지는 지금 응답의 memoBy 에서 읽는다.
	memoBy := map[string]string{}
	for _, c := range d.Cards {
		memoBy[strings.ToLower(str(c, "id"))] = personOf(c["memoBy"])
	}
	for _, l := range d.Links {
		memoBy[strings.ToLower(l.ID)] = person(l.MemoBy)
	}
	name := func(cardID string) string {
		if c, ok := cur.Cards[cardID]; ok {
			return describe(cardID, c)
		}
		if c, ok := old.Cards[cardID]; ok {
			return describe(cardID, c) + "(지워짐)"
		}
		return "[" + cardID + "]"
	}

	lines := []string{}
	add := func(format string, a ...any) { lines = append(lines, fmt.Sprintf(format, a...)) }
	var moves, moved []string // 자리가 바뀐 카드. 많으면 좌표 없이 어떤 카드인지만 한 줄로 줄인다(정리 단추로 한꺼번에 옮긴 경우 등)

	for _, cid := range sortedKeys(cur.Cards) {
		c := cur.Cards[cid]
		o, had := old.Cards[cid]
		if !had {
			line := "카드 추가: " + describe(cid, c) + " " + pos(c.X, c.Y) + by(c.By)
			if IsStamp(c.Kind) {
				// 도장은 활동 로그에 남지 않아(#779) 찍은 사람은 카드의 createdBy 로만 안다
				line = "도장 찍음: " + describe(cid, c) + " " + pos(c.X, c.Y) + by(c.By) + "\n  사용자의 반응 표시입니다. 근거가 아니니 가까운 카드를 다시 살펴볼 신호로만 읽습니다."
			}
			if c.Kind == "memo" && c.Text != "" {
				line += "\n  글: " + cut(c.Text, maxText)
			}
			if c.Memo != "" {
				line += "\n  카드 메모: " + cut(c.Memo, maxText)
			}
			var p map[string]any
			if json.Unmarshal([]byte(c.Props), &p) == nil && p["marks"] != nil {
				line += "\n  강조: " + marksLine(p["marks"])
			}
			lines = append(lines, line)
			continue
		}
		if o.X != c.X || o.Y != c.Y {
			moves = append(moves, fmt.Sprintf("카드 이동: %s %s → %s", describe(cid, c), pos(o.X, o.Y), pos(c.X, c.Y)))
			moved = append(moved, describe(cid, c))
		}
		if o.Text != c.Text && IsWebAI(c.Kind) {
			// 웹 화면에서 AI 카드를 다시 만든 것이다. 사용자가 쓴 글이 아니다.
			add("웹 AI 카드 다시 만듦: %s%s\n  새 제목: %s (근거로 쓰지 않습니다)", describe(cid, c), by(who(cid, "")), cut(c.Text, maxText))
		} else if o.Text != c.Text {
			add("메모 수정: %s%s\n  새 글: %s", describe(cid, c), by(who(cid, "메모를 고침")), cut(c.Text, maxText))
		}
		if o.Memo != c.Memo {
			switch {
			case c.Memo == "":
				add("카드 메모 삭제: %s%s", describe(cid, c), by(who(cid, "카드 메모를 고침")))
			case o.Memo == "":
				add("카드 메모 추가: %s%s\n  글: %s", describe(cid, c), by(memoBy[cid]), cut(c.Memo, maxText))
			default:
				add("카드 메모 수정: %s%s\n  새 글: %s", describe(cid, c), by(memoBy[cid]), cut(c.Memo, maxText))
			}
		}
		if o.Props != ownProps && sameForm(o.Props) != c.Props {
			what := "행·열·고친 값 등"
			if c.Kind == "compare" || c.Kind == "chart" {
				what = "원본 표 목록"
			}
			if old, now, ok := splitMarks(sameForm(o.Props), c.Props); ok && old != now {
				add("강조 변경: %s%s\n  지금 강조: %s", describe(cid, c), by(who(cid, "")), now)
			} else {
				add("카드 내용 변경: %s (%s이 달라졌습니다)%s", describe(cid, c), what, by(who(cid, "")))
			}
		}
	}
	if len(moves) >= manyMoves {
		list := moved
		if len(list) > maxMovedList {
			list = append(list[:maxMovedList:maxMovedList], fmt.Sprintf("외 %d장", len(moved)-maxMovedList))
		}
		add("카드 %d장의 자리가 바뀌었습니다(내용은 그대로입니다. 새 자리는 open_canvas 로 볼 수 있습니다): %s", len(moves), strings.Join(list, ", "))
	} else {
		lines = append(lines, moves...)
	}
	for _, cid := range sortedKeys(old.Cards) {
		if _, ok := cur.Cards[cid]; !ok {
			add("카드 삭제: %s%s", describe(cid, old.Cards[cid]), by(who(cid, "카드를 지움")))
		}
	}
	for _, lid := range sortedKeys(cur.Links) {
		l := cur.Links[lid]
		o, had := old.Links[lid]
		if !had {
			line := fmt.Sprintf("연결 추가: %s → %s [%s]", name(l.Source), name(l.Target), lid)
			if l.Memo != "" {
				line += by(memoBy[lid]) + "\n  선 메모: " + cut(l.Memo, maxText)
			}
			lines = append(lines, line)
			continue
		}
		if o.Memo != l.Memo {
			if l.Memo == "" {
				add("선 메모 삭제: %s → %s [%s]", name(l.Source), name(l.Target), lid)
			} else {
				add("선 메모 변경: %s → %s [%s]%s\n  새 글: %s", name(l.Source), name(l.Target), lid, by(memoBy[lid]), cut(l.Memo, maxText))
			}
		}
	}
	for _, lid := range sortedKeys(old.Links) {
		if _, ok := cur.Links[lid]; !ok {
			l := old.Links[lid]
			add("연결 삭제: %s → %s [%s]", name(l.Source), name(l.Target), lid)
		}
	}
	if old.Name != "" && old.Name != cur.Name {
		add("페이지 이름 변경: %q → %q", old.Name, cur.Name)
	}

	out["changed"] = len(lines) > 0
	out["change_count"] = len(lines)
	if len(lines) > maxChanges {
		out["note"] = fmt.Sprintf("달라진 것이 %d건이라서 앞의 %d건만 보였습니다. 전체 상태는 open_canvas 로 확인해 주세요.", len(lines), maxChanges)
		lines = lines[:maxChanges]
	} else if len(lines) == 0 {
		out["note"] = "마지막으로 읽은 뒤에 달라진 것이 없습니다."
	}
	out["changes"] = lines

	// 활동 기록: 누가 무엇을 했는지(서버가 남긴 최근 기록). stella 가 한 일도 들어 있다.
	if len(fresh) > 0 {
		total := len(fresh)
		if total > 30 {
			fresh = fresh[:30]
			out["activity_note"] = fmt.Sprintf("그동안의 활동 %d건 가운데 최근 30건만 보였습니다.", total)
		}
		al := make([]string, 0, len(fresh))
		for _, a := range fresh {
			line := a.CreatedAt + " " + person(a.Author) + ": " + a.Text
			if a.CardID != nil {
				line += " — " + name(strings.ToLower(*a.CardID))
			}
			al = append(al, line)
		}
		out["activities"] = al
	}
	return out, nil
}

func sortedKeys[V any](m map[string]V) []string {
	ks := make([]string, 0, len(m))
	for k := range m {
		ks = append(ks, k)
	}
	sort.Strings(ks)
	return ks
}

// splitMarks 는 두 props 가 강조(marks)만 다른지 보고, 그렇다면 앞뒤 강조를 한 줄씩 돌려준다.
func splitMarks(a, b string) (string, string, bool) {
	var x, y map[string]any
	if json.Unmarshal([]byte(a), &x) != nil || json.Unmarshal([]byte(b), &y) != nil {
		return "", "", false
	}
	mx, my := x["marks"], y["marks"]
	delete(x, "marks")
	delete(y, "marks")
	bx, _ := json.Marshal(x)
	by, _ := json.Marshal(y)
	if string(bx) != string(by) {
		return "", "", false
	}
	return marksLine(mx), marksLine(my), true
}

// marksLine 은 강조 목록을 사람이 읽을 한 줄로 만든다.
func marksLine(v any) string {
	xs, _ := v.([]any)
	if len(xs) == 0 {
		return "없음"
	}
	style := map[string]string{"mark": "형광펜", "bold": "굵게"}
	var parts []string
	for i, x := range xs {
		if i == 12 {
			parts = append(parts, fmt.Sprintf("외 %d개", len(xs)-i))
			break
		}
		m, _ := x.(map[string]any)
		what := ""
		switch {
		case m["row"] != nil:
			what = fmt.Sprintf("행 r=%v", m["row"])
		case m["line"] != nil:
			what = fmt.Sprintf("%v번째 줄", m["line"])
		default:
			what = fmt.Sprintf("%q", cut(str(m, "text"), 40))
		}
		who := "사용자"
		if str(m, "by") == "stella" {
			who = "에이전트"
		}
		parts = append(parts, fmt.Sprintf("%s(%s, %s)", what, style[str(m, "style")], who))
	}
	return strings.Join(parts, ", ")
}
