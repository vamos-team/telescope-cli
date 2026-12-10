// Package report 는 보고서를 파일 하나로 만든다.
// 에이전트는 구성(제목, 글, 어느 자리에 어떤 그림과 표)만 정하고, 그림과 표의 숫자는 telescope 에서 받아 그대로 채운다.
// 파일은 사용자 컴퓨터에만 두며 밖에서 받아 오는 것이 없어 망이 막힌 곳에서도 열린다.
package report

import (
	"bytes"
	"fmt"
	"html"
	"html/template"
	"regexp"
	"strings"

	"stella/internal/prose"
)

// Doc 는 보고서 한 편이다.
type Doc struct {
	Title     string
	Lead      []Para // 맨 위에 두는 결론
	Made      string // 만든 날짜
	Page      string // 바탕이 된 페이지의 이름
	PageWhere string // 그 페이지가 있는 곳("telescope 페이지", "내 컴퓨터 페이지")
	Internal  bool   // 사내 자료가 들어갔다
	Calc      bool   // stella 가 계산한 칸이 있다
	CalcFrom  string // 계산 칸들이 쓴 값의 종류("telescope 값과 직접 넣은 값"). 바닥글에 적는다
	Sections  []Section
	Cards     []PageCard // 바탕이 된 페이지의 메모와, 보고서에 실린 카드
	Rest      string     // 보고서에 싣지 않은 카드의 수
}

type Section struct {
	Title  string
	Blocks []Block
}

// Block 은 본문의 한 덩어리다. 글, 그림, 표, 원문 인용 가운데 하나만 채운다.
type Block struct {
	Paras  []Para
	Note   bool // 글을 눈에 띄는 상자로 보인다(확인하지 못한 것 등)
	Figure *Figure
	Table  *Table
	Quote  *Quote
	// Analyst 는 예측모델의 애널리스트 의견을 참고 상자로 보인다. 근거 번호를 붙이지 않는다
	Analyst *Analyst
	// Calc 는 stella 가 계산한 칸이다. 쓴 값(telescope 값, 직접 넣은 값, 사내 자료 값)은 목록으로 보인다
	Calc *CalcBlock
}

// Analyst 는 애널리스트 의견 참고 상자다.
type Analyst struct {
	Sub             string
	Signals         []AnalystSignal
	Price           string
	Agenda, Types   []string
	AITitle, AIBody string
	Caption, Note   string
	Missing         string
}

// AnalystSignal 은 투자의견이나 목표가 방향 하나다.
type AnalystSignal struct {
	Name, Pick string
	Probs      []AnalystProb
}

// AnalystProb 은 라벨 하나의 확률 막대다.
type AnalystProb struct {
	Name, Pct string
	Width     float64 // 0~100
	On        bool    // 고른 라벨
}

// Para 는 문단 하나이거나 목록 하나다. 글은 이스케이프를 마친 것이다.
type Para struct {
	Text  template.HTML
	Items []template.HTML
}

type Legend struct{ Name, Color string }

type Figure struct {
	No                               int // 근거 번호
	Title, Subtitle, Caption, Source string
	SVG                              template.HTML
	Cards                            []Card
	Legend                           []Legend
	Head                             []string   // 값 표의 머리줄
	Rows                             [][]string // 값 표
}

type Table struct {
	No                           int
	Title, Caption, Source, Note string
	OnPage                       bool // 작업 중인 페이지에 카드로 올라 있는 표다
	Head                         []Cell
	Rows                         []Row
}

type Row struct {
	Label string
	Depth int
	Mark  bool // 근거가 되는 행
	Cells []Cell
}

type Cell struct {
	Text string
	Num  bool // 숫자 칸은 오른쪽으로 맞춘다
	Mark bool // 근거가 되는 칸
}

// Quote 는 문서 원문에서 가져온 대목이다. 근거가 되는 구절을 칠해 보인다.
type Quote struct {
	No            int
	Title, Where  string
	Body          template.HTML
	Caption, Note string
	OnPage        bool
}

// PageCard 는 바탕이 된 페이지의 카드 하나다.
type PageCard struct {
	Kind, Name, Text string
	Used             bool // 이 보고서에 실렸다
}

var (
	reRef  = regexp.MustCompile(`\[\[([^\[\]]{1,40})\]\]`)
	reMark = regexp.MustCompile(`==([^=\n]{1,300})==`)
	reBold = regexp.MustCompile(`\*\*([^*\n]{1,120})\*\*`)
)

// inline 은 글 한 줄을 안전한 HTML 로 바꾼다. ==구절== 은 칠하고, **낱말** 은 굵게 하고, [[이름]] 은 그 이름의 근거로 가는 고리가 된다.
// refs 에 없는 이름은 missing 에 적는다.
func inline(text string, refs map[string]int, missing *[]string) template.HTML {
	out := html.EscapeString(prose.Bind(text)) // "1조 732억원" 같은 묶음은 줄이 바뀌어도 떨어지지 않게 한다
	out = reMark.ReplaceAllString(out, `<mark>$1</mark>`)
	out = reBold.ReplaceAllString(out, `<strong>$1</strong>`)
	out = strings.ReplaceAll(out, "**", "") // 짝이 맞지 않는 기호는 걷어 낸다
	out = reRef.ReplaceAllStringFunc(out, func(m string) string {
		name := strings.TrimSpace(html.UnescapeString(reRef.FindStringSubmatch(m)[1]))
		n, ok := refs[name]
		if !ok {
			if missing != nil {
				*missing = append(*missing, name)
			}
			return ""
		}
		return fmt.Sprintf(`<a class="ref" href="#ev-%d">근거 %d</a>`, n, n)
	})
	return template.HTML(out)
}

// paras 는 에이전트가 적은 글을 문단과 목록으로 나눈다. 빈 줄이 문단을 나누고, "- "로 시작하는 줄은 목록이 된다.
func paras(text string, refs map[string]int, missing *[]string) []Para {
	text = strings.ReplaceAll(text, "\r", "")
	var out []Para
	var cur []string
	var items []template.HTML
	// split 은 이어진 줄을 한 문단으로 모은 뒤, 길면 문장 경계에서 길이가 고르게 나눈다(글자는 그대로)
	split := func(lines []string) []Para {
		var ps []Para
		for _, p := range prose.SplitPara(strings.Join(lines, " ")) {
			ps = append(ps, Para{Text: inline(p, refs, missing)})
		}
		return ps
	}
	flush := func() {
		if len(cur) > 0 {
			out = append(out, split(cur)...)
			cur = nil
		}
		if len(items) > 0 {
			out = append(out, Para{Items: items})
			items = nil
		}
	}
	for _, line := range strings.Split(text, "\n") {
		line = strings.TrimSpace(line)
		line = strings.TrimSpace(strings.TrimLeft(line, "#"))
		switch {
		case line == "":
			flush()
		case strings.HasPrefix(line, "- "), strings.HasPrefix(line, "• "), strings.HasPrefix(line, "* "):
			if len(cur) > 0 {
				out = append(out, split(cur)...)
				cur = nil
			}
			items = append(items, inline(strings.TrimSpace(line[strings.Index(line, " "):]), refs, missing))
		default:
			if len(items) > 0 {
				out = append(out, Para{Items: items})
				items = nil
			}
			cur = append(cur, line)
		}
	}
	flush()
	return out
}

// HTML 은 보고서를 혼자 열리는 문서 하나로 만든다.
func HTML(d *Doc) ([]byte, error) {
	var b bytes.Buffer
	if err := page.Execute(&b, d); err != nil {
		return nil, err
	}
	return b.Bytes(), nil
}

var page = template.Must(template.New("report").Funcs(template.FuncMap{
	"indent":    func(n int) int { return 14 + n*14 },
	"splitPara": prose.SplitPara, // 서버가 준 긴 글은 문장 경계에서 문단만 나눈다(글자는 그대로)
	"clauses": func(t string) template.HTML { // 제목은 마디 사이에서 먼저 줄을 바꾼다
		var parts []string
		for _, c := range prose.Clauses(t) {
			parts = append(parts, `<span class="cl">`+html.EscapeString(c)+`</span>`)
		}
		return template.HTML(strings.Join(parts, " "))
	},
	"num": func(i int) int { return i + 1 },
}).Parse(`<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{.Title}}</title>
<style>
:root { --ink:#1f2933; --sub:#5f6b7a; --line:#e3e7ec; --soft:#f5f7f9; --accent:#4f7cac; }
* { box-sizing: border-box; }
body { margin:0; background:#eef1f4; color:var(--ink); font:16px/1.75 -apple-system, "Apple SD Gothic Neo", "Malgun Gothic", "Noto Sans KR", sans-serif; word-break:keep-all; overflow-wrap:break-word; }
main { max-width:860px; margin:32px auto; background:#fff; padding:56px 64px 48px; border-radius:6px; box-shadow:0 1px 4px rgba(0,0,0,.08); }
header { border-bottom:2px solid var(--ink); padding-bottom:20px; margin-bottom:28px; }
h1 { font-size:28px; line-height:1.35; margin:0 0 10px; letter-spacing:-.3px; text-wrap:balance; }
.meta { color:var(--sub); font-size:13px; }
.flag { display:inline-block; margin-top:10px; padding:2px 10px; border:1px solid #c9a15a; color:#8a6418; background:#fdf6e7; border-radius:3px; font-size:12.5px; }
.lead { margin:0 0 32px; padding:16px 20px; background:var(--soft); border-left:4px solid var(--accent); font-size:17px; }
.lead p { margin:0 0 6px; } .lead p:last-child { margin:0; }
h2 { font-size:20px; margin:40px 0 12px; padding-bottom:6px; border-bottom:1px solid var(--line); }
h2 .no { color:var(--accent); margin-right:8px; }
.cl { display:inline-block; } /* 제목의 마디는 통째로 다음 줄로 넘긴다. 한 줄보다 긴 마디만 안에서 줄을 바꾼다 */
p, li, .lead { text-wrap:pretty; } h2, h3 { text-wrap:balance; }
p { margin:0 0 12px; }
strong { font-weight:700; color:#16202b; }
ul { margin:0 0 14px; padding-left:22px; } li { margin:2px 0; }
.note { margin:16px 0; padding:12px 16px; border:1px solid var(--line); background:#fafbfc; font-size:14.5px; color:#3d4852; }
.note p:last-child, .note ul:last-child { margin-bottom:0; }
.analyst { margin:20px 0; padding:14px 18px; border:1px dashed #b9c2cc; background:#fbfaf6; }
.analyst h3 { margin:0 0 2px; font-size:15px; }
.analyst .ref { display:inline-block; margin-right:8px; padding:1px 7px; border-radius:9px; background:#efe7d2; color:#6b5418; font-size:12px; font-weight:600; }
.analyst .sig { display:flex; gap:14px; align-items:flex-start; margin:10px 0 4px; }
.analyst .sk { width:150px; font-size:14px; }
.analyst .bars { flex:1; }
.analyst .bar { display:flex; align-items:center; gap:8px; font-size:12.5px; color:#5b6670; margin:2px 0; }
.analyst .bar .bn { width:34px; }
.analyst .bar .bt { flex:1; height:8px; background:#eceff2; border-radius:4px; overflow:hidden; }
.analyst .bar .bt i { display:block; height:100%; background:#a9b4bf; }
.analyst .bar.on { color:#1f2933; font-weight:600; }
.analyst .bar.on .bt i { background:#7a6327; }
.analyst .bar .bp { width:40px; text-align:right; font-variant-numeric:tabular-nums; }
.analyst .kv { font-size:13.5px; margin:4px 0; color:#3d4852; }
.analyst details { margin:8px 0; font-size:13.5px; color:#4a5560; }
figure { margin:22px 0 26px; padding:18px 20px 14px; border:1px solid var(--line); border-radius:6px; break-inside:avoid; }
figure h3 { margin:0; font-size:15.5px; }
.sub { color:var(--sub); font-size:12.5px; margin:2px 0 8px; }
.legend { display:flex; flex-wrap:wrap; gap:4px 16px; font-size:12.5px; color:#3d4852; margin:4px 0 2px; }
.legend i { display:inline-block; width:10px; height:10px; border-radius:2px; margin-right:5px; }
svg.chart { width:100%; height:auto; display:block; }
svg.rank { max-width:560px; }
svg .grid { stroke:var(--line); stroke-width:1; }
svg .axis { stroke:#9aa5b1; stroke-width:1; }
svg .ref { stroke:#9aa5b1; stroke-width:1; stroke-dasharray:4 4; }
svg text { font-family:inherit; }
svg .ax { font-size:11px; fill:var(--sub); }
svg .val { font-size:10.5px; fill:#3d4852; }
svg .lbl { font-size:13px; fill:#3d4852; } svg .b { font-weight:700; fill:var(--ink); }
.cards { display:grid; grid-template-columns:repeat(3, 1fr); gap:10px; margin-top:8px; }
.card { border:1px solid var(--line); border-radius:5px; padding:10px 12px; }
.card .k { font-size:12.5px; color:var(--sub); }
.card .v { font-size:21px; font-weight:700; letter-spacing:-.3px; } .card .v small { font-size:12px; font-weight:400; color:var(--sub); margin-left:3px; }
.card .c { font-size:12px; color:var(--sub); } .card .c.up { color:#2f7d5b; } .card .c.down { color:#b0553f; }
figcaption { font-size:13.5px; color:#3d4852; margin-top:10px; }
.src { font-size:12px; color:var(--sub); margin-top:6px; }
details { margin-top:8px; font-size:12.5px; } summary { cursor:pointer; color:var(--sub); }
table { border-collapse:collapse; width:auto; min-width:62%; max-width:100%; font-size:13.5px; line-height:1.55; margin-top:10px; font-variant-numeric:tabular-nums; }
table.vals { min-width:0; width:100%; font-size:12.5px; }
th, td { padding:7px 14px; border-bottom:1px solid var(--line); text-align:left; vertical-align:top; }
th { background:var(--soft); font-weight:600; border-bottom:1px solid #cfd6de; white-space:nowrap; }
td.lab { min-width:11em; max-width:22em; color:var(--ink); }
td.n, th.n { text-align:right; white-space:nowrap; }
td.t { min-width:9em; max-width:26em; }
tbody tr:nth-child(even) { background:#fbfcfd; }
tr.hl, tbody tr.hl:nth-child(even) { background:#fff7d6; }
tr.hl td.lab { font-weight:700; box-shadow:inset 3px 0 0 #e0a458; }
td.hlc { font-weight:700; background:#ffe9a3; }
mark { background:#ffe9a3; padding:1px 2px; border-radius:2px; }
.ev { display:inline-block; margin-right:8px; padding:0 7px; border-radius:3px; background:var(--accent); color:#fff; font-size:11.5px; font-weight:600; vertical-align:2px; }
a.ref { display:inline-block; margin:0 2px; padding:0 6px; border:1px solid var(--accent); border-radius:3px; color:var(--accent); font-size:11.5px; text-decoration:none; vertical-align:1px; white-space:nowrap; }
figure:target { border-color:var(--accent); box-shadow:0 0 0 3px rgba(79,124,172,.22); }
.onpage { display:inline-block; margin-left:8px; padding:0 7px; border:1px solid #6aa587; color:#2f7d5b; border-radius:3px; font-size:11.5px; font-weight:400; vertical-align:2px; }
blockquote { margin:8px 0 4px; padding:10px 16px; border-left:3px solid #cfd6de; background:#fafbfc; font-size:14.5px; white-space:pre-line; }
.calc .exprs { margin:8px 0 0; padding:0; list-style:none; font-size:12.5px; color:#3d4852; }
.calc .exprs code { font-family:ui-monospace, Menlo, Consolas, monospace; font-size:12px; background:var(--soft); padding:1px 5px; border-radius:3px; }
.calc h4 { margin:12px 0 0; font-size:13px; color:var(--sub); font-weight:600; }
.badge { display:inline-block; margin-left:6px; padding:0 6px; border:1px solid #c9a15a; color:#8a6418; background:#fdf6e7; border-radius:3px; font-size:11px; white-space:nowrap; }
.warn { font-size:12.5px; color:#8a6418; margin-top:6px; }
.pagecards ul { list-style:none; padding:0; } .pagecards li { padding:8px 0; border-bottom:1px solid var(--line); font-size:14px; }
.pagecards li { display:flex; flex-wrap:wrap; align-items:baseline; } .pagecards .memo { flex:1; }
.pagecards .kind { display:inline-block; min-width:3.6em; margin-right:8px; color:var(--sub); font-size:12.5px; }
.pagecards .memo { margin:0; color:#3d4852; font-size:13.5px; white-space:pre-line; }
.scroll { overflow-x:auto; }
footer { margin-top:44px; padding-top:14px; border-top:1px solid var(--line); font-size:12px; color:var(--sub); }
@page { size:A4; margin:16mm 14mm; }
@media print {
  body { background:#fff; font-size:11.5pt; } main { margin:0; padding:0; box-shadow:none; max-width:none; }
  details > summary { display:none; } details > .scroll { display:block; }
  h2 { break-after:avoid; } tr { break-inside:avoid; }
}
</style>
</head>
<body>
<main>
<header>
<h1>{{clauses .Title}}</h1>
<div class="meta">{{.Made}} 작성{{if .Page}} · {{.PageWhere}} 「{{.Page}}」 기준{{end}} · stella</div>
{{if .Internal}}<div class="flag">사내 자료 포함 · 밖으로 보내기 전에 확인이 필요합니다</div>{{end}}
</header>
{{if .Lead}}<section class="lead">{{template "paras" .Lead}}</section>{{end}}
{{range $i, $s := .Sections}}
<section>
{{if $s.Title}}<h2><span class="no">{{num $i}}</span>{{clauses $s.Title}}</h2>{{end}}
{{range $s.Blocks}}
{{if .Figure}}{{with .Figure}}
<figure id="ev-{{.No}}">
<h3><span class="ev">근거 {{.No}}</span>{{clauses .Title}}</h3>
{{if .Subtitle}}<div class="sub">{{.Subtitle}}</div>{{end}}
{{if .Legend}}<div class="legend">{{range .Legend}}<span><i style="background:{{.Color}}"></i>{{.Name}}</span>{{end}}</div>{{end}}
{{if .Cards}}<div class="cards">{{range .Cards}}<div class="card"><div class="k">{{.Name}}{{if .Period}} · {{.Period}}{{end}}</div><div class="v">{{.Value}}{{if .Unit}}<small>{{.Unit}}</small>{{end}}</div>{{if .Change}}<div class="c {{if .Up}}up{{else}}down{{end}}">{{.Change}}</div>{{end}}</div>{{end}}</div>{{end}}
{{.SVG}}
{{if .Caption}}<figcaption>{{.Caption}}</figcaption>{{end}}
{{if .Rows}}<details><summary>값 보기</summary><div class="scroll"><table class="vals"><thead><tr>{{range .Head}}<th class="n">{{.}}</th>{{end}}</tr></thead><tbody>{{range .Rows}}<tr>{{range $j, $c := .}}<td{{if $j}} class="n"{{end}}>{{$c}}</td>{{end}}</tr>{{end}}</tbody></table></div></details>{{end}}
{{if .Source}}<div class="src">{{.Source}}</div>{{end}}
</figure>
{{end}}{{else if .Table}}{{with .Table}}
<figure id="ev-{{.No}}">
<h3><span class="ev">근거 {{.No}}</span>{{clauses .Title}}{{if .OnPage}}<span class="onpage">페이지 카드</span>{{end}}</h3>
<div class="scroll"><table><thead><tr>{{range .Head}}<th{{if .Num}} class="n"{{end}}>{{.Text}}</th>{{end}}</tr></thead><tbody>
{{range .Rows}}<tr{{if .Mark}} class="hl"{{end}}><td class="lab" style="padding-left:{{indent .Depth}}px">{{.Label}}</td>{{range .Cells}}<td class="{{if .Num}}n{{else}}t{{end}}{{if .Mark}} hlc{{end}}">{{.Text}}</td>{{end}}</tr>
{{end}}</tbody></table></div>
{{if .Note}}<div class="src">{{.Note}}</div>{{end}}
{{if .Caption}}<figcaption>{{.Caption}}</figcaption>{{end}}
{{if .Source}}<div class="src">{{.Source}}</div>{{end}}
</figure>
{{end}}{{else if .Quote}}{{with .Quote}}
<figure id="ev-{{.No}}" class="quote">
<h3><span class="ev">근거 {{.No}}</span>{{clauses .Title}}{{if .OnPage}}<span class="onpage">페이지 카드</span>{{end}}</h3>
<div class="sub">{{.Where}}</div>
<blockquote>{{.Body}}</blockquote>
{{if .Caption}}<figcaption>{{.Caption}}</figcaption>{{end}}
{{if .Note}}<div class="src">{{.Note}}</div>{{end}}
</figure>
{{end}}{{else if .Calc}}{{with .Calc}}
<figure id="ev-{{.No}}" class="calc">
<h3><span class="ev">근거 {{.No}}</span>{{clauses .Title}}</h3>
<div class="sub">{{.Subtitle}}</div>
{{if .Legend}}<div class="legend">{{range .Legend}}<span><i style="background:{{.Color}}"></i>{{.Name}}</span>{{end}}</div>{{end}}
{{.SVG}}
{{if .ShowTable}}<div class="scroll"><table class="vals"><thead><tr>{{range $j, $h := .Head}}<th{{if $j}} class="n"{{end}}>{{$h}}</th>{{end}}</tr></thead><tbody>{{range .Rows}}<tr>{{range $j, $c := .}}<td{{if $j}} class="n"{{else}} class="lab"{{end}}>{{$c}}</td>{{end}}</tr>{{end}}</tbody></table></div>{{end}}
<ul class="exprs">{{range .Exprs}}<li>식 <code>{{.}}</code></li>{{end}}</ul>
{{if .Caption}}<figcaption>{{.Caption}}</figcaption>{{end}}
<details{{if .Open}} open{{end}}><summary>계산에 쓴 값 {{len .Inputs}}개</summary><div class="scroll"><table class="vals"><thead><tr><th>이름</th><th>회사·기간</th><th class="n">값</th><th>출처</th></tr></thead><tbody>{{range .Inputs}}<tr><td>{{.Var}}</td><td>{{.Where}}</td><td class="n">{{.Value}}</td><td class="t">{{.Source}}{{if .Badge}}<span class="badge">{{.Badge}}</span>{{end}}</td></tr>{{end}}</tbody></table></div></details>
{{range .Warnings}}<div class="warn">주의: {{.}}</div>{{end}}
<div class="src">자료: 위 "계산에 쓴 값"({{.From}})을 stella가 식대로 계산했습니다. 칸마다의 근거는 그 목록에 있습니다.</div>
</figure>
{{end}}{{else if .Analyst}}{{with .Analyst}}
<aside class="analyst">
<h3><span class="ref">참고</span>모델 기반 애널리스트 의견</h3>
<div class="sub">{{.Sub}}</div>
{{range .Signals}}<div class="sig"><div class="sk">{{.Name}} <b>{{.Pick}}</b></div><div class="bars">{{range .Probs}}<div class="bar{{if .On}} on{{end}}"><span class="bn">{{.Name}}</span><span class="bt"><i style="width:{{printf "%.1f" .Width}}%"></i></span><span class="bp">{{.Pct}}</span></div>{{end}}</div></div>{{end}}
{{if .Price}}<div class="kv">현재 주가 {{.Price}}</div>{{end}}
{{if .Agenda}}<div class="kv">쟁점 {{range $i, $a := .Agenda}}{{if $i}} · {{end}}{{$a}}{{end}}</div>{{end}}
{{if .Types}}<div class="kv">주로 본 근거 {{range $i, $a := .Types}}{{if $i}} · {{end}}{{$a}}{{end}}</div>{{end}}
{{if or .AITitle .AIBody}}<details><summary>웹 AI가 풀어 쓴 글 (근거로 쓰지 않습니다)</summary>{{if .AITitle}}<p><b>{{.AITitle}}</b></p>{{end}}{{range splitPara .AIBody}}<p>{{.}}</p>{{end}}</details>{{end}}
{{if .Caption}}<figcaption>{{.Caption}}</figcaption>{{end}}
<div class="src">{{.Note}}{{if .Missing}} 입력에 없던 것: {{.Missing}}.{{end}}</div>
</aside>
{{end}}{{else if .Note}}<div class="note">{{template "paras" .Paras}}</div>
{{else}}{{template "paras" .Paras}}{{end}}
{{end}}
</section>
{{end}}
{{if or .Cards .Rest}}
<section class="pagecards">
<h2>참고한 페이지{{if .Page}} 「{{.Page}}」{{end}}</h2>
<p class="sub">이 보고서가 바탕으로 삼은 {{.PageWhere}}의 카드와 메모입니다. 보고서에 실린 자료에는 표시가 붙습니다.</p>
{{if .Cards}}<ul>{{range .Cards}}<li{{if .Used}} class="used"{{end}}><span class="kind">{{.Kind}}</span>{{.Name}}{{if .Used}}<span class="onpage">보고서에 실림</span>{{end}}{{if .Text}}<div class="memo">{{.Text}}</div>{{end}}</li>{{end}}</ul>{{end}}
{{if .Rest}}<p class="sub">{{.Rest}}</p>{{end}}
</section>
{{end}}
<footer>이 보고서는 stella가 telescope의 공개 자료{{if .Internal}}와 사내 자료{{end}}를 받아 만들었습니다. {{if .Calc}}계산 칸을 뺀 {{end}}그림과 표의 숫자는 telescope가 계산한 값 그대로이고{{if .Calc}}, 계산 칸의 숫자는 stella가 {{.CalcFrom}}으로 식대로 계산했으며{{end}}, 글은 에이전트가 썼습니다. 글에 인용된 숫자는 그림과 표로 확인해 주세요.</footer>
</main>
</body>
</html>
{{define "paras"}}{{range .}}{{if .Items}}<ul>{{range .Items}}<li>{{.}}</li>{{end}}</ul>{{else}}<p>{{.Text}}</p>{{end}}{{end}}{{end}}`))
