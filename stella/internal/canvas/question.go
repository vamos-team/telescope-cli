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

// QuestionsEnv 는 사용자가 이 대화에서 친 최근 문장들을 도구에 넘기는 환경 변수다(JSON 글 배열).
// 0 번이 이번 차례, 1 번이 바로 앞 차례다. 에이전트에게 보낸 차례마다 한 칸이고, 질문이 아닌 차례(/report 등)는 빈 글이다.
// 에이전트 연결(internal/agent)이 claude 를 부를 때 넣고, 도구 서버는 그 아래에서 물려받는다.
// 질문 메모의 질문은 에이전트가 옮겨 적지 않고 고른 차례의 글을 그대로 쓴다.
const QuestionsEnv = "STELLA_QUESTIONS"

const (
	maxTopic    = 80  // 주제 한 줄
	maxQuestion = 500 // telescope 웹의 AI 카드 구성 입력과 같은 길이
)

// questions 는 이 대화의 최근 질문들을 돌려준다. 받지 못했으면 nil 이다.
func questions() []string {
	var qs []string
	if err := json.Unmarshal([]byte(os.Getenv(QuestionsEnv)), &qs); err != nil {
		return nil
	}
	return qs
}

// questionAt 은 turn 차례에 사용자가 친 질문을 돌려준다(길면 자른다).
// 질문을 하나도 받지 못했으면(대화형 실행 등) 빈 글과 nil 이고, 그 차례가 없거나 질문이 아니면 오류다.
func questionAt(turn int) (text string, cut bool, err error) {
	qs := questions()
	if len(qs) == 0 {
		return "", false, nil
	}
	if turn < 0 || turn >= len(qs) {
		return "", false, fmt.Errorf("question_turn %d 의 질문은 남아 있지 않습니다. 0(이번 메시지)부터 %d 사이에서 고르거나, 비워서 주제만 남겨 주세요", turn, len(qs)-1)
	}
	q := strings.TrimSpace(qs[turn])
	if q == "" {
		return "", false, fmt.Errorf("question_turn %d 차례는 사용자가 친 질문이 아니라(보고서 요청 등) 붙일 글이 없습니다. 분석을 시작한 질문의 차례를 고르거나, 비워서 주제만 남겨 주세요", turn)
	}
	if r := []rune(q); len(r) > maxQuestion {
		return strings.TrimSpace(string(r[:maxQuestion])) + "…", true, nil
	}
	return q, false, nil
}

// addQuestion 은 분석의 시작이 되는 질문 메모를 만든다.
// 주제(에이전트가 줄인 한 줄)와, question_turn 을 주면 그 차례에 사용자가 친 질문을 적고, 시작 카드와 같은 묶음으로 잇는다.
// 한 번의 실행(대화의 한 차례) 안에서 같은 질문 줄을 주제가 다른 두 메모에 붙이지 않는다.
// telescope 웹의 AI 카드 구성(#677)과 같이 메모를 묶음의 맨 왼쪽에 두고 시작 카드에만 선을 긋는다.
func (s *svc) addQuestion(ctx context.Context, raw json.RawMessage) (any, error) {
	var in struct {
		posIn
		Topic        string   `json:"topic"`
		CardIDs      []string `json:"card_ids"`
		QuestionTurn *int     `json:"question_turn"`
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
	if in.QuestionTurn != nil {
		if question, clipped, err = questionAt(*in.QuestionTurn); err != nil {
			return nil, err
		}
		if question != "" {
			if prev := s.questionUsed(*in.QuestionTurn); prev != "" && prev != topic {
				return nil, fmt.Errorf("이 질문(question_turn %d)은 이번 차례에 이미 「%s」 메모에 붙였습니다. 같은 질문에서 나온 카드면 그 메모와 link_cards 로 잇고, 다른 질문이면 그 질문의 차례를 넣거나 question_turn 을 비워 주제만 남겨 주세요", *in.QuestionTurn, prev)
			}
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
	if question != "" {
		s.useQuestion(*in.QuestionTurn, topic)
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
	case in.QuestionTurn == nil:
		notes = append(notes, "question_turn 을 넣지 않아 질문 글 없이 주제만 적었습니다.")
	case question == "":
		notes = append(notes, "이 대화의 질문을 받지 못해 주제만 적었습니다.")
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

// questionUsed 는 이번 실행에서 turn 차례의 질문을 붙인 메모의 주제를 돌려준다. 없으면 빈 글이다.
func (s *svc) questionUsed(turn int) string {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.asked[turn]
}

// useQuestion 은 turn 차례의 질문을 topic 메모에 붙였다고 적어 둔다.
func (s *svc) useQuestion(turn int, topic string) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.asked == nil {
		s.asked = map[int]string{}
	}
	if _, ok := s.asked[turn]; !ok {
		s.asked[turn] = topic
	}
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
