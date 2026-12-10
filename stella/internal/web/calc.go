package web

// 계산 카드: 페이지에는 계산 규격(spec)만 있고, 볼 때마다 stella 가 telescope 의 값으로 다시 계산한다.
// 그림은 보고서와 같은 길(calc.Run → report.CalcSpec → report.Draw)로 그려 내려준다. telescope 토큰은 화면에 넘기지 않는다.

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"strings"
	"time"

	"stella/internal/calc"
	"stella/internal/report"
)

// calcLine 은 사내 자료 폴더 안 파일 path 의 line 번째 줄을 읽는다. 지금 정해 둔 폴더를 읽을 때마다 묻는다.
func (s *Server) calcLine(path string, line int) (string, error) {
	if s.o.CalcInternal != nil {
		return s.o.CalcInternal(path, line)
	}
	dir := s.o.Dir()
	if dir == "" {
		return "", errors.New("사내 자료 폴더가 정해져 있지 않아 사내 자료 값을 읽지 못합니다. /folder 로 폴더를 정해 주세요")
	}
	text, err := s.o.ReadFile(dir, path)
	if err != nil {
		return "", err
	}
	lines := strings.Split(strings.TrimRight(text, "\n"), "\n")
	if line < 1 || line > len(lines) {
		return "", errors.New(path + " 에 그 줄이 없습니다. 파일이 바뀌었을 수 있습니다")
	}
	return strings.TrimRight(lines[line-1], "\r"), nil
}

var calcBadge = map[string]string{
	calc.KindMetric: "주요 지표", calc.KindCell: "공시 표 칸", calc.KindDocCell: "원문 표 칸", calc.KindNumber: "직접 넣은 값", calc.KindInternal: "사내 자료",
}

// calcCard 는 계산 카드의 내용(그림, 표, 식, 계산에 쓴 값)을 만든다. 같은 규격은 잠시 기억해 두고 다시 쓴다.
func (s *Server) calcCard(ctx context.Context, c map[string]any) (map[string]any, error) {
	if s.o.Calc == nil {
		return nil, errors.New("계산 카드를 계산할 준비가 되지 않았습니다")
	}
	raw, err := json.Marshal(c["spec"])
	if err != nil || c["spec"] == nil {
		return nil, errors.New("이 계산 카드에는 계산 규격이 없습니다")
	}
	key := "calc" + string(raw)
	s.mu.Lock()
	v, hit := s.cache[key]
	s.mu.Unlock()
	if hit && time.Since(v.at) < cacheFor {
		return v.val, nil
	}
	sp, err := calc.Parse(raw)
	if err != nil {
		return nil, err
	}
	r, err := s.o.Calc(ctx, sp, calc.Options{Internal: s.calcLine})
	if err != nil {
		return nil, err
	}
	out := map[string]any{"calc": calcView(r)}
	if !r.HasInternal() { // 사내 자료 값은 이 컴퓨터의 파일이라 바뀌면 바로 보이도록 기억해 두지 않는다
		s.mu.Lock()
		s.cache[key] = cached{at: time.Now(), val: out}
		s.mu.Unlock()
	}
	return out, nil
}

// calcView 는 계산 결과를 화면이 그대로 그릴 모양으로 바꾼다.
func calcView(r *calc.Result) map[string]any {
	out := map[string]any{"title": r.Title}
	cs := report.CalcSpec(r) // 계열이 많으면 r.Warnings 에 알림을 더하므로 경고보다 먼저 부른다
	if cs != nil {
		if svg := report.Draw(cs); svg != "" {
			out["svg"] = svg
			out["legend"] = legend(cs)
		} else {
			out["note"] = "그릴 값이 없습니다."
		}
		out["sub"] = cs.Subtitle
		if cs.UnitLabel != "" {
			out["sub"] = cs.Subtitle + " · 그림의 금액 " + cs.UnitLabel
		}
	} else {
		sub := "stella 계산"
		if cos := r.Companies(); len(cos) > 0 {
			sub += " · " + strings.Join(cos, ", ")
		}
		out["sub"] = sub
	}

	// 표: 줄(회사별) × 기간. 모두 값 하나인 계산은 기간 대신 "값"이다.
	head := make([]string, 0, len(r.Labels))
	for _, l := range r.Labels {
		if l == "" {
			l = "값"
		}
		head = append(head, l)
	}
	var rows, exprs, preview []map[string]any
	for _, row := range r.Rows {
		exprs = append(exprs, map[string]any{"name": row.Name, "expr": row.Expr, "format": row.Format})
		var order []string
		by := map[string]map[string]calc.Cell{}
		for _, c := range row.Cells {
			if by[c.Company] == nil {
				by[c.Company] = map[string]calc.Cell{}
				order = append(order, c.Company)
			}
			by[c.Company][c.Label] = c
		}
		var last []map[string]any
		for _, co := range order {
			name := row.Name
			if co != "" {
				name = co + " " + row.Name
			}
			cells := make([]map[string]any, 0, len(r.Labels))
			var lastCell *calc.Cell
			for _, l := range r.Labels {
				c, ok := by[co][l]
				if !ok {
					cells = append(cells, map[string]any{"v": ""})
					continue
				}
				x := map[string]any{"v": c.Display}
				if len(c.Cites) > 0 {
					x["cites"] = c.Cites
				}
				if len(c.Inputs) > 0 {
					x["inputs"] = c.Inputs
				}
				cells = append(cells, x)
				if c.Value != nil {
					cc := c
					lastCell = &cc
				}
			}
			rows = append(rows, map[string]any{"name": name, "row": row.Name, "company": co, "cells": cells})
			if lastCell != nil {
				last = append(last, map[string]any{"company": co, "label": lastCell.Label, "v": lastCell.Display})
			}
		}
		preview = append(preview, map[string]any{"name": row.Name, "last": last})
	}
	var inputs []map[string]any
	internal, remote := false, false
	for i, in := range r.Inputs {
		x := map[string]any{"n": i, "var": in.Var, "company": in.Company, "label": in.Label, "v": in.Display,
			"source": in.Source, "kind": in.Kind, "badge": calcBadge[in.Kind]}
		if in.Cite != "" {
			x["cite"] = in.Cite
		}
		if in.TableID != "" {
			x["tableId"] = in.TableID
		}
		internal = internal || in.Kind == calc.KindInternal
		remote = remote || in.Kind == calc.KindMetric || in.Kind == calc.KindCell || in.Kind == calc.KindDocCell
		inputs = append(inputs, x)
	}
	out["head"], out["rows"], out["exprs"], out["preview"], out["inputs"] = head, rows, exprs, preview, inputs
	if len(r.Warnings) > 0 {
		out["warnings"] = r.Warnings
	}
	if internal {
		out["internal"] = true
	}
	if remote { // telescope 에서 읽은 값이 하나라도 있을 때만 화면이 "telescope 에서 다시 읽어" 라고 적는다
		out["remote"] = true
	}
	return out
}

// tryCalc 는 계산 규격을 검사하고 한 번 계산해 본다. 화면이 그릴 모양(calcView)을 돌려준다.
// 사내 자료가 든 계산은 기억해 두지 않는다(calcCard 와 같다).
func (s *Server) tryCalc(ctx context.Context, spec json.RawMessage) (map[string]any, error) {
	if len(strings.TrimSpace(string(spec))) == 0 || string(spec) == "null" {
		return nil, errors.New("계산할 내용을 정하지 못했습니다. 값과 식을 골라 주세요")
	}
	if _, err := calc.Parse(spec); err != nil {
		return nil, err
	}
	out, err := s.calcCard(ctx, map[string]any{"spec": spec})
	if err != nil {
		return nil, fmt.Errorf("계산해 보니 오류가 있습니다: %w", err)
	}
	return out["calc"].(map[string]any), nil
}

// calcPreview 는 카드로 올리기 전에 비교·시각화를 미리 계산해 보여 준다. 페이지는 바꾸지 않는다.
func (s *Server) calcPreview(ctx context.Context, r *http.Request) (map[string]any, error) {
	var in struct {
		Spec json.RawMessage `json:"spec"`
	}
	if err := readBody(r, &in); err != nil {
		return nil, err
	}
	view, err := s.tryCalc(ctx, in.Spec)
	if err != nil {
		return nil, err
	}
	return map[string]any{"calc": view}, nil
}
