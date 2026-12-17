package telescope

import (
	"context"
	"fmt"
	"math"
	"net/url"
	"regexp"
	"strconv"
	"strings"
	"sync"

	"stella/internal/api"
	"stella/internal/picked"
	"stella/internal/report"
)

// Ref 는 답에 붙은 근거 하나다. Table 이 있으면 공시 표의 칸(Row 는 행 번호 r, Col 은 값 열의 순서), 없으면 문서의 대목이다.
type Ref struct {
	Table    string
	Row, Col int
	Doc      string // 문서 번호. 뉴스는 "news:기사번호"
	Unit     string
}

// Proof 는 근거를 사용자가 읽는 한 줄로 푼 것이다. "어느 표 · 계정 이름 · 기간 값" 또는 "어느 문서 · 몇 쪽" 모양이다.
// OK 가 false 면 그 번호의 표, 행, 열, 문서가 telescope 에 없다는 뜻이다.
type Proof struct {
	Text string
	OK   bool
}

// Describe 는 근거마다 telescope 에서 실제 자료를 읽어 계정 이름과 값, 문서 이름과 쪽을 채운다.
// 같은 표와 문서는 한 번만 읽는다.
func Describe(ctx context.Context, c *api.Client, refs []Ref) []Proof {
	s := &svc{c: c}
	type table struct {
		Company    string       `json:"company"`
		Title      string       `json:"title"`
		Basis      string       `json:"basis"`
		Unit       string       `json:"unit"`
		Cols       []string     `json:"cols"`
		ColPeriods []*colPeriod `json:"colPeriods"`
		Rows       []struct {
			R      *int       `json:"r"`
			Label  string     `json:"label"`
			Values []*float64 `json:"values"`
		} `json:"rows"`
		err error
	}
	type doc struct {
		Company   string   `json:"company"`
		Title     string   `json:"title"`
		Kind      string   `json:"kind"`
		Publisher string   `json:"publisher"`
		Date      flexDate `json:"date"`
		Pending   bool     `json:"pending"` // 고른 뒤 아직 적재되지 않은 기사(#768)
		err       error
	}
	type unit struct {
		Title string `json:"title"`
		Page  *int   `json:"page"`
		err   error
	}
	tables, docs, units := map[string]*table{}, map[string]*doc{}, map[string]*unit{}
	for _, r := range refs {
		if r.Table != "" {
			tables[r.Table] = &table{}
			continue
		}
		docs[r.Doc] = &doc{}
		if r.Unit != "" {
			units[r.Doc+"/"+r.Unit] = &unit{}
		}
	}
	var wg sync.WaitGroup
	sem := make(chan struct{}, 4)
	run := func(f func()) {
		wg.Add(1)
		go func() {
			defer wg.Done()
			sem <- struct{}{}
			defer func() { <-sem }()
			f()
		}()
	}
	for id, t := range tables {
		run(func() { t.err = s.get(ctx, "/api/v1/filings/tables/"+url.PathEscape(id), nil, t) })
	}
	for id, d := range docs {
		run(func() { d.err = s.get(ctx, "/api/v1/documents/"+docRef{s: id}.path(), nil, d) })
	}
	for key, u := range units {
		id, name, _ := strings.Cut(key, "/")
		run(func() { u.err = s.get(ctx, "/api/v1/documents/"+id+"/units/"+url.PathEscape(name), nil, u) })
	}
	wg.Wait()

	out := make([]Proof, len(refs))
	for i, r := range refs {
		if r.Table == "" {
			d := docs[r.Doc]
			if d.err != nil {
				text := fmt.Sprintf("문서 %s번을 telescope에서 확인하지 못했습니다", r.Doc)
				if (docRef{s: r.Doc}).news() && strings.Contains(d.err.Error(), "(C002)") {
					text = fmt.Sprintf("기사 %s는 아직 telescope에 적재되지 않아 확인하지 못했습니다", r.Doc)
					if picked.Has(r.Doc) {
						text = fmt.Sprintf("기사 %s는 골랐지만 이 telescope 서버에서는 다음 적재 뒤에 열려 아직 확인하지 못했습니다", r.Doc)
					}
				}
				out[i] = Proof{Text: text}
				continue
			}
			if (docRef{s: r.Doc}).news() || d.Kind == "news" {
				name := strings.TrimSpace("뉴스 · " + d.Publisher + " " + d.Title)
				if d.Date != "" {
					name += " (" + string(d.Date) + ")"
				}
				if d.Pending {
					name += " · 적재 전"
				}
				out[i] = Proof{Text: name, OK: true}
				continue
			}
			name := strings.TrimSpace(d.Company + " " + d.Title)
			if name == "" {
				name = "문서 " + r.Doc
			}
			if r.Unit == "" {
				out[i] = Proof{Text: name, OK: true}
				continue
			}
			u := units[r.Doc+"/"+r.Unit]
			switch {
			case u.err != nil:
				out[i] = Proof{Text: fmt.Sprintf("%s · %s 대목을 확인하지 못했습니다", name, r.Unit)}
			case u.Page != nil:
				out[i] = Proof{Text: fmt.Sprintf("%s · %d쪽", name, *u.Page), OK: true}
			case u.Title != "":
				out[i] = Proof{Text: name + " · " + clip(u.Title, 60), OK: true}
			default:
				out[i] = Proof{Text: name + " · " + r.Unit, OK: true}
			}
			continue
		}
		t := tables[r.Table]
		if t.err != nil {
			out[i] = Proof{Text: fmt.Sprintf("공시 표(%s)를 telescope에서 확인하지 못했습니다", r.Table)}
			continue
		}
		name := strings.TrimSpace(t.Company + " " + t.Title)
		if t.Basis != "" {
			name += "(" + t.Basis + ")"
		}
		// 행은 번호 r 로 찾는다. r 이 없는 표는 순서로 찾는다.
		row := -1
		for j, x := range t.Rows {
			if x.R != nil && *x.R == r.Row {
				row = j
				break
			}
		}
		if row < 0 && r.Row >= 0 && r.Row < len(t.Rows) && t.Rows[r.Row].R == nil {
			row = r.Row
		}
		if row < 0 || r.Col < 0 || r.Col >= len(t.Cols) {
			out[i] = Proof{Text: fmt.Sprintf("%s · %d번째 행 %d번째 열은 이 표에 없습니다", name, r.Row, r.Col)}
			continue
		}
		x := t.Rows[row]
		label := x.Label
		if k := strings.LastIndex(label, " > "); k >= 0 {
			label = label[k+3:]
		}
		col := t.Cols[r.Col]
		if r.Col < len(t.ColPeriods) && t.ColPeriods[r.Col] != nil {
			if end := t.ColPeriods[r.Col].End; len(end) >= 7 && !strings.Contains(col, end[:4]) {
				col += "(" + end[:7] + ")"
			}
		}
		val := "값 없음"
		if r.Col < len(x.Values) && x.Values[r.Col] != nil {
			val = cellAmount(*x.Values[r.Col], t.Unit, label)
		}
		out[i] = Proof{Text: fmt.Sprintf("%s · %s · %s %s", name, label, col, val), OK: true}
	}
	return out
}

// cellAmount 는 표의 한 칸을 적는다. 금액 표 안에서 단위를 바꾸면 안 되는 행(규칙은 보고서 쪽과 같다)은
// 억원으로 바꾸지 않고, 그 가운데 주당 금액만 표의 단위를 붙인다. 비율과 주식 수에는 금액 단위를 붙이지 않는다
// (이자율 0.02 가 "0.02원"으로 보이지 않게).
func cellAmount(v float64, unit, label string) string {
	if !report.KeepUnit(label) {
		return amount(v, unit)
	}
	if !perShareRe.MatchString(label) {
		unit = ""
	}
	dec := 0
	if v != math.Trunc(v) {
		dec = 2
	}
	return strings.TrimSpace(group(v, dec) + unit)
}

var perShareRe = regexp.MustCompile(`(?i)주당|\b(EPS|BPS|DPS)\b`)

// amount 는 공시 표의 값을 읽기 좋게 적는다. 원, 천원, 백만원 단위의 큰 금액은 억원으로 바꾸고 원래 값도 알 수 있게 단위를 밝힌다.
func amount(v float64, unit string) string {
	mult := map[string]float64{"원": 1, "천원": 1e3, "백만원": 1e6}[strings.ReplaceAll(unit, " ", "")]
	if mult > 0 && math.Abs(v)*mult >= 1e7 {
		return group(v*mult/1e8, 0) + "억원"
	}
	if v == math.Trunc(v) {
		return strings.TrimSpace(group(v, 0) + unit)
	}
	return strings.TrimSpace(group(v, 2) + unit)
}

func group(v float64, dec int) string {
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
