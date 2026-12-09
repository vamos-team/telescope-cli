package telescope

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/url"
	"strings"

	"stella/internal/api"
	"stella/internal/tool"
)

// 실시간 뉴스 검색(#686). telescope 가 네이버 뉴스 검색을 그 자리에서 불러 주는 공개 경로(GET /api/v1/news/live)다.
// 아직 적재하지 않은 기사라 문서 번호로 열 수 없고, 근거 번호나 문서 카드로 쓰지 못한다. 고르기(적재 요청)는 공용 적재 판에
// 쓰는 일이라 이 도구 묶음에 두지 않는다.

const liveQueryMax = 100 // 서버가 받는 검색어 길이(앞뒤 공백을 뺀 글자 수)

// liveCompanies 는 서버가 받는 회사 표기다(NewsLiveService.COMPANIES).
var liveCompanies = map[string]string{"SKT": "SKT", "KT": "KT", "LGU+": "LGU+", "SKB": "SKB"}

// liveFake 는 telescope 가 네이버 대신 시험용 가짜 결과를 줄 때 요약에 적는 말이다(NewsLiveClientStub).
const liveFake = "가짜 결과입니다"

func searchLiveNewsTool(s *svc) tool.Tool {
	return tool.Tool{
		Name: "search_live_news",
		Description: "아직 telescope 에 적재되지 않은 최신 뉴스를 telescope 를 거쳐 네이버 뉴스 검색으로 그 자리에서 찾습니다. " +
			"먼저 list_documents(kind news)로 적재된 뉴스를 보고, 오늘이나 어제처럼 적재 전일 수 있는 기사가 필요할 때만 씁니다. " +
			"결과는 기사마다 제목, 언론사, 발행일, 요약(네이버 설명), 원문 주소이고 최신 기사부터 나옵니다. 본문은 없습니다. 다른 회사나 상관없는 기사도 섞여 나오니 제목과 요약을 보고 고릅니다. " +
			"이 기사들은 telescope 에 없어서 문서 번호로 열 수 없고, 근거 번호([news:…])와 문서 카드로 쓰지 못합니다. 답에 쓸 때는 언론사, 날짜, 제목으로 출처를 적고, 흐름을 보는 데만 씁니다. 숫자는 공시와 IR 자료로 확인합니다. " +
			"검색어는 telescope 를 거쳐 네이버로 전송되고 다른 사용자와 같은 검색 결과를 함께 씁니다. 사내 자료에서 읽은 말이나 내부 사정을 검색어에 넣지 않습니다. " +
			"한 사람이 1분에 10번까지 부를 수 있고(같은 회사와 검색어를 1분 안에 다시 찾으면 세지 않습니다), 검색어를 조금씩 바꿔 여러 번 부르지 않습니다.",
		Schema: tool.Object(map[string]any{
			"company": tool.Prop("string", "회사입니다. SKT, KT, LGU+, SKB 가운데 하나입니다."),
			"q":       tool.Prop("string", "검색어입니다. 100자까지 넣습니다(예: \"요금제 개편\"). 회사 이름은 company 로 넣으므로 다시 적지 않아도 됩니다."),
		}, "company", "q"),
		Run: s.searchLiveNews,
	}
}

type liveCard struct {
	ID          string `json:"id"`
	Company     string `json:"company"`
	Title       string `json:"title"`
	Publisher   string `json:"publisher"`
	Date        string `json:"date"`
	PublishedAt string `json:"publishedAt"`
	Summary     string `json:"summary"`
	URL         string `json:"url"`
}

func (s *svc) searchLiveNews(ctx context.Context, args json.RawMessage) (any, error) {
	var in struct {
		Company string `json:"company"`
		Q       string `json:"q"`
	}
	if err := parse(args, &in); err != nil {
		return nil, err
	}
	company, ok := liveCompanies[strings.ToUpper(strings.TrimSpace(in.Company))]
	if !ok {
		return nil, errors.New("회사는 SKT, KT, LGU+, SKB 가운데 하나로 넣어 주세요")
	}
	q := strings.TrimSpace(in.Q)
	if q == "" || len([]rune(q)) > liveQueryMax {
		return nil, errors.New("검색어는 1~100자로 넣어 주세요")
	}
	var res struct {
		Items []liveCard `json:"items"`
	}
	err := s.c.Do(ctx, http.MethodGet, "/api/v1/news/live", url.Values{"company": {company}, "q": {q}}, nil, &res)
	switch {
	case api.IsCode(err, "D003"):
		return nil, errors.New("실시간 뉴스 검색은 한 사람이 1분에 10번까지입니다. 1분쯤 뒤에 다시 하거나, list_documents(kind news)로 적재된 뉴스를 봐 주세요 (D003)")
	case api.IsCode(err, "D002"):
		return nil, errors.New("telescope 가 지금 네이버 뉴스 검색을 쓸 수 없습니다. 적재된 뉴스는 list_documents(kind news)로 볼 수 있습니다 (D002)")
	case err != nil:
		return nil, translate(err)
	}
	items := make([]map[string]any, 0, len(res.Items))
	fake := false
	for _, it := range res.Items {
		fake = fake || strings.Contains(it.Summary, liveFake)
		c := map[string]any{"title": it.Title}
		putStr(c, "publisher", it.Publisher)
		putStr(c, "date", it.Date)
		putStr(c, "publishedAt", it.PublishedAt)
		putStr(c, "summary", clip(it.Summary, 300))
		putStr(c, "url", it.URL)
		items = append(items, c)
	}
	out := map[string]any{"company": company, "q": q, "articles": items,
		"note": "아직 telescope 에 적재되지 않은 기사입니다. 근거 번호와 문서 카드로 쓰지 말고, 언론사·날짜·제목으로 출처를 적어 흐름을 보는 데만 써 주세요."}
	switch {
	case fake:
		// 서버가 네이버 대신 시험용 결과를 돌려주는 설정이다. 기사로 쓰면 안 된다.
		out["articles"] = []map[string]any{}
		out["note"] = "telescope 가 실제 네이버 검색 대신 시험용 가짜 결과를 돌려줬습니다. 실시간 뉴스 검색이 이 서버에서 켜져 있지 않습니다. 적재된 뉴스는 list_documents(kind news)로 봐 주세요."
	case len(items) == 0:
		out["note"] = "맞는 기사가 없습니다. 낱말을 줄이거나 바꿔 한 번만 다시 찾아 보세요."
	}
	return out, nil
}
