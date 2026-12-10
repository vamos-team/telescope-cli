package view

import (
	"context"
	"strings"
	"testing"
)

var calcResult = map[string]any{
	"title":   "영업이익률",
	"periods": []any{"2024", "2025"},
	"rows": []any{map[string]any{"name": "영업이익률", "expr": "op / rev * 100", "format": "percent", "cells": []any{
		map[string]any{"company": "SKT", "period": "2024", "display": "10.0%"},
		map[string]any{"company": "SKT", "period": "2025", "display": "12.0%"},
		map[string]any{"company": "KT", "period": "2025", "display": "8.1%"},
	}}},
	"inputs": []any{
		map[string]any{"var": "op", "company": "SKT", "period": "2025", "display": "1조 3,200억원", "source": "주요 지표 영업이익", "kind": "metric", "tableId": "T-SKT"},
		map[string]any{"var": "plan", "display": "1조 3,000억원", "source": "사내 자료 · 계획.txt 2번째 줄", "kind": "internal"},
	},
	"warnings": []any{"KT 2024 값이 없습니다"},
	"internal": "사내 자료 값이 들어 있습니다.",
}

// 계산 카드는 규격으로 계산한 결과의 식, 표, 쓴 값을 보인다. 같은 규격은 한 번만 계산한다.
func TestCalcCard(t *testing.T) {
	spec := map[string]any{"title": "영업이익률", "vars": map[string]any{}, "rows": []any{}}
	f := &fakeSrc{cards: []any{map[string]any{"card_id": "k1", "kind": "calc", "title": "영업이익률", "spec": spec, "x": 0.0, "y": 0.0}}}
	src := f.source()
	var got []map[string]any
	src.Calc = func(_ context.Context, sp map[string]any) (map[string]any, error) {
		got = append(got, sp)
		return calcResult, nil
	}
	m := newModel(src, false)
	m.reload("")
	if len(got) != 1 || got[0]["title"] != "영업이익률" {
		t.Fatalf("계산 요청: %v", got)
	}
	s := strings.Join(m.detailLines(80), "\n")
	for _, want := range []string{"계산  영업이익률", "영업이익률 = op / rev * 100", "SKT 영업이익률", "10.0%", "12.0%", "KT 영업이익률", "—", "8.1%",
		"[주요 지표] op SKT 2025: 1조 3,200억원 — 주요 지표 영업이익 (표 T-SKT)", "[사내 자료] plan", "KT 2024 값이 없습니다", "이 컴퓨터에서만"} {
		if !strings.Contains(s, want) {
			t.Errorf("%q 가 없습니다:\n%s", want, s)
		}
	}
	if !strings.Contains(strings.Join(m.listLines(60, 10), "\n"), "계산") {
		t.Error("목록에 종류 이름이 없습니다")
	}
	m.reload("k1")
	if len(got) != 1 {
		t.Errorf("같은 규격을 다시 계산했습니다: %d", len(got))
	}
	// 좁은 화면에서도 줄이 넘치지 않는다.
	for _, w := range []int{80, 40, 24} {
		for _, l := range m.frame(w, 20) {
			if width(plain(l)) > w {
				t.Errorf("%d칸: 줄이 넘칩니다: %q", w, l)
			}
		}
	}
	if s := strings.Join(calcLines(calcResult, 24, false), "\n"); !strings.Contains(s, "앞의 기간 1개는 뺐습니다") {
		t.Errorf("좁은 표:\n%s", s)
	}
}

// Calc 가 없으면 calculate 도구를 부르고, 실패하면 이유를 보인다.
func TestCalcCardFallsBackToTool(t *testing.T) {
	f := &fakeSrc{cards: []any{map[string]any{"card_id": "k1", "kind": "calc", "title": "x", "spec": map[string]any{"rows": []any{}}}}}
	m := newModel(f.source(), false)
	m.src.Explain = func(err error) string { return err.Error() }
	m.reload("")
	if len(f.tools) != 1 || f.tools[0] != "calculate" {
		t.Fatalf("부른 도구: %v", f.tools)
	}
	if s := strings.Join(m.detailLines(60), "\n"); !strings.Contains(s, "계산하지 못했습니다: 모르는 도구") {
		t.Errorf("오류 표시:\n%s", s)
	}
	if s := strings.Join(calcLines(nil, 60, false), ""); !strings.Contains(s, "계산하는 중") {
		t.Error(s)
	}
}

// r 로 다시 읽을 때 계산이 실패하면(사내 자료 숫자가 바뀌는 등) 예전 결과를 남기지 않고 이유를 보인다.
func TestCalcCardStaleShowsError(t *testing.T) {
	spec := map[string]any{"title": "한도", "vars": map[string]any{}, "rows": []any{}}
	f := &fakeSrc{cards: []any{map[string]any{"card_id": "k1", "kind": "calc", "title": "한도", "spec": spec, "x": 0.0, "y": 0.0}}}
	src := f.source()
	fail := false
	src.Calc = func(_ context.Context, sp map[string]any) (map[string]any, error) {
		if fail {
			return nil, errTest("사내 자료 4번째 줄에 18 이 없습니다(지금 그 줄: 20%)")
		}
		return calcResult, nil
	}
	m := newModel(src, false)
	m.reload("")
	if s := strings.Join(m.detailLines(80), "\n"); !strings.Contains(s, "12.0%") {
		t.Fatalf("처음 계산:\n%s", s)
	}
	fail = true
	m.key(Key{R: 'r'})
	s := strings.Join(m.detailLines(80), "\n")
	if strings.Contains(s, "12.0%") || !strings.Contains(s, "지금 그 줄") {
		t.Errorf("예전 결과가 남았거나 이유가 없습니다:\n%s", s)
	}
}

type errTest string

func (e errTest) Error() string { return string(e) }
