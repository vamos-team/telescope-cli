package web

import (
	"context"
	"encoding/json"
	"fmt"
	"math"
	"regexp"
	"strings"
	"time"

	"stella/internal/canvas"
	"stella/internal/report"
)

// 카드 안의 그림. 보고서와 같은 그리기(report.Draw)를 쓰고, 숫자는 telescope 가 준 그대로다.
//   - 대시보드 카드: telescope 가 계산한 그림 자료(ChartSpec)를 받아 그린다. 웹 화면과 같이
//     "v2:종류:회사:기간:기준:단위" 번호의 10종만 서버 그림으로 그리고, 예전 번호는 그리지 않는다. 주요 지표 전년 대비 증감(yoy_heat)은
//     웹 화면이 직접 계산해 그리지만, 서버도 같은 값을 표 모양으로 주므로(#683) 그것을 받아 연도별 표로 보인다.
//   - 비교 카드: 묶인 공시 표 카드들의 고른 행을 계정 이름으로 맞춰 막대로 그린다. 표준 계정 번호가 오지 않아 이름으로만 맞춘다.

var peers = map[string]bool{"SKT": true, "KT": true, "LGU+": true}

// dashParams 는 대시보드 카드 번호를 그림 요청으로 바꾼다. 그릴 수 없는 칸이면 ok 가 false 다.
func dashParams(panel string) (kind string, req map[string]any, ok bool) {
	// 예전 번호(kpis 등)는 웹 화면이 자기 계산으로 그리는 칸이라 서버 그림과 숫자가 다를 수 있어 그리지 않는다.
	p := strings.Split(panel, ":")
	if len(p) != 6 || p[0] != "v2" || !peers[p[2]] || (p[3] != "y" && p[3] != "q") ||
		(p[4] != "consolidated" && p[4] != "separate") || (p[5] != "eok" && p[5] != "bil" && p[5] != "tril") {
		return panel, nil, false
	}
	kind, company, period, basis, unit := p[1], p[2], p[3], p[4], p[5]
	if !report.IsKind(kind) {
		return kind, nil, false
	}
	if report.AnnualOnly(kind) {
		period = "y"
	}
	return kind, map[string]any{"kind": kind, "company": company, "period": period, "basis": basis, "unit": unit}, true
}

func (s *Server) dash(ctx context.Context, panel string) (map[string]any, error) {
	kind, req, ok := dashParams(panel)
	if !ok {
		return map[string]any{"chart": map[string]any{
			"note": "이 대시보드 칸은 telescope 웹 화면이 직접 계산해 그리는 칸이라 여기서는 그리지 않습니다. telescope 웹 화면에서 봅니다."}}, nil
	}
	if s.o.Chart == nil {
		return nil, fmt.Errorf("그림을 받아 올 수 없습니다")
	}
	b, _ := json.Marshal(req)
	key := "chart" + string(b)
	s.mu.Lock()
	v, hit := s.cache[key]
	s.mu.Unlock()
	var sp *report.Spec
	if hit && time.Since(v.at) < cacheFor {
		sp = v.val["spec"].(*report.Spec)
	} else {
		got, err := s.o.Chart(ctx, req)
		if err != nil {
			return nil, err
		}
		sp = got
		s.mu.Lock()
		s.cache[key] = cached{at: time.Now(), val: map[string]any{"spec": sp}}
		s.mu.Unlock()
	}
	title := sp.Title
	if title == "" {
		title = report.KindName(kind)
	}
	// 부제(서버가 적은 회사·기간·기준)가 있으면 그것을 쓰고, 없을 때만 회사와 기준을 붙인다.
	sub := []string{}
	if sp.Subtitle != "" {
		sub = append(sub, sp.Subtitle)
	} else {
		for _, x := range []string{strings.Join(sp.Companies, "·"), map[string]string{"consolidated": "연결", "separate": "별도"}[sp.Basis]} {
			if x != "" {
				sub = append(sub, x)
			}
		}
	}
	if sp.UnitLabel != "" && !strings.Contains(sp.Subtitle, sp.UnitLabel) {
		sub = append(sub, unitText(sp.UnitLabel))
	}
	out := map[string]any{"title": title, "sub": strings.Join(sub, " · ")}
	if sp.ChartType == "kpis" {
		cards := report.Cards(sp)
		if len(cards) == 0 {
			out["note"] = "이 조건으로는 값이 없습니다."
		}
		var cs []map[string]any
		for _, c := range cards {
			cs = append(cs, map[string]any{"name": c.Name, "value": c.Value, "unit": c.Unit, "period": c.Period, "change": c.Change, "up": c.Up})
		}
		out["cards"] = cs
		if kind == "yoy_heat" {
			out["heat"] = heat(sp) // 웹 화면처럼 해마다의 값과 전년 대비 증감을 표로 보인다
		}
	} else {
		svg := report.Draw(sp)
		if svg == "" {
			out["note"] = "이 조건으로는 그릴 값이 없습니다."
		}
		out["svg"] = svg
		if sp.ChartType != "hbars" {
			out["legend"] = legend(sp)
		}
	}
	if sp.Missing > 0 {
		out["missing"] = fmt.Sprintf("값이 없는 칸 %d개는 비워 두었습니다.", sp.Missing)
	}
	return map[string]any{"chart": out}, nil
}

// heat 는 주요 지표 전년 대비 증감(yoy_heat)을 행 = 지표, 열 = 연도인 표로 만든다. 칸마다 그해 값과 한 해 앞과의 증감이다.
// 증감의 크기는 lv(1~3)로 나눠 화면이 색의 진하기로 보인다. 금액은 증감률(%), 비율은 차이(%p)다.
func heat(sp *report.Spec) map[string]any {
	var rows []map[string]any
	for _, s := range sp.Series {
		var cells []map[string]any
		for i, p := range s.Points {
			c := map[string]any{"v": ""}
			if p.Value != nil {
				c["v"] = report.Num(*p.Value, s.Format)
				if i > 0 && s.Points[i-1].Value != nil {
					v, prev := *p.Value, *s.Points[i-1].Value
					d := 0.0
					switch {
					case s.Format == "percent":
						d = v - prev
						c["ch"] = fmt.Sprintf("%+.1f%%p", d)
					case prev > 0:
						d = (v - prev) / prev * 100
						c["ch"] = fmt.Sprintf("%+.1f%%", d)
					}
					if c["ch"] != nil {
						c["up"] = d >= 0
						a := math.Abs(d)
						c["lv"] = map[bool]int{true: 1, false: 2}[a < 5]
						if a >= 20 {
							c["lv"] = 3
						}
					}
				}
			}
			cells = append(cells, c)
		}
		unit := ""
		if s.Format != "percent" {
			unit = sp.UnitLabel
		}
		rows = append(rows, map[string]any{"name": s.Name, "unit": unit, "cells": cells})
	}
	return map[string]any{"head": sp.Labels, "rows": rows}
}

func unitText(u string) string {
	if u == "" {
		return ""
	}
	return "단위 " + u
}

func legend(sp *report.Spec) []map[string]string {
	var out []map[string]string
	for i, sr := range sp.Series {
		out = append(out, map[string]string{"name": report.SeriesName(sr, sp.UnitLabel), "color": report.SeriesColor(sp, i)})
	}
	return out
}

// ---- 비교 카드 ----

const maxCompareRows = 8

var (
	reLead  = regexp.MustCompile(`^\s*([ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+|[0-9]+|[가-하])\s*[\.\)]\s*`)
	reParen = regexp.MustCompile(`\([^)]*\)|\[[^\]]*\]`)
	reSpace = regexp.MustCompile(`[\s·.,]+`)
)

// accountKey 는 회사마다 조금씩 다른 계정 이름을 맞춰 보기 위한 열쇠다(번호, 괄호, 띄어쓰기를 뺀다).
func accountKey(label string) string {
	if i := strings.LastIndex(label, " > "); i >= 0 {
		label = label[i+3:]
	}
	label = reLead.ReplaceAllString(label, "")
	label = reParen.ReplaceAllString(label, "")
	return strings.ToLower(reSpace.ReplaceAllString(label, ""))
}

func shortLabel(label string) string {
	if i := strings.LastIndex(label, " > "); i >= 0 {
		label = label[i+3:]
	}
	return strings.TrimSpace(reLead.ReplaceAllString(label, ""))
}

type source struct {
	name   string
	period string
	unit   string
	mult   float64 // 원 기준 배수. 금액이 아니면 0
	values map[string]float64
	labels map[string]string
	order  []string
}

var wonUnits = map[string]float64{"원": 1, "천원": 1e3, "백만원": 1e6, "억원": 1e8, "조원": 1e12}

// compare 는 비교 카드의 그림을 만든다. unit 은 화면에서 고른 단위(auto, raw, 원 …)다.
func (s *Server) compare(ctx context.Context, c map[string]any, unit string) (map[string]any, error) {
	ids, _ := c["sources"].([]any)
	var srcs []source
	missing, unread := 0, 0
	for _, x := range ids {
		sc, err := s.findCard(ctx, fmt.Sprint(x))
		if err != nil || fmt.Sprint(sc["kind"]) != "table" || canvas.IsDocTable(fmt.Sprint(sc["table_id"])) {
			missing++
			continue
		}
		t, err := s.tool(ctx, "get_filing_table", map[string]any{"tableId": fmt.Sprint(sc["table_id"]), "maxRows": 200})
		if err != nil { // 정정되었거나 없어진 표 하나 때문에 그림 전체를 버리지 않는다
			unread++
			continue
		}
		srcs = append(srcs, readSource(sc, t))
	}
	// 이름이 겹치면(같은 회사의 다른 기간) 기간을 붙여 가른다.
	names := map[string]int{}
	for _, sr := range srcs {
		names[sr.name]++
	}
	for i := range srcs {
		if names[srcs[i].name] > 1 && srcs[i].period != "" {
			srcs[i].name += " " + srcs[i].period
		}
	}
	used := map[string]int{} // 그래도 겹치면 순번을 붙인다(같은 이름은 같은 색이 되므로)
	for i := range srcs {
		used[srcs[i].name]++
		if n := used[srcs[i].name]; n > 1 {
			srcs[i].name += fmt.Sprintf(" (%d)", n)
		}
	}
	out := map[string]any{"title": "비교 그림"}
	if len(srcs) < 2 {
		out["note"] = "그림으로 비교하려면 이 카드에 묶인 공시 표 2장 이상을 읽을 수 있어야 합니다."
		if unread > 0 {
			out["note"] = fmt.Sprintf("%s 묶인 표 %d장은 telescope 에서 읽지 못했습니다.", out["note"], unread)
		}
		return map[string]any{"chart": out}, nil
	}
	// 둘 넘는 표에 함께 있는 계정만, 첫 표의 순서대로 쓴다(주당 금액·주식 수·비율은 금액과 섞지 않는다).
	count := map[string]int{}
	for _, sr := range srcs {
		for _, k := range sr.order {
			count[k]++
		}
	}
	var keys []string
	seen := map[string]bool{}
	skipped := 0
	for _, sr := range srcs {
		for _, k := range sr.order {
			if seen[k] || count[k] < 2 {
				continue
			}
			seen[k] = true
			if report.KeepUnit(sr.labels[k]) {
				skipped++
				continue
			}
			keys = append(keys, k)
		}
	}
	if len(keys) == 0 {
		out["note"] = "묶인 표들의 고른 행 가운데 이름이 같은 계정이 없어 그림을 그리지 않았습니다."
		return map[string]any{"chart": out}, nil
	}
	more := 0
	if len(keys) > maxCompareRows {
		more = len(keys) - maxCompareRows
		keys = keys[:maxCompareRows]
	}
	// 단위: 모두 금액이면 원으로 맞춘 뒤 고른 단위로, 하나라도 금액이 아니면 단위가 모두 같을 때만 그대로 그린다.
	money := true
	for _, sr := range srcs {
		if sr.mult == 0 {
			money = false
		}
	}
	label, div := "", 1.0
	if money {
		big := 0.0
		for _, sr := range srcs {
			for _, k := range keys {
				if v, ok := sr.values[k]; ok {
					big = math.Max(big, math.Abs(v*sr.mult))
				}
			}
		}
		target := unit
		if _, ok := wonUnits[target]; !ok { // auto, raw, 모르는 값
			target = "원"
			if big >= 1e10 {
				target = "억원"
			} else if big >= 1e7 {
				target = "백만원"
			}
			if unit == "raw" && sameUnit(srcs) && wonUnits[srcs[0].unit] > 0 {
				target = srcs[0].unit
			}
		}
		label, div = target, wonUnits[target]
	} else if sameUnit(srcs) {
		label = srcs[0].unit
	} else {
		out["note"] = "묶인 표들의 단위가 서로 달라 그림으로 맞춰 그리지 않았습니다."
		return map[string]any{"chart": out}, nil
	}
	sp := &report.Spec{ChartType: "bars", UnitLabel: label}
	for _, k := range keys {
		sp.Labels = append(sp.Labels, srcs[firstWith(srcs, k)].labels[k])
	}
	for _, sr := range srcs {
		se := report.Series{Name: sr.name, Format: "amount", Mark: "bar", Axis: "left"}
		for _, k := range keys {
			var p report.Point
			if v, ok := sr.values[k]; ok {
				x := v
				if money {
					x = v * sr.mult / div
				}
				p.Value = &x
			}
			se.Points = append(se.Points, p)
		}
		sp.Series = append(sp.Series, se)
	}
	out["svg"] = report.Draw(sp)
	var lg []map[string]string // 범례는 표 이름 그대로(단위는 위에 한 번만 적는다)
	for i, sr := range sp.Series {
		lg = append(lg, map[string]string{"name": sr.Name, "color": report.ColorOf(i)})
	}
	out["legend"] = lg
	out["sub"] = unitText(label)
	var notes []string
	if more > 0 {
		notes = append(notes, fmt.Sprintf("맞춘 계정이 많아 앞의 %d개만 그렸습니다(%d개 더 있음).", maxCompareRows, more))
	}
	if skipped > 0 {
		notes = append(notes, "주당 금액·주식 수·비율 계정은 금액과 단위가 달라 그리지 않았습니다.")
	}
	if missing > 0 {
		notes = append(notes, fmt.Sprintf("묶인 표 %d장은 페이지에 없어 뺐습니다.", missing))
	}
	if unread > 0 {
		notes = append(notes, fmt.Sprintf("묶인 표 %d장은 telescope 에서 읽지 못해 뺐습니다.", unread))
	}
	notes = append(notes, "계정은 이름으로 맞췄습니다. 회사마다 계정 이름이 다르면 빠질 수 있습니다.")
	out["missing"] = strings.Join(notes, " ")
	return map[string]any{"chart": out}, nil
}

// clean 은 그림(XML)에 쓸 수 없는 제어 문자를 뺀다.
func clean(s string) string {
	return strings.Map(func(r rune) rune {
		if r < 0x20 && r != '\t' && r != '\n' || r == 0xFFFE || r == 0xFFFF {
			return -1
		}
		return r
	}, s)
}

func sameUnit(srcs []source) bool {
	for _, sr := range srcs[1:] {
		if strings.ReplaceAll(sr.unit, " ", "") != strings.ReplaceAll(srcs[0].unit, " ", "") {
			return false
		}
	}
	return true
}

func firstWith(srcs []source, k string) int {
	for i, sr := range srcs {
		if _, ok := sr.labels[k]; ok {
			return i
		}
	}
	return 0
}

// readSource 는 표 카드 하나에서 고른 행(없으면 표 전체)의 첫 고른 열 값을 읽는다.
func readSource(card, t map[string]any) source {
	str := func(m map[string]any, k string) string {
		if v, ok := m[k]; ok && v != nil {
			return strings.TrimSpace(fmt.Sprint(v))
		}
		return ""
	}
	col := 0 // 카드에서 고른 기간 열, 없으면 첫 고른 열
	if v, ok := card["period_col"]; ok && v != nil {
		col = num(v)
	} else if cs, _ := card["cols"].([]any); len(cs) > 0 {
		col = num(cs[0])
	}
	pick := map[int]bool{}
	if rs, _ := card["rows"].([]any); len(rs) > 0 {
		for _, r := range rs {
			pick[num(r)] = true
		}
	}
	unit := str(t, "unit")
	sr := source{unit: unit, mult: wonUnits[strings.ReplaceAll(unit, " ", "")], values: map[string]float64{}, labels: map[string]string{}}
	colName := ""
	if names, _ := t["cols"].([]any); col < len(names) && names[col] != nil {
		colName = fmt.Sprint(names[col])
	}
	parts := []string{}
	for _, x := range []string{str(t, "company"), colName, str(t, "basis")} {
		if x != "" {
			parts = append(parts, x)
		}
	}
	sr.name = clean(strings.Join(parts, " "))
	sr.period = str(t, "period")
	rows, _ := t["rows"].([]any)
	for i, x := range rows {
		r, _ := x.(map[string]any)
		if r == nil {
			continue
		}
		no := i
		if v, ok := r["r"]; ok && v != nil {
			no = num(v)
		}
		if len(pick) > 0 && !pick[no] {
			continue
		}
		vs, _ := r["values"].([]any)
		if col >= len(vs) {
			continue
		}
		f, ok := vs[col].(float64)
		if !ok {
			continue
		}
		label := str(r, "label")
		k := accountKey(label)
		if k == "" {
			continue
		}
		if _, dup := sr.values[k]; dup {
			continue
		}
		sr.values[k] = f
		sr.labels[k] = clean(shortLabel(label))
		sr.order = append(sr.order, k)
	}
	return sr
}
