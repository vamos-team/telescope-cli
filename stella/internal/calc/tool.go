package calc

import (
	"context"
	"encoding/json"
	"math"

	"stella/internal/api"
	"stella/internal/tool"
)

// Note 는 계산 결과를 쓰는 법이다. 도구 결과에 붙는다.
const Note = "값은 도구가 출처(telescope 지표와 표, 직접 넣은 값, 사내 자료)에서 읽어 계산했습니다. 답에는 cells 의 display 를 그대로 쓰고, 근거는 그 칸의 cites(공시 표 칸)를 붙입니다. " +
	"cite 가 없는 주요 지표 값은 inputs 의 tableId 로 get_filing_table 을 열어 행을 찾은 뒤 근거 표시를 답니다. " +
	"derived 가 붙은 입력은 telescope 가 다른 값으로 계산한 값이라 그 값이 든 표 칸이 없습니다. 근거 표시를 붙이지 말고, derivedFrom 의 표는 말로만 출처로 적습니다(그 표의 칸을 근거로 달지 않습니다). " +
	"원문 표 칸(kind doc_cell)은 [표번호#r행c열] 근거 표시를 쓰지 않고 source 의 원문 표 이름과 행·열 이름으로 출처를 적으며, 페이지에는 그 행을 고른 원문 표 카드로 올립니다. " +
	"직접 넣은 값(kind number)과 사내 자료(kind internal)는 답에서 그렇다고 밝힙니다. 결과의 숫자를 다시 계산하거나 반올림을 바꾸지 않습니다."

// Tool 은 도구 결과다. 크지 않게 줄인다.
func (r *Result) Tool() map[string]any {
	rows := make([]map[string]any, 0, len(r.Rows))
	for _, row := range r.Rows {
		cells := make([]map[string]any, 0, len(row.Cells))
		for _, c := range row.Cells {
			m := map[string]any{"display": c.Display}
			if c.Company != "" {
				m["company"] = c.Company
			}
			if c.Label != "" {
				m["period"] = c.Label
			}
			if c.Value != nil {
				m["value"] = round(*c.Value, row.Format)
			}
			if len(c.Cites) > 0 {
				m["cites"] = c.Cites
			}
			cells = append(cells, m)
		}
		rows = append(rows, map[string]any{"name": row.Name, "expr": row.Expr, "format": row.Format, "cells": cells})
	}
	inputs := make([]map[string]any, 0, len(r.Inputs))
	for _, in := range r.Inputs {
		m := map[string]any{"var": in.Var, "display": in.Display, "source": in.Source, "kind": in.Kind}
		if in.Company != "" {
			m["company"] = in.Company
		}
		if in.Label != "" {
			m["period"] = in.Label
		}
		switch {
		case in.Cite != "":
			m["cite"] = in.Cite
		case in.Derived:
			m["derived"] = "telescope 가 계산한 값이라 근거 칸이 없습니다"
			if len(in.DerivedFrom) > 0 {
				m["derivedFrom"] = in.DerivedFrom
			}
		case in.TableID != "":
			m["tableId"] = in.TableID
		}
		inputs = append(inputs, m)
	}
	out := map[string]any{"title": r.Title, "rows": rows, "inputs": inputs, "note": Note}
	if len(r.Labels) > 0 {
		out["periods"] = r.Labels
	}
	if len(r.Warnings) > 0 {
		out["warnings"] = r.Warnings
	}
	if r.Chart != nil {
		out["chart"] = map[string]any{"type": r.Chart.Type, "title": r.Chart.Title}
	}
	if r.HasInternal() {
		out["internal"] = "사내 자료 값이 들어 있습니다. 이 결과는 telescope 페이지의 메모나 카드에 적지 않습니다."
	}
	return out
}

// round 는 도구 결과의 숫자를 줄인다. 금액(원)은 정수로, 그 밖은 소수 넷째 자리까지다.
func round(v float64, format string) float64 {
	if format == FormatAmount {
		return math.Round(v)
	}
	return math.Round(v*1e4) / 1e4
}

// Description 은 calculate 도구의 설명이다. 보고서 칸 설명 등에서 다시 쓸 수 있다.
const Description = "숫자를 계산합니다. 비율, 성장률, 차이, 합계, 연평균 성장률(CAGR), 비중처럼 값으로 다른 값을 내야 할 때는 머릿속으로 계산하지 말고 꼭 이 도구를 씁니다. " +
	"값의 출처(vars)와 식(rows)만 주면 도구가 값을 직접 읽어(telescope 지표와 표는 telescope 에서, 사내 자료는 이 컴퓨터에서) 정확히 계산하고, 식·쓴 값·근거·읽기 좋은 단위를 돌려줍니다. 부작용은 없습니다.\n" +
	"vars: 이름(영문자로 시작, 영문자·숫자·_ 20자 이내) → 출처 하나. 최대 8개. 출처는 다섯 가운데 하나입니다.\n" +
	"- metric: telescope 주요 지표. {\"metric\":\"rev\", \"companies\":[\"SKT\",\"KT\",\"LGU+\"], \"from\":\"2021\", \"to\":\"2025\", \"freq\":\"year\", \"basis\":\"consolidated\"}. " +
	"지표 이름은 list_metric_keys 로 확인합니다. companies 를 비우면 telescope 의 상장사 전부입니다(최대 4곳, 넘으면 골라 넣습니다), freq 는 year(기본, 연간) 또는 quarter(분기, from·to 는 \"2025Q1\" 모양), basis 는 consolidated(연결, 기본) 또는 separate(별도). 기간은 24개까지입니다.\n" +
	"- cell: 공시 표 칸 하나. {\"cell\":{\"tableId\":\"20260318000532:D320000\", \"row\":12, \"col\":0}}. row 는 get_filing_table 결과의 행 번호 r, col 은 cols 순서(0부터)입니다. 값과 단위는 표에서 읽고, 근거 표시가 붙습니다. \"#\"이 든 원문 표는 doc_cell 로 넣습니다.\n" +
	"- doc_cell: 원문 표(공시 원문·IR 자료 안의 표, get_document_table 로 읽는 표) 칸 하나. {\"doc_cell\":{\"tableId\":\"dart:20261116002081#t341\", \"row\":1, \"col\":3, \"text\":\"115,000\"}}. row 는 get_document_table 결과 행의 r(표 전체에서의 행 번호, 0 은 머리 행이라 1부터), col 은 그 행 cells 의 순번(0부터, 첫 칸은 보통 이름)입니다. text 에는 그 칸의 글을 그대로 꼭 넣습니다. 도구가 그 칸을 다시 읽어 text 와 맞는지 확인하고 숫자로 바꾸며(쉼표·괄호 음수·△·− 음수·끝의 % 를 받음), 단위는 표의 unit 을 씁니다. 검산하지 않은 원문 값이라 결과에 그렇다는 알림이 붙습니다. 문서에서 읽은 숫자는 number 가 아니라 이것으로 넣습니다.\n" +
	"- number: 사용자가 대화에서 직접 말한 숫자(계획, 가정)만 씁니다. 문서나 표에서 읽은 숫자를 옮겨 적지 않습니다(그런 값은 cell, doc_cell 로 넣습니다). {\"number\":1.2, \"unit\":\"조원\", \"note\":\"사용자가 말한 내년 매출 목표\"}. note 는 꼭 넣고, unit 은 원·천원·백만원·억원·십억원·조원·%·배 가운데 하나이거나 비웁니다. 결과에 \"직접 넣은 값\"으로 보입니다.\n" +
	"- internal: 사내 자료 파일의 한 줄. {\"internal\":{\"path\":\"사업계획.csv\", \"line\":3, \"text\":\"1,234\"}, \"unit\":\"백만원\"}. read_internal_file 로 읽은 줄 번호와, 그 줄에 실제로 있는 숫자 글을 그대로 넣습니다(쉼표·괄호 음수 허용. CSV·TSV 는 그 칸의 값 그대로). 사내 자료 폴더를 정했을 때만 되고, 이 값은 telescope 로 보내지 않습니다.\n" +
	"rows: 계산할 줄, 최대 6줄. {\"name\":\"영업이익률\", \"expr\":\"op / rev * 100\", \"format\":\"percent\"}. name 40자, expr 200자 안. " +
	"format 은 amount(금액), percent(%), number(일반 수), times(배)이고, amount 는 식의 결과가 금액, 나머지는 금액이 아니어야 합니다(금액÷금액은 비율).\n" +
	"식: 숫자, 값 이름, + - * /, 괄호, 단항 -, 함수. 금액은 모두 원으로 바꿔 계산하므로 단위를 맞추려고 곱하지 않습니다. 금액과 비율은 더하거나 뺄 수 없습니다. " +
	"단위가 %인 값(metric·cell·doc_cell·number·internal)과 growth·yoy·cagr·share 의 결과는 퍼센트 포인트 그대로입니다(5% 는 0.05 가 아니라 5). 금액에 곱하거나 1에 더할 때는 꼭 100으로 나눕니다. 예: rev * (1 + g / 100), goal * pct / 100. " +
	"함수는 회사마다 기간을 따라 계산합니다: growth(x) 직전 기간 대비 증감률(%), yoy(x) 전년 같은 기간 대비 증감률(%), diff(x) 직전 기간과의 차, lag(x, n) n 기간 앞 값(n 1~8), " +
	"cagr(x) 처음과 마지막 값으로 낸 연평균 성장률(%), sum(x)·avg(x) 기간 합계·평균, share(a, b) a 가 b 에서 차지하는 비중(a/b×100). " +
	"metric 값은 (회사, 기간) 칸마다 계산하고, cell·doc_cell·number·internal 값은 모든 칸에 퍼집니다. 한쪽에 없는 칸이나 0으로 나눈 칸은 0이 아니라 값 없음이 됩니다.\n" +
	"예: {\"title\":\"3사 영업이익률\", \"vars\":{\"rev\":{\"metric\":\"rev\",\"from\":\"2021\",\"to\":\"2025\"}, \"op\":{\"metric\":\"op\",\"from\":\"2021\",\"to\":\"2025\"}}, " +
	"\"rows\":[{\"name\":\"영업이익률\",\"expr\":\"op / rev * 100\",\"format\":\"percent\"}, {\"name\":\"매출 성장률\",\"expr\":\"growth(rev)\",\"format\":\"percent\"}, {\"name\":\"매출 5년 CAGR\",\"expr\":\"cagr(rev)\",\"format\":\"percent\"}]}\n" +
	"결과: rows 의 칸마다 display(읽기 좋은 글, 금액은 \"17조 992억원\" 모양)와 value(금액은 원), cites(공시 표 칸 근거)가 있고, inputs 에 쓴 값과 출처가 있습니다. " +
	"답에는 display 를 그대로 쓰고 숫자를 다시 계산하지 않습니다. 근거는 inputs 의 cite 를 붙이고, cite 가 없는 주요 지표 값은 tableId 로 get_filing_table 을 열어 행을 찾아 붙입니다. " +
	"derived 가 붙은 입력(telescope 가 계산한 값)은 근거 칸이 없으니 근거 표시 없이 말로 출처를 적습니다. warnings 가 있으면 답에서 함께 알립니다."

// Tools 는 calculate 도구를 돌려준다.
func Tools(c *api.Client, o Options) []tool.Tool {
	obj := map[string]any{"type": "object"}
	return []tool.Tool{{
		Name:        "calculate",
		Description: Description,
		Schema: tool.Object(map[string]any{
			"title": tool.Prop("string", "계산의 제목입니다. 80자 안입니다."),
			"vars":  map[string]any{"type": "object", "description": "값 이름 → 출처(metric, cell, doc_cell, number, internal 가운데 하나). 최대 8개입니다.", "additionalProperties": obj},
			"rows": map[string]any{"type": "array", "description": "계산할 줄입니다. 최대 6줄입니다.", "items": tool.Object(map[string]any{
				"name":   tool.Prop("string", "줄 이름입니다. 40자 안입니다."),
				"expr":   tool.Prop("string", "식입니다. 200자 안입니다. 예: op / rev * 100, growth(rev), cagr(rev)"),
				"format": map[string]any{"type": "string", "enum": []string{FormatAmount, FormatPercent, FormatNumber, FormatTimes}, "description": "보이기 형식입니다. 비우면 금액은 amount, 그 밖은 number 입니다."},
			}, "name", "expr")},
			"chart": tool.Object(map[string]any{
				"type":  map[string]any{"type": "string", "enum": []string{"lines", "bars", "combo", "none"}, "description": "그림 모양입니다. 비우면 줄의 형식에 맞춰 정합니다."},
				"title": tool.Prop("string", "그림 제목입니다. 비우면 title 을 씁니다."),
			}),
		}, "vars", "rows"),
		Run: func(ctx context.Context, raw json.RawMessage) (any, error) {
			sp, err := Parse(raw)
			if err != nil {
				return nil, err
			}
			res, err := Run(ctx, c, sp, o)
			if err != nil {
				return nil, err
			}
			return res.Tool(), nil
		},
	}}
}
