package view

import (
	"fmt"
	"strings"
)

const (
	bold    = "\033[1m"
	dim     = "\033[2m"
	reverse = "\033[7m"
	hilite  = "\033[48;5;229m\033[38;5;16m" // 근거가 되는 행과 찾은 낱말
	reset   = "\033[0m"
)

func (m *model) paint(code, s string) string {
	if !m.color {
		return s
	}
	return code + s + reset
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
	out := wrap(kindName[c.kind]+"  "+m.title(c), w)
	out[0] = m.paint(bold, out[0])
	if c.by != "" {
		out = append(out, m.paint(dim, "만든 사람: "+c.by))
	}
	out = append(out, "")
	switch c.kind {
	case "memo":
		out = append(out, wrap(c.text, w)...)
	case "summary":
		out = append(out, wrap(c.text, w)...)
		out = append(out, "", m.paint(dim, "telescope 웹 화면의 stella 가 만든 AI 정리입니다. 주장과 근거는 웹 화면에서 볼 수 있습니다."))
	case "analyst_view":
		out = append(out, wrap(c.text, w)...)
		out = append(out, "", m.paint(dim, "telescope 의 애널리스트 Agent(예측모델과 AI)가 만든 투자의견 카드의 제목입니다. 모델 기반 참고 의견이라 근거가 아니며, 의견과 확률은 stella 에게 묻거나 telescope 웹 화면에서 볼 수 있습니다."))
	case "table":
		if m.whole && len(c.rows) > 0 {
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
		if !m.local {
			out = append(out, "", m.paint(dim, "비교한 결과는 o 를 눌러 브라우저에서 볼 수 있습니다."))
		}
	case "dash":
		if !m.local {
			out = append(out, m.paint(dim, "지표 카드의 내용은 o 를 눌러 브라우저에서 볼 수 있습니다."))
		}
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
			k := "문서"
			if x.table {
				k = "표"
			}
			all = append(all, m.pick(i == m.hsel && !m.detail, i == m.hsel, fit(k, 6)+" "+x.label, w))
		}
		sel = m.hsel
	} else {
		for i, r := range m.rows {
			if r.head != "" {
				all = append(all, m.paint(dim, fit("── "+r.head, w)))
				continue
			}
			s := strings.Repeat("  ", r.indent)
			if r.indent > 0 {
				s += "└ "
			}
			all = append(all, m.pick(i == m.sel && !m.detail, i == m.sel, s+m.label(m.cards[r.cardID]), w))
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

// pick 은 목록의 한 줄을 그린다. 고른 줄은 앞에 ▸ 를 붙이고, 이쪽을 움직이는 중이면 뒤집어 보인다.
func (m *model) pick(active, selected bool, s string, w int) string {
	pre := "  "
	if selected {
		pre = "▸ "
	}
	s = fit(pre+s, w)
	if active {
		return m.paint(reverse, s)
	}
	if selected {
		return m.paint(bold, s)
	}
	return s
}

func (m *model) hints() string {
	switch m.mode {
	case modeSearch:
		if m.detail {
			return "↑↓ 내용 넘기기  Enter 페이지에 올리기  Tab 결과 목록으로"
		}
		return "낱말 입력  ↑↓ 고르기  Enter 페이지에 올리기  Tab 내용 보기  Esc 닫기"
	case modeConfirm:
		return "이 카드를 페이지에서 지울까요?  y 지우기  그 밖의 글쇠 그만두기"
	case modeInput:
		return "Enter 보내기  Esc 그만두기"
	}
	if m.detail {
		return "↑↓ 내용 넘기기  ← 목록으로  t 표 전체  a 질문  d 지우기  q 나가기"
	}
	return "↑↓ 이동  Enter 내용  / 찾아 올리기  a 질문  f 문서 안 찾기  t 표 전체  d 지우기  r 다시 읽기  o 브라우저  q 나가기"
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
	info := fmt.Sprintf("카드 %d · 연결 %d ", len(m.cards), len(m.links))
	if m.busy > 0 || len(m.loading) > 0 {
		info = "불러오는 중… " + info
	}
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
		if !wide {
			dw = w - 1
		}
		d := m.detailLines(dw)
		if m.jump && m.mode == modeSearch && m.hsel < len(m.hits) && m.meta["t:"+m.hits[m.hsel].id] != nil {
			// 긴 표에서는 낱말에 맞은 행이 보이는 데까지 내려 준다.
			m.jump = false
			for i, l := range d {
				if strings.HasPrefix(l, "▸ ") {
					if i > body-3 {
						m.dtop = i - 3
					}
					break
				}
			}
		}
		if m.dtop > len(d)-body {
			m.dtop = len(d) - body
		}
		if m.dtop < 0 {
			m.dtop = 0
		}
		end := m.dtop + body
		if end > len(d) {
			end = len(d)
		}
		rightPane = d[m.dtop:end]
		if end < len(d) && len(rightPane) > 0 {
			rightPane[len(rightPane)-1] = m.paint(dim, fmt.Sprintf("↓ 아래에 %d줄 더 있습니다", len(d)-end+1))
		}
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
			lines = append(lines, padTo(l, lw)+m.paint(dim, " │ ")+r)
		case m.detail:
			lines = append(lines, " "+r)
		default:
			lines = append(lines, l)
		}
	}
	foot := m.hints()
	if m.mode == modeInput {
		name := "이 카드로 질문: "
		if m.inputKind == "find" {
			name = "이 문서 안에서 찾을 낱말(쉼표로 여러 개): "
		}
		lines = append(lines, fit(" "+name+string(m.input)+"▏", w))
	} else {
		lines = append(lines, fit(" "+m.status, w))
	}
	lines = append(lines, m.paint(dim, fit(" "+foot, w)))
	return lines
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
