package report

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"html"
	"html/template"
	"math"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"time"

	"stella/internal/analyst"
	"stella/internal/api"
	"stella/internal/tool"
)

// Options 는 보고서를 어디에 두고 어떻게 여는지 정한다.
type Options struct {
	Dir  string                                   // 보고서를 두는 폴더
	Page func(ctx context.Context) (*Page, error) // 지금 작업 중인 페이지. 없으면 nil 을 돌려준다
	Open func(path string) error                  // 만든 파일을 사용자에게 띄운다. nil 이면 띄우지 않는다
	Now  func() time.Time
	// CalcInternal 은 계산 칸의 사내 자료 값을 읽는다. 사내 자료 폴더 안 파일 path 의 line 번째 줄(1부터)을 돌려준다.
	// 폴더가 정해지지 않았으면 nil 이고, 그때 사내 자료 값을 쓰는 계산 칸은 만들지 않는다.
	CalcInternal func(path string, line int) (string, error)
}

// Page 는 보고서의 바탕이 된 페이지다. Local 이면 내 컴퓨터 페이지다.
type Page struct {
	Name  string
	Local bool
	Cards []Source
}

// Source 는 페이지의 카드 하나다. 표, 문서, 그림, 메모, 사내 자료(내 컴퓨터 페이지) 가운데 하나다.
// 사내 자료 카드는 Path 에 파일 경로와 줄 범위를 담는다.
type Source struct {
	Kind, TableID, DocID, Panel, Text, Path string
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
	"yoy_heat": "주요 지표 전년 대비 증감",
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
			"글은 직접 적고, 그림과 표와 원문 인용은 종류와 번호만 고릅니다. 그 안의 숫자와 글은 이 도구가 telescope에서 받아 채우므로 직접 적지 않습니다. " +
			"sections 의 blocks 에 본문을 차례로 넣습니다. 블록의 type 은 일곱입니다. " +
			"text: 문단입니다. 빈 줄로 문단을 나누고 \"- \"로 시작하는 줄은 목록이 됩니다. 표나 # 같은 기호는 쓰지 않습니다. 주장을 받치는 수치(금액, 비율, 증감을 단위와 함께)와 문단의 주장이 되는 문구는 **낱말** 로 감싸면 굵게 나옵니다. 연도나 쪽 번호 같은 숫자는 굵게 하지 않고, 문장 전체를 굵게 하지 않습니다. 가장 중요한 결론 구절은 ==구절== 로 감싸면 칠해집니다(문단에 하나 정도만). " +
			"note: 확인하지 못한 것이나 주의할 점을 상자로 보입니다. " +
			"chart: 재무 그림입니다. kind 는 " + strings.Join(names, ", ") + " 가운데 하나입니다. company 는 SKT, KT, LGU+ 만 되고(peer_opm 은 비웁니다), period 는 y(연간, 최근 5년) 또는 q(분기, 최근 8분기)입니다. 분기 그림은 perf_combo, margin_lines, growth_rev_op 만 됩니다. " +
			"table: 표입니다. tableId 에 get_filing_table 이나 get_document_table 로 읽어 본 표 번호를 넣습니다. 긴 표는 rows 에 보일 행의 순서 번호(0부터)를, 넓은 표는 cols 에 보일 값 열의 순서 번호(0부터)를 넣어 줄입니다. " +
			"주장의 근거가 되는 계정은 marks 에 {row, col} 로 넣으면 그 행과 칸이 칠해집니다(col 을 비우면 행만). row 와 col 은 원래 표의 순서 번호입니다. 공시 표의 금액은 억원으로 바꿔 보이며 unit 으로 bil(십억원), tril(조원), raw(원문 단위 그대로)를 고를 수 있습니다. " +
			"quote: 문서 원문의 대목입니다. documentId 와 unitId 에 get_document_unit 이나 search_documents 로 읽어 본 값을 넣고, highlights 에 근거가 되는 구절을 원문 글자 그대로 넣으면 그 주변 글과 함께 구절이 칠해집니다. 원문에 없는 구절이면 보고서를 만들지 않습니다. " +
			"analyst: telescope 예측모델(Jupeter)의 애널리스트 의견을 \"참고\" 상자로 넣습니다. analystViewId 에 get_analyst_view 의 run_id 를 넣거나, company 와 year 로 연간 의견을 고릅니다. 투자의견과 목표가 방향의 확률, 쟁점, 웹 AI 가 풀어 쓴 글, 모델의 한계가 함께 들어갑니다. 근거 번호가 붙지 않고 [[이름]] 으로 가리킬 수 없으며, 글에서는 참고 의견이라고만 적습니다. " +
			"calc: 계산입니다. spec 에 calculate 도구와 같은 규격(vars, rows, chart)을 넣으면, 이 도구가 보고서를 만들 때 telescope 에서 값을 다시 읽어 계산하고 그림과 표(줄 × 회사·기간), 식, \"계산에 쓴 값\" 목록을 채웁니다. 계산한 숫자는 직접 적지 말고, 글에서는 calculate 가 준 display 를 쓰고 [[이름]] 으로 이 칸을 가리킵니다. view 는 chart, table, both(기본)입니다. 사내 자료 값(internal)이 들어가면 보고서에 사내 자료 포함이 붙습니다. " +
			"chart, table, quote, calc 는 차례대로 \"근거 1, 근거 2\" 번호가 붙습니다. 블록에 id 로 짧은 이름을 붙이고 글에서 [[이름]] 이라고 적으면 그 근거로 가는 고리가 됩니다. 숫자나 사실을 적은 문장에는 그 근거의 고리를 붙입니다. " +
			"그림, 표, 인용에는 caption 으로 읽는 법이나 눈여겨볼 점을 한두 문장 붙입니다. 그림 목록에 없는 내용(가입자 추이 등)은 표로 넣습니다. " +
			"작업 중인 페이지가 있으면 그 페이지의 카드와 메모가 보고서 끝에 \"참고한 페이지\"로 붙고, 보고서에 실은 카드에 표시가 붙습니다. 페이지의 표와 문서를 근거로 삼았으면 같은 번호로 table, quote 를 넣습니다. " +
			"사내 자료의 내용이 한 줄이라도 들어가면 usesInternal 을 true 로 넣습니다. 보고서는 사용자 컴퓨터에만 저장됩니다. " +
			"하나라도 받아 오지 못하거나 맞지 않으면 파일을 만들지 않고 무엇이 문제인지 알려 주니, 고쳐서 다시 부릅니다.",
		Schema: tool.Object(map[string]any{
			"title":        tool.Prop("string", "보고서 제목입니다. 결론이 드러나게 짧게 적습니다."),
			"lead":         tool.Prop("string", "맨 위에 두는 결론입니다. 두세 문장으로 적습니다."),
			"usesInternal": tool.Prop("boolean", "사내 자료의 내용이 들어가면 true 입니다. 보고서 첫머리에 표시됩니다."),
			"sections": map[string]any{
				"type": "array", "description": "본문의 장입니다. 차례대로 번호가 붙습니다.",
				"items": map[string]any{"type": "object", "required": []string{"title", "blocks"}, "properties": map[string]any{
					"title": tool.Prop("string", "장 제목입니다."),
					"blocks": map[string]any{"type": "array", "description": "장의 본문입니다. 글, 그림, 표, 인용을 차례로 넣습니다.",
						"items": map[string]any{"type": "object", "required": []string{"type"}, "properties": map[string]any{
							"type":    map[string]any{"type": "string", "enum": []string{"text", "note", "chart", "table", "quote", "analyst", "calc"}, "description": "블록의 종류입니다."},
							"id":      tool.Prop("string", "chart, table, quote, calc 에 붙이는 짧은 이름입니다. 글에서 [[이름]] 으로 가리킵니다."),
							"text":    tool.Prop("string", "text, note 의 글입니다."),
							"kind":    tool.Prop("string", "chart 의 그림 종류입니다."),
							"company": tool.Prop("string", "chart 의 회사입니다. SKT, KT, LGU+ 가운데 하나입니다."),
							"period":  map[string]any{"type": "string", "enum": []string{"y", "q"}, "description": "chart 의 기간 단위입니다. 기본은 y(연간)입니다."},
							"basis":   map[string]any{"type": "string", "enum": []string{"consolidated", "separate"}, "description": "chart 의 재무제표 기준입니다. 기본은 consolidated(연결)입니다."},
							"unit":    map[string]any{"type": "string", "enum": []string{"eok", "bil", "tril", "raw"}, "description": "chart 와 table 의 금액 단위입니다. eok(억원, 기본), bil(십억원), tril(조원). raw 는 table 에서만 쓰며 원문 단위 그대로입니다."},
							"tableId": tool.Prop("string", "table 의 표 번호입니다."),
							"title":   tool.Prop("string", "table 과 calc 의 제목입니다. table 은 비우면 원래 표의 제목을, calc 는 spec 의 title 을 씁니다. 원문 표는 제목이 없거나 어색할 때가 많으니 무슨 표인지 알 수 있게 적습니다."),
							"rows":    map[string]any{"type": "array", "items": map[string]any{"type": "integer"}, "description": "table 에서 보일 행의 순서 번호입니다(0부터). 비우면 앞에서부터 보입니다."},
							"cols":    map[string]any{"type": "array", "items": map[string]any{"type": "integer"}, "description": "table 에서 보일 값 열의 순서 번호입니다(0부터, 행 이름 열은 빼고 셉니다). 비우면 모두 보입니다."},
							"marks": map[string]any{"type": "array", "description": "table 에서 근거가 되는 행과 칸입니다.",
								"items": map[string]any{"type": "object", "required": []string{"row"}, "properties": map[string]any{
									"row": tool.Prop("integer", "행의 순서 번호입니다(0부터)."),
									"col": tool.Prop("integer", "값 열의 순서 번호입니다(0부터). 비우면 행 전체만 칠합니다."),
								}}},
							"documentId":    tool.Prop("integer", "quote 의 문서 번호입니다."),
							"unitId":        tool.Prop("string", "quote 의 단위 번호입니다(예: p11, s20)."),
							"highlights":    map[string]any{"type": "array", "items": map[string]any{"type": "string"}, "description": "quote 에서 칠할 구절입니다. 원문 글자 그대로 넣습니다."},
							"spec":          map[string]any{"type": "object", "description": "calc 의 계산 규격입니다. calculate 도구의 입력과 같습니다."},
							"view":          map[string]any{"type": "string", "enum": []string{"chart", "table", "both"}, "description": "calc 에서 보일 것입니다. 기본은 both(그림과 표)입니다."},
							"caption":       tool.Prop("string", "chart, table, quote, analyst, calc 아래에 붙는 설명입니다."),
							"analystViewId": tool.Prop("integer", "analyst 에서 읽을 애널리스트 의견 실행 번호입니다(get_analyst_view 의 run_id). 비우면 company 와 year 로 연간 의견을 읽습니다."),
							"year":          tool.Prop("integer", "analyst 에서 연간 의견을 읽을 연도입니다(get_analyst_insight 와 같음)."),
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
	ID      string `json:"id"`
	Text    string `json:"text"`
	Kind    string `json:"kind"`
	Company string `json:"company"`
	Period  string `json:"period"`
	Basis   string `json:"basis"`
	Unit    string `json:"unit"`
	TableID string `json:"tableId"`
	Title   string `json:"title"`
	Rows    []int  `json:"rows"`
	Cols    []int  `json:"cols"`
	Marks   []struct {
		Row int  `json:"row"`
		Col *int `json:"col"`
	} `json:"marks"`
	DocumentID docNo    `json:"documentId"`
	UnitID     string   `json:"unitId"`
	Highlights []string `json:"highlights"`
	Caption    string   `json:"caption"`
	AnalystID  int64    `json:"analystViewId"`
	Year       int      `json:"year"`
	// calc
	Spec json.RawMessage `json:"spec"`
	View string          `json:"view"`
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
	doc := &Doc{Title: in.Title, Internal: in.UsesInternal, Made: w.o.Now().Format("2006-01-02")}
	var page *Page
	if w.o.Page != nil {
		// 페이지를 읽지 못해도 보고서는 만든다. 참고한 페이지 목록만 빠진다.
		if p, err := w.o.Page(ctx); err == nil && p != nil {
			page, doc.Page = p, p.Name
			doc.PageWhere = "telescope 페이지"
			if p.Local {
				// 내 컴퓨터 페이지의 메모와 사내 자료 카드는 사내 자료일 수 있어 끝에 싣는 순간 사내 자료가 들어간다.
				doc.PageWhere, doc.Internal = "내 컴퓨터 페이지", true
			}
		}
	}
	onPage := func(tableID, docID string) bool {
		if page == nil {
			return false
		}
		for _, c := range page.Cards {
			if (tableID != "" && c.TableID == tableID) || (docID != "" && c.DocID == docID) {
				return true
			}
		}
		return false
	}
	var problems []string
	// 글은 근거 번호가 다 정해진 뒤에 만든다.
	type pending struct {
		sec, at int
		where   string
		text    string
		note    bool
	}
	var texts []pending
	refs := map[string]int{}
	usedTables, usedDocs := map[string]string{}, map[string]string{} // 번호 → 보고서에 실린 제목
	charts, tables, quotes, calcs, total, no := 0, 0, 0, 0, 0, 0
	var calcWarnings []string
	calcKinds := map[string]bool{} // 계산 칸들이 쓴 값의 종류(metric, cell, number, internal)
	name := func(b blockIn, at string) {
		if id := strings.TrimSpace(b.ID); id != "" {
			if _, dup := refs[id]; dup {
				problems = append(problems, at+": id \""+id+"\" 가 두 번 쓰였습니다")
			}
			refs[id] = no
		}
	}
	for si, s := range in.Sections {
		sec := Section{Title: strings.TrimSpace(s.Title)}
		for bi, b := range s.Blocks {
			if total++; total > maxBlocks {
				return nil, fmt.Errorf("블록은 모두 %d개까지 넣을 수 있습니다", maxBlocks)
			}
			at := fmt.Sprintf("%d장 %d번째 블록", si+1, bi+1)
			switch b.Type {
			case "text", "note":
				if strings.TrimSpace(b.Text) != "" {
					texts = append(texts, pending{si, len(sec.Blocks), at, b.Text, b.Type == "note"})
					sec.Blocks = append(sec.Blocks, Block{Note: b.Type == "note"})
				}
			case "chart":
				f, err := w.figure(ctx, b)
				if err != nil {
					problems = append(problems, at+"(그림 "+b.Kind+"): "+err.Error())
					continue
				}
				charts++
				no++
				f.No = no
				name(b, at)
				sec.Blocks = append(sec.Blocks, Block{Figure: f})
			case "table":
				t, err := w.table(ctx, b)
				if err != nil {
					problems = append(problems, at+"(표 "+b.TableID+"): "+err.Error())
					continue
				}
				tables++
				no++
				t.No = no
				id := strings.TrimSpace(b.TableID)
				t.OnPage = onPage(id, "")
				usedTables[id] = t.Title
				name(b, at)
				sec.Blocks = append(sec.Blocks, Block{Table: t})
			case "quote":
				q, err := w.quote(ctx, b)
				if err != nil {
					problems = append(problems, at+"(인용 문서 "+b.DocumentID.String()+" "+b.UnitID+"): "+err.Error())
					continue
				}
				quotes++
				no++
				q.No = no
				q.OnPage = onPage("", b.DocumentID.String())
				usedDocs[b.DocumentID.String()] = q.Title
				name(b, at)
				sec.Blocks = append(sec.Blocks, Block{Quote: q})
			case "analyst":
				a, err := w.analyst(ctx, b)
				if err != nil {
					problems = append(problems, at+"(애널리스트 의견): "+err.Error())
					continue
				}
				if strings.TrimSpace(b.ID) != "" {
					problems = append(problems, at+": analyst 는 근거가 아니라 id 를 붙여 [[이름]] 으로 가리킬 수 없습니다. id 를 빼 주세요")
					continue
				}
				sec.Blocks = append(sec.Blocks, Block{Analyst: a})
			case "calc":
				cb, r, err := w.calc(ctx, b)
				if err != nil {
					problems = append(problems, at+"(계산): "+err.Error())
					continue
				}
				calcs++
				no++
				cb.No = no
				doc.Calc = true
				for _, in := range r.Inputs {
					calcKinds[in.Kind] = true
				}
				if r.HasInternal() {
					doc.Internal = true // 사내 자료 값으로 계산한 숫자가 들어갔다
				}
				for _, m := range r.Warnings {
					calcWarnings = append(calcWarnings, at+": "+m)
				}
				name(b, at)
				sec.Blocks = append(sec.Blocks, Block{Calc: cb})
			default:
				problems = append(problems, at+": type 은 text, note, chart, table, quote, analyst, calc 가운데 하나여야 합니다")
			}
		}
		doc.Sections = append(doc.Sections, sec)
	}
	if doc.Calc {
		doc.CalcFrom = calcFrom(calcKinds)
	}
	var missing []string
	doc.Lead = paras(in.Lead, refs, &missing)
	for _, m := range missing {
		problems = append(problems, "lead: [["+m+"]] 라는 id 를 가진 그림, 표, 인용, 계산이 없습니다")
	}
	for _, t := range texts {
		missing = nil
		doc.Sections[t.sec].Blocks[t.at].Paras = paras(t.text, refs, &missing)
		for _, m := range missing {
			problems = append(problems, t.where+": [["+m+"]] 라는 id 를 가진 그림, 표, 인용, 계산이 없습니다")
		}
	}
	if len(problems) > 0 {
		return nil, errors.New("보고서를 만들지 않았습니다. 아래를 고쳐 다시 불러 주세요.\n- " + strings.Join(problems, "\n- "))
	}
	if page != nil {
		// 메모는 모두 싣고, 카드는 보고서에 실린 것만 이름과 함께 싣는다. 나머지는 수만 적는다.
		seen := map[string]bool{}
		rest := map[string]int{}
		for _, c := range page.Cards {
			switch {
			case c.TableID != "" && usedTables[c.TableID] != "":
				if !seen["t"+c.TableID] {
					seen["t"+c.TableID] = true
					doc.Cards = append(doc.Cards, PageCard{Kind: "표", Name: usedTables[c.TableID], Used: true})
				}
			case c.DocID != "" && usedDocs[c.DocID] != "":
				if !seen["d"+c.DocID] {
					seen["d"+c.DocID] = true
					doc.Cards = append(doc.Cards, PageCard{Kind: "문서", Name: usedDocs[c.DocID], Used: true})
				}
			case c.TableID != "":
				rest["표"]++
			case c.DocID != "":
				rest["문서"]++
			case c.Panel != "":
				rest["그림"]++
			case c.Kind == "file" && c.Path != "":
				doc.Cards = append(doc.Cards, PageCard{Kind: "사내 자료", Name: c.Path})
			case c.Kind == "compare":
				rest["비교"]++
			case c.Kind == "calc":
				rest["계산"]++
			case c.Kind == "summary" || c.Kind == "analyst_view":
				rest["웹 AI 카드"]++ // telescope 웹 화면의 AI 가 쓴 글이라 메모로 싣지 않는다
			case strings.TrimSpace(c.Text) != "":
				text := strings.TrimSpace(c.Text)
				if r := []rune(text); len(r) > 600 {
					text = string(r[:600]) + "…"
				}
				doc.Cards = append(doc.Cards, PageCard{Kind: "메모", Text: text})
			}
		}
		var parts []string
		for _, k := range []string{"표", "문서", "그림", "비교", "계산", "웹 AI 카드"} {
			if rest[k] > 0 {
				parts = append(parts, fmt.Sprintf("%s %d장", k, rest[k]))
			}
		}
		if len(parts) > 0 {
			doc.Rest = "이 보고서에 싣지 않은 카드: " + strings.Join(parts, ", ")
		}
	}
	body, err := HTML(doc)
	if err != nil {
		return nil, errors.New("보고서를 만들지 못했습니다")
	}
	path, err := save(w.o.Dir, doc.Made+" "+doc.Title, body)
	if err != nil {
		return nil, fmt.Errorf("보고서를 저장하지 못했습니다(%s)", w.o.Dir)
	}
	out := map[string]any{"path": path, "charts": charts, "tables": tables, "quotes": quotes, "calcs": calcs}
	if len(calcWarnings) > 0 {
		out["calcWarnings"] = calcWarnings // 보고서에도 적혔다. 사용자에게 알릴 만한 것이 있으면 함께 알린다
	}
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
		case "A002", "A003":
			return errors.New("로그인이 만료되었습니다. 사용자에게 stella login 을 실행해 달라고 알려 주세요")
		case "A007", "A008", "A009":
			return errors.New("telescope 계정을 지금 쓸 수 없습니다: " + strings.TrimRight(e.Message, ".") + ". 다시 시도하지 말고 사용자에게 알려 주세요")
		}
	}
	if errors.Is(err, api.ErrNotLoggedIn) {
		return errors.New("로그인이 필요합니다. 사용자에게 stella login 을 실행해 달라고 알려 주세요")
	}
	return errors.New("telescope에서 받아 오지 못했습니다. 잠시 뒤 다시 해 주세요")
}

var annualOnly = map[string]bool{"kpis": true, "stab_ratios": true, "bs_le": true, "cf_act": true, "capex_combo": true, "peer_opm": true, "yoy_heat": true}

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

// money 는 공시 표의 단위 글자를 원 기준 배수로 바꾼다. 모르는 단위면 0 이다.
func money(unit string) float64 {
	switch strings.ReplaceAll(strings.TrimSpace(unit), " ", "") {
	case "원", "KRW":
		return 1
	case "천원":
		return 1e3
	case "백만원":
		return 1e6
	case "억원":
		return 1e8
	case "십억원":
		return 1e9
	case "조원":
		return 1e12
	}
	return 0
}

var reNumCell = regexp.MustCompile(`^[\(\-+△▲▽▼]*[\d][\d,\.]*\s*(%p?|p|배|x|원|명)?\)?$`)

// numeric 은 원문 표의 칸이 숫자인지 본다. 숫자 칸은 오른쪽으로 맞춘다.
func numeric(s string) bool {
	s = strings.TrimSpace(s)
	return s == "-" || s == "" || reNumCell.MatchString(s)
}

func (w *writer) table(ctx context.Context, b blockIn) (*Table, error) {
	id := strings.TrimSpace(b.TableID)
	if id == "" {
		return nil, errors.New("tableId 를 넣어 주세요")
	}
	t := &Table{Caption: strings.TrimSpace(b.Caption)}
	var head []Cell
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
		if len(raw.Rows) < 2 {
			return nil, errors.New("표에 내용이 없습니다")
		}
		t.Title = raw.Title
		width := 0
		for _, r := range raw.Rows {
			if len(r) > width {
				width = len(r)
			}
		}
		for _, r := range raw.Rows[1:] {
			row := Row{}
			for j := 0; j < width; j++ {
				v := ""
				if j < len(r) {
					v = strings.TrimSpace(r[j])
				}
				if j == 0 {
					row.Label = v
					continue
				}
				row.Cells = append(row.Cells, Cell{Text: v})
			}
			all = append(all, row)
		}
		// 열마다 숫자가 절반을 넘으면 숫자 열로 본다.
		for j := 0; j < width; j++ {
			h := ""
			if j < len(raw.Rows[0]) {
				h = strings.TrimSpace(raw.Rows[0][j])
			}
			c := Cell{Text: h}
			if j > 0 {
				nums, filled := 0, 0
				for _, r := range all {
					if v := r.Cells[j-1].Text; v != "" {
						filled++
						if numeric(v) {
							nums++
						}
					}
				}
				c.Num = filled > 0 && nums*2 > filled
				for i := range all {
					all[i].Cells[j-1].Num = c.Num
				}
			}
			head = append(head, c)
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
		// 금액 단위. 원 단위 그대로는 자릿수가 길어 읽기 어려우므로 억원으로 바꿔 보인다(telescope 화면과 같은 환산).
		mult, div, shown, dec := money(raw.Unit), 1.0, raw.Unit, 0
		if mult > 0 && b.Unit != "raw" {
			switch b.Unit {
			case "bil":
				div, shown = 1e9, "십억원"
			case "tril":
				div, shown, dec = 1e12, "조원", 2
			default:
				div, shown = 1e8, "억원"
			}
		} else {
			mult = 1
		}
		small := false
		head = []Cell{{}}
		for _, c := range raw.Cols {
			head = append(head, Cell{Text: c, Num: true})
		}
		for _, r := range raw.Rows {
			row := Row{Label: r.Label}
			if r.Depth != nil {
				row.Depth = *r.Depth
			}
			// 주당이익처럼 금액이 작은 행은 바꾸면 0 이 되므로 원문 단위 그대로 둔다.
			keep := div > 1
			if keep {
				for _, v := range r.Values {
					if v != nil && math.Abs(*v)*mult >= div/20 {
						keep = false
						break
					}
				}
			}
			for j := range raw.Cols {
				c := Cell{Num: true}
				if j < len(r.Values) && r.Values[j] != nil {
					v := *r.Values[j]
					switch {
					case div == 1 || keep:
						c.Text = cell(&v)
					default:
						c.Text = commas(v*mult/div, dec)
					}
				}
				row.Cells = append(row.Cells, c)
			}
			if keep && div > 1 {
				hasValue := false
				for _, c := range row.Cells {
					hasValue = hasValue || c.Text != ""
				}
				if hasValue {
					row.Label += " (" + raw.Unit + ")"
					small = true
				}
			}
			all = append(all, row)
		}
		parts := []string{"자료: telescope 공시 표 " + id}
		for _, p := range []string{raw.Basis, raw.Period} {
			if p != "" {
				parts = append(parts, p)
			}
		}
		switch {
		case shown == "":
		case shown != raw.Unit:
			u := "단위 " + shown + "(원문의 " + raw.Unit + " 단위를 바꿔 반올림)"
			if small {
				u += ", 단위를 따로 적은 행은 원문 그대로"
			}
			parts = append(parts, u)
		default:
			parts = append(parts, "단위 "+shown)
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
	ncols := len(head) - 1
	// 근거 표시. 원래 표의 순서 번호로 받는다.
	for _, m := range b.Marks {
		if m.Row < 0 || m.Row >= len(all) {
			return nil, fmt.Errorf("marks 의 row %d 는 없는 행입니다. 이 표는 0부터 %d까지 있습니다", m.Row, len(all)-1)
		}
		all[m.Row].Mark = true
		if m.Col != nil {
			if *m.Col < 0 || *m.Col >= ncols {
				return nil, fmt.Errorf("marks 의 col %d 는 없는 열입니다. 이 표의 값 열은 0부터 %d까지 있습니다", *m.Col, ncols-1)
			}
			all[m.Row].Cells[*m.Col].Mark = true
		}
	}
	// 보일 열.
	if len(b.Cols) > 0 {
		keepHead := []Cell{head[0]}
		for _, j := range b.Cols {
			if j < 0 || j >= ncols {
				return nil, fmt.Errorf("cols 의 %d 는 없는 열입니다. 이 표의 값 열은 0부터 %d까지 있습니다", j, ncols-1)
			}
			keepHead = append(keepHead, head[j+1])
		}
		for i := range all {
			var cells []Cell
			for _, j := range b.Cols {
				cells = append(cells, all[i].Cells[j])
			}
			all[i].Cells = cells
		}
		head = keepHead
	}
	t.Head = head
	// 보일 행. 근거로 표시한 행은 고르지 않았어도 넣는다.
	if len(b.Rows) > 0 {
		pick := map[int]bool{}
		for _, i := range b.Rows {
			if i < 0 || i >= len(all) {
				return nil, fmt.Errorf("rows 의 %d 는 없는 행입니다. 이 표는 0부터 %d까지 있습니다", i, len(all)-1)
			}
			pick[i] = true
		}
		for i, r := range all {
			if pick[i] || r.Mark {
				t.Rows = append(t.Rows, r)
			}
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
		t.Rows = nil
		for i, r := range all {
			if i < defRows || r.Mark {
				t.Rows = append(t.Rows, r)
			}
		}
		t.Note = fmt.Sprintf("전체 %d행 가운데 %d행만 실었습니다.", len(all), len(t.Rows))
	}
	return t, nil
}

// vlmMark 는 telescope 가 그림을 모델로 읽은 줄 앞에 붙이는 표시다(telescope 패키지의 같은 값).
const vlmMark = "[VLM 판독, 확인 필요]"

var reTableTag = regexp.MustCompile(`\[(?:원문|공시) 표 [^\]\n]+\] ?`)

const quoteAround = 140 // 칠한 구절 앞뒤로 보이는 글자 수

func (w *writer) quote(ctx context.Context, b blockIn) (*Quote, error) {
	if strings.HasPrefix(b.DocumentID.String(), "news:") {
		return nil, errors.New("뉴스 기사는 telescope에 원문 대목이 없어 인용할 수 없습니다. 기사 내용은 글에서 출처와 함께 짧게 다뤄 주세요")
	}
	docID, err := strconv.ParseInt(b.DocumentID.String(), 10, 64)
	if err != nil || docID <= 0 {
		return nil, errors.New("documentId 를 숫자로 넣어 주세요")
	}
	unit := strings.TrimSpace(b.UnitID)
	if i := strings.LastIndex(unit, "#"); i >= 0 {
		unit = unit[i+1:]
	}
	if unit == "" {
		return nil, errors.New("unitId 를 넣어 주세요")
	}
	var u struct {
		Title string `json:"title"`
		Page  *int   `json:"page"`
		Text  string `json:"text"`
	}
	if err := w.c.Do(ctx, http.MethodGet, fmt.Sprintf("/api/v1/documents/%d/units/%s", docID, url.PathEscape(unit)), nil, nil, &u); err != nil {
		return nil, explain(err)
	}
	var d struct {
		Company string `json:"company"`
		Title   string `json:"title"`
	}
	if err := w.c.Do(ctx, http.MethodGet, fmt.Sprintf("/api/v1/documents/%d", docID), nil, nil, &d); err != nil {
		return nil, explain(err)
	}
	byModel := strings.Contains(u.Text, vlmMark)
	text := strings.ReplaceAll(strings.ReplaceAll(u.Text, vlmMark+" ", ""), vlmMark, "")
	text = reTableTag.ReplaceAllString(text, "") // 본문에 끼워 둔 표 번호는 읽는 데 방해가 되어 뺀다
	r := []rune(text)
	if len(strings.TrimSpace(text)) == 0 {
		return nil, errors.New("이 단위에는 글이 없습니다")
	}
	// 칠할 자리를 찾는다. 원문에 없는 구절은 받지 않는다.
	type span struct{ lo, hi int }
	var spans []span
	for _, h := range b.Highlights {
		h = strings.TrimSpace(h)
		if h == "" {
			continue
		}
		i := strings.Index(text, h)
		if i < 0 {
			return nil, fmt.Errorf("\"%s\" 는 이 단위의 원문에 없습니다. get_document_unit 으로 읽은 글자 그대로 넣어 주세요", h)
		}
		lo := len([]rune(text[:i]))
		spans = append(spans, span{lo, lo + len([]rune(h))})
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
	// 보일 범위. 짧은 글은 다 보이고, 긴 글은 칠한 구절의 앞뒤만 보인다.
	var windows []span
	switch {
	case len(r) <= 700:
		windows = []span{{0, len(r)}}
	case len(merged) == 0:
		windows = []span{{0, 500}}
	default:
		for _, sp := range merged {
			lo, hi := sp.lo-quoteAround, sp.hi+quoteAround
			if lo < 0 {
				lo = 0
			}
			if hi > len(r) {
				hi = len(r)
			}
			if n := len(windows); n > 0 && lo <= windows[n-1].hi {
				windows[n-1].hi = hi
				continue
			}
			windows = append(windows, span{lo, hi})
		}
	}
	var body strings.Builder
	for wi, win := range windows {
		if win.lo > 0 {
			body.WriteString("… ")
		} else if wi > 0 {
			body.WriteString("\n")
		}
		pos := win.lo
		for _, sp := range merged {
			if sp.hi <= win.lo || sp.lo >= win.hi {
				continue
			}
			body.WriteString(html.EscapeString(string(r[pos:sp.lo])))
			body.WriteString("<mark>" + html.EscapeString(string(r[sp.lo:sp.hi])) + "</mark>")
			pos = sp.hi
		}
		body.WriteString(html.EscapeString(string(r[pos:win.hi])))
		if win.hi < len(r) {
			body.WriteString(" …\n")
		}
	}
	q := &Quote{Title: strings.TrimSpace(d.Company + " " + d.Title), Body: template.HTML(strings.TrimSpace(body.String())), Caption: strings.TrimSpace(b.Caption)}
	if q.Title == "" {
		q.Title = fmt.Sprintf("문서 %d", docID)
	}
	where := []string{fmt.Sprintf("telescope 문서 %d", docID)}
	if u.Page != nil {
		where = append(where, fmt.Sprintf("%d쪽", *u.Page))
	} else if u.Title != "" {
		where = append(where, u.Title)
	}
	q.Where = strings.Join(where, " · ")
	if byModel {
		q.Note = "그림을 모델이 읽은 글이라 숫자는 원문과 맞춰 볼 필요가 있습니다."
	}
	return q, nil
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

// docNo 는 문서 번호를 숫자와 글 모두로 받는다(뉴스는 "news:..." 글이다).
type docNo string

func (d *docNo) UnmarshalJSON(b []byte) error {
	var s string
	if json.Unmarshal(b, &s) != nil {
		s = string(b)
	}
	if s == "null" {
		s = ""
	}
	*d = docNo(strings.TrimSpace(s))
	return nil
}

func (d docNo) String() string { return string(d) }

// analyst 는 애널리스트 의견 참고 상자를 만든다. 숫자는 telescope 결과 그대로다.
func (w *writer) analyst(ctx context.Context, b blockIn) (*Analyst, error) {
	var v *analyst.View
	var err error
	switch {
	case b.AnalystID > 0:
		v, err = analyst.Get(ctx, w.c, b.AnalystID)
	case b.Year > 0:
		company := analyst.Company(b.Company)
		if company == "" {
			return nil, errors.New("company 는 SKT, KT, LGU+ 가운데 하나여야 합니다")
		}
		v, err = analyst.Insight(ctx, w.c, company, b.Year)
	default:
		return nil, errors.New("analystViewId 를 넣거나 company 와 year 를 넣어 주세요")
	}
	if err != nil {
		return nil, err
	}
	if !v.Ready() {
		if v.Error != "" {
			return nil, errors.New("아직 결과가 없습니다(" + v.Status + "): " + v.Error)
		}
		return nil, errors.New("아직 결과가 없습니다(" + v.Status + ")")
	}
	a := &Analyst{Caption: strings.TrimSpace(b.Caption), Note: v.Disclaimer() + " " + analyst.Note, AITitle: v.Title, AIBody: v.Body,
		Missing: strings.Join(v.Missing, ", ")}
	sub := []string{v.Company}
	if v.Annual {
		sub = append(sub, fmt.Sprintf("%d년 연간", v.Year))
	}
	if v.AsOf != "" {
		sub = append(sub, "기준 시점 "+v.AsOf)
	}
	model := v.Model
	if model == "" {
		model = "Jupeter"
	}
	a.Sub = strings.Join(append(sub, "telescope 예측모델 "+model), " · ")
	for _, x := range []struct {
		name string
		s    *analyst.Signal
	}{{"투자의견", v.Opinion}, {"목표가 방향", v.Direction}} {
		if x.s == nil {
			continue
		}
		sg := AnalystSignal{Name: x.name, Pick: x.s.Name}
		for _, p := range x.s.Probs {
			ap := AnalystProb{Name: p.Name, Pct: "-", On: p.Label == x.s.Label}
			if p.P >= 0 {
				ap.Pct, ap.Width = fmt.Sprintf("%.0f%%", p.P*100), p.P*100
			}
			sg.Probs = append(sg.Probs, ap)
		}
		a.Signals = append(a.Signals, sg)
	}
	if p := v.Price; p != nil {
		a.Price = commas(p.Value, 0) + p.Unit
		if p.Date != "" {
			a.Price += " (" + p.Date + " 종가)"
		}
	}
	for _, k := range v.Agenda {
		a.Agenda = append(a.Agenda, k.Word)
	}
	for _, t := range v.EvidenceTypes {
		a.Types = append(a.Types, t.Name)
	}
	return a, nil
}
