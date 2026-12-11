package view

import (
	"fmt"
	"strings"
	"time"

	"stella/internal/report"
)

const (
	bold    = "\033[1m"
	dim     = "\033[2m"
	reverse = "\033[7m"
	hilite  = "\033[48;5;229m\033[38;5;16m" // 근거가 되는 행과 찾은 낱말
	reset   = "\033[0m"
	accent  = "\033[38;5;111m" // 지금 움직이는 칸
	okColor = "\033[38;5;151m" // 해낸 일 ✓
	errCol  = "\033[38;5;209m" // 오류 ! 와 지울지 묻기
	lowered = "\033[1m\033[2m" // 내용 칸에 있을 때 목록의 고른 줄
)

// spinFrames 는 기다리는 동안 머리줄에서 도는 모양이다. 대화 화면과 같다.
var spinFrames = []string{"⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"}

func (m *model) paint(code, s string) string {
	if !m.color || code == "" {
		return s
	}
	return code + s + reset
}

// paintAll 은 안에 색이 섞인 줄 전체를 칠한다. 안쪽 색이 끝난 뒤에도 바깥 색이 이어지게 한다.
func (m *model) paintAll(code, s string) string {
	if !m.color || code == "" {
		return s
	}
	return code + strings.ReplaceAll(s, reset, reset+code) + reset
}

// tableLines 는 공시 표를 w 칸에 맞춰 그린다. only 가 있으면 그 행만, cols 가 있으면 그 열만 보인다.
// mark 는 근거가 되는 행이다. 앞에 ▸ 를 붙이고, color 가 켜져 있으면 줄을 칠한다.
func tableLines(t map[string]any, only, cols, mark []int, w int, color bool) []string {
	if t == nil {
		return []string{"불러오는 중입니다…"}
	}
	if e := str(t, "error"); e != "" {
		return []string{e}
	}
	names, _ := t["cols"].([]any)
	if len(cols) == 0 {
		for i := range names {
			cols = append(cols, i)
		}
	}
	pick := map[int]bool{}
	for _, r := range only {
		pick[r] = true
	}
	marked := map[int]bool{}
	for _, r := range mark {
		marked[r] = true
	}
	type line struct {
		label string
		vals  []any
		mark  bool
		raw   bool // 주당 금액처럼 단위를 바꾸면 안 되는 행
	}
	var rows []line
	var all []float64
	for _, r := range list(t["rows"]) {
		n, _ := r["r"].(float64)
		if len(pick) > 0 && !pick[int(n)] {
			continue
		}
		label := str(r, "label")
		if i := strings.LastIndex(label, " > "); i >= 0 {
			label = label[i+3:]
		}
		depth, _ := r["depth"].(float64)
		if depth > 1 {
			label = strings.Repeat("  ", int(depth)-1) + label
		}
		vs, _ := r["values"].([]any)
		l := line{label: label, mark: marked[int(n)], raw: perShare(label)}
		for _, c := range cols {
			var v any
			if c >= 0 && c < len(vs) {
				v = vs[c]
			}
			l.vals = append(l.vals, v)
			if f, ok := v.(float64); ok && !l.raw {
				all = append(all, f)
			}
		}
		rows = append(rows, l)
	}
	div, unit := scale(str(t, "unit"), all)

	head := make([]string, len(cols))
	periods := list(t["colPeriods"])
	for i, c := range cols {
		if c >= 0 && c < len(names) {
			head[i] = fmt.Sprint(names[c])
		}
		if c >= 0 && c < len(periods) {
			p := str(periods[c], "end")
			if p == "" {
				p = str(periods[c], "instant")
			}
			if y := year(p); y != "" && !strings.Contains(head[i], y) {
				head[i] += " " + y
			}
		}
	}
	cells := make([][]string, len(rows))
	cw := make([]int, len(cols))
	for i, h := range head {
		cw[i] = width(h)
	}
	for i, r := range rows {
		cells[i] = make([]string, len(cols))
		for j, v := range r.vals {
			s := "-"
			switch x := v.(type) {
			case float64:
				if r.raw {
					s = number(x, 1)
				} else {
					s = number(x, div)
				}
			case string:
				s = x
			}
			cells[i][j] = s
			if width(s) > cw[j] {
				cw[j] = width(s)
			}
		}
	}
	// 너비에 들어가는 열만 그린다. 이름 칸은 적어도 16칸을 남긴다.
	show, used := 0, 0
	for show < len(cols) && used+cw[show]+2 <= w-18 {
		used += cw[show] + 2
		show++
	}
	if show == 0 && len(cols) > 0 {
		show, used = 1, cw[0]+2
	}
	lw := w - used - 2
	if lw < 8 {
		lw = 8
	}
	maxLabel := 0
	for _, r := range rows {
		if n := width(r.label); n > maxLabel {
			maxLabel = n
		}
	}
	if maxLabel+2 < lw {
		lw = maxLabel + 2
	}

	var out []string
	if unit != "" {
		u := "단위: " + unit
		if div != 1 {
			for _, r := range rows {
				if r.raw {
					u += " · 주당 금액 행은 원 그대로"
					break
				}
			}
		}
		out = append(out, u)
	}
	h := strings.Repeat(" ", lw+2)
	for i := 0; i < show; i++ {
		h += right(head[i], cw[i]+2)
	}
	out = append(out, h, strings.Repeat("─", min(w, lw+2+used)))
	for i, r := range rows {
		pre := "  "
		if r.mark {
			pre = "▸ "
		}
		s := fit(r.label, lw)
		for j := 0; j < show; j++ {
			s += right(cells[i][j], cw[j]+2)
		}
		if r.mark && color {
			s = hilite + s + reset
		}
		out = append(out, pre+s)
	}
	if len(rows) == 0 {
		out = append(out, "  (보일 행이 없습니다)")
	}
	if show < len(cols) {
		out = append(out, "", fmt.Sprintf("열 %d개 가운데 앞의 %d개만 보입니다. 창을 넓히면 더 보입니다.", len(cols), show))
	}
	if t["truncated"] == true && len(pick) == 0 {
		out = append(out, "", fmt.Sprintf("전체 %s행 가운데 앞부분만 보입니다.", str(t, "totalRows")))
	}
	return out
}

func docLines(d map[string]any, w int) []string {
	if d == nil {
		return []string{"불러오는 중입니다…"}
	}
	if e := str(d, "error"); e != "" {
		return []string{e}
	}
	kinds := map[string]string{"dart": "공시 원문", "ir": "IR 자료", "prelim": "잠정실적", "news": "뉴스"}
	k := kinds[str(d, "kind")]
	if k == "" {
		k = str(d, "kind")
	}
	var out []string
	add := func(name, v string) {
		if v != "" {
			out = append(out, wrap(name+"  "+v, w)...)
		}
	}
	add("종류  ", k)
	add("회사  ", str(d, "company"))
	add("발행일", str(d, "date"))
	add("출처  ", str(d, "publisher"))
	add("원문  ", str(d, "url"))
	if s := str(d, "summary"); s != "" {
		out = append(out, "")
		if str(d, "summaryNote") != "" {
			// 공시 원문의 요약은 적재 때 모델이 만든 자동 요약이다. 원문으로 오해하지 않게 머리를 단다.
			out = append(out, "자동 요약 (telescope 가 적재할 때 모델로 만든 요약입니다. 근거는 원문에서 확인합니다)")
		}
		out = append(out, wrap(s, w)...)
	}
	if s := str(d, "note"); s != "" {
		out = append(out, "")
		out = append(out, wrap(s, w)...)
	}
	return out
}

// focusLines 는 문서 카드에 담긴 근거 대목을 그 단위의 원문에서 앞뒤와 함께 보인다. 칠한 구절은 따로 줄을 잡아 ▸ 를 붙이고 칠한다.
func focusLines(u map[string]any, c *card, w int, color bool) []string {
	where := c.where
	if where == "" {
		where = c.unit
	}
	out := []string{"근거 대목 · " + where}
	if u == nil {
		return append(out, "불러오는 중입니다…")
	}
	if e := str(u, "error"); e != "" {
		return append(out, "원문을 읽지 못했습니다: "+e)
	}
	pieces, missing := report.Excerpt(str(u, "text"), c.quotes)
	var plain strings.Builder
	flush := func() {
		t := strings.Trim(plain.String(), " ")
		plain.Reset()
		if strings.TrimSpace(t) == "" {
			return
		}
		for _, l := range strings.Split(strings.Trim(t, "\n"), "\n") {
			out = append(out, wrap(l, w)...)
		}
	}
	for _, p := range pieces {
		if !p.Mark {
			plain.WriteString(p.Text)
			continue
		}
		flush()
		for _, l := range wrap(strings.Join(strings.Fields(p.Text), " "), w-2) {
			if color {
				l = hilite + l + reset
			}
			out = append(out, "▸ "+l)
		}
	}
	flush()
	if len(missing) > 0 {
		out = append(out, "", "원문에서 찾지 못한 구절: "+strings.Join(missing, " / "))
	}
	if r := str(u, "reading"); r != "" {
		out = append(out, r)
	}
	return out
}

// markWords 는 줄 안의 찾은 낱말을 칠한다. 대소문자는 가리지 않는다.
func markWords(line string, words []string, color bool) string {
	if !color {
		return line
	}
	low := strings.ToLower(line)
	type span struct{ lo, hi int }
	var spans []span
	for _, w := range words {
		w = strings.ToLower(strings.TrimSpace(w))
		if w == "" || len(low) != len(line) {
			continue
		}
		for at := 0; ; {
			i := strings.Index(low[at:], w)
			if i < 0 {
				break
			}
			spans = append(spans, span{at + i, at + i + len(w)})
			at += i + len(w)
		}
	}
	if len(spans) == 0 {
		return line
	}
	// 겹치는 자리는 하나로 합친다.
	for i := 1; i < len(spans); i++ {
		for j := i; j > 0 && spans[j].lo < spans[j-1].lo; j-- {
			spans[j], spans[j-1] = spans[j-1], spans[j]
		}
	}
	var b strings.Builder
	pos := 0
	for _, sp := range spans {
		if sp.lo < pos {
			if sp.hi <= pos {
				continue
			}
			sp.lo = pos
		}
		b.WriteString(line[pos:sp.lo] + hilite + line[sp.lo:sp.hi] + reset)
		pos = sp.hi
	}
	b.WriteString(line[pos:])
	return b.String()
}

func foundLines(f map[string]any, w int, color bool) []string {
	words, _ := f["words"].([]any)
	var ws []string
	for _, x := range words {
		ws = append(ws, fmt.Sprint(x))
	}
	out := []string{"", "찾은 낱말: " + strings.Join(ws, ", ")}
	hits := list(f["hits"])
	if len(hits) == 0 {
		if n := str(f, "note"); n != "" { // 뉴스처럼 본문이 없는 문서
			return append(out, wrap(n, w)...)
		}
		return append(out, wrap("이 문서의 본문에는 그 낱말이 나오지 않습니다. 표 안의 글자는 찾지 않았습니다.", w)...)
	}
	for _, h := range hits {
		where := str(h, "title")
		if p := str(h, "page"); p != "" {
			where = p + "쪽"
		}
		out = append(out, "", "■ "+clip(where, w-2))
		lines, _ := h["lines"].([]any)
		for _, l := range lines {
			for i, x := range wrap(fmt.Sprint(l), w-4) {
				x = markWords(x, ws, color)
				if i == 0 {
					out = append(out, "  · "+x)
				} else {
					out = append(out, "    "+x)
				}
			}
		}
		if n := str(h, "moreLines"); n != "" {
			out = append(out, fmt.Sprintf("    (이 밖에 %s줄 더 있습니다)", n))
		}
	}
	if n := str(f, "unreadUnits"); n != "" {
		out = append(out, "", fmt.Sprintf("단위 %s개는 읽지 못했습니다. 그 안에 찾는 내용이 있을 수 있습니다.", n))
	}
	return out
}

// detailLines 는 오른쪽에 보일 내용이다.
func (m *model) detailLines(w int) []string {
	if m.mode == modeSearch {
		if m.hsel >= len(m.hits) {
			return wrap("찾을 낱말을 입력하면 telescope에 적재된 공시 표와 문서가 나옵니다. 예: 충당부채, SKT 기타영업비용, 실적발표", w)
		}
		h := m.hits[m.hsel]
		out := []string{m.paint(bold, clip(h.label, w)), ""}
		if h.table {
			return append(out, tableLines(m.meta["t:"+h.id], nil, nil, h.rows, w, m.color)...)
		}
		return append(out, docLines(m.meta["d:"+h.id], w)...)
	}
	c := m.current()
	if c == nil {
		if !m.loaded {
			return []string{"페이지를 읽는 중입니다…"}
		}
		return wrap("이 페이지에는 아직 카드가 없습니다. / 를 눌러 표나 문서를 찾아 올리거나, q 로 대화로 돌아가 정리해 달라고 해 보세요.", w)
	}
	// 제목 줄. 내용 칸에 있으면 앞에 ▸ 를, 메모 묶음의 카드면 그 메모 색의 ▍ 를 둔다.
	lead, lw := "", 0
	if m.detail {
		lead, lw = m.paint(accent, "▸ "), 2
	}
	if i, ok := m.colors[c.id]; ok && m.color {
		lead, lw = lead+memoBar(i, true, true)+" ", lw+2
	}
	out := wrap(c.kindOf().Name+"  "+m.title(c), w-lw)
	for i := range out {
		if i == 0 {
			out[i] = lead + m.paint(bold, out[i])
		} else {
			out[i] = strings.Repeat(" ", lw) + m.paint(bold, out[i])
		}
	}
	if c.by != "" {
		out = append(out, m.paint(dim, "만든 사람: "+c.by))
	}
	out = append(out, "")
	switch c.kind {
	case "memo":
		out = append(out, wrap(c.text, w)...)
	case "summary":
		out = append(out, wrap(c.text, w)...)
		out = append(out, "", m.paint(dim, "telescope 웹 화면의 요약 AI 가 만든 정리입니다. 본문과 근거는 웹 화면에서 볼 수 있습니다."))
	case "stamp":
		out = append(out, m.paint(dim, "telescope 웹 화면에서 찍은 반응 도장입니다. 근거가 아니고, 잇거나 메모를 달 수 없습니다."))
	case "analyst_view":
		out = append(out, wrap(c.text, w)...)
		out = append(out, "", m.paint(dim, "telescope 의 애널리스트 Agent(예측모델과 AI)가 만든 투자의견 카드의 제목입니다. 모델 기반 참고 의견이라 근거가 아니며, 의견과 확률은 stella 에게 묻거나 telescope 웹 화면에서 볼 수 있습니다."))
	case "table":
		if m.whole[c.id] && len(c.rows) > 0 {
			// 표 전체를 보이고, 카드에 고른 행을 칠한다. 근거가 표의 어디에 있는지 보인다.
			out = append(out, tableLines(m.meta["t:"+c.tableID], nil, c.cols, c.rows, w, m.color)...)
			out = append(out, "", m.paint(dim, "칠한 줄이 이 카드에 고른 행입니다. t 를 누르면 고른 행만 봅니다."))
		} else {
			out = append(out, tableLines(m.meta["t:"+c.tableID], c.rows, c.cols, nil, w, m.color)...)
			if len(c.rows) > 0 {
				out = append(out, "", m.paint(dim, "t 를 누르면 표 전체에서 이 행들이 어디에 있는지 봅니다."))
			}
		}
	case "doc":
		if c.unit != "" {
			out = append(out, focusLines(m.meta[unitKey(c.docID, c.unit)], c, w, m.color)...)
			out = append(out, "", m.paint(dim, "── 문서 정보와 자동 요약(문서를 고르는 데 쓰는 요약이라 근거가 아닙니다)"))
		}
		out = append(out, docLines(m.meta["d:"+c.docID], w)...)
		if f := m.found[c.docID]; f != nil {
			out = append(out, foundLines(f, w, m.color)...)
		} else {
			out = append(out, "", m.paint(dim, "f 를 누르면 이 문서 안에서 낱말을 찾습니다."))
		}
	case "compare", "chart":
		out = append(out, "묶은 표:")
		for _, id := range c.sources {
			if s := m.cards[id]; s != nil {
				out = append(out, "  · "+clip(m.title(s), w-4))
			}
		}
		out = append(out, "", m.paint(dim, "비교한 결과는 o 를 눌러 브라우저에서 볼 수 있습니다."))
	case "dash":
		out = append(out, m.paint(dim, "지표 카드의 내용은 o 를 눌러 브라우저에서 볼 수 있습니다."))
	case "calc":
		if c.spec == nil {
			out = append(out, "이 계산 카드에는 계산 규격이 없습니다.")
			break
		}
		out = append(out, calcLines(m.meta[calcKey(c)], w, m.color)...)
		out = append(out, "", m.paint(dim, "카드에는 계산 규격만 있고, 볼 때마다 출처에서 값을 다시 읽어 계산합니다. 그림은 o 를 눌러 브라우저에서 봅니다."))
	case "file":
		out = append(out, fileLines(m.meta["f:"+c.path], c.from, c.to, w, m.color)...)
		out = append(out, "", m.paint(dim, "이 카드의 내용은 사내 자료 폴더의 파일에서 읽었습니다. telescope 로는 보내지 않습니다."))
	}
	var ls []string
	for _, l := range m.links {
		other := ""
		switch c.id {
		case l.a:
			other = l.b
		case l.b:
			other = l.a
		}
		if o := m.cards[other]; o != nil {
			s := "  · " + m.label(o)
			if l.memo != "" {
				s += "  — " + l.memo
			}
			ls = append(ls, clip(s, w))
		}
	}
	if len(ls) > 0 {
		out = append(out, "", "이어진 카드:")
		out = append(out, ls...)
	}
	return out
}

// listLines 는 왼쪽에 보일 목록이다. h 줄을 넘지 않도록 고른 줄 주변만 돌려준다.
// 카드 목록의 줄마다 맨 앞 한 칸에는 그 카드의 메모 색 ▍ 를 둔다(색을 끄면 빈칸).
func (m *model) listLines(w, h int) []string {
	var all []string
	sel := 0
	if m.mode == modeSearch {
		if len(m.hits) == 0 {
			text := "낱말을 입력해 주세요."
			if m.searching {
				text = "찾는 중입니다…"
			} else if strings.TrimSpace(string(m.query)) != "" {
				text = "맞는 것이 없습니다."
			}
			return []string{m.paint(dim, fit(text, w))}
		}
		for i, x := range m.hits {
			k := KindOf("doc")
			if x.table {
				k = KindOf("table")
			}
			tail := ""
			if m.onPage(x) {
				tail = "  ✓ 올림"
			}
			all = append(all, m.pick(i == m.hsel && !m.detail, i == m.hsel, "", k, x.label, tail, w))
		}
		sel = m.hsel
	} else {
		for i, r := range m.rows {
			if r.head != "" {
				all = append(all, " "+m.paint(dim, fit("── "+r.head, w-1)))
				continue
			}
			lead := strings.Repeat("  ", r.indent)
			if r.indent > 0 {
				lead += "└ "
			}
			c := m.cards[r.cardID]
			// 색은 카드 자신의 것(메모는 제 색, 카드는 가장 가까운 메모의 색)이라 브라우저 화면과 같다.
			// 두 메모에 이어진 카드는 다른 메모 아래에 놓여도 제 색을 보인다.
			ci, ok := m.colors[r.cardID]
			all = append(all, memoBar(ci, ok, m.color)+
				m.pick(i == m.sel && !m.detail, i == m.sel, lead, c.kindOf(), m.title(c), "", w-1))
		}
		sel = m.sel
	}
	// 고른 줄이 늘 보이게 맨 윗줄을 옮긴다.
	if sel < m.top {
		m.top = sel
	}
	if sel >= m.top+h {
		m.top = sel - h + 1
	}
	if m.top > len(all)-h {
		m.top = len(all) - h
	}
	if m.top < 0 {
		m.top = 0
	}
	end := m.top + h
	if end > len(all) {
		end = len(all)
	}
	return all[m.top:end]
}

// pick 은 목록의 한 줄을 w 칸으로 그린다. 고른 줄은 앞에 ▸ 를 붙이고, 이쪽을 움직이는 중이면 뒤집어 보이며,
// 내용 칸으로 옮겨 갔으면 흐리게 낮춘다. 종류 칸(6칸)은 종류 색으로, tail 은 흐리게 끝에 붙인다.
func (m *model) pick(active, selected bool, lead string, k Kind, text, tail string, w int) string {
	pre := "  "
	if selected {
		pre = "▸ "
	}
	kind := fit(k.Short, 6)
	s := fit(pre+lead+kind+" "+text, w-width(tail))
	if m.color && k.Color != "" && strings.HasPrefix(s, pre+lead+kind) {
		n := len(pre + lead + kind)
		s = s[:len(pre+lead)] + k.Color + kind + reset + s[n:]
	}
	if tail != "" {
		s += m.paint(dim, tail)
	}
	switch {
	case active:
		return m.paintAll(reverse, s)
	case selected:
		return m.paintAll(lowered, s)
	}
	return s
}

// hint 는 아래 글쇠 안내의 한 칸이다. key 는 굵게, what 은 흐리게 보인다.
type hint struct{ key, what string }

// hintSegs 는 지금 화면에서 듣는 글쇠들과, 폭이 모자랄 때 먼저 뺄 글쇠의 차례다.
func (m *model) hintSegs() (segs []hint, drop []string) {
	switch m.mode {
	case modeHelp:
		return []hint{{"↑↓", "넘기기"}, {"그 밖의 글쇠", "닫기"}}, nil
	case modeSearch:
		if m.detail {
			return []hint{{"↑↓", "내용 넘기기"}, {"Enter", "페이지에 올리기"}, {"←·Tab", "결과 목록으로"}}, nil
		}
		return []hint{{"", "낱말 입력"}, {"↑↓", "고르기"}, {"Enter", "페이지에 올리기"}, {"Tab", "내용 보기"}, {"Esc", "찾기 닫기"}}, []string{""}
	case modeConfirm:
		return []hint{{"y", "지우기"}, {"n·Esc", "그만두기"}}, nil
	case modeInput:
		if m.inputKind == "find" {
			return []hint{{"Enter", "찾기"}, {"Esc", "그만두기"}}, nil
		}
		return []hint{{"Enter", "대화에서 답 받기(이 화면은 닫힙니다)"}, {"Esc", "그만두기"}}, nil
	}
	if m.detail {
		segs = []hint{{"↑↓", "넘기기"}, {"←", "목록"}}
	} else {
		segs = []hint{{"↑↓", "이동"}, {"Enter", "내용"}}
	}
	if c := m.current(); c != nil {
		switch c.kind {
		case "table":
			segs = append(segs, hint{"t", "표 전체"})
		case "doc":
			segs = append(segs, hint{"f", "문서 안 찾기"})
		}
		segs = append(segs, hint{"a", "질문"}, hint{"d", "지우기"})
	}
	segs = append(segs, hint{"r", "다시 읽기"}, hint{"/", "찾기"}, hint{"o", "브라우저"}, hint{"?", "도움말"}, hint{"q", "대화로"})
	return segs, []string{"r", "t", "f", "d", "a", "Enter", "↑↓", "←"}
}

func hintPlain(segs []hint) string {
	parts := make([]string, len(segs))
	for i, h := range segs {
		parts[i] = strings.TrimSpace(h.key + " " + h.what)
	}
	return " " + strings.Join(parts, "  ")
}

// hintLine 은 맨 아래 글쇠 안내 줄이다. 폭이 모자라면 덜 쓰는 글쇠부터 빼서, 끝의 / ? q 는 늘 보이게 한다.
func (m *model) hintLine(w int) string {
	segs, drop := m.hintSegs()
	for _, d := range drop {
		if width(hintPlain(segs)) <= w {
			break
		}
		for i, h := range segs {
			if h.key == d {
				segs = append(segs[:i:i], segs[i+1:]...)
				break
			}
		}
	}
	p := hintPlain(segs)
	if width(p) > w || !m.color {
		return m.paint(dim, fit(p, w))
	}
	var b strings.Builder
	b.WriteString(" ")
	for i, h := range segs {
		if i > 0 {
			b.WriteString("  ")
		}
		if h.key == "" {
			b.WriteString(m.paint(dim, h.what))
			continue
		}
		b.WriteString(m.paint(bold, h.key) + m.paint(dim, " "+h.what))
	}
	return b.String() + strings.Repeat(" ", w-width(p))
}

// helpLines 는 ? 로 여는 글쇠 안내 전체다.
func (m *model) helpLines(w int) []string {
	type row struct{ key, what string }
	groups := []struct {
		name string
		rows []row
	}{
		{"목록에서", []row{
			{"↑↓  j k", "카드 고르기"},
			{"PgUp PgDn", "열 줄씩 옮기기"},
			{"Home End", "맨 위, 맨 아래 카드로"},
			{"Enter → Tab", "고른 카드의 내용 칸으로"},
			{"/", "공시 표와 문서를 찾아 페이지에 올리기"},
			{"a", "고른 카드를 두고 질문하기(대화로 돌아가 답을 받습니다)"},
			{"d", "고른 카드 지우기(한 번 더 묻습니다)"},
			{"t", "표 카드: 표 전체에서 고른 행이 어디인지 보기"},
			{"f", "문서 카드: 문서 안에서 낱말 찾기"},
			{"r", "페이지 다시 읽기"},
			{"o", "브라우저에서 열기"},
			{"?", "이 안내 열기"},
			{"q", "대화로 돌아가기"},
			{"Esc", "두 번 누르면 대화로 돌아가기"},
		}},
		{"내용 칸에서", []row{
			{"↑↓  j k", "한 줄씩 넘기기"},
			{"PgUp PgDn Space", "열 줄씩 넘기기"},
			{"← Esc Tab", "목록으로"},
			{"?", "이 안내 열기"},
		}},
		{"찾기에서", []row{
			{"글자", "찾을 낱말 입력"},
			{"↑↓", "결과 고르기"},
			{"Tab →", "결과의 내용 보기"},
			{"Enter", "페이지에 올리기"},
			{"Esc", "찾기 닫기"},
		}},
		{"어디서나", []row{
			{"Ctrl-C", "바로 대화로 돌아가기"},
		}},
	}
	out := []string{m.paint(bold, "글쇠 안내"), ""}
	kw := 18
	for gi, g := range groups {
		if gi > 0 {
			out = append(out, "")
		}
		out = append(out, m.paint(dim, g.name))
		for _, r := range g.rows {
			out = append(out, "  "+m.paint(bold, fit(r.key, kw))+clip(r.what, w-kw-2))
		}
	}
	return out
}

// frame 은 화면 전체를 w×h 로 그린다. 줄마다 색 코드를 빼면 w 칸을 넘지 않는다.
func (m *model) frame(w, h int) []string {
	if w < 20 {
		w = 20
	}
	if h < 6 {
		h = 6
	}
	head := " [" + m.name + "]"
	if m.name == "" {
		head = " 페이지"
	}
	info := clip(m.waitText()+fmt.Sprintf("카드 %d · 연결 %d ", len(m.cards), len(m.links)), w-4)
	lines := []string{m.paint(bold, fit(head, w-width(info))) + m.paint(dim, info)}
	body := h - 3
	if m.mode == modeSearch {
		lines = append(lines, fit(" 찾기: "+string(m.query)+"▏", w))
		body--
	}

	wide := w >= 76
	lw := w * 2 / 5
	if lw > 56 {
		lw = 56
	}
	if lw < 30 {
		lw = 30
	}
	if !wide {
		lw = w
	}
	rw := w - lw - 3
	var left, rightPane []string
	showDetail := wide || m.detail
	if wide || !m.detail {
		left = m.listLines(lw, body)
	}
	if showDetail {
		dw := rw
		dbody := body
		if !wide {
			dw = w - 1
			dbody-- // 좁은 화면에서는 맨 위에 어디서 왔는지 한 줄을 둔다
		}
		d := m.fitLines(m.detailLines(dw), dw)
		if m.jump && m.mode == modeSearch && m.hsel < len(m.hits) && m.meta["t:"+m.hits[m.hsel].id] != nil {
			// 긴 표에서는 낱말에 맞은 행이 보이는 데까지 내려 준다.
			m.jump = false
			for i, l := range d {
				if strings.HasPrefix(l, "▸ ") {
					if i > dbody-3 {
						m.dtop = i - 3
					}
					break
				}
			}
		}
		if c := m.current(); m.jump && m.mode == modeList && c != nil && c.kind == "doc" && m.found[c.docID] != nil {
			// 문서 안에서 찾은 뒤에는 "찾은 낱말:" 줄을 위에서 둘째 줄로 올린다.
			m.jump = false
			for i, l := range d {
				if strings.HasPrefix(plain(l), "찾은 낱말:") {
					m.dtop = i - 1
					break
				}
			}
		}
		if m.dtop > len(d)-dbody {
			m.dtop = len(d) - dbody
		}
		if m.dtop < 0 {
			m.dtop = 0
		}
		end := m.dtop + dbody
		if end > len(d) {
			end = len(d)
		}
		rightPane = d[m.dtop:end]
		if end < len(d) && len(rightPane) > 0 {
			rightPane[len(rightPane)-1] = m.paint(dim, fmt.Sprintf("↓ 아래에 %d줄 더 있습니다", len(d)-end+1))
		}
		if !wide {
			rightPane = append([]string{m.paint(accent, clip(m.backLine(), dw))}, rightPane...)
		}
	}
	if m.mode == modeHelp {
		left, rightPane, wide = nil, nil, false
		hl := m.helpLines(w - 1)
		if m.helpTop > len(hl)-body {
			m.helpTop = len(hl) - body
		}
		if m.helpTop < 0 {
			m.helpTop = 0
		}
		left = hl[m.helpTop:min(len(hl), m.helpTop+body)]
	}
	divider := m.paint(dim, " │ ")
	if m.detail {
		divider = m.paint(accent, " │ ")
	}
	for i := 0; i < body; i++ {
		l, r := "", ""
		if i < len(left) {
			l = left[i]
		}
		if i < len(rightPane) {
			r = rightPane[i]
		}
		switch {
		case wide:
			lines = append(lines, padTo(l, lw)+divider+r)
		case m.mode == modeHelp:
			lines = append(lines, " "+l)
		case m.detail:
			lines = append(lines, " "+r)
		default:
			lines = append(lines, l)
		}
	}
	if m.mode == modeInput {
		name := "이 문서 안에서 찾을 낱말(쉼표로 여러 개): "
		if m.inputKind != "find" {
			name = "「이 카드」에 묻기: "
			if c := m.current(); c != nil {
				name = "「" + clip(m.title(c), 24) + "」에 묻기: "
			}
		}
		lines = append(lines, fit(" "+name+string(m.input)+"▏", w))
	} else {
		lines = append(lines, m.statusLine(w))
	}
	lines = append(lines, m.hintLine(w))
	return lines
}

// waitText 는 머리줄에 보이는 기다림 표시다. 3초가 넘으면 걸린 시간을, 10초가 넘으면 나가는 방법을 함께 보인다.
func (m *model) waitText() string {
	if !m.waiting() {
		return ""
	}
	g := "…"
	if m.anim {
		g = spinFrames[m.spin%len(spinFrames)]
	}
	s := g + " 불러오는 중"
	if m.busy > 0 && !m.busySince.IsZero() {
		if d := m.now().Sub(m.busySince); d >= 10*time.Second {
			// q 는 목록과 내용 칸에서만 닫는다. 찾기나 입력 중에는 글자로 들어가므로 어디서나 듣는 Ctrl-C 를 알린다.
			key := "q"
			if m.mode != modeList {
				key = "Ctrl-C"
			}
			s += fmt.Sprintf(" · %d초 · %s 로 나갈 수 있습니다", int(d.Seconds()), key)
		} else if d >= 3*time.Second {
			s += fmt.Sprintf(" · %d초", int(d.Seconds()))
		}
	}
	return s + " · "
}

// statusLine 은 아래 알림 줄이다. 해낸 일은 초록 ✓, 오류는 주황 !, 안내는 흐린 · 를 앞에 둔다.
func (m *model) statusLine(w int) string {
	if m.status == "" {
		return fit("", w)
	}
	switch m.statusKind {
	case stOK:
		return " " + m.paint(okColor, "✓") + fit(" "+m.status, w-2)
	case stErr:
		return m.paint(errCol, fit(" ! "+m.status, w))
	case stConfirm:
		return m.paint(errCol, fit(" "+m.status, w))
	case stInfo:
		return m.paint(dim, fit(" · "+m.status, w))
	case stWait:
		g := "…"
		if m.anim {
			g = spinFrames[m.spin%len(spinFrames)]
		}
		return m.paint(dim, fit(" "+g+" "+m.status, w))
	}
	return fit(" "+m.status, w)
}

// backLine 은 좁은 화면에서 내용 칸 맨 위에 두는, 어디서 왔는지 알리는 줄이다.
func (m *model) backLine() string {
	if m.mode == modeSearch {
		if m.hsel < len(m.hits) {
			h := m.hits[m.hsel]
			k := "문서"
			if h.table {
				k = "표"
			}
			return "← 결과 목록 · " + k + " 「" + h.label + "」"
		}
		return "← 결과 목록"
	}
	if c := m.current(); c != nil {
		return "← 목록 · " + c.kindOf().Short + " 「" + m.title(c) + "」"
	}
	return "← 목록"
}

// fitLines 는 w 칸을 넘는 줄을 여러 줄로 접는다. 안내 글처럼 칸 너비를 모르고 만든 줄이 창을 넘어 화면 틀을 밀지 않게 한다.
// 접은 줄은 색을 다시 입히지 못하므로 흐린 줄만 흐리게 되돌린다.
func (m *model) fitLines(lines []string, w int) []string {
	if w < 1 {
		return lines
	}
	out := make([]string, 0, len(lines))
	for _, l := range lines {
		if width(plain(l)) <= w {
			out = append(out, l)
			continue
		}
		faint := strings.HasPrefix(l, dim)
		for _, part := range wrap(plain(l), w) {
			if faint {
				part = m.paint(dim, part)
			}
			out = append(out, part)
		}
	}
	return out
}

// padTo 는 색 코드가 섞인 줄을 w 칸으로 맞춘다.
func padTo(s string, w int) string {
	if d := w - width(plain(s)); d > 0 {
		return s + strings.Repeat(" ", d)
	}
	return s
}

// plain 은 색 코드를 뺀 글이다.
func plain(s string) string {
	var b strings.Builder
	for i := 0; i < len(s); i++ {
		if s[i] == 0x1b && i+1 < len(s) && s[i+1] == '[' {
			i += 2
			for i < len(s) && (s[i] < '@' || s[i] > '~') {
				i++
			}
			continue
		}
		b.WriteByte(s[i])
	}
	return b.String()
}

// fileLines 는 사내 자료 카드의 내용이다. 카드에 정한 줄 범위만 줄 번호를 붙여 보인다.
func fileLines(f map[string]any, from, to, w int, color bool) []string {
	if f == nil {
		return []string{"파일을 읽는 중입니다…"}
	}
	if e := str(f, "error"); e != "" {
		return wrap("이 파일을 읽지 못했습니다: "+e+" 사내 자료 폴더를 바꿨거나 파일을 옮겼을 수 있습니다.", w)
	}
	lines := strings.Split(strings.TrimRight(str(f, "content"), "\n"), "\n")
	if from < 1 {
		from = 1
	}
	if to < 1 || to > len(lines) {
		to = len(lines)
	}
	if from > len(lines) {
		return wrap(fmt.Sprintf("이 파일은 이제 %d줄이라 카드에 정한 %d번째 줄이 없습니다. 파일이 바뀌었을 수 있습니다.", len(lines), from), w)
	}
	var out []string
	for i := from; i <= to; i++ {
		no := fmt.Sprintf("%4d ", i)
		if color {
			no = dim + no + reset
		}
		out = append(out, no+clip(strings.ReplaceAll(lines[i-1], "\t", "  "), max(8, w-5)))
	}
	if b, _ := f["truncated"].(bool); b {
		out = append(out, "", "파일이 길어 앞부분만 읽었습니다.")
	}
	return out
}
