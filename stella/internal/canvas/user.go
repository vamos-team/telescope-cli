package canvas

import (
	"context"
	"errors"

	"stella/internal/api"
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
		cards = append(cards, cardViewN(c, 1<<20))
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
	if resp.nothing(events) {
		return errors.New("바뀐 것이 없습니다. 이미 지워진 카드일 수 있습니다")
	}
	return nil
}

// AddTable 은 공시 표를 카드로 올린다. rows 와 cols 는 하나 이상이어야 한다.
func (u *User) AddTable(ctx context.Context, id, tableID string, rows, cols []int) error {
	if tableID == "" || len(rows) == 0 || len(cols) == 0 {
		return errors.New("올릴 표의 행과 열을 정하지 못했습니다")
	}
	cid, err := newUUID()
	if err != nil {
		return err
	}
	return u.send(ctx, id, []event{{"type": "add_card", "cardId": cid, "tableId": tableID, "rows": rows, "cols": cols}})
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
