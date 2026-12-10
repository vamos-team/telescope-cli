// Package prose 는 에이전트가 쓴 한국어 글을 읽기 좋게 다듬는다.
//
// 낱말 목록으로 문장을 고치지 않는다. 글자는 바꾸지 않고 모양(빈칸, 줄, 문단)만 다루고, 표현은 에이전트가 고른다.
//
//   - Tidy 는 겹친 빈칸과 문장부호 앞 빈칸만 고른다.
//   - Split 은 긴 문단을 문장 경계에서 길이가 고르게 나눈다. 기준은 문장 수와 글자 수뿐이다.
//   - Bind 는 줄이 바뀌면 안 되는 숫자 묶음("1조 732억원", "2025년 4분기")과 근거 번호 앞 빈칸을 묶는다.
//   - Wrap 은 터미널 폭에 맞춰 낱말 단위로 줄을 바꾼다.
//   - Lint 는 고치지 않고, 너무 긴 문장과 섞여 든 영어 문장을 알려 준다.
//
// 표 줄(| 로 시작), 코드(`…`), 원문 인용(==…==), 근거 이름([[…]])은 건드리지 않는다.
package prose

import (
	"regexp"
	"strings"
	"unicode/utf8"
)

// NBSP 는 줄을 바꾸지 않는 빈칸이다. 화면에는 보통 빈칸처럼 보인다.
const NBSP = " "

// 건드리지 않는 구간: 코드, 칠한 원문 구절, 근거 이름.
var keepRe = regexp.MustCompile("`[^`\n]*`|==[^=\n]+==|\\[\\[[^\\]\n]+\\]\\]")

// eachText 는 한 줄에서 건드려도 되는 구간에만 f 를 적용한다.
func eachText(line string, f func(string) string) string {
	locs := keepRe.FindAllStringIndex(line, -1)
	if len(locs) == 0 {
		return f(line)
	}
	var b strings.Builder
	at := 0
	for _, l := range locs {
		b.WriteString(f(line[at:l[0]]))
		b.WriteString(line[l[0]:l[1]])
		at = l[1]
	}
	b.WriteString(f(line[at:]))
	return b.String()
}

// eachLine 은 표 줄과 코드 블록을 빼고 줄마다 f 를 적용한다. 줄 앞 들여쓰기는 남긴다.
func eachLine(s string, f func(string) string) string {
	lines := strings.Split(s, "\n")
	fence := false
	for i, l := range lines {
		t := strings.TrimSpace(l)
		if strings.HasPrefix(t, "```") {
			fence = !fence
			continue
		}
		if fence || strings.HasPrefix(t, "|") || t == "" {
			continue
		}
		lead := l[:len(l)-len(strings.TrimLeft(l, " \t"))]
		lines[i] = lead + eachText(l[len(lead):], f)
	}
	return strings.Join(lines, "\n")
}

var (
	spacesRe      = regexp.MustCompile(`[ \t]{2,}`)
	beforePunctRe = regexp.MustCompile(`([^\s]) +([,.!?;)\]%])`)
	afterOpenRe   = regexp.MustCompile(`\( +`)
)

// Tidy 는 글자를 바꾸지 않고 빈칸만 고른다: 겹친 빈칸을 하나로, 문장부호와 괄호 안쪽의 빈칸을 없앤다.
// 낱말을 바꾸거나 띄어쓰기를 판단하는 일은 하지 않는다(그런 일은 에이전트가 문맥을 보고 한다).
func Tidy(s string) string {
	s = strings.ReplaceAll(s, "\r", "")
	return eachLine(s, func(t string) string {
		t = spacesRe.ReplaceAllString(t, " ")
		t = afterOpenRe.ReplaceAllString(t, "(")
		return beforePunctRe.ReplaceAllString(t, "$1$2")
	})
}

var (
	bigNumRe = regexp.MustCompile(`(\d[\d,.]*조) (\d[\d,.]*(?:억|만))`)
	dateRe   = regexp.MustCompile(`(\d{4}년) (\d{1,2}(?:분기|월))`)
	citeRe   = regexp.MustCompile(`([^\s]) (\[\d{1,3}\])`)
)

// Bind 는 줄이 바뀌면 읽기 어려운 숫자 묶음("1조 732억원", "2025년 4분기")과 근거 번호 앞의 빈칸을
// 줄바꿈 없는 빈칸으로 바꾼다. 글자는 그대로다. 화면에 그릴 때만 쓴다.
func Bind(s string) string {
	return eachLine(s, func(t string) string {
		t = bigNumRe.ReplaceAllString(t, "$1"+NBSP+"$2")
		t = dateRe.ReplaceAllString(t, "$1"+NBSP+"$2")
		return citeRe.ReplaceAllString(t, "$1"+NBSP+"$2")
	})
}

var sgrRe = regexp.MustCompile("\x1b\\[[0-9;]*m")

// Width 는 터미널에서 차지하는 칸 수다. 색 코드는 세지 않고, 한글과 전각 문자는 두 칸이다.
func Width(s string) int {
	s = sgrRe.ReplaceAllString(s, "")
	n := 0
	for _, r := range s {
		n += runeWidth(r)
	}
	return n
}

func runeWidth(r rune) int {
	switch {
	case r == 0x200d || (r >= 0x300 && r <= 0x36f):
		return 0
	case r >= 0x1100 && (r <= 0x115f || (r >= 0x2e80 && r <= 0xa4cf) || (r >= 0xac00 && r <= 0xd7a3) ||
		(r >= 0xf900 && r <= 0xfaff) || (r >= 0xfe30 && r <= 0xfe4f) || (r >= 0xff00 && r <= 0xff60) || (r >= 0xffe0 && r <= 0xffe6) || r >= 0x1f300):
		return 2
	}
	return 1
}

// Wrap 은 한 줄을 폭 w 칸 안에 맞춰 여러 줄로 나눈다. 보통 빈칸에서만 나누고, 줄바꿈 없는 빈칸에서는 나누지 않는다.
// 둘째 줄부터는 hang 을 앞에 붙인다(목록의 글머리만큼 들여 맞춘다). 색 코드가 줄을 넘어가면 줄 끝에서 닫고 다음 줄에서 다시 연다.
// 한 낱말이 폭보다 길면 그 낱말만 글자 단위로 자른다.
func Wrap(s string, w int, hang string) []string {
	if w <= 0 || Width(s) <= w {
		return []string{s}
	}
	hw := Width(hang)
	if w-hw < 8 { // 들여쓰기가 너무 깊으면 들여쓰지 않는다
		hang, hw = "", 0
	}
	lead := s[:len(s)-len(strings.TrimLeft(s, " "))]
	words := strings.Split(s[len(lead):], " ")

	var lines []string
	var cur strings.Builder
	cur.WriteString(lead)
	curW := Width(lead)
	active := "" // 지금 열려 있는 색 코드
	limit := w
	empty := true
	track := func(t string) {
		for _, c := range sgrRe.FindAllString(t, -1) {
			if c == "\x1b[0m" || c == "\x1b[m" {
				active = ""
			} else {
				active += c
			}
		}
	}
	newLine := func() {
		line := cur.String()
		if active != "" {
			line += "\x1b[0m"
		}
		lines = append(lines, strings.TrimRight(line, " "))
		cur.Reset()
		cur.WriteString(hang)
		cur.WriteString(active)
		curW = hw
		empty = true
	}
	for _, word := range words {
		ww := Width(word)
		if !empty && curW+1+ww > limit {
			newLine()
		}
		if ww > limit-curW && empty {
			// 한 줄에 들어가지 않는 긴 낱말은 글자 단위로 자른다
			for _, part := range splitWidth(word, limit-curW, limit-hw) {
				if !empty {
					newLine()
				}
				cur.WriteString(part)
				curW += Width(part)
				track(part)
				empty = false
			}
			continue
		}
		if !empty {
			cur.WriteString(" ")
			curW++
		}
		cur.WriteString(word)
		curW += ww
		track(word)
		empty = false
	}
	lines = append(lines, strings.TrimRight(cur.String(), " "))
	return lines
}

// splitWidth 는 긴 낱말을 첫 조각은 first 칸, 나머지는 rest 칸에 맞게 자른다. 색 코드는 자르지 않는다.
func splitWidth(word string, first, rest int) []string {
	if first < 1 {
		first = rest
	}
	var out []string
	var b strings.Builder
	n, limit := 0, first
	for i := 0; i < len(word); {
		if loc := sgrRe.FindStringIndex(word[i:]); loc != nil && loc[0] == 0 {
			b.WriteString(word[i : i+loc[1]])
			i += loc[1]
			continue
		}
		r, size := utf8.DecodeRuneInString(word[i:])
		rw := runeWidth(r)
		if n+rw > limit && n > 0 {
			out = append(out, b.String())
			b.Reset()
			n, limit = 0, rest
		}
		b.WriteRune(r)
		n += rw
		i += size
	}
	if b.Len() > 0 {
		out = append(out, b.String())
	}
	return out
}
