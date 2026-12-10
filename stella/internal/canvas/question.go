package canvas

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"os"
	"strings"
)

// QuestionEnv 는 이번 차례에 사용자가 친 문장을 도구에 넘기는 환경 변수다.
// 에이전트 연결(internal/agent)이 claude 를 부를 때 넣고, 도구 서버는 그 아래에서 물려받는다.
// 질문 메모의 질문은 에이전트가 옮겨 적지 않고 이 값을 그대로 쓴다.
const QuestionEnv = "STELLA_QUESTION"

const (
	maxTopic    = 80  // 주제 한 줄
	maxQuestion = 500 // telescope 웹의 AI 카드 구성 입력과 같은 길이
)

// questionText 는 이번 질문을 돌려준다. 없으면 빈 문자열이다.
func questionText() (text string, cut bool) {
	q := strings.TrimSpace(os.Getenv(QuestionEnv))
	if r := []rune(q); len(r) > maxQuestion {
		return strings.TrimSpace(string(r[:maxQuestion])) + "…", true
	}
	return q, false
}

// addQuestion 은 분석의 시작이 되는 질문 메모를 만든다.
// 주제(에이전트가 줄인 한 줄)와 사용자가 친 질문을 적고, 시작 카드와 같은 묶음으로 잇는다.
// telescope 웹의 AI 카드 구성(#677)과 같이 메모를 묶음의 맨 왼쪽에 두고 시작 카드에만 선을 긋는다.
func (s *svc) addQuestion(ctx context.Context, raw json.RawMessage) (any, error) {
	var in struct {
		posIn
		Topic        string   `json:"topic"`
		CardIDs      []string `json:"card_ids"`
		WithQuestion *bool    `json:"with_question"`
	}
	if err := decode(raw, &in); err != nil {
		return nil, err
	}
	topic := strings.Join(strings.Fields(in.Topic), " ")
	if topic == "" {
		return nil, errors.New("질문의 주제(topic)를 한 줄로 넣어 주세요")
	}
	if n := len([]rune(topic)); n > maxTopic {
		return nil, fmt.Errorf("주제가 너무 깁니다(%d자). %d자 안의 한 줄로 줄여 주세요", n, maxTopic)
	}
	id, err := s.canvasID(in.CanvasID)
	if err != nil {
		return nil, err
	}

	var targets []string
	seen := map[string]bool{}
	for _, c := range in.CardIDs {
		if err := needUUID("card_ids", c); err != nil {
			return nil, err
		}
		if k := strings.ToLower(c); !seen[k] {
			seen[k] = true
			targets = append(targets, c)
		}
	}
	d, err := s.get(ctx, id)
	if err != nil {
		return nil, err
	}
	minX, minY := math.Inf(1), math.Inf(1)
	stamps := 0
	kept := targets[:0:0]
	for _, t := range targets {
		c := findCard(d, t)
		if c == nil {
			return nil, fmt.Errorf("이 페이지에 없는 카드입니다: %s. open_canvas 로 card_id 를 다시 확인해 주세요", t)
		}
		if IsWebAI(str(c, "kind")) {
			return nil, errors.New("웹 AI 카드(AI 정리, 애널리스트 의견)에는 질문 메모를 잇지 않습니다. 그 카드가 근거로 삼은 표나 문서 카드를 넣어 주세요")
		}
		if IsStamp(str(c, "kind")) {
			// 서버는 도장에 선을 받지 않아 묶음 전체가 실패한다. 도장만 빼고 나머지로 만든다
			stamps++
			continue
		}
		kept = append(kept, t)
		minX, minY = math.Min(minX, num(c, "x")), math.Min(minY, num(c, "y"))
	}
	targets = kept

	text := topic
	question, clipped := "", false
	if in.WithQuestion == nil || *in.WithQuestion {
		question, clipped = questionText()
		if question != "" {
			text += "\n\n질문: " + question
		}
	}

	cid, err := newUUID()
	if err != nil {
		return nil, err
	}
	e := event{"type": "add_memo", "cardId": cid, "text": text}
	switch {
	case in.X != nil && in.Y != nil:
		e["x"], e["y"] = *in.X, *in.Y
	case len(targets) > 0:
		// 시작 카드들의 왼쪽 칸. 차 있으면 그 열을 아래로, 그다음 한 열 더 왼쪽을 찾는다.
		// 그래도 없으면 place 가 페이지의 빈자리를 고른다
		if p, ok := nearSpot(d, minX, minY, -cellW); ok {
			e["x"], e["y"] = p.x, p.y
		}
	}
	if IsLocal(id) && s.local.User != "" {
		// 내 컴퓨터 페이지는 서버가 만든 사람을 적어 주지 않으니 직접 남긴다
		e["createdBy"] = map[string]any{"name": s.local.User}
	}
	events := []event{e}
	links := make([]string, 0, len(targets))
	for _, t := range targets {
		lid, err := newUUID()
		if err != nil {
			return nil, err
		}
		events = append(events, event{"type": "add_link", "linkId": lid, "source": cid, "target": t})
		links = append(links, lid)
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
	out["text"] = text
	var notes []string
	if stamps > 0 {
		notes = append(notes, fmt.Sprintf("도장 %d개는 반응 표시라 잇지 않았습니다.", stamps))
	}
	if len(links) > 0 && !IsLocal(id) {
		// 그사이 다른 사람이 시작 카드를 지웠으면 서버는 그 선만 말없이 건너뛴다. 실제로 생긴 선만 알린다
		if d2, err := s.get(ctx, id); err == nil {
			kept := links[:0:0]
			for _, l := range links {
				if findLink(d2, l) {
					kept = append(kept, l)
				}
			}
			if n := len(links) - len(kept); n > 0 {
				notes = append(notes, fmt.Sprintf("그사이 지워진 카드가 있어 선 %d개는 잇지 못했습니다.", n))
			}
			links = kept
		}
	}
	if len(links) > 0 {
		out["link_ids"] = links
	}
	switch {
	case in.WithQuestion != nil && !*in.WithQuestion:
		notes = append(notes, "질문 글은 넣지 않고 주제만 적었습니다.")
	case question == "":
		notes = append(notes, "이번 질문을 받지 못해 주제만 적었습니다.")
	case clipped:
		notes = append(notes, fmt.Sprintf("질문이 길어 앞 %d자만 적었습니다.", maxQuestion))
	}
	if len(targets) == 0 {
		notes = append(notes, "이은 카드가 없습니다. 시작 카드가 생기면 link_cards 로 이 메모와 잇습니다.")
	}
	if len(notes) > 0 {
		out["note"] = strings.Join(notes, " ")
	}
	return out, nil
}

// nearSpot 은 (x, y) 의 옆 열(step 이 음수면 왼쪽, 양수면 오른쪽)에서 다른 카드와 겹치지 않는 칸을 찾는다.
// 그 열을 아래로 내려가며 찾고, 없으면 한 열 더 바깥을 찾는다.
func nearSpot(d *detail, x, y, step float64) (point, bool) {
	taken := func(p point) bool {
		for _, c := range d.Cards {
			if math.Abs(num(c, "x")-p.x) < cellW && math.Abs(num(c, "y")-p.y) < cellH {
				return true
			}
		}
		return false
	}
	for col := 1; col <= 3; col++ {
		for row := 0; row < 8; row++ {
			if p := (point{x + float64(col)*step, y + float64(row)*cellH}); !taken(p) {
				return p, true
			}
		}
	}
	return point{}, false
}
