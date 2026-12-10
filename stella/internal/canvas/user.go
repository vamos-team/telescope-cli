package canvas

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"strconv"
	"strings"

	"stella/internal/api"
	"stella/internal/calc"
)

// User 는 사용자가 stella 의 페이지 화면에서 직접 하는 조작이다.
// 에이전트 도구와 달리 "마지막으로 읽은 상태"를 건드리지 않는다. 그래서 여기서 지우거나 올린 카드는
// 다음 canvas_changes 에서 사용자가 고친 것으로 나온다.
type User struct{ s *svc }

func ForUser(c *api.Client, loc Local) *User { return &User{s: &svc{c: c, local: loc}} }

// Read 는 페이지 하나를 open_canvas 와 같은 모양으로 읽는다. 메모는 줄이지 않고 다 담는다.
func (u *User) Read(ctx context.Context, id string) (map[string]any, error) {
	d, err := u.s.get(ctx, id)
	if err != nil {
		return nil, err
	}
	out := map[string]any{"canvas": summaryView(d.Meta), "card_count": len(d.Cards), "link_count": len(d.Links)}
	cards := make([]any, 0, len(d.Cards))
	for _, c := range d.Cards {
		v := cardViewN(c, 1<<20)
		for _, k := range []string{"rows", "cols", "sources"} { // 화면은 고른 행을 모두 칠해야 하므로 줄이지 않는다
			if xs, ok := c[k].([]any); ok {
				v[k] = xs
				delete(v, k+"_count")
			}
		}
		if ms, ok := c["marks"].([]any); ok && len(ms) > 0 { // 화면은 누가 칠했는지를 user·stella 그대로 받아 가른다
			v["marks"] = ms
		}
		cards = append(cards, v)
	}
	links := make([]any, 0, len(d.Links))
	for _, l := range d.Links {
		v := map[string]any{"link_id": l.ID, "source_card_id": l.Source, "target_card_id": l.Target}
		if l.Memo != nil && *l.Memo != "" {
			v["memo"] = *l.Memo
		}
		links = append(links, v)
	}
	out["cards"], out["links"] = cards, links
	return out, nil
}

func (u *User) send(ctx context.Context, id string, events []event) error {
	if err := u.s.place(ctx, id, events); err != nil {
		return err
	}
	resp, err := u.s.postOnce(ctx, id, events)
	if err != nil {
		return explain(err)
	}
	if resp.nothing(events) || (IsLocal(id) && resp.FirstChangedLayer == nil) { // 내 컴퓨터 페이지는 실제로 바뀌었는지 정확히 안다
		return errors.New("바뀐 것이 없습니다. 이미 지워진 카드일 수 있습니다")
	}
	return nil
}

// AddTable 은 공시 표를 카드로 올린다. rows 와 cols 는 하나 이상이어야 한다.
func (u *User) AddTable(ctx context.Context, id, tableID string, rows, cols []int) error {
	_, err := u.AddTableAt(ctx, id, tableID, rows, cols, nil, nil)
	return err
}

// AddTableAt 은 공시 표를 정한 자리에 카드로 올리고 그 번호를 돌려준다. 자리를 주지 않으면 빈 곳에 놓는다.
func (u *User) AddTableAt(ctx context.Context, id, tableID string, rows, cols []int, x, y *float64) (string, error) {
	if tableID == "" || len(rows) == 0 || len(cols) == 0 {
		return "", errors.New("올릴 표의 행과 열을 정하지 못했습니다")
	}
	cid, err := newUUID()
	if err != nil {
		return "", err
	}
	e := event{"type": "add_card", "cardId": cid, "tableId": tableID, "rows": rows, "cols": cols}
	if x != nil && y != nil {
		e["x"], e["y"] = *x, *y
	}
	return cid, u.send(ctx, id, []event{e})
}

// SetMarks 는 카드의 강조를 바꾼다. by 는 user(사용자가 칠한 것) 또는 stella(에이전트가 짚은 것)이고 그 사람의 강조만 건드린다.
// mode 가 add 면 더하고, remove 면 같은 자리의 강조를 빼고, replace 면 marks 로 바꾼다. 사용자는 화면에서 에이전트가 짚은 것도 지울 수 있다.
func (u *User) SetMarks(ctx context.Context, id, cardID, by, mode string, marks []map[string]any) error {
	if err := needUUID("card_id", cardID); err != nil {
		return err
	}
	if !IsLocal(id) {
		return errors.New("강조는 내 컴퓨터 페이지에서만 남길 수 있습니다")
	}
	list := make([]any, len(marks))
	for i, m := range marks {
		list[i] = m
	}
	return u.send(ctx, id, []event{{"type": "set_marks", "cardId": cardID, "by": by, "mode": mode, "marks": list}})
}

// AddDoc 은 문서를 카드로 올린다.
func (u *User) AddDoc(ctx context.Context, id, docID string) error {
	cid, err := newUUID()
	if err != nil {
		return err
	}
	return u.send(ctx, id, []event{{"type": "add_doc", "cardId": cid, "docId": docID}})
}

// Remove 는 카드 하나를 지운다.
func (u *User) Remove(ctx context.Context, id, cardID string) error {
	if err := needUUID("card_id", cardID); err != nil {
		return err
	}
	return u.send(ctx, id, []event{{"type": "remove_card", "cardId": cardID}})
}

// Move 는 카드를 옮긴다.
func (u *User) Move(ctx context.Context, id, cardID string, x, y float64) error {
	if err := needUUID("card_id", cardID); err != nil {
		return err
	}
	return u.send(ctx, id, []event{{"type": "move_card", "cardId": cardID, "x": x, "y": y}})
}

// Place 는 여러 카드의 자리를 한 번에 바꾼다(정리 단추). 이미 지워진 카드는 건너뛴다.
type Place struct {
	Card string  `json:"card"`
	X    float64 `json:"x"`
	Y    float64 `json:"y"`
}

func (u *User) Arrange(ctx context.Context, id string, places []Place) error {
	if len(places) == 0 {
		return errors.New("옮길 카드가 없습니다")
	}
	if len(places) > maxArrange {
		return fmt.Errorf("한 번에 %d장까지만 옮길 수 있습니다", maxArrange)
	}
	events := make([]event, 0, len(places))
	for _, p := range places {
		if err := needUUID("card", p.Card); err != nil {
			return err
		}
		events = append(events, event{"type": "move_card", "cardId": p.Card, "x": p.X, "y": p.Y})
	}
	return u.send(ctx, id, events)
}

// AddMemo 는 메모 카드를 올리고 그 번호를 돌려준다. 자리를 주지 않으면 빈 곳에 놓는다.
func (u *User) AddMemo(ctx context.Context, id, text string, x, y *float64) (string, error) {
	if strings.TrimSpace(text) == "" {
		return "", errors.New("메모에 쓸 글을 넣어 주세요")
	}
	if err := checkMemo(text); err != nil {
		return "", err
	}
	cid, err := newUUID()
	if err != nil {
		return "", err
	}
	e := event{"type": "add_memo", "cardId": cid, "text": text}
	if x != nil && y != nil {
		e["x"], e["y"] = *x, *y
	}
	return cid, u.send(ctx, id, []event{e})
}

// SetText 는 메모 카드의 본문, 다른 카드의 카드 메모, 연결의 선 메모를 고친다. 빈 글은 카드 메모와 선 메모를 지운다.
func (u *User) SetText(ctx context.Context, id, target, text string) error {
	if err := errors.Join(needUUID("target_id", target), checkMemo(text)); err != nil {
		return err
	}
	d, err := u.s.get(ctx, id)
	if err != nil {
		return err
	}
	e, _, err := memoEvent(d, id, target, text)
	if errors.Is(err, errNoTarget) {
		return errors.New("그 카드나 연결이 이미 지워졌습니다. 페이지를 다시 읽어 주세요")
	}
	if err != nil {
		return err
	}
	return u.send(ctx, id, []event{e})
}

// Link 는 두 카드를 잇고 연결 번호를 돌려준다.
func (u *User) Link(ctx context.Context, id, source, target string) (string, error) {
	if err := errors.Join(needUUID("source_card_id", source), needUUID("target_card_id", target)); err != nil {
		return "", err
	}
	if strings.EqualFold(source, target) {
		return "", errors.New("같은 카드끼리는 이을 수 없습니다")
	}
	lid, err := newUUID()
	if err != nil {
		return "", err
	}
	return lid, u.send(ctx, id, []event{{"type": "add_link", "linkId": lid, "source": source, "target": target}})
}

// Unlink 는 연결 하나를 끊는다.
func (u *User) Unlink(ctx context.Context, id, linkID string) error {
	if err := needUUID("link_id", linkID); err != nil {
		return err
	}
	return u.send(ctx, id, []event{{"type": "remove_link", "linkId": linkID}})
}

// Stamp 는 내 컴퓨터 페이지 파일이 바뀌었는지 가리는 값이다(고친 시각과 크기). 다른 곳에서 고치면 값이 바뀐다.
func (u *User) Stamp(id string) string {
	if !IsLocal(id) || u.s.local.Dir == "" {
		return ""
	}
	st, err := os.Stat(u.s.local.path(id))
	if err != nil {
		return ""
	}
	return strconv.FormatInt(st.ModTime().UnixNano(), 36) + "." + strconv.FormatInt(st.Size(), 36)
}

// maxCalcFrom 는 계산 카드 하나에 한 번에 이을 수 있는 카드 수다.
const maxCalcFrom = 12

// AddCalc 는 사용자가 화면에서 만든 계산 카드(비교, 시각화)를 올리고, from 의 카드마다 새 카드로 잇는다.
// 카드에는 규격만 담고 값은 볼 때마다 다시 계산한다. 계산해 보는 일은 부르는 쪽(페이지 화면)이 먼저 한다.
// 내 컴퓨터 페이지에만 올린다. 새 카드 번호와 연결 번호를 돌려준다.
func (u *User) AddCalc(ctx context.Context, id string, spec json.RawMessage, x, y *float64, from []string) (string, []string, error) {
	if !IsLocal(id) {
		return "", nil, errors.New(errCalcServer)
	}
	if len(strings.TrimSpace(string(spec))) == 0 || string(spec) == "null" {
		return "", nil, errors.New("계산할 내용을 정하지 못했습니다")
	}
	sp, err := calc.Parse(spec)
	if err != nil {
		return "", nil, err
	}
	m, err := specMap(sp)
	if err != nil {
		return "", nil, err
	}
	var srcs []string
	seen := map[string]bool{}
	for _, f := range from {
		f = strings.TrimSpace(f)
		if f == "" || seen[strings.ToLower(f)] {
			continue
		}
		if err := needUUID("from", f); err != nil {
			return "", nil, err
		}
		seen[strings.ToLower(f)] = true
		srcs = append(srcs, f)
	}
	if len(srcs) > maxCalcFrom {
		return "", nil, fmt.Errorf("한 번에 %d장까지만 이을 수 있습니다", maxCalcFrom)
	}
	if len(srcs) > 0 {
		d, err := u.s.get(ctx, id)
		if err != nil {
			return "", nil, err
		}
		for _, f := range srcs {
			if findCard(d, f) == nil {
				return "", nil, errors.New("고른 카드 가운데 이 페이지에 없는 것이 있습니다. 페이지를 다시 읽어 주세요")
			}
		}
	}
	cid, err := newUUID()
	if err != nil {
		return "", nil, err
	}
	e := event{"type": "add_calc", "cardId": cid, "title": calcTitle(sp), "spec": m}
	if x != nil && y != nil {
		e["x"], e["y"] = *x, *y
	}
	events := []event{e}
	links := make([]string, 0, len(srcs))
	for _, f := range srcs {
		lid, err := newUUID()
		if err != nil {
			return "", nil, err
		}
		links = append(links, lid)
		events = append(events, event{"type": "add_link", "linkId": lid, "source": f, "target": cid})
	}
	if err := u.send(ctx, id, events); err != nil {
		return "", nil, err
	}
	return cid, links, nil
}
