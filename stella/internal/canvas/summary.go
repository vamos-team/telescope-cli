package canvas

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"regexp"
	"strings"

	"stella/internal/company"
	"stella/internal/view"

	"stella/internal/prose"
)

// 요약 메모: 사용자가 고른 카드를 "정리해 줘", "요약해 줘"라고 하면 에이전트가 직접 쓴 요약을 메모 카드로 붙인다.
// telescope 웹 화면의 AI 요약 카드(/api/v1/summaries 결과 v3, docs/ai/agent-summary.md 7.3·#775, 화면 #713)와 같은 모양을
// 메모 글로 옮긴다: 머리 한 줄(제목) → 회사별 개조식 사실(한 줄에 사실 하나) → "AI 해석"(존댓말 1~2문장씩) → 근거 카드 수와 기준 분기.
// 웹 AI 경로는 부르지 않는다. 무엇을 쓸지는 에이전트가 정하고, 모양은 이 도구가 정한다.
// 첫 줄의 "stella 요약" 은 사용자가 쓴 메모가 아니라 stella 가 쓴 글이라는 표시다.

const (
	summaryHead     = "stella 요약"
	maxSummaryTitle = 30 // 웹 요약 카드 제목은 24자 안이다. 조금 넉넉히 받는다
	maxPoints       = 30
	maxPointLen     = 300
	maxInsights     = 3
	maxSummaryCards = 50 // 웹 요약이 한 번에 고르는 카드 수(#627)
)

// citeRe 는 답에 쓰는 근거 표시다. 메모에는 글자 그대로 보이므로 지운다.
var citeRe = regexp.MustCompile(`\s*\[(?:doc:|news:|\d{6,}:)[^\]]*\]`)

// cleanLine 은 한 줄을 메모에 맞게 다듬는다. 글머리 기호, 굵게·강조 표시, 근거 표시를 지우고 공백을 한 칸으로 줄인다.
func cleanLine(s string) string {
	s = citeRe.ReplaceAllString(s, "")
	s = strings.NewReplacer("**", "", "==", "", "`", "").Replace(s)
	s = strings.Join(strings.Fields(s), " ")
	for _, p := range []string{"- ", "• ", "· ", "* "} {
		s = strings.TrimPrefix(s, p)
	}
	return prose.Tidy(strings.TrimSpace(s))
}

type summaryPoint struct {
	Group string `json:"group"`
	Text  string `json:"text"`
}

// formatSummary 는 요약 메모의 글을 만든다. kinds 는 근거 카드의 종류 목록, quarter 는 페이지의 기준 분기다.
// companies 는 telescope 의 회사 목록이다. 문단은 묶음 없는 것 → 회사(목록 순서) → 그 밖(받은 순서)으로 둔다.
func formatSummary(title string, points []summaryPoint, insights []string, kinds []string, quarter string, companies company.List) string {
	var b strings.Builder
	b.WriteString(summaryHead + " · " + title + "\n")

	type group struct {
		name  string
		lines []string
	}
	var groups []*group
	byName := map[string]*group{}
	for _, p := range points {
		g := byName[p.Group]
		if g == nil {
			g = &group{name: p.Group}
			byName[p.Group] = g
			groups = append(groups, g)
		}
		g.lines = append(g.lines, p.Text)
	}
	rank := func(g *group) int {
		if g.name == "" {
			return 0
		}
		if r := companies.Order(g.name); r > 0 {
			return r
		}
		return len(companies) + 1
	}
	// 안정 정렬: 알려진 회사는 정한 순서, 그 밖은 받은 순서
	for i := 1; i < len(groups); i++ {
		for j := i; j > 0 && rank(groups[j]) < rank(groups[j-1]); j-- {
			groups[j], groups[j-1] = groups[j-1], groups[j]
		}
	}
	for _, g := range groups {
		b.WriteString("\n")
		if g.name != "" {
			b.WriteString(g.name + "\n")
		}
		for _, l := range g.lines {
			b.WriteString("- " + l + "\n")
		}
	}

	b.WriteString("\nAI 해석\n")
	if len(insights) == 0 {
		b.WriteString("- 이번 근거로는 덧붙일 해석이 없습니다.\n")
	}
	for _, s := range insights {
		b.WriteString("- " + s + "\n")
	}

	count := map[string]int{}
	var order []string
	for _, k := range kinds {
		name := view.KindOf(k).Name // 세 화면이 같이 쓰는 카드 종류 이름
		if count[name] == 0 {
			order = append(order, name)
		}
		count[name]++
	}
	parts := make([]string, 0, len(order))
	for _, n := range order {
		parts = append(parts, fmt.Sprintf("%s %d장", n, count[n]))
	}
	foot := fmt.Sprintf("\n근거 카드 %d장(%s)", len(kinds), strings.Join(parts, ", "))
	if quarter != "" {
		foot += " · 기준 " + quarter
	}
	b.WriteString(foot)
	return b.String()
}

func (s *svc) addSummaryMemo(ctx context.Context, raw json.RawMessage) (any, error) {
	var in struct {
		posIn
		Title          string          `json:"title"`
		Points         json.RawMessage `json:"points"`
		Interpretation []string        `json:"interpretation"`
		CardIDs        []string        `json:"card_ids"`
	}
	if err := decode(raw, &in); err != nil {
		return nil, err
	}
	title := cleanLine(in.Title)
	if title == "" {
		return nil, errors.New("요약의 제목(title)을 한 줄로 넣어 주세요. 예: SKT 감가상각비·영업이익 요약")
	}
	if n := len([]rune(title)); n > maxSummaryTitle {
		return nil, fmt.Errorf("제목이 너무 깁니다(%d자). %d자 안으로 줄여 주세요(24자 안을 권합니다)", n, maxSummaryTitle)
	}
	points, err := parsePoints(in.Points)
	if err != nil {
		return nil, err
	}
	var insights []string
	for _, x := range in.Interpretation {
		if x = cleanLine(x); x == "" {
			continue
		}
		if len([]rune(x)) > maxPointLen {
			return nil, fmt.Errorf("해석 한 항목은 %d자 안으로 써 주세요", maxPointLen)
		}
		insights = append(insights, x)
	}
	if len(insights) > maxInsights {
		return nil, fmt.Errorf("해석은 %d개까지 넣습니다", maxInsights)
	}

	if len(in.CardIDs) == 0 {
		return nil, errors.New("요약한 카드의 card_id 를 card_ids 에 하나 이상 넣어 주세요")
	}
	if len(in.CardIDs) > maxSummaryCards {
		return nil, fmt.Errorf("한 요약에는 카드 %d장까지 넣습니다", maxSummaryCards)
	}
	id, err := s.canvasID(in.CanvasID)
	if err != nil {
		return nil, err
	}
	d, err := s.get(ctx, id)
	if err != nil {
		return nil, err
	}
	var targets, kinds []string
	seen := map[string]bool{}
	skippedAI, skippedStamp := 0, 0
	maxX, minY := math.Inf(-1), math.Inf(1)
	for _, cid := range in.CardIDs {
		if err := needUUID("card_ids", cid); err != nil {
			return nil, err
		}
		if seen[strings.ToLower(cid)] {
			continue
		}
		seen[strings.ToLower(cid)] = true
		c := findCard(d, cid)
		if c == nil {
			return nil, fmt.Errorf("이 페이지에 없는 카드입니다: %s. open_canvas 로 card_id 를 다시 확인해 주세요", cid)
		}
		k := str(c, "kind")
		switch {
		case IsWebAI(k):
			skippedAI++
			continue
		case IsStamp(k):
			skippedStamp++
			continue
		}
		targets = append(targets, str(c, "id"))
		kinds = append(kinds, k)
		maxX, minY = math.Max(maxX, num(c, "x")), math.Min(minY, num(c, "y"))
	}
	if len(targets) == 0 {
		return nil, errors.New("요약할 수 있는 카드가 없습니다. 웹 AI 카드와 도장은 근거가 아니니, 표, 문서, 메모 같은 카드를 넣어 주세요")
	}

	companies, _ := company.Load(ctx, s.c) // 받지 못하면 받은 순서대로 둔다
	for i, p := range points {
		if c, ok := companies.Find(p.Group); ok {
			points[i].Group = c.Short
		}
	}
	text := formatSummary(title, points, insights, kinds, d.Meta.Quarter, companies)
	if err := checkMemo(text); err != nil {
		return nil, err
	}
	cid, err := newUUID()
	if err != nil {
		return nil, err
	}
	e := event{"type": "add_memo", "cardId": cid, "text": text}
	switch {
	case in.X != nil && in.Y != nil:
		e["x"], e["y"] = *in.X, *in.Y
	default:
		// 근거 카드들의 오른쪽 칸. 웹 화면도 요약 카드를 고른 카드 옆에 둔다. 없으면 place 가 빈자리를 고른다
		if p, ok := nearSpot(d, maxX, minY, cellW); ok {
			e["x"], e["y"] = p.x, p.y
		}
	}
	// 만든 사람(createdBy)은 적지 않는다. 내 컴퓨터 페이지에서도 사용자가 쓴 메모로 보이지 않게 한다
	events := []event{e}
	links := make([]string, 0, len(targets))
	for _, t := range targets {
		lid, err := newUUID()
		if err != nil {
			return nil, err
		}
		events = append(events, event{"type": "add_link", "linkId": lid, "source": t, "target": cid})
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
	if !IsLocal(id) {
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
	out["link_ids"] = links
	if skippedAI > 0 {
		notes = append(notes, fmt.Sprintf("웹 AI 카드 %d장은 근거가 아니라 잇지 않았습니다.", skippedAI))
	}
	if skippedStamp > 0 {
		notes = append(notes, fmt.Sprintf("도장 %d개는 반응 표시라 잇지 않았습니다.", skippedStamp))
	}
	if len(notes) > 0 {
		out["note"] = strings.Join(notes, " ")
	}
	return out, nil
}

// parsePoints 는 points 를 읽는다. {group, text} 목록이 기본이고, 글 목록도 받는다(묶음 없이).
func parsePoints(raw json.RawMessage) ([]summaryPoint, error) {
	var ps []summaryPoint
	if len(raw) > 0 && string(raw) != "null" {
		if err := json.Unmarshal(raw, &ps); err != nil {
			var xs []string
			if json.Unmarshal(raw, &xs) != nil {
				return nil, errors.New("points 는 {group, text} 목록으로 넣어 주세요")
			}
			for _, x := range xs {
				ps = append(ps, summaryPoint{Text: x})
			}
		}
	}
	out := ps[:0:0]
	for _, p := range ps {
		p.Group = cleanLine(p.Group) // 회사 이름은 addSummaryMemo 가 telescope 의 회사 키로 맞춘다
		if p.Text = cleanLine(p.Text); p.Text == "" {
			continue
		}
		if len([]rune(p.Text)) > maxPointLen {
			return nil, fmt.Errorf("사실 한 줄은 %d자 안으로 써 주세요. 한 줄에 사실 하나만 적습니다", maxPointLen)
		}
		if len([]rune(p.Group)) > 20 {
			return nil, errors.New("group 은 회사 이름이나 \"비교\", \"문서\"처럼 짧게 적어 주세요")
		}
		out = append(out, p)
	}
	if len(out) == 0 {
		return nil, errors.New("요약할 사실(points)을 한 줄에 하나씩 넣어 주세요")
	}
	if len(out) > maxPoints {
		return nil, fmt.Errorf("사실은 %d줄까지 넣습니다. 길면 묶음별로 요약 메모를 나눠 주세요", maxPoints)
	}
	return out, nil
}
