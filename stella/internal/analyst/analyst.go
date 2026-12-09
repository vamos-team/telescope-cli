// Package analyst 는 telescope 의 애널리스트 의견(예측모델 Jupeter 가 낸 투자의견·목표가 방향·쟁점과,
// 그것을 웹 AI 가 풀어 쓴 글)을 읽고 새로 만든다.
//
// 모델이 낸 신호는 참고 의견으로만 쓴다. 실제 애널리스트 리포트가 아니고, 근거나 결론으로 쓰지 않는다.
// 웹 AI 가 쓴 제목과 본문은 AI 정리 카드처럼 근거로 쓰지 않는다.
package analyst

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/url"
	"regexp"
	"strconv"
	"strings"
	"time"

	"stella/internal/api"
)

// Note 는 에이전트와 보고서가 함께 보여 줄 읽는 법이다.
const Note = "telescope 의 예측모델(Jupeter)이 재무 12분기와 IR·뉴스 문장으로 낸 참고 의견입니다. 실제 애널리스트 리포트가 아닙니다. " +
	"telescope 문서에 적힌 모델의 한계: 목표가 방향의 맞힘 정도(F1)는 시험 자료 0.74, 따로 둔 자료 0.69이고, 관점을 바꿔도 투자의견은 거의 같게 나옵니다. " +
	"직전 리포트가 입력에 없어 목표가 방향이 무엇에 견준 방향인지 정해져 있지 않습니다. 근거나 결론으로 쓰지 않고 참고로만 말합니다."

// Disclaimer 는 telescope 웹 화면이 이 카드에 붙이는 문구와 같다(페이지에서 만든 것, 연간).
const (
	DisclaimerRun    = "고른 자료 기준 모델 추정이며 투자 권유가 아닙니다."
	DisclaimerAnnual = "모델 추정이며 투자 권유가 아닙니다."
)

// Disclaimer 는 이 의견에 붙일 문구다.
func (v *View) Disclaimer() string {
	if v.Annual {
		return DisclaimerAnnual
	}
	return DisclaimerRun
}

// WebAINote 는 웹 AI 가 쓴 제목과 본문에 붙는 안내다.
const WebAINote = "모델 신호를 telescope 웹 AI 가 애널리스트 말투로 풀어 쓴 글입니다. 근거로 인용하지 않습니다."

var opinionName = map[string]string{"BUY": "매수", "HOLD": "중립", "SELL": "매도"}
var directionName = map[string]string{"UP": "상향", "KEEP": "유지", "DOWN": "하향"}

// Prob 은 라벨 하나와 그 확률이다.
type Prob struct {
	Label string  // BUY, UP 같은 서버 라벨
	Name  string  // 매수, 상향 같은 한국어 이름
	P     float64 // 0~1. 서버가 주지 않았으면 -1
}

// Signal 은 고른 라벨과 라벨마다의 확률이다.
type Signal struct {
	Label, Name string
	Probs       []Prob // 정해진 순서(매수·중립·매도, 상향·유지·하향)
}

// Price 는 기준 시점까지의 마지막 종가다.
type Price struct {
	Value      float64
	Unit, Date string
}

// Keyword 는 쟁점 낱말과 비중이다.
type Keyword struct {
	Word   string
	Weight float64 // 없으면 0
}

// View 는 애널리스트 의견 하나다. 페이지에서 만든 것(Annual false)과 회사·연도별로 미리 만든 것(Annual true)이 같은 모양이다.
type View struct {
	ID, JobID     int64
	CanvasID      int64 // 페이지에서 만든 것이면 그 페이지 번호
	Annual        bool
	Status        string // QUEUED, RUNNING, SUCCEEDED, FAILED (연간은 READY, PENDING, FAILED, NONE)
	Error         string
	Company       string
	Year          int
	AsOf          string
	CreatedSource string // web, stela
	Opinion       *Signal
	Direction     *Signal
	Price         *Price
	Agenda        []Keyword
	EvidenceTypes []Prob
	Title, Body   string // 웹 AI 글. 본문은 근거 표시([doc:41] 등)를 뺀 글
	EvidenceCards []string
	SkippedCards  []string
	Missing       []string
	Warnings      []string
	Model         string
}

// Ready 는 결과를 읽을 수 있는지 본다.
func (v *View) Ready() bool {
	return v != nil && (v.Status == "SUCCEEDED" || v.Status == "READY") && (v.Opinion != nil || v.Direction != nil || v.Title != "" || v.Body != "")
}

type serverResult struct {
	Company         string      `json:"company"`
	Year            int         `json:"year"`
	Opinion         *labelProbs `json:"opinion"`
	TargetDirection *labelProbs `json:"targetDirection"`
	CurrentPrice    *struct {
		Value *float64 `json:"value"`
		Unit  string   `json:"unit"`
		Date  string   `json:"date"`
	} `json:"currentPrice"`
	Agenda []struct {
		Keyword string   `json:"keyword"`
		Weight  *float64 `json:"weight"`
	} `json:"agenda"`
	EvidenceTypes []struct {
		Type string   `json:"type"`
		Name string   `json:"name"`
		Prob *float64 `json:"prob"`
	} `json:"evidenceTypes"`
	Summary *struct {
		Title string `json:"title"`
		Body  string `json:"body"`
	} `json:"summary"`
	EvidenceCardIDs []string `json:"evidenceCardIds"`
	Meta            *struct {
		MissingInputs []string `json:"missingInputs"`
		Warnings      []string `json:"warnings"`
		SkippedCards  []struct {
			CardID string `json:"cardId"`
		} `json:"skippedCards"`
		Model *struct {
			Name     string `json:"name"`
			Revision string `json:"revision"`
		} `json:"model"`
	} `json:"meta"`
}

type labelProbs struct {
	Label string              `json:"label"`
	Probs map[string]*float64 `json:"probs"`
}

func signal(lp *labelProbs, order []string, names map[string]string) *Signal {
	if lp == nil || names[lp.Label] == "" {
		return nil // 정해진 라벨이 아니면 없는 것으로 본다(웹 화면과 같다)
	}
	s := &Signal{Label: lp.Label, Name: names[lp.Label]}
	for _, k := range order {
		p := -1.0
		if v := lp.Probs[k]; v != nil && *v >= 0 && *v <= 1 {
			p = *v
		}
		s.Probs = append(s.Probs, Prob{Label: k, Name: names[k], P: p})
	}
	return s
}

var citeRe = regexp.MustCompile(`[ \t]*\[[^\[\]\n]+\]`)

// fill 은 서버 결과를 View 에 옮긴다.
func (v *View) fill(raw json.RawMessage) error {
	if len(raw) == 0 || string(raw) == "null" {
		return nil
	}
	var r serverResult
	if err := json.Unmarshal(raw, &r); err != nil {
		return errors.New("애널리스트 의견 결과를 읽지 못했습니다: " + err.Error())
	}
	if r.Company != "" {
		v.Company = r.Company
	}
	if r.Year > 0 {
		v.Year = r.Year
	}
	v.Opinion = signal(r.Opinion, []string{"BUY", "HOLD", "SELL"}, opinionName)
	v.Direction = signal(r.TargetDirection, []string{"UP", "KEEP", "DOWN"}, directionName)
	if p := r.CurrentPrice; p != nil && p.Value != nil {
		unit := p.Unit
		if unit == "" {
			unit = "원"
		}
		v.Price = &Price{Value: *p.Value, Unit: unit, Date: p.Date}
	}
	for _, a := range r.Agenda {
		if w := strings.TrimSpace(a.Keyword); w != "" {
			k := Keyword{Word: w}
			if a.Weight != nil {
				k.Weight = *a.Weight
			}
			v.Agenda = append(v.Agenda, k)
		}
	}
	for _, t := range r.EvidenceTypes {
		name := strings.TrimSpace(t.Name)
		if name == "" {
			name = t.Type
		}
		if name == "" {
			continue
		}
		p := -1.0
		if t.Prob != nil {
			p = *t.Prob
		}
		v.EvidenceTypes = append(v.EvidenceTypes, Prob{Label: t.Type, Name: name, P: p})
	}
	if s := r.Summary; s != nil {
		v.Title = strings.TrimSpace(s.Title)
		v.Body = strings.TrimSpace(citeRe.ReplaceAllString(s.Body, ""))
	}
	v.EvidenceCards = r.EvidenceCardIDs
	if m := r.Meta; m != nil {
		v.Missing, v.Warnings = m.MissingInputs, m.Warnings
		for _, c := range m.SkippedCards {
			if c.CardID != "" {
				v.SkippedCards = append(v.SkippedCards, c.CardID)
			}
		}
		if m.Model != nil {
			v.Model = m.Model.Name
		}
	}
	return nil
}

// Get 은 페이지에서 만든 애널리스트 의견 하나를 읽는다(GET /api/v1/analyst-views/{id}).
func Get(ctx context.Context, c *api.Client, id int64) (*View, error) {
	var res struct {
		ID            int64           `json:"id"`
		CanvasID      int64           `json:"canvasId"`
		JobID         int64           `json:"jobId"`
		Status        string          `json:"status"`
		ErrorMessage  string          `json:"errorMessage"`
		AsOfDate      string          `json:"asOfDate"`
		Company       string          `json:"company"`
		CreatedSource string          `json:"createdSource"`
		Result        json.RawMessage `json:"result"`
	}
	if err := c.Do(ctx, http.MethodGet, "/api/v1/analyst-views/"+strconv.FormatInt(id, 10), nil, nil, &res); err != nil {
		return nil, explain(err)
	}
	v := &View{ID: res.ID, CanvasID: res.CanvasID, JobID: res.JobID, Status: res.Status, Error: res.ErrorMessage, AsOf: res.AsOfDate,
		Company: res.Company, CreatedSource: res.CreatedSource}
	return v, v.fill(res.Result)
}

// Insight 는 회사·연도별로 미리 만든 애널리스트 의견을 읽는다(GET /api/v1/analyst-insights). 새로 만들지 않는다.
func Insight(ctx context.Context, c *api.Client, company string, year int) (*View, error) {
	var res struct {
		Company          string          `json:"company"`
		Year             int             `json:"year"`
		Status           string          `json:"status"`
		AnalystInsightID int64           `json:"analystInsightId"`
		JobID            int64           `json:"jobId"`
		AsOfDate         string          `json:"asOfDate"`
		ErrorMessage     string          `json:"errorMessage"`
		Result           json.RawMessage `json:"result"`
	}
	q := url.Values{"company": {company}, "year": {strconv.Itoa(year)}}
	if err := c.Do(ctx, http.MethodGet, "/api/v1/analyst-insights", q, nil, &res); err != nil {
		return nil, explain(err)
	}
	v := &View{ID: res.AnalystInsightID, JobID: res.JobID, Annual: true, Status: res.Status, Error: res.ErrorMessage,
		Company: res.Company, Year: res.Year, AsOf: res.AsOfDate}
	return v, v.fill(res.Result)
}

// Start 는 페이지에서 고른 카드로 애널리스트 의견을 새로 만들게 한다(POST /api/v1/analyst-views).
// 같은 카드와 회사로 끝나지 않은 실행이 있으면 서버가 그 실행 번호를 돌려준다.
func Start(ctx context.Context, c *api.Client, canvasID int64, cards []string, company string) (runID, jobID int64, err error) {
	var res struct {
		JobID         int64 `json:"jobId"`
		AnalystViewID int64 `json:"analystViewId"`
	}
	body := map[string]any{"canvasId": canvasID, "selectedCardIds": cards, "company": company}
	if err := c.Do(ctx, http.MethodPost, "/api/v1/analyst-views", nil, body, &res); err != nil {
		return 0, 0, explain(err)
	}
	if res.AnalystViewID <= 0 || res.JobID <= 0 {
		return 0, 0, errors.New("telescope 가 애널리스트 의견 실행 번호를 돌려주지 않았습니다")
	}
	return res.AnalystViewID, res.JobID, nil
}

// Wait 는 작업이 끝나거나 ctx 가 끝날 때까지 작업 상태(GET /api/v1/jobs/{id})를 본다.
// 서버는 이 조회 때 결과를 받아 저장하므로 결과 조회가 아니라 작업 조회로 기다린다.
// ctx 가 먼저 끝나면 마지막 상태와 함께 nil 을 돌려준다.
func Wait(ctx context.Context, c *api.Client, jobID int64, every time.Duration) (status, message string, err error) {
	for {
		var res struct {
			Status       string `json:"status"`
			ErrorMessage string `json:"errorMessage"`
		}
		if err := c.Do(ctx, http.MethodGet, "/api/v1/jobs/"+strconv.FormatInt(jobID, 10), nil, nil, &res); err != nil {
			if ctx.Err() != nil {
				return status, "", nil
			}
			return "", "", explain(err)
		}
		status = res.Status
		if status == "SUCCEEDED" || status == "FAILED" {
			return status, res.ErrorMessage, nil
		}
		select {
		case <-ctx.Done():
			return status, "", nil
		case <-time.After(every):
		}
	}
}

// explain 은 서버 오류를 사용자에게 보일 말로 바꾼다. 서버가 화면에 보일 문구를 준 C001 은 그대로 둔다.
func explain(err error) error {
	var e *api.Error
	if !errors.As(err, &e) {
		return err
	}
	switch e.Code {
	case "C001":
		return errors.New(e.Message)
	case "C002":
		return errors.New("telescope 에 그 애널리스트 의견이나 페이지가 없습니다")
	case "K001", "K002":
		return errors.New("이 페이지의 애널리스트 의견을 보거나 만들 권한이 없습니다. 만들려면 편집 권한이 있어야 합니다")
	case "P005":
		return errors.New("telescope 에 지금 쓰는 재무 데이터가 없어 애널리스트 의견을 만들 수 없습니다")
	}
	return err
}

// CardText 는 페이지 카드에 적을 한 줄이다. telescope 웹 화면과 같이 제목, 없으면 본문 첫 문장, 500자까지다.
func (v *View) CardText() string {
	t := plain(v.Title)
	if t == "" {
		for _, line := range strings.Split(v.Body, "\n") {
			if l := plain(line); l != "" {
				t = l
				if m := strings.TrimSpace(firstSentence.FindString(l)); m != "" {
					t = m
				}
				break
			}
		}
	}
	if r := []rune(t); len(r) > 500 {
		t = string(r[:500])
	}
	if t == "" {
		t = "애널리스트 Agent"
	}
	return t
}

var firstSentence = regexp.MustCompile(`^.*?[.!?。](\s|$)`)

func plain(s string) string { return strings.Join(strings.Fields(s), " ") }

func pct(p float64) string {
	if p < 0 {
		return "알 수 없음"
	}
	return fmt.Sprintf("%.0f%%", p*100)
}

// Summary 는 신호를 한 줄로 적는다. 예: "투자의견 매수(매수 82%, 중립 17%, 매도 1%), 목표가 방향 유지(…)"
func (v *View) Summary() string {
	var parts []string
	for _, x := range []struct {
		name string
		s    *Signal
	}{{"투자의견", v.Opinion}, {"목표가 방향", v.Direction}} {
		if x.s == nil {
			continue
		}
		var ps []string
		for _, p := range x.s.Probs {
			ps = append(ps, p.Name+" "+pct(p.P))
		}
		parts = append(parts, fmt.Sprintf("%s %s(%s)", x.name, x.s.Name, strings.Join(ps, ", ")))
	}
	return strings.Join(parts, ", ")
}

// Tool 은 에이전트에게 돌려줄 모양이다.
func (v *View) Tool() map[string]any {
	out := map[string]any{"status": v.Status, "company": v.Company}
	if v.Annual {
		out["kind"] = "연간(회사·연도별로 미리 만든 것)"
		out["year"] = v.Year
		if v.ID > 0 {
			out["insight_id"] = v.ID
		}
	} else {
		out["kind"] = "페이지에서 만든 것"
		out["run_id"] = v.ID
		if v.CreatedSource != "" {
			out["made_from"] = map[string]string{"web": "telescope 웹 화면", "stela": "stella"}[v.CreatedSource]
		}
	}
	if v.AsOf != "" {
		out["as_of"] = v.AsOf
	}
	if v.Error != "" {
		out["error"] = v.Error
	}
	if !v.Ready() {
		out["note"] = map[string]string{
			"QUEUED":  "아직 시작 전입니다.",
			"RUNNING": "만드는 중입니다.",
			"PENDING": "telescope 가 만드는 중입니다.",
			"NONE":    "telescope 가 이 회사·연도의 의견을 아직 만들지 않았습니다. 연간 의견은 telescope 관리자가 만듭니다.",
			"FAILED":  "만들지 못했습니다.",
		}[v.Status]
		return out
	}
	sig := func(s *Signal) map[string]any {
		probs := map[string]any{}
		for _, p := range s.Probs {
			if p.P >= 0 {
				probs[p.Name] = p.P
			}
		}
		return map[string]any{"label": s.Name, "probs": probs}
	}
	if v.Opinion != nil {
		out["opinion"] = sig(v.Opinion)
	}
	if v.Direction != nil {
		out["target_direction"] = sig(v.Direction)
	}
	if v.Price != nil {
		out["current_price"] = map[string]any{"value": v.Price.Value, "unit": v.Price.Unit, "date": v.Price.Date}
	}
	if len(v.Agenda) > 0 {
		var ws []string
		for _, k := range v.Agenda {
			ws = append(ws, k.Word)
		}
		out["agenda"] = ws
	}
	if len(v.EvidenceTypes) > 0 {
		var ts []string
		for _, t := range v.EvidenceTypes {
			ts = append(ts, t.Name)
		}
		out["evidence_types"] = ts
	}
	if v.Title != "" || v.Body != "" {
		out["web_ai_text"] = map[string]any{"title": v.Title, "body": v.Body, "note": WebAINote}
	}
	if len(v.EvidenceCards) > 0 {
		out["evidence_card_ids"] = v.EvidenceCards
	}
	if len(v.Missing) > 0 {
		out["missing_inputs"] = v.Missing
	}
	if len(v.Warnings) > 0 {
		out["warnings"] = v.Warnings
	}
	if v.Model != "" {
		out["model"] = v.Model
	}
	out["note"] = v.Disclaimer() + " " + Note
	return out
}

// Company 는 회사 이름을 서버 값(SKT, KT, LGU+)으로 맞춘다. 모르면 빈 문자열이다.
func Company(s string) string {
	k := strings.ToUpper(strings.Join(strings.Fields(s), ""))
	switch k {
	case "SKT", "SK텔레콤", "SKTELECOM":
		return "SKT"
	case "KT", "케이티":
		return "KT"
	case "LGU+", "LGU", "LG유플러스", "LGUPLUS", "엘지유플러스":
		return "LGU+"
	}
	return ""
}
