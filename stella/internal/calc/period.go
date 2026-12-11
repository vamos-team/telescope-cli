package calc

import (
	"errors"
	"math"
	"regexp"
	"sort"
	"strconv"
	"strings"
)

// period 는 기간 이름("2025", "2025Q1")을 푼 것이다. Q 는 연간이면 0 이다.
type period struct {
	Y, Q int
}

func parsePeriod(s string) (period, bool) {
	if !rePeriod.MatchString(s) {
		return period{}, false
	}
	y, _ := strconv.Atoi(s[:4])
	if len(s) == 4 {
		return period{Y: y}, true
	}
	return period{Y: y, Q: int(s[5] - '0')}, true
}

func (p period) String() string {
	if p.Q == 0 {
		return strconv.Itoa(p.Y)
	}
	return strconv.Itoa(p.Y) + "Q" + strconv.Itoa(p.Q)
}

// shift 는 n 기간 뒤(음수면 앞)의 기간이다. 연간은 해, 분기는 분기 단위로 옮긴다.
func (p period) shift(n int) period {
	if p.Q == 0 {
		return period{Y: p.Y + n}
	}
	i := p.Y*4 + p.Q - 1 + n
	return period{Y: floorDiv(i, 4), Q: i - floorDiv(i, 4)*4 + 1}
}

func floorDiv(a, b int) int {
	return int(math.Floor(float64(a) / float64(b)))
}

// years 는 두 기간 사이의 햇수다. 분기는 분기 차를 4로 나눈다.
func years(a, b period) float64 {
	if a.Q == 0 || b.Q == 0 {
		return float64(b.Y - a.Y)
	}
	return float64((b.Y*4+b.Q)-(a.Y*4+a.Q)) / 4
}

// bound 는 기간을 견줄 수 있는 수로 바꾼다. 연간은 아래쪽이 그해의 처음, 위쪽이 그해의 끝이다(서버와 같은 규칙).
func bound(p string, low bool) int {
	y, _ := strconv.Atoi(p[:4])
	if len(p) == 4 {
		if low {
			return y * 10
		}
		return y*10 + 9
	}
	return y*10 + int(p[5]-'0')
}

// spanCount 는 from~to 에 드는 기간의 수다.
func spanCount(from, to, freq string) int {
	a, _ := parsePeriod(from)
	b, _ := parsePeriod(to)
	if freq == "year" {
		return b.Y - a.Y + 1
	}
	if a.Q == 0 {
		a.Q = 1
	}
	if b.Q == 0 {
		b.Q = 4
	}
	return (b.Y*4 + b.Q) - (a.Y*4 + a.Q) + 1
}

// labelLess 는 기간 이름의 순서다. 빈 이름, 연도 오름차순(같은 해는 연간, Q1..Q4 순), 그 뒤에 묶은 기간(합계·평균·cagr)이다.
func labelLess(a, b string) bool {
	ra, rb := labelRank(a), labelRank(b)
	if ra != rb {
		return ra < rb
	}
	if ra == 1 {
		pa, _ := parsePeriod(a)
		pb, _ := parsePeriod(b)
		if pa.Y != pb.Y {
			return pa.Y < pb.Y
		}
		return pa.Q < pb.Q
	}
	return a < b
}

func labelRank(s string) int {
	switch {
	case s == "":
		return 0
	case rePeriod.MatchString(s):
		return 1
	}
	return 2
}

func sortLabels(ls []string) {
	sort.SliceStable(ls, func(i, j int) bool { return labelLess(ls[i], ls[j]) })
}

// 단위 표. mult 는 원(금액) 또는 그대로(그 밖)로 바꾸는 배수, dim 은 금액이면 1.
type unitInfo struct {
	mult float64
	dim  int
	kind string // money | percent | times | count
}

var units = map[string]unitInfo{
	"원": {1, 1, "money"}, "KRW": {1, 1, "money"}, "천원": {1e3, 1, "money"}, "만원": {1e4, 1, "money"},
	"십만원": {1e5, 1, "money"}, "백만원": {1e6, 1, "money"}, "천만원": {1e7, 1, "money"},
	"억원": {1e8, 1, "money"}, "십억원": {1e9, 1, "money"}, "백억원": {1e10, 1, "money"},
	"천억원": {1e11, 1, "money"}, "조원": {1e12, 1, "money"},
	"%": {1, 0, "percent"}, "배": {1, 0, "times"},
}

// unitHead 는 단위 앞에 붙는 머리말이다: "단위:", "(단위 : 백만원)".
var unitHead = regexp.MustCompile(`^단위[:：]?`)

// unitKey 는 단위 글에서 빈칸, 괄호, "단위:" 머리말을 벗긴다.
func unitKey(u string) string {
	k := strings.ReplaceAll(strings.TrimSpace(u), " ", "")
	k = strings.Trim(k, "()[]（）")
	return strings.Trim(unitHead.ReplaceAllString(k, ""), "()[]（）")
}

// unitOf 는 단위 글을 풀어 준다. 모르는 단위(주, 명 등)는 일반 수다.
func unitOf(u string) unitInfo {
	k := unitKey(u)
	if k == "" {
		return unitInfo{1, 0, "count"}
	}
	if info, ok := units[k]; ok {
		return info
	}
	if strings.EqualFold(k, "krw") {
		return units["원"]
	}
	return unitInfo{1, 0, "count"}
}

// moneyLike 는 금액 단위로 보이는 글이다.
var moneyLike = regexp.MustCompile(`(?i)원|달러|유로|엔|위안|usd|eur|jpy|cny|\$|€|¥`)

// unknownMoney 는 금액 단위로 보이는데 풀지 못한 단위인지 본다. 이런 값은 환산 없이 그냥 수로 셈하게 되어 자릿수가 틀린다.
func unknownMoney(u string) bool {
	k := unitKey(u)
	if k == "" || strings.EqualFold(k, "krw") {
		return false
	}
	_, ok := units[k]
	return !ok && moneyLike.MatchString(k)
}

// plainNumber 는 쉼표를 뺀 숫자 글의 모양이다: 부호, 숫자, 소수점만.
var plainNumber = regexp.MustCompile(`^[+-]?(\d+(\.\d*)?|\.\d+)$`)

// parseNumber 는 사람이 쓴 숫자 글을 읽는다. 쉼표, 괄호 음수, 앞뒤 공백을 받는다.
func parseNumber(s string) (float64, error) {
	t := strings.TrimSpace(s)
	neg := false
	if strings.HasPrefix(t, "(") && strings.HasSuffix(t, ")") {
		neg, t = true, strings.TrimSpace(t[1:len(t)-1])
		// "(-879)" 처럼 음수 표시가 겹치면 어느 쪽인지 알 수 없다. 뒤집어 양수로 읽지 않고 받지 않는다.
		if strings.HasPrefix(t, "-") || strings.HasPrefix(t, "+") {
			return 0, errors.New("음수 표시가 겹침")
		}
	}
	t = strings.ReplaceAll(t, ",", "")
	if t == "" {
		return 0, errors.New("빈 글")
	}
	if !plainNumber.MatchString(t) { // 1e3, 0x1p4, Inf 같은 글은 숫자로 받지 않는다
		return 0, errors.New("숫자가 아님")
	}
	v, err := strconv.ParseFloat(t, 64)
	if err != nil || math.IsNaN(v) || math.IsInf(v, 0) {
		return 0, errors.New("숫자가 아님")
	}
	if neg {
		v = -v
	}
	return v, nil
}
