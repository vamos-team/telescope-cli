package web

import (
	"context"
	"errors"
	"strings"
	"testing"

	"stella/internal/report"
)

func TestDashParams(t *testing.T) {
	kind, req, ok := dashParams("v2:perf_combo:KT:q:separate:bil")
	if !ok || kind != "perf_combo" || req["company"] != "KT" || req["period"] != "q" || req["basis"] != "separate" || req["unit"] != "bil" {
		t.Fatalf("v2 번호를 잘못 읽었습니다: %v %v", kind, req)
	}
	if _, req, ok := dashParams("v2:cf_act:SKT:q:consolidated:eok"); !ok || req["period"] != "y" {
		t.Fatalf("연간 전용 그림은 연간으로 받아야 합니다: %v", req)
	}
	for _, p := range []string{"kpis", "op_bridge", "v2:perf_combo:삼성:y:consolidated:eok", "v2:perf_combo:KT:y", "v2:perf_combo:KT:y:consolidated:won"} {
		if _, _, ok := dashParams(p); ok {
			t.Errorf("%q 는 그리지 않아야 합니다", p)
		}
	}
}

func TestAccountKey(t *testing.T) {
	if accountKey("Ⅰ. 영업수익") != accountKey("영업수익") || accountKey("영업이익(손실)") != accountKey("영업 이익") {
		t.Fatal("번호, 괄호, 띄어쓰기를 빼고 맞춰야 합니다")
	}
	if accountKey("손익 > 매출액") != accountKey("매출액") {
		t.Fatal("경로가 붙은 이름은 마지막 이름으로 맞춰야 합니다")
	}
}

func TestCompareChart(t *testing.T) {
	f := &fakePage{stamp: "s", cards: []any{
		map[string]any{"card_id": "a", "kind": "table", "table_id": "A", "rows": []any{0.0, 1.0, 2.0}},
		map[string]any{"card_id": "b", "kind": "table", "table_id": "B", "cols": []any{1.0, 0.0}, "period_col": 0.0},
		map[string]any{"card_id": "bad", "kind": "table", "table_id": "X"},
		map[string]any{"card_id": "cmp", "kind": "compare", "sources": []any{"a", "b", "gone", "bad"}},
	}}
	tables := map[string]map[string]any{
		"A": {"company": "SKT", "unit": "원", "basis": "별도", "cols": []any{"당기", "전기"}, "rows": []any{
			map[string]any{"r": 0.0, "label": "영업수익", "values": []any{1.2e13, 1.3e13}},
			map[string]any{"r": 1.0, "label": "기본주당이익", "values": []any{1836.0, 5923.0}},
			map[string]any{"r": 2.0, "label": "영업이익(손실)", "values": []any{1e12, 2e12}},
			map[string]any{"r": 3.0, "label": "고르지 않은 행", "values": []any{1.0, 1.0}},
		}},
		"B": {"company": "KT", "unit": "백만원", "basis": "별도", "cols": []any{"당기", "전기"}, "rows": []any{
			map[string]any{"label": "Ⅰ. 영업수익", "values": []any{19324000.0, 1.0}},
			map[string]any{"label": "기본 주당이익", "values": []any{3000.0, 1.0}},
			map[string]any{"label": "영업이익", "values": []any{800000.0, 1.0}},
			map[string]any{"label": "고르지 않은 행", "values": []any{9.0, 1.0}},
		}},
	}
	s, err := Start(Options{ID: "L12345678", Page: f, Dir: func() string { return "" }, ReadFile: func(dir, rel string) (string, error) { return "", nil },
		Tool: func(ctx context.Context, name string, args map[string]any) (map[string]any, error) {
			if args["tableId"] == "X" {
				return nil, errors.New("정정된 표입니다")
			}
			return tables[args["tableId"].(string)], nil
		},
	})
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()
	out, err := s.card(context.Background(), "cmp", "auto")
	if err != nil {
		t.Fatal(err)
	}
	ch := out["chart"].(map[string]any)
	svg, _ := ch["svg"].(string)
	if !strings.Contains(svg, "<svg") || ch["sub"] != "단위 억원" {
		t.Fatalf("억원으로 그린 그림이 있어야 합니다: %v", ch["sub"])
	}
	// 원 단위 1.2e13 과 백만원 단위 19,324,000 은 억원으로 120,000 과 193,240 이다.
	if !strings.Contains(svg, "120,000") || !strings.Contains(svg, "193,240") {
		t.Fatalf("단위를 원으로 맞춘 뒤 억원으로 바꿔야 합니다:\n%s", svg)
	}
	if strings.Contains(svg, "주당") || strings.Contains(svg, "고르지 않은") {
		t.Fatal("주당 금액 행과 고르지 않은 행은 그리지 않아야 합니다")
	}
	miss, _ := ch["missing"].(string)
	if !strings.Contains(miss, "주당 금액") || !strings.Contains(miss, "1장은 페이지에 없어") || !strings.Contains(miss, "1장은 telescope 에서 읽지 못해") {
		t.Fatalf("뺀 것을 알려야 합니다: %s", miss)
	}
	if lg := ch["legend"].([]map[string]string); len(lg) != 2 || lg[0]["name"] != "SKT 당기 별도" {
		t.Fatalf("범례가 맞지 않습니다: %v", lg)
	}
	out, _ = s.card(context.Background(), "cmp", "조원")
	if out["chart"].(map[string]any)["sub"] != "단위 조원" {
		t.Fatal("고른 단위로 그려야 합니다")
	}
}

func TestDashChart(t *testing.T) {
	f := &fakePage{stamp: "s", cards: []any{
		map[string]any{"card_id": "d", "kind": "dash", "panel": "v2:perf_combo:KT:y:consolidated:eok"},
		map[string]any{"card_id": "o", "kind": "dash", "panel": "op_bridge"},
	}}
	var got []map[string]any
	v := 10.0
	s, err := Start(Options{ID: "L12345678", Page: f, Dir: func() string { return "" }, ReadFile: func(dir, rel string) (string, error) { return "", nil },
		Tool: func(ctx context.Context, name string, args map[string]any) (map[string]any, error) { return nil, nil },
		Chart: func(ctx context.Context, req map[string]any) (*report.Spec, error) {
			got = append(got, req)
			return &report.Spec{ChartType: "bars", Title: "KT 매출", Subtitle: "KT 연결 · 연간", UnitLabel: "억원", Labels: []string{"2025"},
				Series: []report.Series{{Name: "매출", Format: "amount", Mark: "bar", Points: []report.Point{{Value: &v}}}}}, nil
		},
	})
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()
	for i := 0; i < 2; i++ {
		out, err := s.card(context.Background(), "d", "")
		if err != nil {
			t.Fatal(err)
		}
		ch := out["chart"].(map[string]any)
		if ch["title"] != "KT 매출" || ch["sub"] != "KT 연결 · 연간 · 단위 억원" || !strings.Contains(ch["svg"].(string), "<svg") {
			t.Fatalf("그림이 맞지 않습니다: %v", ch)
		}
	}
	if len(got) != 1 || got[0]["company"] != "KT" {
		t.Fatalf("한 번만 받아 두고 다시 써야 합니다: %v", got)
	}
	out, _ := s.card(context.Background(), "o", "")
	if n, _ := out["chart"].(map[string]any)["note"].(string); !strings.Contains(n, "웹 화면") || len(got) != 1 {
		t.Fatal("웹 화면이 계산하는 칸은 받지 않고 그렇다고 알려야 합니다")
	}
}

// 주요 지표 전년 대비 증감은 해마다의 값과 한 해 앞과의 증감을 표로 만든다. 금액은 증감률, 비율은 차이다.
func TestHeatTable(t *testing.T) {
	f := func(v float64) *float64 { return &v }
	sp := &report.Spec{Labels: []string{"2024", "2025"}, UnitLabel: "억원", Series: []report.Series{
		{Name: "영업이익", Points: []report.Point{{Value: f(100)}, {Value: f(70)}}},
		{Name: "부채비율", Format: "percent", Points: []report.Point{{Value: f(150)}, {Value: f(152)}}},
		{Name: "현금", Points: []report.Point{{Value: nil}, {Value: f(5)}}},
	}}
	rows := heat(sp)["rows"].([]map[string]any)
	op := rows[0]["cells"].([]map[string]any)[1]
	if op["v"] != "70" || op["ch"] != "-30.0%" || op["up"] != false || op["lv"] != 3 || rows[0]["unit"] != "억원" {
		t.Errorf("영업이익 = %v %v", op, rows[0]["unit"])
	}
	if r := rows[1]["cells"].([]map[string]any)[1]; r["ch"] != "+2.0%p" || r["lv"] != 1 || rows[1]["unit"] != "" {
		t.Errorf("부채비율 = %v", r)
	}
	if c := rows[2]["cells"].([]map[string]any); c[0]["v"] != "" || c[1]["ch"] != nil {
		t.Errorf("빈 해 = %v", c)
	}
}
