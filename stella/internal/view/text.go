// Package view 는 터미널 안에서 페이지를 보고 고치는 화면이다. 데이터는 telescope 페이지 그대로이고, 여기서는 보는 방식만 다르다.
package view

import (
	"fmt"
	"math"
	"regexp"
	"strings"
)

// runeW 는 글자 하나가 터미널에서 차지하는 칸 수다. 한글과 한자는 두 칸이다.
func runeW(r rune) int {
	switch {
	case r == 0x200d || (r >= 0x300 && r <= 0x36f):
		return 0
	case r >= 0x1100 && (r <= 0x115f || (r >= 0x2e80 && r <= 0xa4cf) || (r >= 0xac00 && r <= 0xd7a3) ||
		(r >= 0xf900 && r <= 0xfaff) || (r >= 0xfe30 && r <= 0xfe4f) || (r >= 0xff00 && r <= 0xff60) || (r >= 0xffe0 && r <= 0xffe6) || r >= 0x1f300):
		return 2
	}
	return 1
}

func width(s string) int {
	n := 0
	for _, r := range s {
		n += runeW(r)
	}
	return n
}

// clip 은 s 를 w 칸 안에 들어가게 자른다. 잘랐으면 끝에 … 를 붙인다.
func clip(s string, w int) string {
	if w <= 0 {
		return ""
	}
	if width(s) <= w {
		return s
	}
	n := 0
	var b strings.Builder
	for _, r := range s {
		if n+runeW(r) > w-1 {
			break
		}
		n += runeW(r)
		b.WriteRune(r)
	}
	return b.String() + "…"
}

// fit 은 s 를 정확히 w 칸으로 만든다(자르거나 빈칸을 채운다).
func fit(s string, w int) string {
	s = clip(s, w)
	if d := w - width(s); d > 0 {
		s += strings.Repeat(" ", d)
	}
	return s
}

// right 는 s 를 w 칸의 오른쪽에 붙인다.
func right(s string, w int) string {
	s = clip(s, w)
	if d := w - width(s); d > 0 {
		s = strings.Repeat(" ", d) + s
	}
	return s
}

// wrap 은 글을 w 칸에 맞춰 여러 줄로 나눈다. 줄바꿈은 지킨다.
func wrap(text string, w int) []string {
	if w < 4 {
		w = 4
	}
	var out []string
	for _, line := range strings.Split(strings.ReplaceAll(text, "\r", ""), "\n") {
		line = strings.ReplaceAll(line, "\t", "  ")
		if line == "" {
			out = append(out, "")
			continue
		}
		var b strings.Builder
		n := 0
		for _, r := range line {
			if n+runeW(r) > w {
				out = append(out, b.String())
				b.Reset()
				n = 0
			}
			b.WriteRune(r)
			n += runeW(r)
		}
		out = append(out, b.String())
	}
	return out
}

// comma 는 정수에 천 단위 쉼표를 넣는다.
func comma(n int64) string {
	neg := n < 0
	if neg {
		n = -n
	}
	s := fmt.Sprint(n)
	var b strings.Builder
	for i, c := range s {
		if i > 0 && (len(s)-i)%3 == 0 {
			b.WriteByte(',')
		}
		b.WriteRune(c)
	}
	if neg {
		return "-" + b.String()
	}
	return b.String()
}

// scale 은 표의 값들을 읽기 좋은 단위로 바꿀 나눗수와 그 단위 이름을 정한다.
// 원 단위의 큰 금액만 억원으로 바꾸고(반올림), 나머지는 공시에 적힌 그대로 둔다.
func scale(unit string, vals []float64) (div float64, label string) {
	if unit != "원" {
		return 1, unit
	}
	big := 0.0
	for _, v := range vals {
		big = math.Max(big, math.Abs(v))
	}
	if big >= 1e10 {
		return 1e8, "억원 (반올림)"
	}
	return 1, unit
}

// keepUnitRe 는 금액 표 안에서도 단위를 바꾸면 안 되는 행(주당 금액, 주식 수, 비율)의 계정 이름이다.
// 행마다 단위가 오지 않아(표 하나에 단위 하나) 이름으로 가린다. 브라우저 화면의 keepUnit 과 같다.
var (
	keepUnitRe = regexp.MustCompile(`(?i)주당|\b(EPS|BPS|DPS)\b|주식\s*수|주식의\s*수|발행주식|\(주\)|%|(율|비율|배수)\s*(\([^)]*\))?\s*$`)
	notPerRe   = regexp.MustCompile(`주\s*당기`) // "보통주 당기순이익"의 "주 당기"는 주당이 아니다
)

func perShare(label string) bool {
	return keepUnitRe.MatchString(notPerRe.ReplaceAllString(label, ""))
}

// number 는 값 하나를 적는다. 소수가 있는 값(비율 등)은 소수 둘째 자리까지 적는다.
func number(v, div float64) string {
	v /= div
	if div == 1 && v != math.Trunc(v) && math.Abs(v) < 1e6 {
		return fmt.Sprintf("%.2f", v)
	}
	return comma(int64(math.Round(v)))
}
