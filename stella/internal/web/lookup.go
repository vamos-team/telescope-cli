package web

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/url"
	"regexp"
	"strings"
	"unicode/utf8"
)

// 조회 창: 낱말을 치는 대로 공시 표를 찾고(search_filing_tables), 고른 표를 미리 보고(get_filing_table),
// 회사의 주요 지표를 기간별로 본다(get_dashboard). 모두 telescope 공개 API 를 부르는 같은 도구를 쓴다.

var (
	reCompany = regexp.MustCompile(`^[\p{L}\p{N}+&.\- ]{1,40}$`)
	rePeriod  = regexp.MustCompile(`^\d{4}(Q[1-4])?$`)
	reMetric  = regexp.MustCompile(`^[A-Za-z_]{1,20}$`)
)

// searchLimit 는 telescope 공시 표 검색이 한 번에 주는 최대 수다.
const searchLimit = 20

// coreStatements 는 기간이나 회사만 넣었을 때 대신 찾는 주요 재무제표다.
var coreStatements = []string{"재무상태표", "손익계산서", "현금흐름표"}

// companyNames 는 검색어에 이미 회사 이름이 들어 있는지 볼 때 쓰는 이름들이다(회사 키 → 키와 정식 이름).
// 회사 목록은 코드에 적어 두지 않고 telescope 에서 받는다(list_coverage 의 catalog). 받지 못하면 비어 있다.
func (s *Server) companyNames(ctx context.Context) map[string][]string {
	out := map[string][]string{}
	cov, err := s.tool(ctx, "list_coverage", map[string]any{})
	if err != nil {
		return out
	}
	b, _ := json.Marshal(cov["catalog"])
	var cat []struct {
		Company string `json:"company"`
		Name    string `json:"name"`
	}
	_ = json.Unmarshal(b, &cat)
	for _, c := range cat {
		out[strings.ToUpper(c.Company)] = []string{c.Company, c.Name}
	}
	return out
}

// search 는 조회 창의 공시 표 검색이다. 검색어 안의 기간 낱말("26", "2026년", "3분기", "1Q26" 등)은 빼서
// 결과를 거르는 데 쓰고, 고른 회사는 검색어 앞에 붙인다. 낱말이 남지 않으면 주요 재무제표를 찾는다.
func (s *Server) search(ctx context.Context, q url.Values) (map[string]any, error) {
	raw := strings.TrimSpace(q.Get("q"))
	if utf8.RuneCountInString(raw) > 200 {
		return nil, errors.New("검색어는 200자 안으로 넣어 주세요")
	}
	company := strings.TrimSpace(q.Get("company"))
	if company != "" && !reCompany.MatchString(company) {
		return nil, errors.New("회사 이름이 올바르지 않습니다")
	}
	var pf periodFilter
	if p := strings.TrimSpace(q.Get("period")); p != "" {
		var ok bool
		if pf, ok = parsePeriodParam(p); !ok {
			return nil, errors.New("기간은 2026 또는 2026Q3 모양으로 넣어 주세요")
		}
	}
	names := s.companyNames(ctx)
	words, fromQ := splitPeriod(raw, names)
	if pf.empty() {
		pf = fromQ
	}
	out := map[string]any{"tables": []any{}, "period": pf.String(), "company": company, "dropped": 0}
	if company == "" && pf.empty() && utf8.RuneCountInString(raw) < 2 {
		return out, nil
	}
	text := strings.Join(words, " ")
	if company != "" && !hasCompany(words, company, names) {
		text = strings.TrimSpace(company + " " + text)
	}
	var queries []string
	if rest, co := withoutCompanies(words, names); len(rest) == 0 { // 기간과 회사만 넣었으면 주요 재무제표를 찾는다
		if company != "" {
			co = company
		}
		for _, st := range coreStatements {
			queries = append(queries, strings.TrimSpace(co+" "+st))
		}
	} else {
		queries = []string{text}
	}
	var all []map[string]any
	seen := map[string]bool{}
	for _, qq := range queries {
		res, err := s.tool(ctx, "search_filing_tables", map[string]any{"q": qq, "limit": searchLimit})
		if err != nil {
			return nil, err
		}
		for _, t := range tableItems(res["tables"]) {
			id := fmt.Sprint(t["tableId"])
			if t["tableId"] == nil || seen[id] {
				continue
			}
			seen[id] = true
			all = append(all, t)
		}
	}
	kept := make([]any, 0, len(all))
	for _, t := range all {
		if pf.empty() || pf.match(fmt.Sprint(t["period"])) {
			kept = append(kept, t)
		}
	}
	out["tables"], out["dropped"], out["q"] = kept, len(all)-len(kept), strings.Join(queries, " · ")
	switch {
	case !pf.empty() && len(kept) < 3:
		out["note"] = pf.Korean() + " 표가 적게 나왔습니다. telescope 검색은 최근 공시 표를 20개까지만 주므로, 오래된 기간은 회사와 표 이름(예: SKT 손익계산서)을 함께 넣어야 잘 나옵니다."
	case len(kept) == 0:
		out["note"] = "맞는 표를 찾지 못했습니다. 다른 낱말로 다시 찾아 보세요."
	}
	return out, nil
}

// tableItems 는 검색 결과의 표 목록을 같은 모양(map)으로 바꾼다. 도구가 구조체로 돌려줘도 같게 다룬다.
func tableItems(v any) []map[string]any {
	if v == nil {
		return nil
	}
	b, err := json.Marshal(v)
	if err != nil {
		return nil
	}
	var out []map[string]any
	if json.Unmarshal(b, &out) != nil {
		return nil
	}
	return out
}

// withoutCompanies 는 회사 이름이 아닌 낱말과, 낱말 가운데 처음 나온 회사 이름을 돌려준다.
func withoutCompanies(words []string, all map[string][]string) ([]string, string) {
	var rest []string
	co := ""
	for _, w := range words {
		found := false
		for _, names := range all {
			for _, n := range names {
				if strings.EqualFold(w, n) {
					found = true
				}
			}
		}
		if !found {
			rest = append(rest, w)
		} else if co == "" {
			co = w
		}
	}
	return rest, co
}

func hasCompany(words []string, company string, all map[string][]string) bool {
	names := all[strings.ToUpper(company)]
	if len(names) == 0 {
		names = []string{company}
	}
	for _, w := range words {
		for _, n := range names {
			if strings.EqualFold(w, n) {
				return true
			}
		}
	}
	return false
}

func (s *Server) metrics(ctx context.Context, q url.Values) (map[string]any, error) {
	args := map[string]any{"limit": 200}
	company := strings.TrimSpace(q.Get("company"))
	if !reCompany.MatchString(company) {
		return nil, errors.New("회사를 골라 주세요")
	}
	args["companies"] = company
	var ms []string
	for _, m := range strings.Split(q.Get("metrics"), ",") {
		if m = strings.TrimSpace(m); m != "" {
			if !reMetric.MatchString(m) {
				return nil, errors.New("지표 이름이 올바르지 않습니다")
			}
			ms = append(ms, m)
		}
	}
	if len(ms) == 0 {
		return nil, errors.New("볼 지표를 하나 이상 골라 주세요")
	}
	args["metrics"] = strings.Join(ms, ",")
	for _, k := range []string{"from", "to"} {
		v := strings.TrimSpace(q.Get(k))
		if v == "" {
			continue
		}
		if !rePeriod.MatchString(v) {
			return nil, errors.New("기간은 2025 또는 2025Q1 모양으로 넣어 주세요")
		}
		args[k] = v
	}
	// 한 번에 200개까지 오므로, 더 있으면 이어서 받아 합친다(지표 여러 개를 분기로 길게 보면 넘칠 수 있다).
	var all []any
	var first map[string]any
	for page := 0; page < maxMetricPages; page++ {
		j, err := s.tool(ctx, "get_dashboard", args)
		if err != nil {
			return nil, err
		}
		if first == nil {
			first = j
		}
		if vs, ok := j["values"].([]any); ok {
			all = append(all, vs...)
		}
		next, ok := j["nextOffset"].(float64)
		if !ok || next <= 0 {
			return map[string]any{"values": all, "missing": first["missing"]}, nil
		}
		args = copyArgs(args)
		args["offset"] = int(next)
	}
	return map[string]any{"values": all, "missing": first["missing"],
		"note": "값이 많아 앞부분만 보입니다. 기간이나 지표를 좁혀 주세요."}, nil
}

const maxMetricPages = 5

func copyArgs(m map[string]any) map[string]any {
	out := make(map[string]any, len(m))
	for k, v := range m {
		out[k] = v
	}
	return out
}
