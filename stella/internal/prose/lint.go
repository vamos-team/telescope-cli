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

// 번역투와 군더더기. 자동으로 바꾸면 뜻이 흔들릴 수 있어 알려 주기만 한다.
var stiff = []struct {
	re   *regexp.Regexp
	hint string
}{
	{regexp.MustCompile(`에 대해서?`), "\"~에 대해\"는 빼거나 \"~을/를\"로 바꾸면 더 자연스럽습니다"},
	{regexp.MustCompile(`[을를] 통해(서)?`), "\"~를 통해\"는 \"~로\", \"~해서\"로 바꿀 수 있습니다"},
	{regexp.MustCompile(`에 있어(서)?`), "\"~에 있어\"는 \"~에서\", \"~할 때\"로 바꿀 수 있습니다"},
	{regexp.MustCompile(`것으로 (판단|사료|예상|보여)됩니다`), "\"~것으로 판단됩니다\"는 근거를 밝히고 \"~입니다\"로 단정하거나 \"~로 보입니다\"로 줄입니다"},
	{regexp.MustCompile(`할 필요가 있습니다`), "\"~할 필요가 있습니다\"는 \"~해야 합니다\"로 줄일 수 있습니다"},
	{regexp.MustCompile(`[을를] 가지고 있습니다`), "\"~를 가지고 있습니다\"는 \"~가 있습니다\"로 바꿀 수 있습니다"},
	{regexp.MustCompile(`(으로|로) 인(해|하여)`), "\"~로 인해\"는 \"~ 때문에\", \"~로\"로 바꿀 수 있습니다"},
	{regexp.MustCompile(`에 의(해|하여|한)`), "\"~에 의해\"는 주어를 살려 능동으로 쓰면 더 읽기 쉽습니다"},
	{regexp.MustCompile(`[을를] 진행(했|하였|합|하)`), "\"~를 진행했습니다\"는 \"~했습니다\"로 줄일 수 있습니다"},
	{regexp.MustCompile(`이루어(지|졌|진)|이뤄(지|졌|진)`), "\"이루어지다\"는 무엇이 했는지 드러나게 고치면 더 분명합니다"},
	{regexp.MustCompile(`라고 할 수 있습니다`), "\"~라고 할 수 있습니다\"는 \"~입니다\"로 줄일 수 있습니다"},
}

var (
	latinRe    = regexp.MustCompile(`(?:[A-Za-z][A-Za-z'’-]*[ ,]+){4,}[A-Za-z]`)
	plainEndRe = regexp.MustCompile(`[가-힣]다\.$`)
	politeRe   = regexp.MustCompile(`(니다|세요|까요)\.$`)
	endWordRe  = regexp.MustCompile(`([가-힣]+)[.!?]$`)
	markupRe   = regexp.MustCompile("`[^`\n]*`|==([^=\n]+)==|\\[\\[[^\\]\n]+\\]\\]|\\*\\*")
)

// LongSentence 는 한 문장으로 읽기에 긴 길이(글자 수)다.
const LongSentence = 110

// Lint 는 글에서 다듬으면 좋을 곳을 찾는다. 같은 문장은 한 번만 알린다. max 개까지 돌려준다.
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
	polite, plain := 0, 0
	var plainSent string
	var lastEnd string
	run := 0
	for _, line := range strings.Split(s, "\n") {
		t := strings.TrimSpace(line)
		if t == "" || strings.HasPrefix(t, "|") {
			continue
		}
		t = strings.TrimLeft(t, "-*•#> ")
		t = markupRe.ReplaceAllString(t, "$1")
		for _, sent := range sentences(t) {
			if utf8.RuneCountInString(sent) > LongSentence && strings.Count(sent, ",") < 2 {
				add(sent, "문장이 깁니다. 사실 하나에 문장 하나로 나누면 읽기 쉽습니다")
			}
			for _, st := range stiff {
				if st.re.MatchString(sent) {
					add(sent, st.hint)
				}
			}
			if latinRe.MatchString(sent) && !strings.Contains(sent, "://") {
				add(sent, "영어 문장이 섞였습니다. 고유 이름이 아니면 한국어로 씁니다")
			}
			switch {
			case politeRe.MatchString(sent):
				polite++
			case plainEndRe.MatchString(sent):
				plain++
				if plainSent == "" {
					plainSent = sent
				}
			}
			if m := endWordRe.FindStringSubmatch(sent); m != nil {
				if m[1] == lastEnd {
					run++
					if run == 2 {
						add(sent, "\""+m[1]+"\"로 끝나는 문장이 세 번 이어집니다. 끝맺음을 바꾸거나 문장을 합치면 덜 단조롭습니다")
					}
				} else {
					lastEnd, run = m[1], 0
				}
			}
		}
	}
	if polite > 0 && plain > 0 {
		add(plainSent, "\"~다.\"로 끝나는 문장이 섞였습니다. \"~습니다\"체로 맞춥니다")
	}
	return out
}

// sentences 는 한 줄을 문장으로 나눈다. 숫자 안의 점("3.5%")에서는 나누지 않는다.
func sentences(t string) []string {
	var out []string
	start := 0
	rs := []rune(t)
	for i, r := range rs {
		if r != '.' && r != '!' && r != '?' {
			continue
		}
		if r == '.' && i > 0 && i+1 < len(rs) && isDigit(rs[i-1]) && isDigit(rs[i+1]) {
			continue
		}
		if i+1 < len(rs) && rs[i+1] != ' ' && rs[i+1] != ')' && rs[i+1] != '"' {
			continue
		}
		if s := strings.TrimSpace(string(rs[start : i+1])); s != "" {
			out = append(out, s)
		}
		start = i + 1
	}
	if s := strings.TrimSpace(string(rs[start:])); s != "" {
		out = append(out, s)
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
