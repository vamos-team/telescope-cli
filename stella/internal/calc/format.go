package calc

import (
	"math"
	"strconv"
	"strings"
)

// Missing 은 값이 없는 칸의 보이기 글이다.
const Missing = "값 없음"

// Display 는 값을 형식에 맞춰 읽기 좋은 글로 바꾼다. amount 는 원 단위 값을 받는다.
func Display(v *float64, format string) string {
	if v == nil || math.IsNaN(*v) || math.IsInf(*v, 0) {
		return Missing
	}
	switch format {
	case FormatAmount:
		return Money(*v)
	case FormatPercent:
		return Percent(*v)
	case FormatTimes:
		return Commas(*v, 2, false) + "배"
	}
	return Commas(*v, 2, true)
}

// Percent 는 "12.3%" 모양이다. 0.1% 에 못 미치는 값은 소수 둘째 자리까지 보인다.
func Percent(v float64) string {
	dec := 1
	if a := math.Abs(v); a > 0 && a < 0.095 { // 소수 첫째 자리로는 0.1 에 못 미치는 값
		dec = 2
	}
	return Commas(v, dec, false) + "%"
}

// Money 는 원 단위 금액을 한국어 금액 글로 바꾼다.
// 1조 이상은 "17조 992억원", 100억 이상은 "8,520억원", 1억 이상은 백만원 단위까지("3억 2,000만원"),
// 100만 이상 1억 미만은 만원 단위까지("4,540만원"), 1만 이상 100만 미만은 원 단위까지("53만 2,000원"),
// 1만 미만은 원 그대로("8,300원")다.
func Money(v float64) string {
	sign := ""
	if v < 0 {
		sign, v = "-", -v
	}
	var s string
	switch {
	case v >= 1e10:
		eok := int64(math.Round(v / 1e8))
		jo, rest := eok/10000, eok%10000
		switch {
		case jo == 0:
			s = group(rest) + "억원"
		case rest == 0:
			s = group(jo) + "조원"
		default:
			s = group(jo) + "조 " + group(rest) + "억원"
		}
	case v >= 1e8:
		mil := int64(math.Round(v / 1e6))   // 백만원 단위
		eok, rest := mil/100, (mil%100)*100 // 만원
		if rest == 0 {
			s = group(eok) + "억원"
		} else {
			s = group(eok) + "억 " + group(rest) + "만원"
		}
	case v >= 1e6:
		man := int64(math.Round(v / 1e4)) // 만원 단위
		if man >= 10000 {
			s = "1억원"
		} else {
			s = group(man) + "만원"
		}
	default:
		r := int64(math.Round(v))
		if r == 0 {
			sign = ""
		}
		man, rest := r/10000, r%10000
		switch {
		case man == 0:
			s = group(rest) + "원"
		case man >= 100:
			s = group(man) + "만원" // 반올림으로 100만원이 된 값
		case rest == 0:
			s = group(man) + "만원"
		default:
			s = group(man) + "만 " + group(rest) + "원"
		}
	}
	return sign + s
}

// group 은 정수에 천 단위 쉼표를 넣는다.
func group(n int64) string {
	return groupDigits(strconv.FormatInt(n, 10))
}

func groupDigits(s string) string {
	neg := strings.HasPrefix(s, "-")
	s = strings.TrimPrefix(s, "-")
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

// Commas 는 천 단위 쉼표와 소수 dec 자리로 바꾼다. trim 이면 소수 끝의 0 을 지운다.
func Commas(v float64, dec int, trim bool) string {
	// FormatFloat 은 딱 절반인 값을 짝수 쪽으로 맞춘다(6.25 → 6.2). 금액과 같게 사사오입으로 먼저 맞춘다.
	if p := math.Pow(10, float64(dec)); dec >= 0 && math.Abs(v) < 1e15/p {
		v = math.Round(v*p) / p
	}
	s := strconv.FormatFloat(v, 'f', dec, 64)
	neg := strings.HasPrefix(s, "-")
	s = strings.TrimPrefix(s, "-")
	ip, fpart, _ := strings.Cut(s, ".")
	if trim {
		fpart = strings.TrimRight(fpart, "0")
	}
	out := groupDigits(ip)
	if fpart != "" {
		out += "." + fpart
	}
	if neg && strings.Trim(out, "0.,") != "" {
		out = "-" + out
	}
	return out
}
