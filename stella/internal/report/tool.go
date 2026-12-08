package report

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"html/template"
	"math"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
	"time"

	"stella/internal/api"
	"stella/internal/tool"
)

// Options 는 보고서를 어디에 두고 어떻게 여는지 정한다.
type Options struct {
	Dir  string                  // 보고서를 두는 폴더
	Page func() string           // 지금 작업 중인 페이지의 이름. 없으면 빈 글자
	Open func(path string) error // 만든 파일을 사용자에게 띄운다. nil 이면 띄우지 않는다
	Now  func() time.Time
}

const (
	maxSections = 12
	maxBlocks   = 40
	defRows     = 40
	maxRows     = 120
)

var kinds = map[string]string{
	"kpis": "요약 지표", "perf_combo": "매출·영업이익과 영업이익률", "margin_lines": "영업이익률·순이익률",
	"growth_rev_op": "매출·영업이익 성장률", "stab_ratios": "부채비율·유동비율", "bs_le": "부채와 자본",
	"cf_act": "현금흐름과 FCF", "capex_combo": "CapEx와 감가상각비", "peer_opm": "3사 영업이익률 순위",
}

// Tools 는 보고서 도구를 돌려준다.
func Tools(c *api.Client, o Options) []tool.Tool {
	if o.Now == nil {
		o.Now = time.Now
	}
	w := &writer{c: c, o: o}
	names := make([]string, 0, len(kinds))
	for k, v := range kinds {
		names = append(names, k+"("+v+")")
	}
	sort.Strings(names)
	return []tool.Tool{{
		Name: "write_report",
		Description: "보고서를 파일 하나로 만들어 사용자의 브라우저에 띄웁니다. 사용자가 \"보고서로 만들어 줘\", \"문서로 뽑아 줘\"라고 했을 때만 씁니다. 페이지에는 아무것도 올리지 않습니다. " +
			"글은 직접 적고, 그림과 표는 종류와 번호만 고릅니다. 그림과 표의 숫자는 이 도구가 telescope에서 받아 채우므로 직접 적지 않습니다. " +
			"sections 의 blocks 에 본문을 차례로 넣습니다. 블록의 type 은 넷입니다. " +
			"text: 문단입니다. 빈 줄로 문단을 나누고 \"- \"로 시작하는 줄은 목록이 됩니다. 표, #, ** 같은 기호는 쓰지 않습니다. " +
			"note: 확인하지 못한 것이나 주의할 점을 상자로 보입니다. " +
			"chart: 재무 그림입니다. kind 는 " + strings.Join(names, ", ") + " 가운데 하나입니다. company 는 SKT, KT, LGU+ 만 되고(peer_opm 은 비웁니다), period 는 y(연간, 최근 5년) 또는 q(분기, 최근 8분기)입니다. 분기 그림은 perf_combo, margin_lines, growth_rev_op 만 됩니다. " +
			"table: 표입니다. tableId 에 get_filing_table 이나 get_document_table 로 읽어 본 표 번호를 넣습니다. 긴 표는 rows 에 보일 행의 순서 번호(0부터)를 넣어 줄입니다. " +
			"그림과 표에는 caption 으로 읽는 법이나 눈여겨볼 점을 한두 문장 붙입니다. 이 목록에 없는 그림(가입자 추이 등)은 표로 넣습니다. " +
			"글에 적는 숫자는 앞서 도구로 받은 값만 쓰고, 어느 문서 몇 쪽, 어느 표에서 왔는지 함께 적습니다. " +
			"사내 자료의 내용이 한 줄이라도 들어가면 usesInternal 을 true 로 넣습니다. 보고서는 사용자 컴퓨터에만 저장됩니다. " +
			"그림이나 표 하나라도 받아 오지 못하면 파일을 만들지 않고 무엇이 문제인지 알려 주니, 고쳐서 다시 부릅니다.",
		Schema: tool.Object(map[string]any{
			"title":        tool.Prop("string", "보고서 제목입니다. 결론이 드러나게 짧게 적습니다."),
			"lead":         tool.Prop("string", "맨 위에 두는 결론입니다. 두세 문장으로 적습니다."),
			"usesInternal": tool.Prop("boolean", "사내 자료의 내용이 들어가면 true 입니다. 보고서 첫머리에 표시됩니다."),
			"sections": map[string]any{
				"type": "array", "description": "본문의 장입니다. 차례대로 번호가 붙습니다.",
				"items": map[string]any{"type": "object", "required": []string{"title", "blocks"}, "properties": map[string]any{
					"title": tool.Prop("string", "장 제목입니다."),
					"blocks": map[string]any{"type": "array", "description": "장의 본문입니다. 글, 그림, 표를 차례로 넣습니다.",
						"items": map[string]any{"type": "object", "required": []string{"type"}, "properties": map[string]any{
							"type":    map[string]any{"type": "string", "enum": []string{"text", "note", "chart", "table"}, "description": "블록의 종류입니다."},
							"text":    tool.Prop("string", "text, note 의 글입니다."),
							"kind":    tool.Prop("string", "chart 의 그림 종류입니다."),
							"company": tool.Prop("string", "chart 의 회사입니다. SKT, KT, LGU+ 가운데 하나입니다."),
							"period":  map[string]any{"type": "string", "enum": []string{"y", "q"}, "description": "chart 의 기간 단위입니다. 기본은 y(연간)입니다."},
							"basis":   map[string]any{"type": "string", "enum": []string{"consolidated", "separate"}, "description": "chart 의 재무제표 기준입니다. 기본은 consolidated(연결)입니다."},
							"unit":    map[string]any{"type": "string", "enum": []string{"eok", "bil", "tril"}, "description": "chart 의 금액 단위입니다. eok(억원), bil(십억원), tril(조원). 기본은 eok 입니다."},
							"tableId": tool.Prop("string", "table 의 표 번호입니다."),
							"title":   tool.Prop("string", "table 의 제목입니다. 비우면 원래 표의 제목을 씁니다. 원문 표는 제목이 없거나 어색할 때가 많으니 무슨 표인지 알 수 있게 적습니다."),
							"rows":    map[string]any{"type": "array", "items": map[string]any{"type": "integer"}, "description": "table 에서 보일 행의 순서 번호입니다(0부터). 비우면 앞에서부터 보입니다."},
							"caption": tool.Prop("string", "chart, table 아래에 붙는 설명입니다."),
						}}},
				}},
			},
		}, "title", "sections"),
		Run: w.run,
	}}
}

type writer struct {
	c *api.Client
	o Options
}

type blockIn struct {
	Type    string `json:"type"`
	Text    string `json:"text"`
	Kind    string `json:"kind"`
	Company string `json:"company"`
	Period  string `json:"period"`
	Basis   string `json:"basis"`
	Unit    string `json:"unit"`
	TableID string `json:"tableId"`
	Title   string `json:"title"`
	Rows    []int  `json:"rows"`
	Caption string `json:"caption"`
}

func (w *writer) run(ctx context.Context, args json.RawMessage) (any, error) {
	var in struct {
		Title        string `json:"title"`
		Lead         string `json:"lead"`
		UsesInternal bool   `json:"usesInternal"`
		Sections     []struct {
			Title  string    `json:"title"`
			Blocks []blockIn `json:"blocks"`
		} `json:"sections"`
	}
	if len(args) == 0 {
		args = json.RawMessage(`{}`)
	}
	if err := json.Unmarshal(args, &in); err != nil {
		return nil, errors.New("입력을 읽지 못했습니다. title 과 sections 를 정해진 모양으로 넣어 주세요")
	}
	in.Title = strings.TrimSpace(in.Title)
	if in.Title == "" {
		return nil, errors.New("title 을 넣어 주세요")
	}
	if len(in.Sections) == 0 {
		return nil, errors.New("sections 에 본문을 한 장 이상 넣어 주세요")
	}
	if len(in.Sections) > maxSections {
		return nil, fmt.Errorf("장은 %d개까지 넣을 수 있습니다", maxSections)
	}
	if w.o.Dir == "" {
		return nil, errors.New("보고서를 둘 폴더를 찾지 못했습니다")
	}
	doc := &Doc{Title: in.Title, Lead: strings.TrimSpace(in.Lead), Internal: in.UsesInternal, Made: w.o.Now().Format("2006-01-02")}
	if w.o.Page != nil {
		doc.Page = w.o.Page()
	}
	var problems []string
	charts, tables, total := 0, 0, 0
	for si, s := range in.Sections {
		sec := Section{Title: strings.TrimSpace(s.Title)}
		for bi, b := range s.Blocks {
			if total++; total > maxBlocks {
				return nil, fmt.Errorf("블록은 모두 %d개까지 넣을 수 있습니다", maxBlocks)
			}
			at := fmt.Sprintf("%d장 %d번째 블록", si+1, bi+1)
			switch b.Type {
			case "text", "note":
				if p := paras(b.Text); len(p) > 0 {
					sec.Blocks = append(sec.Blocks, Block{Paras: p, Note: b.Type == "note"})
				}
			case "chart":
				f, err := w.figure(ctx, b)
				if err != nil {
					problems = append(problems, at+"(그림 "+b.Kind+"): "+err.Error())
					continue
				}
				charts++
				sec.Blocks = append(sec.Blocks, Block{Figure: f})
			case "table":
				t, err := w.table(ctx, b)
				if err != nil {
					problems = append(problems, at+"(표 "+b.TableID+"): "+err.Error())
					continue
				}
				tables++
				sec.Blocks = append(sec.Blocks, Block{Table: t})
			default:
				problems = append(problems, at+": type 은 text, note, chart, table 가운데 하나여야 합니다")
			}
		}
		doc.Sections = append(doc.Sections, sec)
	}
	if len(problems) > 0 {
		return nil, errors.New("보고서를 만들지 않았습니다. 아래를 고쳐 다시 불러 주세요.\n- " + strings.Join(problems, "\n- "))
	}
	body, err := HTML(doc)
	if err != nil {
		return nil, errors.New("보고서를 만들지 못했습니다")
	}
	path, err := save(w.o.Dir, doc.Made+" "+doc.Title, body)
	if err != nil {
		return nil, fmt.Errorf("보고서를 저장하지 못했습니다(%s)", w.o.Dir)
	}
	out := map[string]any{"path": path, "charts": charts, "tables": tables}
	opened := false
	if w.o.Open != nil {
		opened = w.o.Open(path) == nil
	}
	out["opened"] = opened
	if opened {
		out["note"] = "보고서를 저장하고 브라우저에 띄웠습니다. 사용자에게 저장한 위치와 무엇을 담았는지 짧게 알려 주세요."
	} else {
		out["note"] = "보고서를 저장했지만 자동으로 띄우지는 못했습니다. 사용자에게 저장한 위치를 알려 주고 그 파일을 열어 달라고 해 주세요."
	}
	return out, nil
}

var unsafeName = regexp.MustCompile(`[\\/:*?"<>|\x00-\x1f]+`)

// save 는 같은 이름이 있으면 번호를 붙여 덮어쓰지 않는다.
func save(dir, name string, body []byte) (string, error) {
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return "", err
	}
	name = strings.Join(strings.Fields(unsafeName.ReplaceAllString(name, " ")), " ")
	if r := []rune(name); len(r) > 80 {
		name = strings.TrimSpace(string(r[:80]))
	}
	for i := 1; i < 1000; i++ {
		p := filepath.Join(dir, name+".html")
		if i > 1 {
			p = filepath.Join(dir, fmt.Sprintf("%s (%d).html", name, i))
		}
		f, err := os.OpenFile(p, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o644)
		if errors.Is(err, os.ErrExist) {
			continue
		}
		if err != nil {
			return "", err
		}
		_, werr := f.Write(body)
		if cerr := f.Close(); werr == nil {
			werr = cerr
		}
		return p, werr
	}
	return "", errors.New("같은 이름의 파일이 너무 많습니다")
}

func explain(err error) error {
	var e *api.Error
	if errors.As(err, &e) {
		switch e.Code {
		case "C001":
			return errors.New("telescope가 이 요청을 받지 않았습니다. 종류, 회사, 기간을 확인해 주세요")
		case "C002":
			return errors.New("telescope에서 찾지 못했습니다. 번호를 확인해 주세요")
		}
	}
	if errors.Is(err, api.ErrNotLoggedIn) {
		return errors.New("로그인이 필요합니다. 사용자에게 stella login 을 실행해 달라고 알려 주세요")
	}
	return errors.New("telescope에서 받아 오지 못했습니다. 잠시 뒤 다시 해 주세요")
}

var annualOnly = map[string]bool{"kpis": true, "stab_ratios": true, "bs_le": true, "cf_act": true, "capex_combo": true, "peer_opm": true}

func (w *writer) figure(ctx context.Context, b blockIn) (*Figure, error) {
	kind := strings.TrimSpace(b.Kind)
	if _, ok := kinds[kind]; !ok {
		return nil, errors.New("없는 그림 종류입니다. 도구 설명의 kind 목록에서 골라 주세요")
	}
	req := map[string]any{"kind": kind}
	company := strings.TrimSpace(b.Company)
	if kind != "peer_opm" {
		switch strings.ToUpper(company) {
		case "SKT", "KT", "LGU+":
			req["company"] = strings.ToUpper(company)
		default:
			return nil, errors.New("그림은 SKT, KT, LGU+ 만 그릴 수 있습니다. 다른 회사는 표로 넣어 주세요")
		}
	}
	// 연간으로만 계산되는 그림은 telescope 화면과 같이 연간으로 받는다.
	if b.Period == "q" && !annualOnly[kind] {
		req["period"] = "q"
	}
	if b.Basis == "separate" {
		req["basis"] = "separate"
	}
	if b.Unit == "bil" || b.Unit == "tril" {
		req["unit"] = b.Unit
	}
	var sp Spec
	if err := w.c.Do(ctx, http.MethodPost, "/api/v1/dashboard/charts", nil, req, &sp); err != nil {
		return nil, explain(err)
	}
	f := &Figure{Title: sp.Title, Subtitle: sp.Subtitle, Caption: strings.TrimSpace(b.Caption)}
	if f.Title == "" {
		f.Title = kinds[kind]
	}
	if sp.ChartType == "kpis" {
		f.Cards = Cards(&sp)
		if len(f.Cards) == 0 {
			return nil, errors.New("이 조건으로는 값이 없습니다")
		}
	} else {
		s := Draw(&sp)
		if s == "" {
			return nil, errors.New("이 조건으로는 그릴 값이 없습니다")
		}
		f.SVG = template.HTML(s) // 글자는 Draw 가 모두 이스케이프했다
		if sp.ChartType != "hbars" {
			for i, sr := range sp.Series {
				f.Legend = append(f.Legend, Legend{Name: seriesName(sr, sp.UnitLabel), Color: colorOf(i)})
			}
		}
	}
	// 값 표. 그림의 숫자를 그대로 적는다.
	f.Head = append([]string{""}, sp.Labels...)
	latest, incomplete := "", false
	ids := map[string]bool{}
	for _, sr := range sp.Series {
		name := seriesName(sr, sp.UnitLabel)
		if sp.ChartType == "hbars" && sr.Company != "" {
			name = sr.Company + " " + name
		}
		row := []string{name}
		for i := range sp.Labels {
			cell := "-"
			if i < len(sr.Points) {
				p := sr.Points[i]
				if p.Value != nil && !math.IsNaN(*p.Value) {
					cell = num(*p.Value, sr.Format)
				}
				if p.Published > latest {
					latest = p.Published
				}
				if p.Complete != nil && !*p.Complete {
					incomplete = true
				}
				for _, c := range p.Cites {
					if id, _, ok := strings.Cut(strings.Trim(c, "[]"), "#"); ok && id != "" {
						ids[id] = true
					}
				}
			}
			row = append(row, cell)
		}
		f.Rows = append(f.Rows, row)
	}
	src := "자료: telescope 재무 자료(공시 기준)"
	if len(ids) > 0 {
		src += fmt.Sprintf(" · 근거 공시 표 %d개", len(ids))
	}
	if latest != "" {
		src += " · 가장 늦은 공시 접수일 " + latest
	}
	if sp.Missing > 0 {
		src += fmt.Sprintf(" · 값이 없는 칸 %d개", sp.Missing)
	}
	if incomplete {
		src += " · 일부 값은 주석에서 가져와 근거 표가 다 붙지 않았습니다"
	}
	f.Source = src
	return f, nil
}

func seriesName(s Series, unit string) string {
	if s.Format == "amount" && unit != "" {
		return s.Name + "(" + unit + ")"
	}
	if s.Format == "percent" {
		return s.Name + "(%)"
	}
	return s.Name
}

func (w *writer) table(ctx context.Context, b blockIn) (*Table, error) {
	id := strings.TrimSpace(b.TableID)
	if id == "" {
		return nil, errors.New("tableId 를 넣어 주세요")
	}
	t := &Table{Caption: strings.TrimSpace(b.Caption)}
	var all []Row
	if strings.Contains(id, "#") {
		// 원문 표. 글자 그대로의 표다.
		var raw struct {
			Title  string     `json:"title"`
			Unit   string     `json:"unit"`
			Origin string     `json:"origin"`
			Rows   [][]string `json:"rows"`
		}
		if err := w.c.Do(ctx, http.MethodGet, "/api/v1/filings/document-tables/"+url.PathEscape(id), nil, nil, &raw); err != nil {
			return nil, explain(err)
		}
		if len(raw.Rows) == 0 {
			return nil, errors.New("표에 내용이 없습니다")
		}
		t.Title = raw.Title
		t.Head = raw.Rows[0]
		for _, r := range raw.Rows[1:] {
			if len(r) == 0 {
				continue
			}
			all = append(all, Row{Label: r[0], Cells: r[1:]})
		}
		t.Source = "자료: telescope 문서 원문의 표 " + id
		if raw.Unit != "" {
			t.Source += " · 단위 " + raw.Unit
		}
		if raw.Origin == "vlm" {
			t.Source += " · 그림을 모델이 읽은 표라 원문과 맞춰 볼 필요가 있습니다"
		}
	} else {
		var raw struct {
			Company   string   `json:"company"`
			Title     string   `json:"title"`
			Basis     string   `json:"basis"`
			Period    string   `json:"period"`
			Unit      string   `json:"unit"`
			RceptDate string   `json:"rceptDate"`
			Cols      []string `json:"cols"`
			Rows      []struct {
				Label  string     `json:"label"`
				Depth  *int       `json:"depth"`
				Values []*float64 `json:"values"`
			} `json:"rows"`
		}
		if err := w.c.Do(ctx, http.MethodGet, "/api/v1/filings/tables/"+url.PathEscape(id), nil, nil, &raw); err != nil {
			return nil, explain(err)
		}
		if len(raw.Rows) == 0 {
			return nil, errors.New("표에 내용이 없습니다")
		}
		t.Title = strings.TrimSpace(raw.Company + " " + raw.Title)
		t.Head = append([]string{""}, raw.Cols...)
		for _, r := range raw.Rows {
			row := Row{Label: r.Label}
			if r.Depth != nil {
				row.Depth = *r.Depth
			}
			for _, v := range r.Values {
				row.Cells = append(row.Cells, cell(v))
			}
			all = append(all, row)
		}
		parts := []string{"자료: telescope 공시 표 " + id}
		for _, p := range []string{raw.Basis, raw.Period} {
			if p != "" {
				parts = append(parts, p)
			}
		}
		if raw.Unit != "" {
			parts = append(parts, "단위 "+raw.Unit)
		}
		if raw.RceptDate != "" {
			parts = append(parts, "접수일 "+raw.RceptDate)
		}
		t.Source = strings.Join(parts, " · ")
	}
	if v := strings.TrimSpace(b.Title); v != "" {
		t.Title = v
	}
	if t.Title == "" {
		t.Title = "표"
	}
	if len(b.Rows) > 0 {
		for _, i := range b.Rows {
			if i < 0 || i >= len(all) {
				return nil, fmt.Errorf("rows 의 %d 는 없는 행입니다. 이 표는 0부터 %d까지 있습니다", i, len(all)-1)
			}
			t.Rows = append(t.Rows, all[i])
		}
		if len(t.Rows) > maxRows {
			return nil, fmt.Errorf("표 하나에는 %d행까지 넣을 수 있습니다", maxRows)
		}
		if len(t.Rows) < len(all) {
			t.Note = fmt.Sprintf("전체 %d행 가운데 %d행만 실었습니다.", len(all), len(t.Rows))
		}
		return t, nil
	}
	t.Rows = all
	if len(all) > defRows {
		t.Rows = all[:defRows]
		t.Note = fmt.Sprintf("전체 %d행 가운데 앞의 %d행만 실었습니다.", len(all), defRows)
	}
	return t, nil
}

// cell 은 공시 표의 칸 하나를 글자로 바꾼다. 값이 없는 칸은 비우고, 숫자는 천 단위 쉼표를 붙인다.
func cell(v *float64) string {
	if v == nil {
		return ""
	}
	if *v == math.Trunc(*v) {
		return commas(*v, 0)
	}
	return commas(*v, 2)
}
