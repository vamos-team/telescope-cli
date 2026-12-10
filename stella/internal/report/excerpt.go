package report

import (
	"fmt"
	"regexp"
	"sort"
	"strings"
)

// 원문 대목과 원문 표를 화면(브라우저, /view)과 보고서가 같은 모양으로 보이게 하는 도움 함수다.

// Piece 는 원문 발췌의 한 토막이다. Mark 면 칠한 구절이다.
type Piece struct {
	Text string `json:"t"`
	Mark bool   `json:"m,omitempty"`
}

const (
	excerptWhole = 700 // 이보다 짧은 글은 다 보인다
	excerptHead  = 500 // 칠할 구절이 없으면 앞에서 이만큼 보인다
)

// findQuote 는 text 에서 q 가 있는 자리(글자 단위 [lo, hi))를 찾는다. 글자 그대로 없으면 줄바꿈과 겹친 빈칸을
// 한 칸으로 본 모양으로 다시 찾는다(원문이 줄을 바꿔 적힌 대목도 찾도록).
func findQuote(text, q string) (lo, hi int, ok bool) {
	if i := strings.Index(text, q); i >= 0 {
		lo = len([]rune(text[:i]))
		return lo, lo + len([]rune(q)), true
	}
	fs := strings.Fields(q)
	if len(fs) == 0 {
		return 0, 0, false
	}
	for i := range fs {
		fs[i] = regexp.QuoteMeta(fs[i])
	}
	re, err := regexp.Compile(strings.Join(fs, `\s+`))
	if err != nil {
		return 0, 0, false
	}
	loc := re.FindStringIndex(text)
	if loc == nil {
		return 0, 0, false
	}
	lo = len([]rune(text[:loc[0]]))
	return lo, lo + len([]rune(text[loc[0]:loc[1]])), true
}

// HasQuote 는 text 에 q 가 글자 그대로(줄바꿈·빈칸 차이는 봐줌) 있는지 본다.
func HasQuote(text, q string) bool {
	_, _, ok := findQuote(text, strings.TrimSpace(q))
	return ok
}

// Excerpt 는 원문 text 에서 quotes 를 칠한 발췌를 만든다. 짧은 글은 다 보이고, 긴 글은 칠한 구절의 앞뒤만 보인다.
// 원문에 없는 구절은 missing 으로 돌려준다(칠하지 않는다).
func Excerpt(text string, quotes []string) (pieces []Piece, missing []string) {
	r := []rune(text)
	type span struct{ lo, hi int }
	var spans []span
	for _, q := range quotes {
		q = strings.TrimSpace(q)
		if q == "" {
			continue
		}
		lo, hi, ok := findQuote(text, q)
		if !ok {
			missing = append(missing, q)
			continue
		}
		spans = append(spans, span{lo, hi})
	}
	sort.Slice(spans, func(i, j int) bool { return spans[i].lo < spans[j].lo })
	var merged []span
	for _, sp := range spans {
		if n := len(merged); n > 0 && sp.lo <= merged[n-1].hi {
			if sp.hi > merged[n-1].hi {
				merged[n-1].hi = sp.hi
			}
			continue
		}
		merged = append(merged, sp)
	}
	var windows []span
	switch {
	case len(r) <= excerptWhole:
		windows = []span{{0, len(r)}}
	case len(merged) == 0:
		windows = []span{{0, excerptHead}}
	default:
		for _, sp := range merged {
			lo, hi := max(sp.lo-quoteAround, 0), min(sp.hi+quoteAround, len(r))
			if n := len(windows); n > 0 && lo <= windows[n-1].hi {
				windows[n-1].hi = hi
				continue
			}
			windows = append(windows, span{lo, hi})
		}
	}
	add := func(s string, mark bool) {
		if s == "" {
			return
		}
		if n := len(pieces); n > 0 && pieces[n-1].Mark == mark && !mark {
			pieces[n-1].Text += s
			return
		}
		pieces = append(pieces, Piece{Text: s, Mark: mark})
	}
	for wi, win := range windows {
		if win.lo > 0 {
			add("… ", false)
		} else if wi > 0 {
			add("\n", false)
		}
		pos := win.lo
		for _, sp := range merged {
			if sp.hi <= win.lo || sp.lo >= win.hi {
				continue
			}
			add(string(r[pos:sp.lo]), false)
			add(string(r[sp.lo:sp.hi]), true)
			pos = sp.hi
		}
		add(string(r[pos:win.hi]), false)
		if win.hi < len(r) {
			add(" …\n", false)
		}
	}
	// 앞뒤 빈칸은 덜어 낸다.
	if n := len(pieces); n > 0 {
		if !pieces[0].Mark {
			pieces[0].Text = strings.TrimLeft(pieces[0].Text, " \t\r\n")
		}
		if !pieces[n-1].Mark {
			pieces[n-1].Text = strings.TrimRight(pieces[n-1].Text, " \t\r\n")
		}
	}
	return pieces, missing
}

// DocTable 은 원문 표(get_document_table 의 결과)를 공시 표와 같은 모양(cols, rows 의 r·label·values)으로 바꾼다.
// 머리 행(r 0, 없으면 header)을 열 이름으로, 각 행의 첫 칸을 이름으로 본다. 값은 원문의 글자 그대로 둔다(단위를 바꾸지 않는다).
// 행은 {r, cells} 모양이고 r 은 표 전체에서의 행 번호라 카드에 고른 행 번호와 같다. 예전 모양(칸 목록)이면 순번을 r 로 본다.
func DocTable(t map[string]any) map[string]any {
	rows, _ := t["rows"].([]any)
	out := map[string]any{"doc": true, "tableId": t["tableId"], "unit": t["unit"], "origin": t["origin"]}
	title := strings.TrimSpace(fmt.Sprint(t["title"]))
	if t["title"] == nil {
		title = ""
	}
	out["title"] = strings.TrimSpace("원문 표 · " + title)
	if title == "" {
		out["title"] = "원문 표"
	}
	cells := func(x any) []string {
		xs, _ := x.([]any)
		s := make([]string, len(xs))
		for i, v := range xs {
			if v != nil {
				s[i] = strings.TrimSpace(fmt.Sprint(v))
			}
		}
		return s
	}
	type line struct {
		r  int
		cs []string
	}
	var lines []line
	for i, x := range rows {
		if m, ok := x.(map[string]any); ok {
			r := i
			if f, ok := m["r"].(float64); ok {
				r = int(f)
			} else if n, ok := m["r"].(int); ok {
				r = n
			}
			lines = append(lines, line{r, cells(m["cells"])})
			continue
		}
		lines = append(lines, line{i, cells(x)})
	}
	if h, ok := t["header"].([]any); ok && (len(lines) == 0 || lines[0].r != 0) {
		lines = append([]line{{0, cells(h)}}, lines...)
	}
	width := 0
	for _, l := range lines {
		width = max(width, len(l.cs))
	}
	cols := []any{}
	var list []any
	for _, l := range lines {
		cs := l.cs
		for len(cs) < width {
			cs = append(cs, "")
		}
		if l.r == 0 {
			if len(cs) > 0 {
				out["labelHead"] = cs[0]
			}
			for _, c := range cs[min(1, len(cs)):] {
				cols = append(cols, c)
			}
			continue
		}
		label := ""
		var vals []any
		if len(cs) > 0 {
			label = cs[0]
			for _, c := range cs[1:] {
				vals = append(vals, c)
			}
		}
		list = append(list, map[string]any{"r": float64(l.r), "label": label, "values": vals})
	}
	if list == nil {
		list = []any{}
	}
	out["cols"], out["rows"] = cols, list
	for _, k := range []string{"totalRows", "truncated"} {
		if v, ok := t[k]; ok {
			out[k] = v
		}
	}
	if t["origin"] == "vlm" {
		out["note"] = "그림을 모델이 읽은 표라 원문과 맞춰 볼 필요가 있습니다."
	}
	return out
}
