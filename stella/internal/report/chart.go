package report

import (
	"fmt"
	"html"
	"math"
	"regexp"
	"strconv"
	"strings"
)

// Spec 은 telescope 가 계산해 주는 그림 한 장의 자료다(ChartSpec v1, research 의 ChartSpecResponse).
// 숫자, 제목, 단위는 서버가 정한 그대로 쓰고 여기서는 그리기만 한다.
type Spec struct {
	Kind      string   `json:"kind"`
	ChartType string   `json:"chartType"` // kpis, bars, lines, combo, hbars
	Title     string   `json:"title"`
	Subtitle  string   `json:"subtitle"`
	Companies []string `json:"companies"`
	Basis     string   `json:"basis"`
	Period    string   `json:"period"`
	Unit      string   `json:"unit"`
	UnitLabel string   `json:"unitLabel"`
	AsOfDate  string   `json:"asOfDate"`
	Labels    []string `json:"labels"`
	Series    []Series `json:"series"`
	Refs      []Ref    `json:"referenceLines"`
	Missing   int      `json:"missingCount"`
}

type Series struct {
	Name      string  `json:"name"`
	Company   string  `json:"company"`
	Format    string  `json:"format"` // amount, percent
	Mark      string  `json:"mark"`   // bar, line
	Axis      string  `json:"axis"`   // left, right
	Highlight bool    `json:"highlight"`
	Points    []Point `json:"points"`
	// Color 는 계열 색을 정해 둘 때만 쓴다(계산 그림은 회사마다 한 색). 비면 순서대로 palette 를 쓴다.
	Color string `json:"color,omitempty"`
}

type Point struct {
	Value     *float64 `json:"value"` // 값이 없으면 nil. 0 으로 채우지 않는다
	Cites     []string `json:"cites"`
	Published string   `json:"publishedDate"`
	Complete  *bool    `json:"citesComplete"`
}

type Ref struct {
	Value float64 `json:"value"`
	Label string  `json:"label"`
	Axis  string  `json:"axis"`
}

// 계열 색. 화면과 인쇄 양쪽에서 구분되는 차분한 색 네 가지를 차례로 쓴다.
var palette = []string{"#4f7cac", "#e0a458", "#6aa587", "#b7799b", "#8a8fb5", "#c98b6b"}

func colorOf(i int) string { return palette[i%len(palette)] }

// num 은 값을 읽기 좋게 적는다. 금액은 천 단위 쉼표, 비율은 소수 한 자리와 %.
func num(v float64, format string) string {
	if format == "percent" {
		return commas(v, 1) + "%"
	}
	if math.Abs(v) < 100 && v != math.Trunc(v) {
		return commas(v, 1)
	}
	return commas(v, 0)
}

func commas(v float64, dec int) string {
	s := strconv.FormatFloat(math.Abs(v), 'f', dec, 64)
	whole, frac, _ := strings.Cut(s, ".")
	var b strings.Builder
	for i, r := range whole {
		if i > 0 && (len(whole)-i)%3 == 0 {
			b.WriteByte(',')
		}
		b.WriteRune(r)
	}
	out := b.String()
	if frac != "" {
		out += "." + frac
	}
	if v < 0 && strings.Trim(out, "0.,") != "" {
		out = "-" + out
	}
	return out
}

// 축 눈금. telescope 화면(SvgChart.vue)과 같은 방식으로 1, 2, 2.5, 5, 10 의 배수로 잡는다.
func niceStep(v float64) float64 {
	if v <= 0 {
		return 1
	}
	p := math.Pow(10, math.Floor(math.Log10(v)))
	switch n := v / p; {
	case n <= 1:
		return p
	case n <= 2:
		return 2 * p
	case n <= 2.5:
		return 2.5 * p
	case n <= 5:
		return 5 * p
	}
	return 10 * p
}

func ticks(lo, hi float64) []float64 {
	if lo == hi {
		lo, hi = lo-1, hi+1
	}
	step := niceStep((hi - lo) / 4)
	a, b := math.Floor(lo/step)*step, math.Ceil(hi/step)*step
	var out []float64
	for v := a; v <= b+step/2; v += step {
		out = append(out, math.Round(v*1e6)/1e6)
	}
	return out
}

func axisText(v float64, format string) string {
	if format == "percent" {
		return strconv.FormatFloat(math.Round(v*10)/10, 'f', -1, 64) + "%"
	}
	if v == math.Trunc(v) {
		return commas(v, 0)
	}
	return strconv.FormatFloat(math.Round(v*100)/100, 'f', -1, 64)
}

type svg struct{ b strings.Builder }

func (s *svg) add(format string, a ...any) { fmt.Fprintf(&s.b, format, a...) }
func (s *svg) text(x, y float64, class, anchor, t string) {
	s.add(`<text x="%.1f" y="%.1f" class="%s" text-anchor="%s">%s</text>`, x, y, class, anchor, html.EscapeString(t))
}

// values 는 그릴 수 있는 값만 모은다.
func values(list []Series) []float64 {
	var out []float64
	for _, s := range list {
		for _, p := range s.Points {
			if p.Value != nil && !math.IsNaN(*p.Value) && !math.IsInf(*p.Value, 0) {
				out = append(out, *p.Value)
			}
		}
	}
	return out
}

func span(vs []float64, zero bool) (lo, hi float64) {
	lo, hi = math.Inf(1), math.Inf(-1)
	for _, v := range vs {
		lo, hi = math.Min(lo, v), math.Max(hi, v)
	}
	if zero {
		lo, hi = math.Min(lo, 0), math.Max(hi, 0)
	}
	return
}

// Draw 는 자료 하나를 그림(SVG) 글자로 바꾼다. 그릴 값이 없으면 빈 글자를 돌려준다.
// kpis 는 그림이 아니라 카드 묶음이라 Cards 로 따로 만든다.
func Draw(sp *Spec) string {
	switch sp.ChartType {
	case "bars", "lines", "combo":
		return drawXY(sp)
	case "hbars":
		return drawRank(sp)
	}
	return ""
}

// drawXY 는 막대, 선, 막대+선을 한 틀로 그린다. 왼쪽 축과 오른쪽 축을 따로 잡는다.
func drawXY(sp *Spec) string {
	n := len(sp.Labels)
	var bars, left, right []Series
	idx := map[string]int{}
	for i, s := range sp.Series {
		idx[s.Name+"\x00"+s.Company] = i
		switch {
		case s.Mark == "bar":
			bars = append(bars, s)
		case s.Axis == "right":
			right = append(right, s)
		default:
			left = append(left, s)
		}
	}
	col := func(s Series) string {
		if s.Color != "" {
			return s.Color
		}
		return colorOf(idx[s.Name+"\x00"+s.Company])
	}
	leftAll := values(append(append([]Series{}, bars...), left...))
	rightAll := values(right)
	if n == 0 || len(leftAll)+len(rightAll) == 0 {
		return ""
	}
	// 오른쪽 축만 있는 그림은 없지만, 있으면 왼쪽으로 옮겨 그린다.
	if len(leftAll) == 0 {
		left, right, leftAll, rightAll = right, nil, rightAll, nil
	}
	const W, H, pl, pt, pb = 640.0, 250.0, 56.0, 20.0, 28.0
	pr := 16.0
	if len(right) > 0 {
		pr = 52
	}
	for _, r := range sp.Refs {
		if r.Axis == "right" && len(right) > 0 {
			rightAll = append(rightAll, r.Value)
		} else {
			leftAll = append(leftAll, r.Value)
		}
	}
	lf := "amount"
	if all := append(append([]Series{}, bars...), left...); len(all) > 0 {
		lf = all[0].Format
	}
	llo, lhi := span(leftAll, len(bars) > 0)
	ltk := ticks(llo, lhi)
	lmin, lmax := ltk[0], ltk[len(ltk)-1]
	yl := func(v float64) float64 { return pt + (lmax-v)/(lmax-lmin)*(H-pt-pb) }
	yr := yl
	var s svg
	s.add(`<svg class="chart" viewBox="0 0 %.0f %.0f" role="img" xmlns="http://www.w3.org/2000/svg">`, W, H)
	for _, t := range ltk {
		s.add(`<line x1="%.1f" x2="%.1f" y1="%.1f" y2="%.1f" class="grid"/>`, pl, W-pr, yl(t), yl(t))
		s.text(pl-6, yl(t)+4, "ax", "end", axisText(t, lf))
	}
	if len(rightAll) > 0 {
		rlo, rhi := span(rightAll, false)
		rtk := ticks(rlo, rhi)
		rmin, rmax := rtk[0], rtk[len(rtk)-1]
		yr = func(v float64) float64 { return pt + (rmax-v)/(rmax-rmin)*(H-pt-pb) }
		for _, t := range rtk {
			s.text(W-pr+6, yr(t)+4, "ax", "start", axisText(t, right[0].Format))
		}
	}
	gw := (W - pl - pr) / float64(n)
	k := float64(len(bars))
	bw := 0.0
	if k > 0 {
		bw = math.Min(34, math.Max(4, (gw-16)/k-3))
	}
	label := len(bars)*n <= 12 // 막대가 적을 때만 값을 적는다
	for i, L := range sp.Labels {
		gx := pl + float64(i)*gw + (gw-(bw*k+3*(k-1)))/2
		for j, b := range bars {
			if i >= len(b.Points) || b.Points[i].Value == nil {
				continue
			}
			v := *b.Points[i].Value
			y0, y1 := yl(0), yl(v)
			x := gx + float64(j)*(bw+3)
			s.add(`<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="3" fill="%s"><title>%s</title></rect>`,
				x, math.Min(y0, y1), bw, math.Max(1, math.Abs(y1-y0)), col(b), html.EscapeString(L+" · "+b.Name+" "+num(v, b.Format)))
			if label {
				ty := y1 - 5
				if v < 0 {
					ty = y1 + 13
				}
				s.text(x+bw/2, ty, "val", "middle", num(v, b.Format))
			}
		}
		if n <= 8 || i%2 == 0 || i == n-1 {
			s.text(pl+(float64(i)+0.5)*gw, H-9, "ax", "middle", L)
		}
	}
	if len(bars) > 0 {
		s.add(`<line x1="%.1f" x2="%.1f" y1="%.1f" y2="%.1f" class="axis"/>`, pl, W-pr, yl(0), yl(0))
	}
	for _, r := range sp.Refs {
		y := yl(r.Value)
		if r.Axis == "right" && len(right) > 0 {
			y = yr(r.Value)
		}
		s.add(`<line x1="%.1f" x2="%.1f" y1="%.1f" y2="%.1f" class="ref"/>`, pl, W-pr, y, y)
		s.text(pl+4, y-4, "ax", "start", r.Label) // 마지막 값의 글자와 겹치지 않게 왼쪽에 적는다
	}
	xc := func(i int) float64 { return pl + (float64(i)+0.5)*gw }
	draw := func(ln Series, y func(float64) float64) {
		var seg []string
		flush := func() {
			if len(seg) > 1 {
				s.add(`<polyline points="%s" fill="none" stroke="%s" stroke-width="2.4" stroke-linejoin="round" stroke-linecap="round"/>`, strings.Join(seg, " "), col(ln))
			}
			seg = nil
		}
		last := -1
		for i := 0; i < n; i++ {
			if i >= len(ln.Points) || ln.Points[i].Value == nil {
				flush() // 값이 없는 칸에서 선을 끊는다
				continue
			}
			seg = append(seg, fmt.Sprintf("%.1f,%.1f", xc(i), y(*ln.Points[i].Value)))
			last = i
		}
		flush()
		for i := 0; i < n && i < len(ln.Points); i++ {
			if ln.Points[i].Value == nil {
				continue
			}
			v := *ln.Points[i].Value
			s.add(`<circle cx="%.1f" cy="%.1f" r="3.4" fill="%s" stroke="#fff" stroke-width="1.4"><title>%s</title></circle>`,
				xc(i), y(v), col(ln), html.EscapeString(sp.Labels[i]+" · "+ln.Name+" "+num(v, ln.Format)))
			switch {
			case len(bars) == 0 && n <= 8:
				s.text(xc(i), math.Max(pt+2, y(v)-8), "val", "middle", num(v, ln.Format))
			case i == last:
				// 막대 위의 값과 겹치지 않게 점의 오른쪽에 적는다.
				s.text(xc(i)+7, y(v)+4, "val b", "start", num(v, ln.Format))
			}
		}
	}
	for _, ln := range left {
		draw(ln, yl)
	}
	for _, ln := range right {
		draw(ln, yr)
	}
	s.add(`</svg>`)
	return s.b.String()
}

// drawRank 는 회사별 가로 막대 순위를 그린다. 기간은 하나이고 계열 하나가 막대 하나다.
func drawRank(sp *Spec) string {
	type item struct {
		name string
		v    float64
		f    string
		hl   bool
	}
	var items []item
	hi := 0.0
	for _, s := range sp.Series {
		if len(s.Points) == 0 || s.Points[0].Value == nil {
			continue
		}
		name := s.Company
		if name == "" {
			name = s.Name
		}
		items = append(items, item{name, *s.Points[0].Value, s.Format, s.Highlight})
		hi = math.Max(hi, *s.Points[0].Value)
	}
	if len(items) == 0 || hi <= 0 {
		return ""
	}
	anyHL := false
	for _, it := range items {
		anyHL = anyHL || it.hl
	}
	const W = 520.0
	H := 16 + float64(len(items))*44
	var s svg
	s.add(`<svg class="chart rank" viewBox="0 0 %.0f %.0f" role="img" xmlns="http://www.w3.org/2000/svg">`, W, H)
	for i, it := range items {
		y := 10 + float64(i)*44
		w := math.Max(1, (W-210)*math.Max(0, it.v)/hi)
		fill, class := palette[0], "lbl"
		if it.hl {
			class = "lbl b"
		} else if anyHL {
			fill = "#b9c6d6" // 강조한 회사가 있을 때만 나머지를 흐리게 한다
		}
		s.text(0, y+18, class, "start", fmt.Sprintf("%d  %s", i+1, it.name))
		s.add(`<rect x="110" y="%.1f" width="%.1f" height="26" rx="3" fill="%s"/>`, y, w, fill)
		s.text(118+w, y+18, class, "start", num(it.v, it.f))
	}
	s.add(`</svg>`)
	return s.b.String()
}

// Card 는 요약 지표 하나다.
type Card struct {
	Name, Value, Unit, Period, Change string
	Up                                bool
}

// Cards 는 요약 지표 그림(kpis)을 카드 묶음으로 바꾼다. 마지막 값이 대표값이고, 바로 앞 값과의 차이를 함께 적는다.
// yearRe 는 연간 기간 이름("2025", "2025년")이다.
var yearRe = regexp.MustCompile(`^\d{4}년?$`)

func Cards(sp *Spec) []Card {
	var out []Card
	for _, s := range sp.Series {
		last := -1
		for i := len(s.Points) - 1; i >= 0; i-- {
			if s.Points[i].Value != nil {
				last = i
				break
			}
		}
		if last < 0 {
			continue
		}
		v := *s.Points[last].Value
		c := Card{Name: s.Name, Value: num(v, s.Format)}
		if s.Format != "percent" {
			c.Unit = sp.UnitLabel
		}
		if last < len(sp.Labels) {
			c.Period = sp.Labels[last]
		}
		if last > 0 && s.Points[last-1].Value != nil {
			prev := *s.Points[last-1].Value
			c.Up = v >= prev
			vs := "전기 대비"
			if yearRe.MatchString(c.Period) { // 연간 값이면 한 해 앞과 견준 것이다
				vs = "전년 대비"
			}
			switch {
			case s.Format == "percent":
				c.Change = fmt.Sprintf("%s %+.1f%%p", vs, v-prev)
			case prev > 0:
				c.Change = fmt.Sprintf("%s %+.1f%%", vs, (v-prev)/prev*100)
			}
		}
		out = append(out, c)
	}
	return out
}
