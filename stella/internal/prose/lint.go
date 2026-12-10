package prose

import (
	"regexp"
	"strings"
	"unicode/utf8"
)

// Issue 는 다듬으면 좋을 곳 하나다. Text 는 문제가 된 문장(길면 줄임), Hint 는 어떻게 고치면 좋은지다.
type Issue struct {
	Text string `json:"text"`
	Hint string `json:"hint"`
}

// LongSentence 는 한 문장으로 읽기에 긴 길이(글자 수)다.
const LongSentence = 110

var (
	// 영어 낱말이 다섯 개 넘게 이어지면 영어 문장으로 본다(글자 종류로만 본다).
	latinRe  = regexp.MustCompile(`(?:[A-Za-z][A-Za-z'’-]*[ ,]+){4,}[A-Za-z]`)
	markupRe = regexp.MustCompile("`[^`\n]*`|==[^=\n]+==|\\[\\[[^\\]\n]+\\]\\]|\\*\\*")
)

// Lint 는 글에서 다듬으면 좋을 곳을 찾는다. 낱말 목록은 쓰지 않고 길이와 글자 종류만 본다.
// 같은 문장은 한 번만 알리고, max 개까지 돌려준다. 원문 인용(==…==)은 남이 쓴 글이라 보지 않는다.
func Lint(s string, max int) []Issue {
	var out []Issue
	seen := map[string]bool{}
	add := func(sent, hint string) {
		key := sent + "\x00" + hint
		if seen[key] || len(out) >= max {
			return
		}
		seen[key] = true
		out = append(out, Issue{Text: short(sent), Hint: hint})
	}
	for _, line := range strings.Split(s, "\n") {
		t := strings.TrimSpace(line)
		if t == "" || strings.HasPrefix(t, "|") {
			continue
		}
		t = strings.TrimLeft(t, "-*•#> ")
		t = markupRe.ReplaceAllString(t, "")
		for _, sent := range Sentences(t) {
			if utf8.RuneCountInString(sent) > LongSentence {
				add(sent, "문장이 깁니다. 사실 하나에 문장 하나로 나누면 읽기 쉽습니다")
			}
			if latinRe.MatchString(sent) && !strings.Contains(sent, "://") {
				add(sent, "영어 문장이 섞였습니다. 고유 이름이 아니면 한국어로 씁니다")
			}
		}
	}
	return out
}

func isDigit(r rune) bool { return r >= '0' && r <= '9' }

func short(s string) string {
	rs := []rune(s)
	if len(rs) <= 60 {
		return s
	}
	return string(rs[:57]) + "…"
}
