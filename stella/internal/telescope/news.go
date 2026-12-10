package telescope

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/url"
	"strings"

	"stella/internal/api"
	"stella/internal/picked"
	"stella/internal/tool"
)

// 실시간 뉴스 검색(#686). telescope 가 네이버 뉴스 검색을 그 자리에서 불러 주는 공개 경로(GET /api/v1/news/live)다.
// 찾기만 한 기사는 telescope 에 없어 문서 번호로 열 수 없고, 근거 번호나 문서 카드로 쓰지 못한다.
// 근거로 쓸 기사는 고르기(POST /api/v1/news/live/pins)로 telescope 에 남긴다. 고른 기사는 모든 사용자의 적재 판에 들어가는
// 공용 쓰기라, 에이전트는 실제로 근거로 쓸 기사만 고르고 무엇을 골랐는지 사용자에게 알린다.

const liveQueryMax = 100 // 서버가 받는 검색어 길이(앞뒤 공백을 뺀 글자 수)

// liveCompanies 는 서버가 받는 회사 표기다(NewsLiveService.COMPANIES).
var liveCompanies = map[string]string{"SKT": "SKT", "KT": "KT", "LGU+": "LGU+", "SKB": "SKB"}

// liveFake 는 telescope 가 네이버 대신 시험용 가짜 결과를 줄 때 요약에 적는 말이다(NewsLiveClientStub).
const liveFake = "가짜 결과입니다"

func searchLiveNewsTool(s *svc) tool.Tool {
	return tool.Tool{
		Name: "search_live_news",
		Description: "아직 telescope 에 적재되지 않은 최신 뉴스를 telescope 를 거쳐 네이버 뉴스 검색으로 그 자리에서 찾습니다. " +
			"먼저 list_documents(kind news)로 적재된 뉴스를 보고, 오늘이나 어제처럼 적재 전일 수 있는 기사나 적재 판에 없는 지난 기사가 필요할 때만 씁니다. " +
			"결과는 기사마다 번호(id), 제목, 언론사, 발행일, 요약(네이버 설명), 원문 주소입니다. 본문은 없습니다. 다른 회사나 상관없는 기사도 섞여 나오니 제목과 요약을 보고 고릅니다. " +
			"찾기만 한 기사는 telescope 에 없어서 근거 번호([news:…])와 문서 카드로 쓰지 못합니다. 흐름을 보는 데만 쓸 때는 언론사, 날짜, 제목으로 출처를 적습니다. " +
			"답의 근거로 쓰거나 페이지에 카드로 올릴 기사는 pick_live_news 로 골라 telescope 에 남긴 뒤에 씁니다. 숫자는 공시와 IR 자료로 확인합니다. " +
			"검색어는 telescope 를 거쳐 네이버로 전송되고 다른 사용자와 같은 검색 결과를 함께 씁니다. 사내 자료에서 읽은 말이나 내부 사정을 검색어에 넣지 않습니다. " +
			"한 사람이 1분에 10번까지 부를 수 있고(같은 회사와 검색어를 1분 안에 다시 찾으면 세지 않습니다), 검색어를 조금씩 바꿔 여러 번 부르지 않습니다.",
		Schema: tool.Object(map[string]any{
			"company": tool.Prop("string", "회사입니다. SKT, KT, LGU+, SKB 가운데 하나입니다."),
			"q":       tool.Prop("string", "검색어입니다. 100자까지 넣습니다(예: \"요금제 개편\"). 회사 이름은 company 로 넣으므로 다시 적지 않아도 됩니다."),
			"sort": map[string]any{"type": "string", "enum": []string{"date", "sim"},
				"description": "정렬입니다. date 는 최신순(기본값), sim 은 관련도순입니다. 네이버 검색에는 기간을 정하는 칸이 없어, 몇 주 넘게 지난 사건의 기사는 관련도순으로 찾습니다. telescope 가 정렬을 모르는 판이면 최신순으로 나옵니다."},
		}, "company", "q"),
		Run: s.searchLiveNews,
	}
}

type liveCard struct {
	ID          string          `json:"id"`
	Company     string          `json:"company"`
	Title       string          `json:"title"`
	Publisher   string          `json:"publisher"`
	Date        string          `json:"date"`
	PublishedAt string          `json:"publishedAt"`
	Summary     string          `json:"summary"`
	URL         string          `json:"url"`
	Item        json.RawMessage `json:"item"`
}

// livePick 은 고르기에 그대로 보낼 값이다. 서버는 실시간 검색이 준 그 기사의 item(네이버 원본 항목)을 받는다.
type livePick struct {
	Company, Query, Sort string
	Title, Publisher     string
	Date                 string
	Item                 json.RawMessage
}

// liveSorts 는 서버가 받는 정렬 값이다(develop NewsLiveService.SORTS, #736).
var liveSorts = map[string]bool{"": true, "date": true, "sim": true}

func (s *svc) searchLiveNews(ctx context.Context, args json.RawMessage) (any, error) {
	var in struct {
		Company string `json:"company"`
		Q       string `json:"q"`
		Sort    string `json:"sort"`
	}
	if err := parse(args, &in); err != nil {
		return nil, err
	}
	company, q, sort, err := liveInput(in.Company, in.Q, in.Sort)
	if err != nil {
		return nil, err
	}
	items, err := s.liveSearch(ctx, company, q, sort)
	if err != nil {
		return nil, err
	}
	out := map[string]any{"company": company, "q": q}
	if sort != "" {
		out["sort"] = sort
	}
	articles := make([]map[string]any, 0, len(items))
	fake := false
	for _, it := range items {
		fake = fake || strings.Contains(it.Summary, liveFake)
		c := map[string]any{"title": it.Title}
		putStr(c, "id", strings.ToLower(it.ID))
		putStr(c, "publisher", it.Publisher)
		putStr(c, "date", it.Date)
		putStr(c, "publishedAt", it.PublishedAt)
		putStr(c, "summary", clip(it.Summary, 300))
		putStr(c, "url", it.URL)
		articles = append(articles, c)
	}
	out["articles"] = articles
	out["note"] = "아직 telescope 에 적재되지 않은 기사입니다. 이대로는 근거 번호와 문서 카드로 쓰지 못합니다. 근거로 쓸 기사만 pick_live_news 에 id 를 넣어 고르고, 흐름만 볼 때는 언론사·날짜·제목으로 출처를 적어 주세요."
	switch {
	case fake:
		// 서버가 네이버 대신 시험용 결과를 돌려주는 설정이다. 기사로 쓰면 안 되고, 고르지도 않는다.
		out["articles"] = []map[string]any{}
		out["note"] = "telescope 가 실제 네이버 검색 대신 시험용 가짜 결과를 돌려줬습니다. 실시간 뉴스 검색이 이 서버에서 켜져 있지 않습니다. 적재된 뉴스는 list_documents(kind news)로 봐 주세요."
	case len(articles) == 0:
		out["note"] = "맞는 기사가 없습니다. 낱말을 줄이거나 바꿔 한 번만 다시 찾아 보세요. 지난 사건이면 sort 를 sim(관련도순)으로 찾아 보세요."
	}
	return out, nil
}

// liveInput 은 회사, 검색어, 정렬을 서버가 받는 모양으로 맞춘다.
func liveInput(company, q, sort string) (string, string, string, error) {
	c, ok := liveCompanies[strings.ToUpper(strings.TrimSpace(company))]
	if !ok {
		return "", "", "", errors.New("회사는 SKT, KT, LGU+, SKB 가운데 하나로 넣어 주세요")
	}
	q = strings.TrimSpace(q)
	if q == "" || len([]rune(q)) > liveQueryMax {
		return "", "", "", errors.New("검색어는 1~100자로 넣어 주세요")
	}
	sort = strings.ToLower(strings.TrimSpace(sort))
	if !liveSorts[sort] {
		return "", "", "", errors.New("sort 는 date(최신순) 또는 sim(관련도순)으로 넣어 주세요")
	}
	return c, q, sort, nil
}

// liveSearch 는 실시간 검색을 부르고, 고르기에 쓸 수 있게 기사마다 item 을 기억해 둔다(가짜 결과는 기억하지 않는다).
func (s *svc) liveSearch(ctx context.Context, company, q, sort string) ([]liveCard, error) {
	var res struct {
		Items []liveCard `json:"items"`
	}
	query := url.Values{"company": {company}, "q": {q}}
	if sort != "" {
		query.Set("sort", sort) // main 판은 이 칸을 모르고 넘긴다(최신순)
	}
	err := s.c.Do(ctx, http.MethodGet, "/api/v1/news/live", query, nil, &res)
	switch {
	case api.IsCode(err, "D003"):
		return nil, errors.New("실시간 뉴스 검색은 한 사람이 1분에 10번까지입니다. 1분쯤 뒤에 다시 하거나, list_documents(kind news)로 적재된 뉴스를 봐 주세요 (D003)")
	case api.IsCode(err, "D002"):
		return nil, errors.New("telescope 가 지금 네이버 뉴스 검색을 쓸 수 없습니다. 적재된 뉴스는 list_documents(kind news)로 볼 수 있습니다 (D002)")
	case err != nil:
		return nil, translate(err)
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.live == nil {
		s.live = map[string]livePick{}
	}
	for _, it := range res.Items {
		id := strings.ToLower(strings.TrimSpace(it.ID))
		if !newsIDRe.MatchString(id) || len(it.Item) == 0 || string(it.Item) == "null" || strings.Contains(it.Summary, liveFake) {
			continue
		}
		s.live[id] = livePick{Company: company, Query: q, Sort: sort, Title: it.Title, Publisher: it.Publisher, Date: it.Date, Item: it.Item}
	}
	return res.Items, nil
}

// maxPick 은 한 번에 고르는 기사 수다. 근거로 쓸 기사만 고르게 작게 둔다(서버는 한 사람이 1분에 20번까지 받는다).
const maxPick = 5

func pickLiveNewsTool(s *svc) tool.Tool {
	return tool.Tool{
		Name: "pick_live_news",
		Description: "search_live_news 로 찾은 기사 가운데 답의 근거로 쓰거나 페이지에 카드로 올릴 기사를 골라 telescope 에 남깁니다. " +
			"고른 기사는 telescope 의 공용 적재 판에 들어가 다른 사용자도 자료 검색과 카드에서 보게 되므로, 실제로 근거로 쓸 기사만 고릅니다(한 번에 5건까지). 고른 뒤에는 어떤 기사를 골랐는지 사용자에게 알립니다. " +
			"ids 에는 search_live_news 결과의 id 를 넣고, company 와 q(그리고 sort)는 그 기사를 찾은 검색과 같게 넣습니다. 검색어는 기록으로 남으니 사내 자료의 말을 넣지 않습니다. " +
			"결과의 status 가 opened 면 고른 기사가 바로 문서 번호(news:…)로 열려 근거 번호와 add_document_card 에 쓸 수 있습니다(적재 전이라 pending 이 붙고, 본문 없이 요약과 원문 주소만 있습니다). " +
			"after_load 면 이 telescope 서버에서는 다음 적재 뒤에 열리니, 그때까지는 언론사·날짜·제목으로 출처를 적고 카드로 올리지 않습니다. " +
			"고르기는 한 사람이 1분에 20번까지입니다.",
		Schema: tool.Object(map[string]any{
			"company": tool.Prop("string", "기사를 찾을 때 넣은 회사입니다. SKT, KT, LGU+, SKB 가운데 하나입니다."),
			"q":       tool.Prop("string", "기사를 찾을 때 넣은 검색어입니다."),
			"sort": map[string]any{"type": "string", "enum": []string{"date", "sim"},
				"description": "기사를 찾을 때 넣은 정렬입니다. 비우면 최신순입니다."},
			"ids": map[string]any{"type": "array", "items": map[string]any{"type": "string"},
				"description": "고를 기사의 id 목록입니다(search_live_news 결과의 id, 예: news:89e27b93c07f603a). 5건까지 넣습니다."},
		}, "company", "q", "ids"),
		Run: s.pickLiveNews,
	}
}

func (s *svc) pickLiveNews(ctx context.Context, args json.RawMessage) (any, error) {
	var in struct {
		Company string   `json:"company"`
		Q       string   `json:"q"`
		Sort    string   `json:"sort"`
		IDs     []string `json:"ids"`
	}
	if err := parse(args, &in); err != nil {
		return nil, err
	}
	company, q, sort, err := liveInput(in.Company, in.Q, in.Sort)
	if err != nil {
		return nil, err
	}
	var ids []string
	seen := map[string]bool{}
	for _, id := range in.IDs {
		id = strings.ToLower(strings.TrimSpace(id))
		if !newsIDRe.MatchString(id) {
			return nil, fmt.Errorf("기사 id 는 search_live_news 결과의 id 를 그대로 넣어 주세요(news: 뒤에 16자리): %q", id)
		}
		if !seen[id] {
			seen[id] = true
			ids = append(ids, id)
		}
	}
	if len(ids) == 0 {
		return nil, errors.New("고를 기사의 id 를 하나 이상 넣어 주세요")
	}
	if len(ids) > maxPick {
		return nil, fmt.Errorf("한 번에 %d건까지 고릅니다. 근거로 쓸 기사만 골라 주세요", maxPick)
	}

	// 도구 서버가 새로 떴거나 다른 검색에서 본 기사면 같은 검색을 한 번 다시 해서 item 을 얻는다
	// (서버가 같은 회사·검색어를 잠깐 기억하므로 같은 결과가 나온다)
	if missing := s.unknownLive(ids); len(missing) > 0 {
		if _, err := s.liveSearch(ctx, company, q, sort); err != nil {
			return nil, err
		}
		if missing = s.unknownLive(ids); len(missing) > 0 {
			return nil, fmt.Errorf("이 회사와 검색어의 실시간 검색 결과에 없는 기사입니다: %s. search_live_news 를 같은 company, q, sort 로 다시 부른 뒤 그 결과의 id 를 넣어 주세요", strings.Join(missing, ", "))
		}
	}

	var got []map[string]any
	var notes []string
	later := 0
	for _, id := range ids {
		s.mu.Lock()
		p := s.live[id]
		s.mu.Unlock()
		body := map[string]any{"company": p.Company, "query": p.Query, "item": p.Item}
		var res struct {
			ArticleID string `json:"articleId"`
		}
		err := s.c.Do(ctx, http.MethodPost, "/api/v1/news/live/pins", nil, body, &res)
		switch {
		case api.IsCode(err, "D003"):
			err = errors.New("기사 고르기는 한 사람이 1분에 20번까지입니다. 1분쯤 뒤에 다시 골라 주세요 (D003)")
		case api.IsCode(err, "D002"):
			err = errors.New("telescope 가 지금 기사 고르기를 받을 수 없습니다. 이 기사는 언론사·날짜·제목으로 출처를 적어 주세요 (D002)")
		case err != nil:
			err = translate(err)
		}
		if err != nil {
			if len(got) == 0 {
				return nil, err
			}
			notes = append(notes, "그 뒤 기사는 고르지 못했습니다: "+err.Error())
			break
		}
		aid := strings.ToLower(strings.TrimSpace(res.ArticleID))
		if !newsIDRe.MatchString(aid) {
			aid = id // 서버가 같은 번호를 준다(#702). 모양이 다르면 검색 결과의 번호를 쓴다
		}
		picked.Remember(aid)
		item := map[string]any{"id": aid, "title": p.Title}
		putStr(item, "publisher", p.Publisher)
		putStr(item, "date", p.Date)
		var doc serverDoc
		switch err := s.c.Do(ctx, http.MethodGet, "/api/v1/documents/"+url.PathEscape(aid), nil, nil, &doc); {
		case err == nil:
			item["status"] = "opened"
			if doc.Pending {
				item["pending"] = true
			}
		case api.IsCode(err, "C002"):
			item["status"] = "after_load"
			later++
		default:
			item["status"] = "unknown"
			item["error"] = translate(err).Error()
		}
		got = append(got, item)
	}
	out := map[string]any{"company": company, "q": q, "picked": got}
	notes = append([]string{"고른 기사는 telescope 의 공용 적재 판에 들어가 다른 사용자도 보게 됩니다. 어떤 기사를 골랐는지 사용자에게 알려 주세요."}, notes...)
	if later > 0 {
		notes = append(notes, "고른 기사는 다음 적재 뒤에 열립니다(status after_load). 그때까지는 근거 번호와 카드로 쓰지 말고 언론사·날짜·제목으로 출처를 적어 주세요.")
	}
	out["note"] = strings.Join(notes, " ")
	return out, nil
}

// unknownLive 는 기억해 둔 검색 결과에 없는 기사 번호다.
func (s *svc) unknownLive(ids []string) []string {
	s.mu.Lock()
	defer s.mu.Unlock()
	var out []string
	for _, id := range ids {
		if _, ok := s.live[id]; !ok {
			out = append(out, id)
		}
	}
	return out
}
