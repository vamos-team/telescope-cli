package canvas

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"strconv"
	"strings"
	"time"

	"stella/internal/analyst"
	"stella/internal/tool"
)

// 테스트에서 줄인다.
var (
	analystWait  = 3 * time.Minute
	analystEvery = 3 * time.Second
)

const maxAnalystCards = 50

func analystTools(s *svc) []tool.Tool {
	return []tool.Tool{
		{
			Name: "get_analyst_view",
			Description: "페이지의 애널리스트 의견 카드(kind 가 analyst_view)가 가리키는 결과를 읽습니다. " +
				"telescope 의 예측모델(Jupeter)이 낸 투자의견(매수·중립·매도)과 목표가 방향(상향·유지·하향)의 확률, 현재 주가, 쟁점 낱말, 근거 유형과, " +
				"그 신호를 웹 AI 가 풀어 쓴 글(web_ai_text)을 돌려줍니다. " + analyst.Note + " web_ai_text 는 인용하지 않습니다. " +
				"card_id 를 넣거나, start_analyst_view 가 돌려준 run_id 를 넣습니다.",
			Schema: tool.Object(withCanvas(map[string]any{
				"card_id": tool.Prop("string", "애널리스트 의견 카드의 card_id 입니다. open_canvas 결과에서 얻습니다."),
				"run_id":  tool.Prop("integer", "애널리스트 의견 실행 번호입니다. card_id 대신 넣을 수 있습니다."),
			})),
			Run: s.getAnalystView,
		},
		{
			Name: "start_analyst_view",
			Description: "telescope 페이지에서 고른 카드로 애널리스트 의견을 서버에서 새로 만들고, 끝나면 페이지에 애널리스트 의견 카드로 올립니다. " +
				"사용자가 애널리스트 의견(투자의견 예측)을 만들어 달라고 분명히 말했을 때만 부릅니다. telescope 서버에서 예측모델과 웹 AI 가 돌아 1~2분쯤 걸립니다. " +
				"고른 카드에 IR 문서 카드나 뉴스 카드가 한 장 이상 있어야 하고, 회사는 list_coverage 의 catalog 에 있는 상장사입니다. 다른 회사 카드는 비교 근거로만 쓰입니다. " +
				"만든 카드는 근거로 인용된 카드와 선으로 이어집니다. 내 컴퓨터 페이지에서는 만들 수 없습니다. " +
				"3분 안에 끝나지 않으면 run_id 를 돌려주니, 잠시 뒤 run_id 를 넣어 다시 부르면 끝난 결과를 카드로 올립니다. " +
				"결과를 사용자에게 말할 때는 참고 의견이라고 밝힙니다. " + analyst.Note,
			Schema: tool.Object(withPos(map[string]any{
				"card_ids": arrayOf("string", "의견을 만들 때 쓸 카드의 card_id 목록입니다(1~50장). IR 문서나 뉴스 카드를 한 장 이상 넣습니다."),
				"company":  tool.Prop("string", "대상 회사입니다. list_coverage 의 catalog 에 있는 회사 키(상장사)를 넣습니다."),
				"run_id":   tool.Prop("integer", "앞서 시작해 아직 끝나지 않았던 실행 번호입니다. 넣으면 새로 시작하지 않고 그 실행을 기다려 카드로 올립니다."),
			})),
			Run: s.startAnalystView,
		},
	}
}

// runOf 는 카드가 가리키는 애널리스트 의견 실행 번호다.
func runOf(c map[string]any) int64 {
	switch v := c["analystViewRunId"].(type) {
	case float64:
		return int64(v)
	case string:
		n, _ := strconv.ParseInt(v, 10, 64)
		return n
	case json.Number:
		n, _ := v.Int64()
		return n
	}
	return 0
}

func (s *svc) getAnalystView(ctx context.Context, raw json.RawMessage) (any, error) {
	var in struct {
		CanvasID flexID `json:"canvas_id"`
		CardID   string `json:"card_id"`
		RunID    int64  `json:"run_id"`
	}
	if err := decode(raw, &in); err != nil {
		return nil, err
	}
	run := in.RunID
	if run <= 0 {
		if in.CardID == "" {
			return nil, errors.New("card_id 나 run_id 를 넣어 주세요")
		}
		if err := needUUID("card_id", in.CardID); err != nil {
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
		c := findCard(d, in.CardID)
		if c == nil {
			return nil, errors.New("이 페이지에 없는 카드입니다. open_canvas 로 card_id 를 다시 확인해 주세요")
		}
		if str(c, "kind") != "analyst_view" {
			return nil, errors.New("애널리스트 의견 카드가 아닙니다(kind 가 analyst_view 인 카드만 읽습니다)")
		}
		if run = runOf(c); run <= 0 {
			return nil, errors.New("이 카드에는 애널리스트 의견 실행 번호가 없습니다")
		}
	}
	v, err := analyst.Get(ctx, s.c, run)
	if err != nil {
		return nil, err
	}
	return v.Tool(), nil
}

func (s *svc) startAnalystView(ctx context.Context, raw json.RawMessage) (any, error) {
	var in struct {
		posIn
		CardIDs []string `json:"card_ids"`
		Company string   `json:"company"`
		RunID   int64    `json:"run_id"`
	}
	if err := decode(raw, &in); err != nil {
		return nil, err
	}
	id, err := s.canvasID(in.CanvasID)
	if err != nil {
		return nil, err
	}
	if IsLocal(id) {
		return nil, errors.New("내 컴퓨터 페이지의 카드는 telescope 서버에 없어 애널리스트 의견을 만들 수 없습니다. telescope 페이지에서 만들어 주세요")
	}
	canvasNo, _ := strconv.ParseInt(id, 10, 64)

	run, job := in.RunID, int64(0)
	if run <= 0 {
		company, err := analyst.Company(ctx, s.c, in.Company)
		if err != nil {
			return nil, err
		}
		if len(in.CardIDs) == 0 || len(in.CardIDs) > maxAnalystCards {
			return nil, fmt.Errorf("카드를 1장 이상 %d장 이하로 골라 주세요", maxAnalystCards)
		}
		d, err := s.get(ctx, id)
		if err != nil {
			return nil, err
		}
		seen, docs := map[string]bool{}, 0
		var cards []string
		for _, c := range in.CardIDs {
			if err := needUUID("card_ids", c); err != nil {
				return nil, err
			}
			k := strings.ToLower(c)
			if seen[k] {
				return nil, errors.New("같은 카드를 두 번 고를 수 없습니다")
			}
			seen[k] = true
			card := findCard(d, c)
			if card == nil {
				return nil, fmt.Errorf("이 페이지에 없는 카드입니다: %s. open_canvas 로 card_id 를 다시 확인해 주세요", c)
			}
			if str(card, "kind") == "doc" {
				docs++
			}
			cards = append(cards, str(card, "id"))
		}
		if docs == 0 {
			return nil, errors.New("IR 문서 카드나 뉴스 카드를 한 장 이상 함께 골라 주세요(기준 시점 전에 나온 것)")
		}
		if run, job, err = analyst.Start(ctx, s.c, canvasNo, cards, company); err != nil {
			return nil, err
		}
	} else {
		v, err := analyst.Get(ctx, s.c, run)
		if err != nil {
			return nil, err
		}
		if err := samePage(v, run, canvasNo); err != nil {
			return nil, err
		}
		job = v.JobID
	}
	// 실행을 시작한 뒤의 실패에는 run_id 를 붙여, 다시 만들지 않고 이어 갈 수 있게 한다
	keep := func(err error) error {
		return fmt.Errorf("%w (애널리스트 의견 실행 번호 run_id 는 %d 입니다. start_analyst_view 에 run_id 를 넣어 다시 부르면 새로 만들지 않고 이 결과를 이어서 올립니다)", err, run)
	}

	wctx, cancel := context.WithTimeout(ctx, analystWait)
	status, msg, err := analyst.Wait(wctx, s.c, job, analystEvery)
	cancel()
	if err != nil {
		return nil, keep(err)
	}
	switch status {
	case "FAILED":
		if msg == "" {
			msg = "telescope 가 애널리스트 의견을 만들지 못했습니다. 잠시 뒤 다시 시도해 주세요"
		}
		return nil, errors.New(msg)
	case "SUCCEEDED":
	default:
		if ctx.Err() != nil {
			return nil, ctx.Err()
		}
		return map[string]any{"canvas_id": id, "run_id": run, "status": status,
			"note": "아직 만드는 중입니다. 잠시 뒤 start_analyst_view 에 run_id 를 넣어 다시 부르면 끝난 결과를 카드로 올립니다."}, nil
	}

	v, err := analyst.Get(ctx, s.c, run)
	if err != nil {
		return nil, keep(err)
	}
	if err := samePage(v, run, canvasNo); err != nil {
		return nil, err
	}
	out := v.Tool()
	out["canvas_id"] = id
	d, err := s.get(ctx, id)
	if err != nil {
		return nil, keep(err)
	}
	for _, c := range d.Cards {
		if str(c, "kind") == "analyst_view" && runOf(c) == run {
			out["card_id"] = str(c, "id")
			out["placed"] = "이미 이 결과를 가리키는 카드가 있어 새로 올리지 않았습니다."
			return out, nil
		}
	}
	// 근거 선은 결과가 인용한 카드 가운데 쓰지 못한 카드와 웹 AI 카드를 뺀, 지금 페이지에 있는 카드에만 긋는다(웹 화면과 같다)
	skipped := map[string]bool{}
	for _, c := range v.SkippedCards {
		skipped[strings.ToLower(c)] = true
	}
	var targets []string
	maxX, minY := math.Inf(-1), math.Inf(1)
	seen := map[string]bool{}
	for _, cid := range v.EvidenceCards {
		k := strings.ToLower(cid)
		c := findCard(d, cid)
		if seen[k] || skipped[k] || c == nil || IsWebAI(str(c, "kind")) {
			continue
		}
		seen[k] = true
		targets = append(targets, str(c, "id"))
		maxX, minY = math.Max(maxX, num(c, "x")), math.Min(minY, num(c, "y"))
	}
	cid, err := newUUID()
	if err != nil {
		return nil, err
	}
	e := event{"type": "add_analyst_view", "cardId": cid, "analystViewRunId": run, "text": v.CardText()}
	switch {
	case in.X != nil && in.Y != nil:
		e["x"], e["y"] = *in.X, *in.Y
	case len(targets) > 0:
		if p, ok := nearSpot(d, maxX, minY, cellW); ok {
			e["x"], e["y"] = p.x, p.y
		}
	}
	events := []event{e}
	for _, t := range targets {
		lid, err := newUUID()
		if err != nil {
			return nil, err
		}
		events = append(events, event{"type": "add_link", "linkId": lid, "source": t, "target": cid})
	}
	if err := s.place(ctx, id, events); err != nil {
		return nil, keep(err)
	}
	resp, retried, err := s.post(ctx, id, events)
	if err != nil {
		return nil, keep(err)
	}
	for k, x := range result(id, resp, retried) {
		out[k] = x
	}
	out["card_id"], out["x"], out["y"] = cid, e["x"], e["y"]
	if len(targets) > 0 {
		out["linked_card_ids"] = targets
	}
	return out, nil
}

// samePage 는 실행이 이 페이지에서 만든 것인지 본다. 다른 페이지의 실행을 올리면 근거 카드가 없는 카드가 된다.
func samePage(v *analyst.View, run, canvasNo int64) error {
	if v.CanvasID != 0 && v.CanvasID != canvasNo {
		return fmt.Errorf("이 실행(run_id %d)은 %d번 페이지에서 만든 것이라 이 페이지에 올릴 수 없습니다. canvas_id 를 %d 로 넣어 다시 불러 주세요", run, v.CanvasID, v.CanvasID)
	}
	return nil
}
