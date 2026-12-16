package web

// 조회 창 검색어의 기간 낱말. "26", "2026년", "2026Q1", "1Q26", "26.1Q", "26년 1분기", "1분기", "26.3월", "2026-09" 같은
// 낱말을 찾아 검색어에서 빼고, 공시 표의 기간(보통 "2026-09-30")으로 결과를 거르는 데 쓴다.

import (
	"fmt"
	"regexp"
	"strconv"
	"strings"
	"time"
)

// periodFilter 는 연도와 분기다. 0 이면 정하지 않은 것이다(분기만 있으면 모든 해의 그 분기).
type periodFilter struct {
	Year    int
	Quarter int
}

func (p periodFilter) empty() bool { return p.Year == 0 && p.Quarter == 0 }

// String 은 응답에 싣는 모양이다: "2026", "2026Q3", 분기만 있으면 "Q3", 없으면 "".
func (p periodFilter) String() string {
	switch {
	case p.Year != 0 && p.Quarter != 0:
		return fmt.Sprintf("%dQ%d", p.Year, p.Quarter)
	case p.Year != 0:
		return strconv.Itoa(p.Year)
	case p.Quarter != 0:
		return fmt.Sprintf("Q%d", p.Quarter)
	}
	return ""
}

// Korean 은 안내 글에 쓰는 모양이다: "2026년 3분기", "2026년", "3분기".
func (p periodFilter) Korean() string {
	switch {
	case p.Year != 0 && p.Quarter != 0:
		return fmt.Sprintf("%d년 %d분기", p.Year, p.Quarter)
	case p.Year != 0:
		return fmt.Sprintf("%d년", p.Year)
	case p.Quarter != 0:
		return fmt.Sprintf("%d분기", p.Quarter)
	}
	return ""
}

// match 는 공시 표의 기간이 거르는 기간에 드는지 본다. 기간을 읽지 못한 표는 들지 않는다.
func (p periodFilter) match(tablePeriod string) bool {
	y, q, ok := tableQuarter(tablePeriod)
	if !ok {
		return false
	}
	return (p.Year == 0 || p.Year == y) && (p.Quarter == 0 || p.Quarter == q)
}

var (
	reDate     = regexp.MustCompile(`(\d{4})[-./](\d{1,2})[-./](\d{1,2})`)
	reCompact  = regexp.MustCompile(`^(\d{4})(\d{2})(\d{2})$`)
	reYearQ    = regexp.MustCompile(`^(\d{4})\s*[Qq]([1-4])$`)
	reYearOnly = regexp.MustCompile(`^(\d{4})$`)
)

// tableQuarter 는 공시 표의 기간에서 연도와 분기를 읽는다. 기간이 범위면 끝나는 날을 쓴다.
// 달 3·6·9·12 는 1·2·3·4분기이고(그 사이의 달은 그 달이 든 분기), 사업보고서(12월 31일)는 4분기다. 연도만 있으면 4분기로 본다.
func tableQuarter(s string) (year, quarter int, ok bool) {
	s = strings.TrimSpace(s)
	if ms := reDate.FindAllStringSubmatch(s, -1); len(ms) > 0 {
		m := ms[len(ms)-1]
		return monthQuarter(m[1], m[2])
	}
	if m := reCompact.FindStringSubmatch(s); m != nil {
		return monthQuarter(m[1], m[2])
	}
	if m := reYearQ.FindStringSubmatch(s); m != nil {
		y, _ := strconv.Atoi(m[1])
		q, _ := strconv.Atoi(m[2])
		return y, q, true
	}
	if m := reYearOnly.FindStringSubmatch(s); m != nil {
		y, _ := strconv.Atoi(m[1])
		return y, 4, true
	}
	return 0, 0, false
}

func monthQuarter(ys, ms string) (int, int, bool) {
	y, _ := strconv.Atoi(ys)
	m, _ := strconv.Atoi(ms)
	if m < 1 || m > 12 {
		return 0, 0, false
	}
	return y, (m + 2) / 3, true
}

// 검색어 낱말 하나(또는 붙여 쓴 낱말)의 기간 모양. y 는 두 자리나 네 자리 연도다.
const yy = `(\d{2}|20\d{2})`

var (
	reTokYear      = regexp.MustCompile(`^` + yy + `년?$`)
	reTokYearQ     = regexp.MustCompile(`^` + yy + `[Qq]([1-4])$`)              // 2026Q1, 26Q1
	reTokQYear     = regexp.MustCompile(`^([1-4])[Qq]` + yy + `$`)              // 1Q26, 1Q2026
	reTokYearDotQ  = regexp.MustCompile(`^` + yy + `[.\-/]([1-4])[Qq]$`)        // 26.1Q
	reTokYearKorQ  = regexp.MustCompile(`^` + yy + `년?([1-4])분기$`)              // 26년1분기, 2026년3분기
	reTokYearMonth = regexp.MustCompile(`^` + yy + `[.\-/](0?[1-9]|1[0-2])월?$`) // 26.3월, 2026-09
	reTokKorQ      = regexp.MustCompile(`^([1-4])분기$`)                          // 1분기
	reTokQOnly     = regexp.MustCompile(`^(?:[Qq]([1-4])|([1-4])[Qq])$`)        // Q3, 3Q
)

// 두 자리 숫자만 쓴 낱말("26")은 2015~2039년 사이일 때만 연도로 본다.
const bareYearMin, bareYearMax = 15, 39

func toYear(s string) int {
	n, _ := strconv.Atoi(s)
	if n < 100 {
		n += 2000
	}
	return n
}

func atoi(s string) int { n, _ := strconv.Atoi(s); return n }

// periodToken 은 낱말 하나가 기간이면 그 연도와 분기를 돌려준다(없는 쪽은 0).
func periodToken(w string) (y, q int, ok bool) {
	switch {
	case reTokYear.MatchString(w):
		d := reTokYear.FindStringSubmatch(w)[1]
		if n := atoi(d); len(d) == 2 && !strings.HasSuffix(w, "년") && (n < bareYearMin || n > bareYearMax) {
			return 0, 0, false // "주석 12" 같은 숫자는 연도로 보지 않는다
		}
		return toYear(d), 0, true
	case reTokYearQ.MatchString(w):
		m := reTokYearQ.FindStringSubmatch(w)
		return toYear(m[1]), atoi(m[2]), true
	case reTokQYear.MatchString(w):
		m := reTokQYear.FindStringSubmatch(w)
		return toYear(m[2]), atoi(m[1]), true
	case reTokYearDotQ.MatchString(w):
		m := reTokYearDotQ.FindStringSubmatch(w)
		return toYear(m[1]), atoi(m[2]), true
	case reTokYearKorQ.MatchString(w):
		m := reTokYearKorQ.FindStringSubmatch(w)
		return toYear(m[1]), atoi(m[2]), true
	case reTokYearMonth.MatchString(w):
		m := reTokYearMonth.FindStringSubmatch(w)
		if len(m[1]) == 2 && !strings.HasSuffix(w, "월") {
			return 0, 0, false // "15-1", "10.5" 같은 주석 번호·숫자는 기간으로 보지 않는다("2026-09", "26.3월"은 기간)
		}
		return toYear(m[1]), (atoi(m[2]) + 2) / 3, true
	case reTokKorQ.MatchString(w):
		return 0, atoi(reTokKorQ.FindStringSubmatch(w)[1]), true
	case reTokQOnly.MatchString(w):
		m := reTokQOnly.FindStringSubmatch(w)
		return 0, atoi(m[1] + m[2]), true
	}
	return 0, 0, false
}

// notPeriodAfter 는 바로 뒤의 숫자를 기간으로 읽지 않는 낱말이다("주석 17", "IFRS 16", "제 26 기").
var notPeriodAfter = map[string]bool{"주석": true, "note": true, "notes": true, "ifrs": true, "k-ifrs": true, "kifrs": true, "ias": true, "기준서": true, "제": true}

var (
	reNumberish = regexp.MustCompile(`^[\d.\-/]+$`)
	reBareYY    = regexp.MustCompile(`^\d{2}$`)
)

func blocksPeriod(prev string) bool {
	l := strings.ToLower(prev)
	return notPeriodAfter[l] || strings.HasSuffix(l, "주석")
}

// isQuarterWord 는 "3분기", "Q3", "3Q" 처럼 분기만 적은 낱말인지 본다.
func isQuarterWord(w string) bool { return reTokKorQ.MatchString(w) || reTokQOnly.MatchString(w) }

func isCompanyWord(w string, all map[string][]string) bool {
	for _, names := range all {
		for _, n := range names {
			if strings.EqualFold(w, n) {
				return true
			}
		}
	}
	return false
}

// splitPeriod 는 검색어를 낱말로 나눠 기간 낱말을 빼고, 남은 낱말과 찾은 기간을 돌려준다.
// "26년 1분기"처럼 나눠 쓴 연도와 분기는 합친다. 연도나 분기가 둘 이상이면 처음 것을 쓴다.
// "26"처럼 두 자리 숫자만 쓴 낱말은 검색어가 그 낱말 하나뿐이거나, 다른 낱말에 회사나 분기가 있을 때만 연도로 본다.
// "주석", "IFRS", "기준서", "제" 바로 뒤의 숫자는 기간으로 보지 않는다.
// companies 는 회사 키 → 이름들이다(telescope 의 회사 목록). 비어 있으면 회사 낱말을 보지 않는다.
func splitPeriod(q string, companies map[string][]string) ([]string, periodFilter) {
	var words []string
	var p periodFilter
	fields := strings.Fields(q)
	hasCtx := false // 두 자리 숫자를 연도로 읽게 하는 다른 낱말(회사, 분기)이 있는지
	for _, w := range fields {
		if isCompanyWord(w, companies) || isQuarterWord(w) {
			hasCtx = true
		}
	}
	for i, w := range fields {
		if i > 0 && blocksPeriod(fields[i-1]) && reNumberish.MatchString(w) {
			words = append(words, w)
			continue
		}
		// 다른 낱말과 함께 쓴 두 자리 숫자는 공시가 있는 해(20 ~ 올해+1)일 때만 연도로 읽는다(예: "영업이익 26").
		// 그 밖의 숫자("30 리스")는 회사나 분기 낱말이 함께 있을 때만 연도로 본다.
		if reBareYY.MatchString(w) && len(fields) > 1 && !hasCtx && !recentYY(w) {
			words = append(words, w)
			continue
		}
		y, qt, ok := periodToken(w)
		if !ok {
			words = append(words, w)
			continue
		}
		if p.Year == 0 {
			p.Year = y
		}
		if p.Quarter == 0 {
			p.Quarter = qt
		}
	}
	return words, p
}

// parsePeriodParam 은 period 값("2026", "2026Q3", "Q3")을 읽는다. 검색어와 같은 모양도 받는다.
func parsePeriodParam(s string) (periodFilter, bool) {
	words, p := splitPeriod(s, nil)
	if len(words) > 0 || p.empty() {
		return periodFilter{}, false
	}
	return p, true
}

// recentYY 는 두 자리 숫자가 공시가 있을 만한 해(2020 ~ 올해+1)인지 본다.
func recentYY(w string) bool {
	n := atoi(w)
	return n >= 20 && 2000+n <= time.Now().Year()+1
}
