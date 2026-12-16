package llm

import (
	"errors"
	"net/url"
	"sort"
	"strings"
	"unicode"
)

// CheckBase 는 모델 서버 주소가 https://host/v1 모양인지 본다. 대화 화면은 키를 묻기 전에, stella api 는 저장하기 전에 쓴다.
func CheckBase(base string) (*url.URL, error) {
	base = strings.TrimSpace(base)
	if strings.ContainsAny(base, " \t\n") {
		// url.Parse 는 빈칸이 든 경로도 받아, 그대로 두면 요청 주소가 ".../v1 모델/chat/completions" 가 된다
		return nil, errors.New("주소에 빈칸이 있습니다. 주소만 넣어 주세요(모델 이름은 따로 넣습니다): " + base)
	}
	u, err := url.Parse(strings.TrimRight(base, "/"))
	if err != nil || u.Host == "" || (u.Scheme != "https" && u.Scheme != "http") {
		return nil, errors.New("주소는 https://host/v1 모양으로 넣어 주세요")
	}
	return u, nil
}

// PlainHTTP 는 암호화하지 않는 http 주소로 이 컴퓨터 밖에 보내는지다. 키와 자료가 그대로 보이므로 미리 알린다.
func PlainHTTP(u *url.URL) bool {
	return u != nil && u.Scheme == "http" && u.Hostname() != "localhost" && u.Hostname() != "127.0.0.1" && u.Hostname() != "::1"
}

// Match 는 사용자가 넣은 모델 이름을 서버의 모델 목록과 맞춘다.
//
// 목록에 같은 이름이 있으면 그 이름을 돌려준다. 대소문자, 이음 기호(- _ . : 빈칸)의 종류, 끝의 ":latest" 만 다르고
// 뜻이 같은 이름이 목록에 딱 하나 있으면 서버에 적힌 그 이름을 돌려준다. 앞의 조직 이름("Qwen/")은
// 사용자가 적지 않았을 때만 건너뛰고, 적었으면 같아야 한다.
// 그 밖에는 빈 이름과 함께, 비슷한 이름들을 가까운 것부터 돌려준다(없으면 비어 있다).
// 비슷하다고 고른 이름은 사용자가 고르게 할 뿐 저절로 쓰지 않는다. 다른 모델로 답하게 될 수 있어서다.
// 그래서 기호를 없애면 같아지는 이름(qwen2:57b 와 qwen2.5:7b)도 저절로 쓰지 않고 비슷한 이름으로만 보인다.
func Match(ids []string, name string) (string, []string) {
	name = strings.TrimSpace(name)
	for _, id := range ids {
		if id == name {
			return id, nil
		}
	}
	org, base := splitOrg(name)
	n := sameKey(base)
	if n == "" {
		return "", nil
	}
	var same []string
	for _, id := range ids {
		o, b := splitOrg(id)
		if sameKey(b) == n && (org == "" || org == o) {
			same = append(same, id)
		}
	}
	if len(same) == 1 {
		return same[0], nil
	}
	if len(same) > 1 {
		sort.Strings(same)
		return "", same
	}
	type near struct {
		id   string
		dist int
	}
	var found []near
	l := looseKey(base)
	limit := max(1, len([]rune(l))/4)
	for _, id := range ids {
		_, b := splitOrg(id)
		m := looseKey(b)
		if m == "" || l == "" {
			continue
		}
		d := distance(l, m)
		switch {
		case strings.Contains(m, l), len([]rune(m)) >= 3 && strings.Contains(l, m):
			// "gpt5" 와 "gpt-5.2-mini" 처럼 한쪽이 다른 쪽을 품으면 비슷한 이름으로 본다
		case d <= limit:
			// "gtp-5.2" 처럼 글자 몇 개가 틀린 이름
		default:
			continue
		}
		found = append(found, near{id, d})
	}
	if len(found) == 0 {
		return "", nil
	}
	sort.SliceStable(found, func(i, j int) bool {
		if found[i].dist != found[j].dist {
			return found[i].dist < found[j].dist
		}
		return found[i].id < found[j].id
	})
	out := make([]string, len(found))
	for i, f := range found {
		out[i] = f.id
	}
	return "", out
}

// splitOrg 는 모델 이름을 앞의 조직 이름과 나머지로 나눈다(소문자). 끝의 ":latest" 는 뗀다.
// 예: "Qwen/Qwen3-32B" → "qwen", "qwen3-32b". "llama3:latest" → "", "llama3".
func splitOrg(s string) (string, string) {
	s = strings.TrimSuffix(strings.ToLower(strings.TrimSpace(s)), ":latest")
	if i := strings.LastIndex(s, "/"); i >= 0 {
		return s[:i], s[i+1:]
	}
	return "", s
}

// sameKey 는 뜻이 같은 이름을 같게 만드는 모양이다. 이음 기호(- _ . : 빈칸)가 몇 개든 어느 것이든 "-" 하나로 본다.
// 기호가 있던 자리는 남겨, "qwen2.5:7b"(qwen2-5-7b) 와 "qwen2:57b"(qwen2-57b) 가 같아지지 않게 한다.
func sameKey(s string) string {
	var b strings.Builder
	gap := false
	for _, r := range s {
		if unicode.IsLetter(r) || unicode.IsDigit(r) {
			if gap && b.Len() > 0 {
				b.WriteByte('-')
			}
			b.WriteRune(r)
			gap = false
			continue
		}
		gap = true
	}
	return b.String()
}

// looseKey 는 비슷한 이름을 찾을 때 쓰는 모양이다. 글자와 숫자만 남긴다. 예: "gpt-5.2-mini" → "gpt52mini".
func looseKey(s string) string {
	var b strings.Builder
	for _, r := range s {
		if unicode.IsLetter(r) || unicode.IsDigit(r) {
			b.WriteRune(r)
		}
	}
	return b.String()
}

// distance 는 두 글 사이의 편집 거리다. 글자를 넣고, 빼고, 바꾸고, 붙은 두 글자의 순서를 뒤바꾸는 일을 한 번씩으로 센다.
func distance(a, b string) int {
	x, y := []rune(a), []rune(b)
	d := make([][]int, len(x)+1)
	for i := range d {
		d[i] = make([]int, len(y)+1)
		d[i][0] = i
	}
	for j := range d[0] {
		d[0][j] = j
	}
	for i := 1; i <= len(x); i++ {
		for j := 1; j <= len(y); j++ {
			cost := 1
			if x[i-1] == y[j-1] {
				cost = 0
			}
			d[i][j] = min(d[i-1][j]+1, d[i][j-1]+1, d[i-1][j-1]+cost)
			if i > 1 && j > 1 && x[i-1] == y[j-2] && x[i-2] == y[j-1] {
				d[i][j] = min(d[i][j], d[i-2][j-2]+1)
			}
		}
	}
	return d[len(x)][len(y)]
}
