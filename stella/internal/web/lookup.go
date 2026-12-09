package web

import (
	"context"
	"errors"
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

func (s *Server) search(ctx context.Context, q url.Values) (map[string]any, error) {
	text := strings.TrimSpace(q.Get("q"))
	if utf8.RuneCountInString(text) < 2 {
		return map[string]any{"tables": []any{}}, nil
	}
	if utf8.RuneCountInString(text) > 200 {
		return nil, errors.New("검색어는 200자 안으로 넣어 주세요")
	}
	return s.tool(ctx, "search_filing_tables", map[string]any{"q": text, "limit": 12})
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
