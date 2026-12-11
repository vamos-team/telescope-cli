package report

import (
	"context"
	"net/http"
	"regexp"

	"stella/internal/api"
)

// 브라우저 화면(internal/web)이 카드 안에 그림을 그릴 때 보고서와 같은 그리기와 규칙을 쓰도록 내준다.

// IsKind 는 telescope 가 그림 자료를 계산해 주는 종류인지 본다.
func IsKind(k string) bool { _, ok := kinds[k]; return ok }

// KindName 은 그림 종류의 이름이다.
func KindName(k string) string { return kinds[k] }

// AnnualOnly 는 연간으로만 계산되는 그림인지 본다(telescope 웹 화면과 같은 규칙).
func AnnualOnly(k string) bool { return annualOnly[k] }

// ColorOf 는 i 번째 계열의 색이다.
func ColorOf(i int) string { return colorOf(i) }

// SeriesColor 는 그림의 i 번째 계열 색이다. 계열에 정해 둔 색이 있으면 그것을 쓴다.
func SeriesColor(sp *Spec, i int) string {
	if i < len(sp.Series) && sp.Series[i].Color != "" {
		return sp.Series[i].Color
	}
	return colorOf(i)
}

// SeriesName 은 범례에 적을 계열 이름이다.
func SeriesName(s Series, unit string) string { return seriesName(s, unit) }

// Num 은 그림 값을 보고서와 같은 모양(천 단위 쉼표, 비율은 %)으로 적는다.
func Num(v float64, format string) string { return num(v, format) }

// Money 는 공시 표의 단위 글자를 원 기준 배수로 바꾼다. 금액 단위가 아니면 0 이다.
func Money(unit string) float64 { return money(unit) }

// ChartFetcher 는 telescope 가 계산한 그림 자료(POST /api/v1/dashboard/charts)를 받는 함수를 돌려준다.
func ChartFetcher(c *api.Client) func(ctx context.Context, req map[string]any) (*Spec, error) {
	return func(ctx context.Context, req map[string]any) (*Spec, error) {
		var sp Spec
		if err := c.Do(ctx, http.MethodPost, "/api/v1/dashboard/charts", nil, req, &sp); err != nil {
			return nil, explain(err)
		}
		return &sp, nil
	}
}

// keepUnitRe 는 금액 표 안에서도 단위를 바꾸면 안 되는 행(주당 금액, 주식 수, 비율)의 계정 이름이다.
// 행마다 단위가 오지 않아(표 하나에 단위 하나) 이름으로 가린다. 터미널 페이지 화면과 브라우저 화면이 함께 쓴다.
var (
	keepUnitRe = regexp.MustCompile(`(?i)주당|\b(EPS|BPS|DPS)\b|주식\s*수|주식의\s*수|발행주식|수\s*\(주\)\s*$|\(%\)\s*$|%\s*$|(율|비율|배수)\s*(\([^)]*\))?\s*$`)
	notPerRe   = regexp.MustCompile(`주\s*당기`) // "보통주 당기순이익"의 "주 당기"는 주당이 아니다
)

// KeepUnit 은 단위를 바꾸지 않을 행인지 본다.
func KeepUnit(label string) bool {
	return keepUnitRe.MatchString(notPerRe.ReplaceAllString(label, ""))
}
