package analyst

import (
	"context"
	"encoding/json"
	"errors"
	"strings"

	"stella/internal/api"
	"stella/internal/tool"
)

// Tools 는 회사·연도별 애널리스트 의견을 읽는 도구를 돌려준다. 페이지 카드를 읽고 만드는 도구는 canvas 묶음에 있다.
func Tools(c *api.Client) []tool.Tool {
	return []tool.Tool{{
		Name: "get_analyst_insight",
		Description: "회사·연도별로 telescope 가 미리 만들어 둔 애널리스트 의견을 읽습니다(telescope 웹 화면 둘러보기의 연간 인사이트와 같은 것). " +
			"그해 12월 31일까지 나온 공용 자료로 예측모델(Jupeter)이 낸 투자의견과 목표가 방향의 확률, 현재 주가, 쟁점 낱말과, 그것을 웹 AI 가 풀어 쓴 글(web_ai_text)을 돌려줍니다. " +
			"아직 없으면 status 가 PENDING(만드는 중), NONE(준비 전), FAILED(실패)이고 결과가 없습니다. 읽기만 하고 새로 만들지 않습니다. " +
			Note + " web_ai_text 는 인용하지 않습니다.",
		Schema: tool.Object(map[string]any{
			"company": tool.Prop("string", "회사입니다. SKT, KT, LGU+ 가운데 하나입니다."),
			"year":    tool.Prop("integer", "연도입니다. telescope 가 만드는 연도(보통 최근 5년, 예: 2021~2025) 가운데 하나입니다."),
		}, "company", "year"),
		Run: func(ctx context.Context, raw json.RawMessage) (any, error) {
			var in struct {
				Company string `json:"company"`
				Year    int    `json:"year"`
			}
			d := json.NewDecoder(strings.NewReader(string(raw)))
			if err := d.Decode(&in); err != nil {
				return nil, errors.New("입력을 읽지 못했습니다: " + err.Error())
			}
			company := Company(in.Company)
			if company == "" {
				return nil, errors.New("회사는 SKT, KT, LGU+ 가운데 하나여야 합니다")
			}
			if in.Year < 2000 || in.Year > 2100 {
				return nil, errors.New("연도를 2025 처럼 네 자리로 넣어 주세요")
			}
			v, err := Insight(ctx, c, company, in.Year)
			if err != nil {
				return nil, err
			}
			return v.Tool(), nil
		},
	}}
}
