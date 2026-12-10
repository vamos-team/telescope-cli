package prose

import (
	"regexp"
	"strings"
	"unicode/utf8"
)

// 문단 기준. 낱말이 아니라 길이로만 본다.
const (
	ParaChars     = 180 // 한 문단의 글자 수가 이보다 많으면 나눈다(문장이 둘 이상일 때)
	ParaSentences = 5   // 짧은 문장이라도 이보다 많으면 나눈다
	PartSentences = 3   // 나눈 문단 하나에 넣는 문장 수의 상한
)

// 문장 끝 바로 뒤에 붙는 근거 표시. 다음 문장의 첫머리가 아니라 앞 문장의 끝으로 본다.
var leadRefRe = regexp.MustCompile(`^(?:\[\[[^\]\n]+\]\]|\[\d{1,3}\])(?:\s*(?:\[\[[^\]\n]+\]\]|\[\d{1,3}\]))*`)

// Sentences 는 한 문단을 문장으로 나눈다. 글자는 하나도 바꾸지 않고, 이어 붙이면 원래 글(빈칸 제외)이 된다.
// 숫자 안의 점("3.5%"), 빈칸이 뒤따르지 않는 점("file.html"), 코드·칠한 구절·근거 이름 안에서는 나누지 않는다.
// 문장 뒤에 붙은 근거 표시("…늘었습니다. [[q1]]")는 앞 문장에 붙인다.
func Sentences(t string) []string {
	var keep [][]int
	for _, l := range keepRe.FindAllStringIndex(t, -1) {
		keep = append(keep, l)
	}
	inKeep := func(i int) bool {
		for _, l := range keep {
			if i >= l[0] && i < l[1] {
				return true
			}
		}
		return false
	}
	var out []string
	start := 0
	for i := 0; i < len(t); {
		r, size := utf8.DecodeRuneInString(t[i:])
		end := i + size
		if (r == '.' || r == '!' || r == '?' || r == '。') && !inKeep(i) {
			next, _ := utf8.DecodeRuneInString(t[end:])
			prev, _ := utf8.DecodeLastRuneInString(t[:i])
			boundary := end >= len(t) || next == ' '
			if r == '.' && isDigit(prev) && end < len(t) && isDigit(next) {
				boundary = false
			}
			// 닫는 괄호·따옴표가 바로 붙으면 그 뒤를 경계로 본다
			for boundary == false && end < len(t) && strings.ContainsRune(")\"'”’", next) {
				end += utf8.RuneLen(next)
				next, _ = utf8.DecodeRuneInString(t[end:])
				boundary = end >= len(t) || next == ' '
			}
			if boundary {
				rest := strings.TrimLeft(t[end:], " ")
				if m := leadRefRe.FindString(rest); m != "" {
					end = len(t) - len(rest) + len(m)
				}
				if s := strings.TrimSpace(t[start:end]); s != "" {
					out = append(out, s)
				}
				start = end
				i = end
				continue
			}
		}
		i += size
	}
	if s := strings.TrimSpace(t[start:]); s != "" {
		out = append(out, s)
	}
	return out
}

// SplitPara 는 문단 하나가 길면 문장 경계에서 여러 문단으로 나눈다. 짧으면 그대로 하나를 돌려준다.
// 짧은 문장이 이어진 문단(나열 등)은 길지 않으면 그대로 둔다. 나눌 때는 문단마다 PartSentences 문장 이하로,
// 글자 수가 가장 고르게 되는 자리를 고른다.
func SplitPara(t string) []string {
	t = strings.TrimSpace(t)
	if t == "" {
		return nil
	}
	ss := Sentences(t)
	n := len(ss)
	total := utf8.RuneCountInString(t)
	if n <= 1 || (total <= ParaChars && n <= ParaSentences) {
		return []string{t}
	}
	lens := make([]int, n)
	for i, s := range ss {
		lens[i] = utf8.RuneCountInString(s)
	}
	k := (n + PartSentences - 1) / PartSentences
	if c := (total + ParaChars - 1) / ParaChars; c > k {
		k = c
	}
	if k > n {
		k = n
	}
	groups := balance(lens, k, PartSentences)
	var out []string
	at := 0
	for _, g := range groups {
		out = append(out, strings.Join(ss[at:at+g], " "))
		at += g
	}
	return out
}

// balance 는 길이 목록을 k 묶음으로 차례대로 나눈다. 묶음마다 maxN 개 이하, 묶음 길이의 차이가 가장 작게.
// 돌려주는 것은 묶음마다 든 개수다.
func balance(lens []int, k, maxN int) []int {
	n := len(lens)
	pre := make([]int, n+1)
	for i, l := range lens {
		pre[i+1] = pre[i] + l
	}
	target := float64(pre[n]) / float64(k)
	const inf = 1e18
	// cost[j][i]: 앞의 i 개를 j 묶음으로 나눈 가장 작은 비용
	cost := make([][]float64, k+1)
	from := make([][]int, k+1)
	for j := range cost {
		cost[j] = make([]float64, n+1)
		from[j] = make([]int, n+1)
		for i := range cost[j] {
			cost[j][i] = inf
		}
	}
	cost[0][0] = 0
	for j := 1; j <= k; j++ {
		for i := 1; i <= n; i++ {
			for p := i - 1; p >= 0 && i-p <= maxN; p-- {
				if cost[j-1][p] >= inf {
					continue
				}
				d := float64(pre[i]-pre[p]) - target
				if c := cost[j-1][p] + d*d; c < cost[j][i] {
					cost[j][i], from[j][i] = c, p
				}
			}
		}
	}
	if cost[k][n] >= inf { // 묶음 수가 모자라면 하나 늘린다
		return balance(lens, k+1, maxN)
	}
	sizes := make([]int, k)
	for j, i := k, n; j > 0; j-- {
		p := from[j][i]
		sizes[j-1] = i - p
		i = p
	}
	return sizes
}

// Split 은 마크다운 글에서 긴 문단을 나눠 빈 줄로 띄운다. 줄 하나를 문단 하나로 본다.
// 목록, 표, 제목, 인용, 코드 블록은 그대로 둔다.
func Split(s string) string {
	lines := strings.Split(s, "\n")
	var out []string
	fence := false
	for _, l := range lines {
		t := strings.TrimSpace(l)
		if strings.HasPrefix(t, "```") {
			fence = !fence
		}
		if fence || t == "" || strings.HasPrefix(t, "```") || !isPlain(t) || l != strings.TrimLeft(l, " \t") {
			out = append(out, l)
			continue
		}
		parts := SplitPara(t)
		for i, p := range parts {
			if i > 0 {
				out = append(out, "")
			}
			out = append(out, p)
		}
	}
	return strings.Join(out, "\n")
}

var listRe = regexp.MustCompile(`^(?:[-*•]\s|\d{1,3}[.)]\s)`)

// isPlain 은 줄이 보통 문단인지 본다(목록, 표, 제목, 인용이 아님).
func isPlain(t string) bool {
	return !listRe.MatchString(t) && !strings.HasPrefix(t, "|") && !strings.HasPrefix(t, "#") && !strings.HasPrefix(t, ">")
}

// 마디를 가르는 문장부호. 부호 뒤에 빈칸이 있을 때만 마디 끝으로 본다("1,234"나 "10:30"은 가르지 않는다).
var clauseRe = regexp.MustCompile(`[:,;·]\s+|\s+[—–-]\s+`)

// Clauses 는 제목처럼 짧은 글을 마디(콜론, 쉼표, 줄표로 나뉜 덩어리)로 가른다. 부호는 앞 마디에 붙여 두고,
// 이어 붙이면(마디 사이 빈칸 하나) 원래 글이 된다. 화면은 마디 중간보다 마디 사이에서 먼저 줄을 바꾼다.
func Clauses(t string) []string {
	t = strings.TrimSpace(t)
	var out []string
	at := 0
	for _, l := range clauseRe.FindAllStringIndex(t, -1) {
		if inAny(keepRe.FindAllStringIndex(t, -1), l[0]) {
			continue
		}
		part := strings.TrimSpace(t[at:l[1]])
		if part != "" {
			out = append(out, part)
		}
		at = l[1]
	}
	if s := strings.TrimSpace(t[at:]); s != "" {
		out = append(out, s)
	}
	return out
}

func inAny(locs [][]int, i int) bool {
	for _, l := range locs {
		if i >= l[0] && i < l[1] {
			return true
		}
	}
	return false
}
