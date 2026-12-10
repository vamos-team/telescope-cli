package report

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"html/template"
	"strings"

	"stella/internal/calc"
)

// maxCalcSeries 는 계산 그림 한 장에 그리는 계열의 수다. 넘으면 앞에서부터 이만큼만 그린다.
const maxCalcSeries = 8

// maxCalcInputs 는 보고서의 "계산에 쓴 값" 목록을 펼쳐 둔 채로 보이는 수다. 넘으면 접어 둔다.
const maxCalcInputs = 16

// CalcSpec 은 계산 결과를 그림 자료로 바꾼다. 보고서와 브라우저 화면이 같은 그림을 그리도록 함께 쓴다.
// 계열은 (줄, 회사)마다 하나이고, 금액 줄은 억원으로 바꿔 그린다. 그림을 그리지 않는 결과(chart.type 이 none)면 nil 이다.
// x 축에는 기간만 둔다. 값 하나짜리 줄(이름 없는 칸)과 기간 합계·평균·연평균 성장률("2021~2025 합계" 처럼 ~ 가 든 이름)은
// 그림에서 빼고 표에만 보이며, 그 사실을 r.Warnings 에 한 번 더한다. 남는 기간이 없으면 계열 없는 자료를 돌려준다(Draw 가 그리지 않는다).
// 계열이 많아 앞에서부터만 그리면 r.Warnings 에 그 사실을 한 번 더한다.
func CalcSpec(r *calc.Result) *Spec {
	if r == nil || r.Chart == nil {
		return nil
	}
	var periods []string
	for _, l := range r.Labels {
		if isPeriodLabel(l) {
			periods = append(periods, l)
		}
	}
	sp := &Spec{Kind: "calc", ChartType: r.Chart.Type, Title: r.Chart.Title, Labels: periods}
	if sp.Title == "" {
		sp.Title = r.Title
	}
	cos := r.Companies()
	sp.Companies = cos
	sp.Subtitle = "stella 계산"
	if len(cos) > 0 {
		sp.Subtitle += " · " + strings.Join(cos, ", ")
	}
	at := map[string]int{}
	for i, l := range sp.Labels {
		at[l] = i
	}
	// 그림에 올릴 줄: 기간 칸이 하나라도 있는 줄만. 나머지 칸(합계·평균·성장률·값 하나)은 표에만 보인다.
	var rows []calc.RowResult
	left := false
	for _, row := range r.Rows {
		in := false
		for _, c := range row.Cells {
			if _, ok := at[c.Label]; ok {
				in = true
			} else {
				left = true
			}
		}
		if in {
			rows = append(rows, row)
		}
	}
	if left {
		msg := "기간 합계·평균·연평균 성장률이나 값 하나짜리 줄처럼 기간별 값이 아닌 것은 그림에서 빼고 표에만 보였습니다"
		if len(rows) == 0 {
			msg = "기간별 값이 없어 그림 없이 표로만 보였습니다"
		}
		addWarning(r, msg)
	}
	hasAmount := false
	for _, row := range rows {
		if row.Format == calc.FormatAmount {
			hasAmount = true
		}
	}
	if hasAmount {
		sp.Unit, sp.UnitLabel = "eok", "억원"
	}
	var all []Series
	for _, row := range rows {
		// 회사별로 계열 하나. 회사 순서는 결과에 나온 순서를 따른다.
		var order []string
		by := map[string][]calc.Cell{}
		for _, c := range row.Cells {
			if _, ok := by[c.Company]; !ok {
				order = append(order, c.Company)
			}
			by[c.Company] = append(by[c.Company], c)
		}
		for _, co := range order {
			if !hasPeriod(by[co], at) {
				continue // 이 회사의 칸은 모두 기간이 아니다
			}
			s := Series{Name: row.Name, Company: co, Format: row.Format, Mark: "line", Axis: "left"}
			if len(cos) > 1 && co != "" {
				s.Name = co + " " + row.Name
			}
			switch row.Format {
			case calc.FormatAmount:
				if sp.ChartType != "lines" {
					s.Mark = "bar"
				}
			default:
				if hasAmount {
					// 금액과 같은 축에 두면 비율이 바닥에 붙고 축 단위도 틀린다. 그림 종류와 상관없이 오른쪽 축에 둔다.
					s.Axis = "right"
				}
			}
			s.Points = make([]Point, len(sp.Labels))
			for _, c := range by[co] {
				i, ok := at[c.Label]
				if !ok {
					continue
				}
				p := Point{Cites: c.Cites}
				if c.Value != nil {
					v := *c.Value
					if row.Format == calc.FormatAmount {
						v /= 1e8
					}
					p.Value = &v
				} else {
					sp.Missing++
				}
				s.Points[i] = p
			}
			all = append(all, s)
		}
	}
	// 회사가 여럿이고 막대 줄과 선 줄이 각각 하나 이하면, 회사마다 한 색으로 칠해 막대와 선을 짝지어 보이게 한다.
	if len(cos) > 1 {
		rowsPer := map[string]int{}
		for _, row := range rows {
			m := "line"
			if row.Format == calc.FormatAmount && sp.ChartType != "lines" {
				m = "bar"
			}
			rowsPer[m]++
		}
		if rowsPer["bar"] <= 1 && rowsPer["line"] <= 1 {
			ci := map[string]int{}
			for i, co := range cos {
				ci[co] = i
			}
			for i := range all {
				all[i].Color = colorOf(ci[all[i].Company])
			}
		}
	}
	if len(all) > maxCalcSeries {
		addWarning(r, fmt.Sprintf("그림에는 계열 %d개 가운데 앞의 %d개만 그렸습니다. 나머지는 표에서 확인해 주세요", len(all), maxCalcSeries))
		all = all[:maxCalcSeries]
	}
	sp.Series = all
	return sp
}

// isPeriodLabel 은 칸 이름이 그림의 x 축에 둘 기간인지 본다. 값 하나짜리 칸("")과
// 기간을 묶은 칸("2021~2025", "2021~2025 합계", "2021~2025 평균")은 기간이 아니다.
func isPeriodLabel(l string) bool {
	return l != "" && !strings.Contains(l, "~")
}

func hasPeriod(cells []calc.Cell, at map[string]int) bool {
	for _, c := range cells {
		if _, ok := at[c.Label]; ok {
			return true
		}
	}
	return false
}

// addWarning 은 같은 알림이 이미 없을 때만 더한다. 같은 결과로 그림 자료를 여러 번 만들어도 한 번만 남는다.
func addWarning(r *calc.Result, msg string) {
	for _, w := range r.Warnings {
		if w == msg {
			return
		}
	}
	r.Warnings = append(r.Warnings, msg)
}

// CalcBlock 은 보고서의 계산 칸이다. 숫자는 stella 가 telescope 의 값으로 계산한 것이고, 근거는 쓴 값 목록으로 보인다.
type CalcBlock struct {
	No                       int
	Title, Subtitle, Caption string
	SVG                      template.HTML
	Legend                   []Legend
	Head                     []string // 표의 머리줄(기간)
	Rows                     [][]string
	Exprs                    []string // "영업이익률 = op / rev * 100"
	Inputs                   []CalcInput
	Open                     bool // 쓴 값 목록을 펼쳐 둔다
	Warnings                 []string
	ShowTable                bool
	From                     string // 쓴 값의 종류("telescope 값", "telescope 값과 직접 넣은 값")
}

// CalcInput 은 계산에 쓴 값 하나의 줄이다.
type CalcInput struct {
	Var, Where, Value, Source, Badge string
}

func (w *writer) calc(ctx context.Context, b blockIn) (*CalcBlock, *calc.Result, error) {
	if len(b.Spec) == 0 || string(b.Spec) == "null" {
		return nil, nil, errors.New("spec 에 계산 규격을 넣어 주세요(calculate 도구와 같은 모양입니다)")
	}
	view := strings.TrimSpace(b.View)
	switch view {
	case "":
		view = "both"
	case "chart", "table", "both":
	default:
		return nil, nil, errors.New("view 는 chart, table, both 가운데 하나여야 합니다")
	}
	sp, err := calc.Parse(calcArgs(b.Spec))
	if err != nil {
		return nil, nil, err
	}
	r, err := calc.Run(ctx, w.c, sp, calc.Options{Internal: w.o.CalcInternal})
	if err != nil {
		return nil, nil, err
	}
	cb := &CalcBlock{Title: r.Title, Caption: strings.TrimSpace(b.Caption), ShowTable: view != "chart"}
	if t := strings.TrimSpace(b.Title); t != "" {
		cb.Title = t
	}
	if view != "table" {
		cs := CalcSpec(r)
		if cs != nil {
			if svg := Draw(cs); svg != "" {
				cb.SVG = template.HTML(svg) // 글자는 Draw 가 모두 이스케이프했다
				cb.Subtitle = cs.Subtitle
				for i, s := range cs.Series {
					cb.Legend = append(cb.Legend, Legend{Name: seriesName(s, cs.UnitLabel), Color: SeriesColor(cs, i)})
				}
				if cs.Title != "" && cs.Title != cb.Title {
					cb.Subtitle = cs.Title + " · " + cb.Subtitle
				}
			}
		}
		if cb.SVG == "" {
			if view == "chart" {
				if cs != nil && len(cs.Series) == 0 {
					return nil, nil, errors.New("기간별 값이 없어 그림을 그릴 수 없습니다(합계·평균·연평균 성장률이나 값 하나짜리 계산입니다). view 를 table 로 바꿔 주세요")
				}
				if cs == nil {
					return nil, nil, errors.New("spec 의 chart.type 이 none 이라 그림을 그리지 않습니다. view 를 table 이나 both 로 바꿔 주세요")
				}
				return nil, nil, errors.New("그릴 값이 없습니다. view 를 table 로 바꾸거나 식과 기간을 확인해 주세요")
			}
		}
	}
	if cb.Subtitle == "" {
		cb.Subtitle = "stella 계산"
		if cos := r.Companies(); len(cos) > 0 {
			cb.Subtitle += " · " + strings.Join(cos, ", ")
		}
	}
	// 표: 줄(회사별) × 기간. 칸 하나뿐인 계산(모두 값 하나)은 기간 대신 "값"으로 적는다.
	cb.Head = []string{""}
	for _, l := range r.Labels {
		if l == "" {
			l = "값"
		}
		cb.Head = append(cb.Head, l)
	}
	for _, row := range r.Rows {
		cb.Exprs = append(cb.Exprs, row.Name+" = "+row.Expr)
		var order []string
		by := map[string]map[string]string{}
		for _, c := range row.Cells {
			if by[c.Company] == nil {
				by[c.Company] = map[string]string{}
				order = append(order, c.Company)
			}
			by[c.Company][c.Label] = c.Display
		}
		for _, co := range order {
			name := row.Name
			if co != "" {
				name = co + " " + row.Name
			}
			line := []string{name}
			for _, l := range r.Labels {
				d, ok := by[co][l]
				if !ok {
					d = "-"
				}
				line = append(line, d)
			}
			cb.Rows = append(cb.Rows, line)
		}
	}
	for _, in := range r.Inputs {
		ci := CalcInput{Var: in.Var, Value: in.Display, Source: in.Source}
		var where []string
		if in.Company != "" {
			where = append(where, in.Company)
		}
		if in.Label != "" {
			where = append(where, in.Label)
		}
		ci.Where = strings.Join(where, " ")
		switch in.Kind {
		case calc.KindNumber:
			ci.Badge = "직접 넣은 값"
		case calc.KindInternal:
			ci.Badge = "사내 자료"
		case calc.KindCell:
			if in.Cite != "" {
				ci.Source += " · " + in.Cite
			}
		case calc.KindDocCell:
			if in.TableID != "" {
				ci.Source += " · 표 " + in.TableID
			}
		case calc.KindMetric:
			if in.TableID != "" {
				ci.Source += " · 표 " + in.TableID
			}
		}
		cb.Inputs = append(cb.Inputs, ci)
	}
	kinds := map[string]bool{}
	for _, in := range r.Inputs {
		kinds[in.Kind] = true
	}
	cb.From = calcFrom(kinds)
	cb.Open = len(cb.Inputs) <= maxCalcInputs
	cb.Warnings = r.Warnings
	return cb, r, nil
}

// calcFrom 은 계산에 쓴 값의 종류를 보고서에 적을 말로 바꾼다. telescope 에서 받은 값(주요 지표, 공시 표 칸)만 썼을 때만
// "telescope 값"이라고만 적고, 직접 넣은 값이나 사내 자료 값이 섞였으면 그것도 함께 적는다.
func calcFrom(kinds map[string]bool) string {
	var parts []string
	if kinds[calc.KindMetric] || kinds[calc.KindCell] || kinds[calc.KindDocCell] {
		parts = append(parts, "telescope 값")
	}
	if kinds[calc.KindNumber] {
		parts = append(parts, "직접 넣은 값")
	}
	if kinds[calc.KindInternal] {
		parts = append(parts, "사내 자료 값")
	}
	switch len(parts) {
	case 0:
		return "적힌 값"
	case 1:
		return parts[0]
	}
	// 모두 "값"으로 끝나므로 마지막 둘은 "과"로 잇는다.
	return strings.Join(parts[:len(parts)-1], ", ") + "과 " + parts[len(parts)-1]
}

// calcArgs 는 calc 블록의 spec 이 문자열로 온 경우(JSON 을 글로 감싼 것)도 받는다.
func calcArgs(raw json.RawMessage) json.RawMessage {
	var s string
	if json.Unmarshal(raw, &s) == nil && strings.HasPrefix(strings.TrimSpace(s), "{") {
		return json.RawMessage(s)
	}
	return raw
}
