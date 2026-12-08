// Package report 는 보고서를 파일 하나로 만든다.
// 에이전트는 구성(제목, 글, 어느 자리에 어떤 그림과 표)만 정하고, 그림과 표의 숫자는 telescope 에서 받아 그대로 채운다.
// 파일은 사용자 컴퓨터에만 두며 밖에서 받아 오는 것이 없어 망이 막힌 곳에서도 열린다.
package report

import (
	"bytes"
	"html/template"
	"strings"
)

// Doc 는 보고서 한 편이다.
type Doc struct {
	Title    string
	Lead     string // 맨 위에 두는 결론
	Made     string // 만든 날짜
	Page     string // 바탕이 된 telescope 페이지
	Internal bool   // 사내 자료가 들어갔다
	Sections []Section
}

type Section struct {
	Title  string
	Blocks []Block
}

// Block 은 본문의 한 덩어리다. 글, 그림, 표 가운데 하나만 채운다.
type Block struct {
	Paras  []Para
	Note   bool // 글을 눈에 띄는 상자로 보인다(확인하지 못한 것 등)
	Figure *Figure
	Table  *Table
}

// Para 는 문단 하나이거나 목록 하나다.
type Para struct {
	Text  string
	Items []string
}

type Legend struct{ Name, Color string }

type Figure struct {
	Title, Subtitle, Caption, Source string
	SVG                              template.HTML
	Cards                            []Card
	Legend                           []Legend
	Head                             []string   // 값 표의 머리줄
	Rows                             [][]string // 값 표
}

type Table struct {
	Title, Caption, Source, Note string
	Head                         []string
	Rows                         []Row
}

type Row struct {
	Label string
	Depth int
	Cells []string
}

// paras 는 에이전트가 적은 글을 문단과 목록으로 나눈다. 빈 줄이 문단을 나누고, "- "로 시작하는 줄은 목록이 된다.
func paras(text string) []Para {
	text = strings.NewReplacer("**", "", "\r", "").Replace(text)
	var out []Para
	var cur []string
	var items []string
	flush := func() {
		if len(cur) > 0 {
			out = append(out, Para{Text: strings.Join(cur, " ")})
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
				out = append(out, Para{Text: strings.Join(cur, " ")})
				cur = nil
			}
			items = append(items, strings.TrimSpace(line[strings.Index(line, " "):]))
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
	"indent": func(n int) int { return n * 14 },
	"num":    func(i int) int { return i + 1 },
	"paras":  paras,
}).Parse(`<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{.Title}}</title>
<style>
:root { --ink:#1f2933; --sub:#5f6b7a; --line:#e3e7ec; --soft:#f5f7f9; --accent:#4f7cac; }
* { box-sizing: border-box; }
body { margin:0; background:#eef1f4; color:var(--ink); font:16px/1.75 -apple-system, "Apple SD Gothic Neo", "Malgun Gothic", "Noto Sans KR", sans-serif; word-break:keep-all; }
main { max-width:860px; margin:32px auto; background:#fff; padding:56px 64px 48px; border-radius:6px; box-shadow:0 1px 4px rgba(0,0,0,.08); }
header { border-bottom:2px solid var(--ink); padding-bottom:20px; margin-bottom:28px; }
h1 { font-size:28px; line-height:1.35; margin:0 0 10px; letter-spacing:-.3px; }
.meta { color:var(--sub); font-size:13px; }
.flag { display:inline-block; margin-top:10px; padding:2px 10px; border:1px solid #c9a15a; color:#8a6418; background:#fdf6e7; border-radius:3px; font-size:12.5px; }
.lead { margin:0 0 32px; padding:16px 20px; background:var(--soft); border-left:4px solid var(--accent); font-size:17px; }
.lead p { margin:0 0 6px; } .lead p:last-child { margin:0; }
h2 { font-size:20px; margin:40px 0 12px; padding-bottom:6px; border-bottom:1px solid var(--line); }
h2 .no { color:var(--accent); margin-right:8px; }
p { margin:0 0 12px; }
ul { margin:0 0 14px; padding-left:22px; } li { margin:2px 0; }
.note { margin:16px 0; padding:12px 16px; border:1px solid var(--line); background:#fafbfc; font-size:14.5px; color:#3d4852; }
.note p:last-child, .note ul:last-child { margin-bottom:0; }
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
table { border-collapse:collapse; width:100%; font-size:13.5px; margin-top:8px; font-variant-numeric:tabular-nums; }
th, td { padding:5px 8px; border-bottom:1px solid var(--line); text-align:right; vertical-align:top; }
th { background:var(--soft); font-weight:600; border-bottom:1px solid #cfd6de; }
th:first-child, td:first-child { text-align:left; }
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
<h1>{{.Title}}</h1>
<div class="meta">{{.Made}} 작성{{if .Page}} · telescope 페이지 「{{.Page}}」 기준{{end}} · stella</div>
{{if .Internal}}<div class="flag">사내 자료 포함 · 밖으로 보내기 전에 확인이 필요합니다</div>{{end}}
</header>
{{if .Lead}}<section class="lead">{{template "paras" (paras .Lead)}}</section>{{end}}
{{range $i, $s := .Sections}}
<section>
{{if $s.Title}}<h2><span class="no">{{num $i}}</span>{{$s.Title}}</h2>{{end}}
{{range $s.Blocks}}
{{if .Figure}}{{with .Figure}}
<figure>
<h3>{{.Title}}</h3>
{{if .Subtitle}}<div class="sub">{{.Subtitle}}</div>{{end}}
{{if .Legend}}<div class="legend">{{range .Legend}}<span><i style="background:{{.Color}}"></i>{{.Name}}</span>{{end}}</div>{{end}}
{{if .Cards}}<div class="cards">{{range .Cards}}<div class="card"><div class="k">{{.Name}}{{if .Period}} · {{.Period}}{{end}}</div><div class="v">{{.Value}}{{if .Unit}}<small>{{.Unit}}</small>{{end}}</div>{{if .Change}}<div class="c {{if .Up}}up{{else}}down{{end}}">{{.Change}}</div>{{end}}</div>{{end}}</div>{{end}}
{{.SVG}}
{{if .Caption}}<figcaption>{{.Caption}}</figcaption>{{end}}
{{if .Rows}}<details><summary>값 보기</summary><div class="scroll"><table><thead><tr>{{range .Head}}<th>{{.}}</th>{{end}}</tr></thead><tbody>{{range .Rows}}<tr>{{range .}}<td>{{.}}</td>{{end}}</tr>{{end}}</tbody></table></div></details>{{end}}
{{if .Source}}<div class="src">{{.Source}}</div>{{end}}
</figure>
{{end}}{{else if .Table}}{{with .Table}}
<figure>
<h3>{{.Title}}</h3>
<div class="scroll"><table><thead><tr>{{range .Head}}<th>{{.}}</th>{{end}}</tr></thead><tbody>
{{range .Rows}}<tr><td style="padding-left:{{indent .Depth}}px">{{.Label}}</td>{{range .Cells}}<td>{{.}}</td>{{end}}</tr>
{{end}}</tbody></table></div>
{{if .Note}}<div class="src">{{.Note}}</div>{{end}}
{{if .Caption}}<figcaption>{{.Caption}}</figcaption>{{end}}
{{if .Source}}<div class="src">{{.Source}}</div>{{end}}
</figure>
{{end}}{{else if .Note}}<div class="note">{{template "paras" .Paras}}</div>
{{else}}{{template "paras" .Paras}}{{end}}
{{end}}
</section>
{{end}}
<footer>이 보고서는 stella가 telescope의 공개 자료를 받아 만들었습니다. 그림과 표의 숫자는 telescope가 계산한 값 그대로이고, 글은 에이전트가 썼습니다. 글에 인용된 숫자는 그림과 표로 확인해 주세요.</footer>
</main>
</body>
</html>
{{define "paras"}}{{range .}}{{if .Items}}<ul>{{range .Items}}<li>{{.}}</li>{{end}}</ul>{{else}}<p>{{.Text}}</p>{{end}}{{end}}{{end}}`))
