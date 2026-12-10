package view

import (
	"fmt"
	"sort"
	"strings"
)

// Kind 는 카드 종류 하나의 이름과 터미널 색이다. 대화 화면과 페이지 화면이 같은 표를 쓰고,
// 브라우저 화면(web/static/app.js 의 KIND)도 같은 낱말을 쓴다.
type Kind struct {
	Key   string // 페이지에 적힌 카드 종류 (memo, table, …)
	Name  string // 긴 이름. 내용 칸 제목, 질문 문장에 쓴다
	Short string // 짧은 이름. 목록의 종류 칸(6칸)에 쓴다
	Color string // 터미널 글자색(xterm-256). 빈 글이면 칠하지 않는다
}

// 웹 AI 카드(정리, 애널리스트 의견)는 웹 화면의 AI 표시와 같은 보라로 칠한다.
const aiColor = "\033[38;5;141m"

// Kinds 는 카드 종류 표다. 순서는 대화 화면 첫 화면에 보이는 순서다.
var Kinds = []Kind{
	{"memo", "메모", "메모", "\033[38;5;183m"},
	{"table", "공시 표", "표", "\033[38;5;116m"},
	{"doc", "문서", "문서", "\033[38;5;216m"},
	{"file", "사내 자료", "사내", "\033[38;5;151m"},
	{"compare", "비교", "비교", ""},
	{"chart", "시각화", "그림", ""},
	{"dash", "지표", "지표", ""},
	{"calc", "계산", "계산", "\033[38;5;222m"},
	{"summary", "웹 AI 정리", "AI정리", aiColor},
	{"analyst_view", "애널리스트 의견(모델)", "AI의견", aiColor},
	{"stamp", "도장", "도장", "\033[38;5;217m"}, // telescope 웹 화면에서 찍는 반응 표시(#763). 근거가 아니다
}

// KindOf 는 카드 종류의 이름과 색이다. 표에 없는 종류는 받은 글을 이름으로 쓴다.
func KindOf(key string) Kind {
	for _, k := range Kinds {
		if k.Key == key {
			return k
		}
	}
	return Kind{Key: key, Name: key, Short: key}
}

func kindName(key string) string { return KindOf(key).Name }

// ---- 메모 색 ----

// MemoColor 는 메모 묶음을 눈으로 가르는 낮은 채도의 파스텔 색 하나다. 글자 색으로는 쓰지 않는다.
type MemoColor struct {
	Name string // 장미, 살구, …
	Hex  string // 브라우저 화면
	Term int    // 터미널 xterm-256 번호
}

// MemoPalette 는 메모 색 8가지다. 브라우저 화면(app.js)도 같은 순서, 같은 값을 쓴다.
var MemoPalette = [8]MemoColor{
	{"장미", "#e3a7a7", 181},
	{"살구", "#e6c39a", 223},
	{"올리브", "#cfd2a0", 187},
	{"세이지", "#a9cfae", 151},
	{"청록", "#9fcfcc", 152},
	{"하늘", "#a7bfe0", 153},
	{"라벤더", "#c3aee0", 183},
	{"분홍", "#dfaecb", 182},
}

// MemoIndex 는 메모 카드 id 하나로 고른 색 번호다(겹침을 피하기 전).
// 소문자로 바꾼 id 의 UTF-8 바이트에 FNV-1a 32비트를 돌려 8로 나눈 나머지다.
// 저장하지 않아도 다시 읽거나 다른 화면에서 봐도 같은 색이 나온다.
func MemoIndex(id string) int {
	h := uint32(2166136261)
	for _, b := range []byte(strings.ToLower(id)) {
		h ^= uint32(b)
		h *= 16777619
	}
	return int(h % uint32(len(MemoPalette)))
}

// MemoColors 는 페이지의 카드마다 메모 색 번호를 정한다. 브라우저 화면과 페이지 화면이 같은 규칙을 따른다.
//
//   - kinds 는 카드 id 별 종류, links 는 선의 두 끝이다(방향은 보지 않는다).
//   - 메모는 MemoIndex 로 색을 고른다. 메모가 8개 이하이면 id 오름차순으로 보며
//     이미 쓴 색이면 (번호+1)%8 로 넘어가 빈 색을 찾는다. 8개를 넘으면 겹쳐도 그대로 둔다.
//   - 메모가 아닌 카드는 메모에서 선을 따라 넓이 우선으로 닿으면 그 메모의 색을 받는다.
//     다른 메모와 웹 AI 카드(summary, analyst_view)에서는 더 따라가지 않는다(그 카드는 색을 받는다).
//     여러 메모에 닿으면 선 수가 적은 메모, 같으면 id 오름차순으로 앞선 메모의 색이다.
//   - 어느 메모에도 닿지 않은 카드는 돌려주는 표에 없다.
func MemoColors(kinds map[string]string, links [][2]string) map[string]int {
	var memos []string
	for id, k := range kinds {
		if k == "memo" {
			memos = append(memos, id)
		}
	}
	sort.Slice(memos, func(i, j int) bool { return strings.ToLower(memos[i]) < strings.ToLower(memos[j]) })
	out := map[string]int{}
	var used [len(MemoPalette)]bool
	for _, id := range memos {
		i := MemoIndex(id)
		if len(memos) <= len(MemoPalette) {
			for used[i] {
				i = (i + 1) % len(MemoPalette)
			}
		}
		used[i] = true
		out[id] = i
	}

	adj := map[string][]string{}
	for _, l := range links {
		a, b := l[0], l[1]
		if a == b || kinds[a] == "" || kinds[b] == "" {
			continue
		}
		adj[a] = append(adj[a], b)
		adj[b] = append(adj[b], a)
	}
	best := map[string]int{} // 카드 id → 가장 가까운 메모까지의 선 수
	for _, memo := range memos {
		dist := map[string]int{memo: 0}
		queue := []string{memo}
		for len(queue) > 0 {
			id := queue[0]
			queue = queue[1:]
			for _, n := range adj[id] {
				if _, ok := dist[n]; ok {
					continue
				}
				dist[n] = dist[id] + 1
				k := kinds[n]
				if k == "memo" {
					continue // 다른 메모는 자기 색이 있고, 그 너머로 가지 않는다
				}
				if d, ok := best[n]; !ok || dist[n] < d {
					best[n] = dist[n]
					out[n] = out[memo]
				}
				if k != "summary" && k != "analyst_view" {
					queue = append(queue, n)
				}
			}
		}
	}
	return out
}

// memoBar 는 메모 색 번호 i 의 "▍" 표시다. 색을 끄면 같은 너비의 빈칸이다.
func memoBar(i int, ok, color bool) string {
	if !ok || !color {
		return " "
	}
	return fmt.Sprintf("\033[38;5;%dm▍%s", MemoPalette[i].Term, reset)
}
