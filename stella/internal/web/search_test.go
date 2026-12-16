package web

import (
	"context"
	"fmt"
	"net/url"
	"strings"
	"testing"
)

func TestPeriodTokens(t *testing.T) {
	cases := []struct {
		q     string
		words string
		want  string
	}{
		{"26", "", "2026"},
		{"2026", "", "2026"},
		{"영업이익 26년", "영업이익", "2026"},
		{"영업이익 26", "영업이익", "2026"}, // 공시가 있는 해(20~올해+1)는 다른 낱말과 함께여도 연도로 읽는다
		{"영업이익 19", "영업이익 19", ""},  // 그 밖의 두 자리 숫자는 회사나 분기가 없으면 검색어로 둔다
		{"KT 26", "KT", "2026"},
		{"26 3분기", "", "2026Q3"},
		{"3분기 26 매출", "매출", "2026Q3"},
		{"2026 1분기", "", "2026Q1"},
		{"2026 매출", "매출", "2026"},
		{"26년 매출", "매출", "2026"},
		{"2026년 매출", "매출", "2026"},
		{"2026Q1", "", "2026Q1"},
		{"26Q3 영업이익", "영업이익", "2026Q3"},
		{"1Q26 영업이익", "영업이익", "2026Q1"},
		{"26.1Q 영업이익", "영업이익", "2026Q1"},
		{"26년 1분기 매출", "매출", "2026Q1"},
		{"26년1분기 매출", "매출", "2026Q1"},
		{"1분기 매출", "매출", "Q1"},
		{"Q3 매출", "매출", "Q3"},
		{"3Q 매출", "매출", "Q3"},
		{"26.3월 매출", "매출", "2026Q1"},
		{"26.9월 매출", "매출", "2026Q3"},
		{"26.3 매출", "26.3 매출", ""}, // 두 자리 연도에 점·줄표로 달을 붙인 모양은 "월"이 있어야 기간이다
		{"2026-09 매출", "매출", "2026Q3"},
		{"2026.12 매출", "매출", "2026Q4"},
		{"SKT 손익계산서", "SKT 손익계산서", ""},
		{"주석 12", "주석 12", ""}, // 두 자리 숫자는 2015~2039 만 연도로 본다
		{"주석 15-1", "주석 15-1", ""},
		{"주석 17", "주석 17", ""},
		{"주석 25", "주석 25", ""},
		{"SKT 주석 25", "SKT 주석 25", ""}, // 회사가 있어도 "주석" 바로 뒤의 숫자는 기간이 아니다
		{"KT 주석 15-1 3분기", "KT 주석 15-1", "Q3"},
		{"IFRS 16", "IFRS 16", ""},
		{"K-IFRS 1116 리스", "K-IFRS 1116 리스", ""},
		{"IFRS 16 리스부채", "IFRS 16 리스부채", ""},
		{"제 26 기", "제 26 기", ""},
		{"리스부채 10.5", "리스부채 10.5", ""},
		{"30 리스", "30 리스", ""},
		{"영업이익", "영업이익", ""},
		{"리스부채 만기", "리스부채 만기", ""},
	}
	for _, c := range cases {
		w, p := splitPeriod(c.q, testCompanies)
		if strings.Join(w, " ") != c.words || p.String() != c.want {
			t.Errorf("%q: 낱말 %q 기간 %q, 바라는 것 %q %q", c.q, strings.Join(w, " "), p.String(), c.words, c.want)
		}
	}
}

func TestTableQuarter(t *testing.T) {
	cases := map[string]string{
		"2026-03-31": "2026Q1", "2026-06-30": "2026Q2", "2026-09-30": "2026Q3", "2025-12-31": "2025Q4",
		"2025": "2025Q4", "2026Q2": "2026Q2", "20260930": "2026Q3", "2026-01-01 ~ 2026-09-30": "2026Q3",
	}
	for in, want := range cases {
		y, q, ok := tableQuarter(in)
		if got := fmt.Sprintf("%dQ%d", y, q); !ok || got != want {
			t.Errorf("%q → %s %v, 바라는 것 %s", in, got, ok, want)
		}
	}
	if _, _, ok := tableQuarter(""); ok {
		t.Error("빈 기간을 읽었습니다")
	}
	if p, ok := parsePeriodParam("2026Q3"); !ok || p.String() != "2026Q3" {
		t.Errorf("period 값: %v %v", p, ok)
	}
	if _, ok := parsePeriodParam("영업이익"); ok {
		t.Error("기간이 아닌 값을 받았습니다")
	}
}

// searchServer 는 검색어마다 정해 둔 표를 돌려주는 화면을 띄우고, 부른 검색어를 남긴다.
func searchServer(t *testing.T, byQ map[string][]map[string]any) (*Server, *[]string) {
	t.Helper()
	var asked []string
	f := &fakePage{stamp: "s1"}
	s, err := Start(Options{ID: "L12345678", Page: f,
		Tool: func(ctx context.Context, name string, args map[string]any) (map[string]any, error) {
			if name == "list_coverage" { // 회사 목록은 telescope 가 준다
				return map[string]any{"catalog": []any{
					map[string]any{"company": "SKT", "name": "SK텔레콤"},
					map[string]any{"company": "KT", "name": "케이티"},
					map[string]any{"company": "LGU+", "name": "LG유플러스"},
				}}, nil
			}
			if name != "search_filing_tables" {
				return nil, fmt.Errorf("모르는 도구 %s", name)
			}
			if args["limit"] != searchLimit {
				t.Errorf("limit = %v", args["limit"])
			}
			q := args["q"].(string)
			asked = append(asked, q)
			items := byQ[q]
			if items == nil {
				items = []map[string]any{}
			}
			return map[string]any{"total": len(items), "tables": items}, nil
		},
		Dir:      func() string { return "" },
		ReadFile: func(dir, rel string) (string, error) { return "", nil },
	})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { s.Close() })
	return s, &asked
}

func tbl(id, period string) map[string]any {
	return map[string]any{"tableId": id, "company": "SKT", "title": "연결 손익계산서", "period": period,
		"hits": []any{map[string]any{"r": 3.0, "label": "영업이익"}}}
}

func ids(m map[string]any) string {
	var out []string
	for _, x := range m["tables"].([]any) {
		out = append(out, x.(map[string]any)["tableId"].(string))
	}
	return strings.Join(out, ",")
}

func search(t *testing.T, s *Server, q url.Values) map[string]any {
	t.Helper()
	code, m := call(t, s, "GET", "/api/search?"+q.Encode(), "", map[string]string{"X-Stella-Key": s.key})
	if code != 200 {
		t.Fatalf("%v: %d %v", q, code, m)
	}
	return m
}

func TestSearchPeriodFilter(t *testing.T) {
	op := []map[string]any{tbl("A", "2026-09-30"), tbl("B", "2026-06-30"), tbl("C", "2025-12-31"), tbl("D", "2026-03-31"), tbl("E", "")}
	s, asked := searchServer(t, map[string][]map[string]any{"영업이익": op, "SKT 영업이익": op})

	m := search(t, s, url.Values{"q": {"영업이익 26년"}})
	if ids(m) != "A,B,D" || m["period"] != "2026" || m["dropped"] != 2.0 || m["note"] != nil {
		t.Fatalf("연도로 거르기: %s %v", ids(m), m)
	}
	m = search(t, s, url.Values{"q": {"26년 3분기 영업이익"}})
	if ids(m) != "A" || m["period"] != "2026Q3" || m["dropped"] != 4.0 {
		t.Fatalf("분기로 거르기: %s %v", ids(m), m)
	}
	if n, _ := m["note"].(string); !strings.Contains(n, "20개") || !strings.Contains(n, "2026년 3분기") {
		t.Errorf("안내: %q", n)
	}
	m = search(t, s, url.Values{"q": {"4분기 영업이익"}})
	if ids(m) != "C" || m["period"] != "Q4" {
		t.Fatalf("해 없는 분기: %s %v", ids(m), m)
	}
	// period 값이 검색어보다 앞선다.
	m = search(t, s, url.Values{"q": {"영업이익 25년"}, "period": {"2026Q2"}})
	if ids(m) != "B" || m["period"] != "2026Q2" {
		t.Fatalf("period 값: %s %v", ids(m), m)
	}
	// 기간을 넣지 않으면 거르지 않는다.
	m = search(t, s, url.Values{"q": {"영업이익"}})
	if ids(m) != "A,B,C,D,E" || m["period"] != "" || m["dropped"] != 0.0 || m["note"] != nil {
		t.Fatalf("거르지 않기: %s %v", ids(m), m)
	}
	// 고른 회사는 검색어 앞에 붙는다. 이미 있으면 붙이지 않는다. 기간 낱말은 telescope 로 보내지 않는다.
	for _, c := range [][3]string{
		{"영업이익 26년", "SKT", "SKT 영업이익"},
		{"SKT 영업이익", "SKT", "SKT 영업이익"},
		{"SK텔레콤 영업이익", "SKT", "SK텔레콤 영업이익"},
		{"SKT 영업이익", "KT", "KT SKT 영업이익"}, // "KT" 는 "SKT" 안에 있어도 따로 붙인다
	} {
		if m := search(t, s, url.Values{"q": {c[0]}, "company": {c[1]}}); m["q"] != c[2] {
			t.Errorf("%q + %s → %v", c[0], c[1], m["q"])
		}
	}
	for _, q := range *asked {
		if strings.Contains(q, "26") || strings.Contains(q, "분기") {
			t.Errorf("기간 낱말이 검색어에 남았습니다: %s", q)
		}
	}
}

func TestSearchCoreStatements(t *testing.T) {
	s, asked := searchServer(t, map[string][]map[string]any{
		"재무상태표":     {tbl("BS", "2026-09-30"), tbl("BS-old", "2024-12-31")},
		"손익계산서":     {tbl("IS", "2026-09-30"), tbl("BS", "2026-09-30")},
		"현금흐름표":     {tbl("CF", "2026-06-30")},
		"SKT 재무상태표": {tbl("SBS", "2026-09-30")},
		"SKT 손익계산서": {tbl("SIS", "2026-09-30")},
		"SKT 현금흐름표": {tbl("SCF", "2026-09-30"), tbl("SIS", "2026-09-30")},
	})
	m := search(t, s, url.Values{"q": {"26"}})
	if ids(m) != "BS,IS,CF" || m["dropped"] != 1.0 || m["period"] != "2026" {
		t.Fatalf("기간만: %s %v", ids(m), m)
	}
	if strings.Join(*asked, "|") != "재무상태표|손익계산서|현금흐름표" {
		t.Errorf("부른 검색어: %v", *asked)
	}
	*asked = nil
	m = search(t, s, url.Values{"q": {"3Q26"}, "company": {"SKT"}})
	if ids(m) != "SBS,SIS,SCF" || m["company"] != "SKT" {
		t.Fatalf("회사와 기간: %s %v", ids(m), m)
	}
	if strings.Join(*asked, "|") != "SKT 재무상태표|SKT 손익계산서|SKT 현금흐름표" {
		t.Errorf("부른 검색어: %v", *asked)
	}
	// 회사 이름만 쳐도, 회사만 골라도 주요 재무제표를 찾는다.
	if m := search(t, s, url.Values{"q": {"SKT 2026"}}); m["q"] != "SKT 재무상태표 · SKT 손익계산서 · SKT 현금흐름표" {
		t.Errorf("회사 낱말만: %v", m["q"])
	}
	if m := search(t, s, url.Values{"company": {"KT"}}); m["q"] != "KT 재무상태표 · KT 손익계산서 · KT 현금흐름표" {
		t.Errorf("회사만: %v", m["q"])
	}
	// 아무것도 없거나 한 글자면 부르지 않는다.
	*asked = nil
	if m := search(t, s, url.Values{"q": {"영"}}); len(m["tables"].([]any)) != 0 || len(*asked) != 0 {
		t.Errorf("한 글자: %v %v", m, *asked)
	}
	code, _ := call(t, s, "GET", "/api/search?period=abc&q=x", "", map[string]string{"X-Stella-Key": s.key})
	if code != 400 {
		t.Errorf("틀린 기간: %d", code)
	}
}

// 주석 번호와 기준서 번호는 기간으로 거르지 않고 그대로 telescope 로 보낸다.
func TestSearchKeepsNoteNumbers(t *testing.T) {
	notes := []map[string]any{tbl("N1", "2026-09-30"), tbl("N2", "2025-12-31")}
	s, asked := searchServer(t, map[string][]map[string]any{"주석 17": notes, "주석 15-1": notes, "IFRS 16 리스부채": notes, "리스부채 10.5": notes})
	for _, q := range []string{"주석 17", "주석 15-1", "IFRS 16 리스부채", "리스부채 10.5"} {
		m := search(t, s, url.Values{"q": {q}})
		if ids(m) != "N1,N2" || m["period"] != "" || m["dropped"] != 0.0 || m["q"] != q {
			t.Errorf("%q: %s %v", q, ids(m), m)
		}
	}
	if len(*asked) != 4 {
		t.Errorf("부른 검색어: %v", *asked)
	}
}

// testCompanies 는 시험용 회사 목록이다(실제로는 telescope 의 list_coverage catalog 에서 받는다).
var testCompanies = map[string][]string{"SKT": {"SKT", "SK텔레콤"}, "KT": {"KT", "케이티"}, "LGU+": {"LGU+", "LG유플러스"}}
