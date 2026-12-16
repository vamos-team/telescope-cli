// Package telescope 는 telescope research 서비스의 공개 조회 API(/api/v1/...)를 도구로 묶는다.
// 공시 표, 문서(공시 원문·IR 자료), 주요 지표를 읽기만 한다.
package telescope

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/url"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"sync"

	"stella/internal/api"
	co "stella/internal/company"
	"stella/internal/tool"
)

// 결과 크기의 기본값과 상한.
const (
	defSearch, maxSearch     = 10, 20 // 서버가 최대 20개를 준다
	defRows, maxRows         = 60, 200
	defDocs, maxDocs         = 20, 100
	defUnits, maxUnits       = 100, 300
	defChars, maxChars       = 6000, 20000
	defValues, maxValues     = 200, 1000
	maxMissing               = 50
	defPassages, maxPassages = 8, 30 // 문서 내용 검색이 돌려주는 대목 수
	maxSummary, maxCellChars = 2000, 300
)

// Tools 는 telescope 조회 도구 묶음을 돌려준다.
func Tools(c *api.Client) []tool.Tool {
	s := &svc{c: c}
	return []tool.Tool{
		{
			Name: "search_filing_tables",
			Description: "낱말이나 짧은 문장으로 공시 표(재무제표와 주석 표)를 찾습니다. " +
				"q 에는 찾고 싶은 계정이나 주제를 넣습니다(예: \"영업이익\", \"리스부채 만기\"). 회사 이름이나 연도를 함께 넣으면 범위를 좁힐 수 있습니다. " +
				"결과는 관련도가 높은 순서이며, 표마다 표 번호(tableId), 회사, 제목, 연결·별도 구분, 기간, 단위와 검색어에 맞은 행(행 번호 r, 계정 이름 label, 맞은 이유 why)이 들어 있습니다. " +
				"표의 내용은 여기서 받은 tableId 로 get_filing_table 을 불러 읽습니다. 페이지에 카드로 올릴 때도 이 tableId 를 씁니다.",
			Schema: tool.Object(map[string]any{
				"q":     tool.Prop("string", "검색어입니다. 낱말이나 짧은 문장을 200자 안으로 넣습니다."),
				"limit": tool.Prop("integer", fmt.Sprintf("돌려받을 표의 수입니다. 기본 %d, 최대 %d입니다(한 번의 검색이 찾는 표는 %d개까지입니다).", defSearch, maxSearch, maxSearch)),
			}, "q"),
			Run: s.searchFilingTables,
		},
		{
			Name: "get_filing_table",
			Description: "표 번호로 공시 표 하나를 읽습니다. 값은 공시에 적힌 숫자 그대로이며 단위는 unit 에 있습니다. " +
				"tableId 는 search_filing_tables, list_filing_tables, get_dashboard, get_document_unit 의 결과에서 받은 값을 그대로 넣습니다(예: \"20260101000001:D000001\" 모양). " +
				"결과는 회사, 제목, 접수번호(rceptNo), 접수일, 기간, 단위, 열 이름(cols)과 열마다의 기간(colPeriods), 행(행 번호 r, 계정 이름 label, 들여쓰기 depth, 열 순서대로의 값 values)입니다. " +
				"행이 많으면 일부만 돌려주고 truncated 와 nextStartRow 로 알려 주므로, 이어서 읽으려면 startRow 에 nextStartRow 를 넣어 다시 부릅니다. " +
				"표 번호가 \"#\"을 포함하면 원문 표이므로 get_document_table 을 씁니다." +
				"답에서 이 표의 칸을 근거로 붙일 때는 문장 끝에 [표번호#r행c열] 로 적습니다. 행은 rows 의 r, 열은 cols 의 순서 번호(0부터)입니다(예: [20260318000532:D320000#r12c0]). 도구로 읽은 칸에만 붙입니다.",
			Schema: tool.Object(map[string]any{
				"tableId":  tool.Prop("string", "읽을 표의 번호입니다."),
				"startRow": tool.Prop("integer", "몇 번째 행부터 돌려받을지입니다(0부터). 기본 0입니다."),
				"maxRows":  tool.Prop("integer", fmt.Sprintf("돌려받을 행의 수입니다. 기본 %d, 최대 %d입니다.", defRows, maxRows)),
			}, "tableId"),
			Run: s.getFilingTable,
		},
		{
			Name: "list_filing_tables",
			Description: "공시 하나에서 주석 번호로 주석 표를 찾습니다. 재무제표의 행에 붙은 주석 번호(예: get_filing_table 결과의 notes)를 따라가 근거 표를 열 때 씁니다. " +
				"rceptNo 는 접수번호 14자리, noteNo 는 주석 번호(\"12\" 또는 \"15-1\" 모양), basis 는 \"연결\" 또는 \"별도\"입니다. 세 값을 모두 넣어야 합니다. 회사나 기간으로 표를 찾으려면 search_filing_tables 를 씁니다. " +
				"한 주석에 표가 여럿일 수 있어 목록으로 돌려주며, 없으면 빈 목록입니다. " +
				"결과의 source 가 \"doc\"이면 get_document_table 로, 그 밖에는 get_filing_table 로 tableId 를 넣어 내용을 읽습니다.",
			Schema: tool.Object(map[string]any{
				"rceptNo": tool.Prop("string", "공시의 접수번호 14자리 숫자입니다. get_filing_table 결과의 rceptNo 에 있습니다."),
				"noteNo":  tool.Prop("string", "주석 번호입니다. \"12\" 또는 \"15-1\"처럼 넣습니다."),
				"basis":   map[string]any{"type": "string", "enum": []string{"연결", "별도"}, "description": "연결 재무제표의 주석이면 \"연결\", 별도 재무제표의 주석이면 \"별도\"입니다."},
			}, "rceptNo", "noteNo", "basis"),
			Run: s.listFilingTables,
		},
		{
			Name: "get_document_table",
			Description: "공시 원문이나 IR 자료 안에 있는 표 하나를 읽습니다. 숫자를 검산하지 않은 글자 그대로의 표이므로 인용에는 쓸 수 있지만 계산과 비교에는 get_filing_table 의 값을 쓰는 편이 안전합니다. " +
				"tableId 는 get_document_unit 결과의 tableIds 나 list_filing_tables 결과에서 받은 값 가운데 \"#\"이 들어 있는 번호입니다(예: \"dart:20260101000001#t12\" 모양). " +
				"결과는 제목, 단위, 읽은 방법(origin: code 는 문서의 표를 그대로 읽은 것, vlm 은 그림을 모델이 읽은 것), 행마다의 행 번호 r 과 칸 글자 cells(rows)입니다. r 은 표 전체에서의 번호(0 은 머리 행)라 이어 읽어도 바뀌지 않고, 카드와 계산에는 이 r 을 넣습니다. " +
				"행이 많으면 일부만 돌려주고 truncated 와 nextStartRow 로 알려 줍니다.",
			Schema: tool.Object(map[string]any{
				"tableId":  tool.Prop("string", "읽을 원문 표의 번호입니다. \"#\"을 포함한 값을 그대로 넣습니다."),
				"startRow": tool.Prop("integer", "몇 번째 행부터 돌려받을지입니다(0부터). 기본 0입니다."),
				"maxRows":  tool.Prop("integer", fmt.Sprintf("돌려받을 행의 수입니다. 기본 %d, 최대 %d입니다.", defRows, maxRows)),
			}, "tableId"),
			Run: s.getDocumentTable,
		},
		{
			Name: "list_documents",
			Description: "telescope에 적재된 문서(공시 원문, IR 자료, 잠정실적, 뉴스)의 목록을 보거나 제목과 회사로 찾습니다. 본문 내용으로는 찾지 않습니다. " +
				"kind 로 종류를, company 로 회사를, q 로 제목의 낱말을 좁힙니다. 공시 원문, IR 자료, 잠정실적이 먼저 나오고 뉴스는 그 뒤에 붙으므로, 뉴스를 보려면 kind 에 news 를 넣습니다. " +
				"결과는 문서마다 문서 번호(documentId), 종류, 회사, 제목, 발행일, 원문 주소(url), 검색어에 맞은 이유(why)이고, 공시 원문은 자동 요약의 첫 문장(summaryPreview)이 붙을 수 있습니다. 자동 요약은 문서를 고르는 데만 씁니다. " +
				"뉴스 기사를 근거로 붙일 때는 [news:기사번호](documentId 그대로)로 적습니다. 뉴스는 흐름을 말할 때만 근거로 쓰고, 숫자의 근거는 공시 표와 문서로 붙입니다. " +
				"문서의 본문은 documentId 로 list_document_units 를 불러 목차를 본 뒤 get_document_unit 으로 읽습니다. 페이지에 문서 카드를 올릴 때도 이 documentId 를 씁니다. " +
				"뉴스(kind news)는 documentId 가 news: 로 시작하고, 요약과 원문 주소만 있어 본문을 읽지 못합니다. 뉴스는 검색어 낱말이 제목, 요약, 본문 가운데 어디엔가 모두 들어간 기사 가운데 최신 50건까지 나오고(어디서 맞았는지는 why), company 는 SKT, SKB, KT, LGU+ 표기만 맞습니다. 뉴스 검색어는 10낱말, 200자까지입니다. 뉴스는 흐름을 보는 데만 쓰고 숫자는 공시와 IR 자료로 확인합니다.",
			Schema: tool.Object(map[string]any{
				"kind":    tool.Prop("string", "문서 종류입니다. dart(공시 원문), ir(IR 자료), prelim(잠정실적), news(뉴스) 가운데 고르며 쉼표로 여러 개를 넣을 수 있습니다. 비우면 전체입니다."),
				"company": tool.Prop("string", "회사 이름입니다. 이 도구의 결과에 나오는 company 값과 똑같은 표기만 맞습니다. 표기를 모르면 비우고 q 에 회사 이름을 넣어 찾습니다."),
				"q":       tool.Prop("string", "검색어입니다. 회사 이름이나 제목의 낱말을 넣습니다(예: \"1분기 실적\")."),
				"offset":  tool.Prop("integer", "몇 번째 문서부터 돌려받을지입니다(0부터). 기본 0입니다."),
				"limit":   tool.Prop("integer", fmt.Sprintf("돌려받을 문서의 수입니다. 기본 %d, 최대 %d입니다.", defDocs, maxDocs)),
			}),
			Run: s.listDocuments,
		},
		searchLiveNewsTool(s),
		pickLiveNewsTool(s),
		{
			Name: "get_document",
			Description: "문서 번호로 문서 하나의 정보를 읽습니다. " +
				"documentId 는 list_documents 결과의 documentId 입니다. " +
				"결과는 종류, 회사, 제목, 출처, 발행일, 요약, 수치 목록, 태그, 원문 주소, 사용자가 올린 문서인지(uploaded), 문서 키(documentKey)입니다. 공시와 IR 자료는 요약이 비어 있을 수 있습니다. 공시 원문과 사용자가 telescope 에 올린 문서(uploaded)의 요약과 수치는 telescope 가 모델로 만든 자동 요약(summaryNote 가 붙고, 새 판에는 summaryVersion 도 붙음)이라 근거로 인용하지 않고 원문이나 공시 표로 확인합니다. 뉴스는 언론사(publisher), 발행일, 요약, 원문 주소만 있고, pick_live_news 로 고른 뒤 아직 적재되지 않은 기사에는 pending 이 붙습니다. " +
				"본문은 list_document_units 와 get_document_unit 으로 읽습니다.",
			Schema: tool.Object(map[string]any{
				"documentId": tool.Prop("string", docIDHelp),
			}, "documentId"),
			Run: s.getDocument,
		},
		{
			Name: "list_document_units",
			Description: "문서의 본문이 어떤 단위로 나뉘어 있는지 목차를 봅니다. 공시 원문은 절(unitId 가 s12 모양), IR 자료는 쪽(unitId 가 p3 모양) 단위입니다. " +
				"documentId 는 list_documents 결과의 documentId 입니다. " +
				"결과는 단위마다 번호(unitId), 제목, 쪽 번호(page, 공시는 없음)입니다. 사용자가 올린 문서는 빈 목록입니다. " +
				"읽고 싶은 단위를 골라 get_document_unit 에 documentId 와 unitId 를 넣어 본문을 읽습니다.",
			Schema: tool.Object(map[string]any{
				"documentId": tool.Prop("string", docIDHelp),
				"offset":     tool.Prop("integer", "몇 번째 단위부터 돌려받을지입니다(0부터). 기본 0입니다."),
				"limit":      tool.Prop("integer", fmt.Sprintf("돌려받을 단위의 수입니다. 기본 %d, 최대 %d입니다.", defUnits, maxUnits)),
			}, "documentId"),
			Run: s.listDocumentUnits,
		},
		{
			Name: "get_document_unit",
			Description: "문서의 본문 단위 하나(공시의 절 하나, IR 자료의 쪽 하나)를 읽습니다. " +
				"답에서 이 대목을 근거로 붙일 때는 문장 끝에 [doc:문서번호#단위번호] 로 적습니다(예: [doc:20#p11]). " +
				"documentId 와 unitId 는 list_document_units 결과에서 받은 값을 넣습니다. " +
				"결과는 제목, 쪽 번호, 본문(text), 본문에 나오는 표 번호(tableIds)입니다. 본문의 표 자리에는 표 번호와 제목만 있으므로, 표의 내용은 tableIds 의 번호 가운데 \"#\"이 있는 것은 get_document_table 로, 없는 것은 get_filing_table 로 읽습니다. " +
				"본문이 길면 일부만 돌려주고 truncated 와 nextStartChar 로 알려 주므로, 이어서 읽으려면 startChar 에 nextStartChar 를 넣어 다시 부릅니다.",
			Schema: tool.Object(map[string]any{
				"documentId": tool.Prop("string", docIDHelp),
				"unitId":     tool.Prop("string", "단위 번호입니다. s12 나 p3 같은 모양입니다."),
				"startChar":  tool.Prop("integer", "본문의 몇 번째 글자부터 돌려받을지입니다(0부터). 기본 0입니다."),
				"maxChars":   tool.Prop("integer", fmt.Sprintf("돌려받을 본문의 글자 수입니다. 기본 %d, 최대 %d입니다.", defChars, maxChars)),
			}, "documentId", "unitId"),
			Run: s.getDocumentUnit,
		},
		{
			Name: "search_documents",
			Description: "telescope에 적재된 문서(공시 원문, IR 자료, 잠정실적)에서 질문과 뜻이 가까운 대목을 찾습니다. 뉴스는 여기서 찾지 않으니 list_documents 에 kind news 와 낱말을 넣어 제목으로 찾습니다. 낱말이 달라도 뜻이 가까우면 찾으므로, 어떤 내용이 어느 문서 어디에 있는지 모를 때 가장 먼저 씁니다. " +
				"q 에는 찾는 내용을 평소 말이나 핵심 낱말로 넣습니다. company 로 한 회사의 문서만 볼 수 있습니다. " +
				"결과는 대목마다 문서 번호(documentId), 회사, 문서 종류, 분기(period), 단위 번호(unitId), 쪽이나 절, 그 대목의 글(text), 딸린 표 번호(tableIds)입니다. " +
				"답에서 이 대목을 근거로 붙일 때는 문장 끝에 [doc:문서번호#단위번호] 로 적습니다(예: [doc:20#p11]). " +
				"이어서 할 일: 대목의 앞뒤를 읽으려면 documentId 와 unitId 로 get_document_unit 을 부릅니다. tableIds 의 번호 가운데 \"#\"이 있는 것은 get_document_table 로, 없는 것은 get_filing_table 로 표를 읽습니다. " +
				"같은 회사, 같은 분기의 숫자는 search_filing_tables 나 get_dashboard 로 확인하고, 계산과 비교에는 그쪽 숫자를 씁니다. " +
				"주의: 결과는 가장 가까운 대목일 뿐이어서 관련이 없는 대목이 섞일 수 있고, 점수(score)만으로는 맞는지 가릴 수 없습니다. 글을 읽고 판단합니다. 질문에 적은 연도나 분기로 걸러 주지 않으므로 period 를 확인합니다. " +
				"여기에 나오지 않았다고 자료에 없다고 말하지 않습니다. 그 분기의 문서를 list_documents 로 찾아 find_in_document 로 한 번 더 확인합니다.",
			Schema: tool.Object(map[string]any{
				"q":       tool.Prop("string", "찾는 내용입니다(200자까지). 예: \"해킹 사고 대응에 쓴 비용\", \"무선 가입자 순증과 해지율\""),
				"company": tool.Prop("string", "이 회사의 문서만 찾습니다. list_coverage 의 catalog 에 있는 회사 키를 넣습니다. 비우면 모든 회사입니다."),
				"limit":   tool.Prop("integer", fmt.Sprintf("돌려받을 대목의 수입니다. 기본 %d, 최대 %d입니다.", defPassages, maxPassages)),
			}, "q"),
			Run: s.searchDocuments,
		},
		{
			Name: "find_in_document",
			Description: "문서 하나의 본문 전체에서 낱말이 그대로 나오는 곳을 빠짐없이 찾습니다. 어느 문서인지 이미 알 때, 그리고 search_documents 로 찾지 못한 내용이 그 문서에 정말 없는지 확인할 때 씁니다. " +
				"IR 자료는 목차가 \"1쪽, 2쪽\"뿐이라 어느 쪽에 무엇이 있는지 알 수 없으므로, 읽을 쪽을 고르기 전에 이 도구로 찾습니다. 뜻이 비슷한 말은 찾지 못하므로 같은 뜻의 낱말을 여러 개 넣습니다(예: \"해킹, 침해, 유심, 보상, 과징금\"). " +
				"documentId 는 list_documents 결과의 documentId 입니다. 여러 문서를 한 번에 찾지는 못하므로 문서마다 부릅니다. " +
				"답에서 이 대목을 근거로 붙일 때는 문장 끝에 [doc:문서번호#단위번호] 로 적습니다(예: [doc:20#p11]). " +
				"결과는 낱말이 나온 단위마다 번호(unitId), 쪽 번호나 절 제목, 맞은 줄(lines), 그 단위의 표 번호(tableIds, 표가 많으면 수만 tableCount 로)입니다. 맞은 줄은 일부이므로 내용은 get_document_unit 으로 그 단위를 읽어 확인합니다.",
			Schema: tool.Object(map[string]any{
				"documentId": tool.Prop("string", docIDHelp),
				"q":          tool.Prop("string", "찾을 낱말입니다. 쉼표로 여러 개를 넣으면 하나라도 나오는 곳을 찾습니다."),
			}, "documentId", "q"),
			Run: s.findInDocument,
		},
		{
			Name: "list_coverage",
			Description: "telescope 가 다루는 회사와 주요 지표의 기간을 알려 줍니다. 회사 목록(catalog: 회사 키, 정식 이름, 상장 여부, 업종), 지표 값이 있는 회사(companies), 연간 값이 있는 연도(years), 가장 최근 분기(latestQuarter)를 돌려줍니다. " +
				"회사 목록은 telescope 관리자가 정하므로 회사 이름이나 \"최근 몇 년\"의 범위를 짐작하지 말고, 모르면 먼저 이 도구로 확인합니다. 다른 도구의 company 에는 catalog 의 회사 키를 넣습니다. 지표와 예측모델 의견은 상장사만 있습니다.",
			Schema: tool.Object(map[string]any{}),
			Run:    s.coverage,
		},
		{
			Name: "list_metric_keys",
			Description: "get_dashboard 의 metrics 에 넣을 수 있는 지표 이름 목록을 telescope에서 받습니다. 지표마다 이름(id), 뜻(name), 종류(kind), 분기 값이 있는지(quarterly), 별도 기준 값이 있는 회사(separateFor)를 돌려줍니다. " +
				"kind 가 none 인 지표는 값이 오지 않습니다. 지표 이름을 짐작하지 말고, 모르면 먼저 이 도구로 확인합니다.",
			Schema: tool.Object(map[string]any{}),
			Run:    s.listMetricKeys,
		},
		{
			Name: "get_dashboard",
			Description: "회사의 주요 재무 지표 값을 기간별로 받습니다. 값마다 근거가 된 공시 표의 번호(tableId)가 붙어 있습니다. " +
				"companies 와 metrics 는 쉼표로 구분한 목록이고, from 과 to 는 기간의 범위입니다(연간은 \"2025\", 분기는 \"2025Q1\" 모양). 연간 범위는 그해의 분기와 연간 값을 모두 포함합니다. " +
				"metrics 에는 지표 이름을 넣습니다. 자주 쓰는 것은 rev(매출), op(영업이익), ni(당기순이익), A(자산총계), L(부채총계), E(자본총계), cfo(영업활동 현금흐름), capex(유형자산 취득)이고, 전체 목록과 분기 값이 있는지는 list_metric_keys 로 확인합니다. " +
				"companies 를 비우면 telescope 의 상장사 전부를 돌려줍니다(list_coverage 의 catalog 에서 listed 인 회사). 모르는 회사나 지표 이름을 넣으면 입력 오류가 납니다. " +
				"결과는 값 목록(지표 metric, 회사, 연결·별도 구분 basis(consolidated 는 연결, separate 는 별도), 기간, 값, 단위, tableId)과 값이 없는 칸의 사유(missing)입니다. " +
				"값의 근거를 확인하거나 페이지에 올리려면 tableId 로 get_filing_table 을 부릅니다. 계산으로 낸 값(예: 4분기 = 연간 - 3분기 누적)은 tableId 가 없고 derived.inputs 에 계산에 쓴 값과 그 근거 표 번호가 있습니다. " +
				"답에서 이 값에는 근거 표시를 붙이지 않고 \"telescope 지표, ○○ 표\"처럼 말로 출처를 적습니다. tableId 만 대괄호로 적으면 근거로 풀리지 않습니다. 칸을 근거로 붙이려면 get_filing_table 로 그 행을 읽고 [표번호#r행c열] 로 붙입니다.",
			Schema: tool.Object(map[string]any{
				"companies": tool.Prop("string", "회사 목록입니다. 쉼표로 구분하며 이전 결과의 company 값이나 list_coverage 의 catalog 에 있는 회사 키를 넣습니다. 비우면 telescope 의 상장사 전부입니다."),
				"metrics":   tool.Prop("string", "지표 이름 목록입니다. 쉼표로 구분합니다(예: \"rev,op\"). 비우면 전체입니다."),
				"from":      tool.Prop("string", "시작 기간입니다. \"2024\" 또는 \"2024Q1\" 모양입니다."),
				"to":        tool.Prop("string", "끝 기간입니다. \"2025\" 또는 \"2025Q4\" 모양입니다."),
				"offset":    tool.Prop("integer", "몇 번째 값부터 돌려받을지입니다(0부터). 기본 0입니다."),
				"limit":     tool.Prop("integer", fmt.Sprintf("돌려받을 값의 수입니다. 기본 %d, 최대 %d입니다.", defValues, maxValues)),
			}),
			Run: s.getDashboard,
		},
	}
}

type svc struct {
	c *api.Client

	mu   sync.Mutex
	live map[string]livePick // 실시간 검색에서 본 기사(번호 → 고르기에 보낼 값). 고르기(pick_live_news)가 쓴다
}

func (s *svc) get(ctx context.Context, path string, q url.Values, out any) error {
	return translate(s.c.Do(ctx, http.MethodGet, path, q, nil, out))
}

// translate 는 서버 실패를 한국어 한 줄로 바꾼다. 오류 코드는 남긴다.
func translate(err error) error {
	if err == nil {
		return nil
	}
	var e *api.Error
	if !errors.As(err, &e) {
		return err
	}
	var msg string
	switch e.Code {
	case "F002":
		msg = "telescope에 조회할 데이터가 아직 준비되지 않았습니다. 잠시 후 다시 시도해 주세요"
	case "F003":
		msg = "분석 당시의 데이터를 더 이상 볼 수 없습니다"
	case "F001":
		msg = "정정공시로 대체된 표입니다"
		var gone struct {
			SupersededBy string `json:"supersededBy"`
		}
		if json.Unmarshal(e.Data, &gone) == nil && gone.SupersededBy != "" {
			msg += ". 대신 표 번호 " + gone.SupersededBy + " 를 읽어 주세요"
		} else {
			msg += ". search_filing_tables 로 정정된 공시의 표를 다시 찾아 주세요"
		}
	case "C001":
		msg = "입력값이 올바르지 않습니다"
		if e.Message != "" && e.Message != "입력값이 올바르지 않습니다." {
			msg += ": " + strings.TrimRight(e.Message, ".")
		}
	case "C002":
		msg = "찾을 수 없습니다. 번호를 다시 확인해 주세요"
	case "A002", "A003":
		msg = "로그인이 필요하거나 만료되었습니다. stella login 을 실행해 주세요"
	case "A004", "K001":
		msg = "이 자료를 볼 권한이 없습니다"
	case "A007", "A008", "A009":
		// 계정 상태 문제는 다시 해도 풀리지 않는다(#590 뒤로 모든 보호 API가 이 코드를 낸다).
		msg = "telescope 계정을 지금 쓸 수 없습니다: " + strings.TrimRight(e.Message, ".") + ". 다시 시도하지 말고 사용자에게 이 내용을 알려 주세요"
	default:
		switch {
		case e.Message != "":
			msg = strings.TrimRight(e.Message, ".")
		case e.Status == http.StatusTooManyRequests:
			msg = "요청이 많아 잠시 막혔습니다. 잠시 후 다시 시도해 주세요"
		case e.Status >= 500:
			msg = "telescope 서버에 문제가 생겨 조회하지 못했습니다"
		default:
			msg = "telescope 서버가 요청을 처리하지 못했습니다"
		}
	}
	code := e.Code
	if code == "" {
		code = "HTTP " + strconv.Itoa(e.Status)
	}
	return fmt.Errorf("%s (%s)", msg, code)
}

// flexInt 는 숫자와 숫자 글 모두 받는다(에이전트가 "12"로 보내는 일이 있다).
type flexInt struct {
	v   int64
	set bool
}

func (f *flexInt) UnmarshalJSON(b []byte) error {
	t := strings.Trim(strings.TrimSpace(string(b)), `"`)
	if t == "" || t == "null" {
		return nil
	}
	n, err := strconv.ParseInt(t, 10, 64)
	if err != nil {
		fl, ferr := strconv.ParseFloat(t, 64)
		if ferr != nil || fl != float64(int64(fl)) {
			return fmt.Errorf("정수가 아닙니다: %s", t)
		}
		n = int64(fl)
	}
	f.v, f.set = n, true
	return nil
}

// or 는 값이 없거나 범위를 벗어나면 기본값과 상한으로 맞춘다.
func (f flexInt) or(def, max int) int {
	if !f.set || f.v <= 0 {
		return def
	}
	if f.v > int64(max) {
		return max
	}
	return int(f.v)
}

func (f flexInt) offset() int {
	if !f.set || f.v < 0 {
		return 0
	}
	return int(f.v)
}

const docIDHelp = "문서 번호입니다. 공시와 IR 자료는 숫자(예: 12), 뉴스는 news: 로 시작하는 글(예: news:89e27b93c07f603a)입니다."

// docRef 는 문서 번호다. 공시와 IR 자료는 양의 정수, 뉴스는 "news:" 뒤에 16자리 16진수다(#611).
// 숫자와 글 모두 받는다. 서버가 준 값은 그대로 두고, 사용자가 넣은 값은 check 로 확인한다.
type docRef struct {
	s string
}

var newsIDRe = regexp.MustCompile(`^news:[0-9a-f]{16}$`)

func (d *docRef) UnmarshalJSON(b []byte) error {
	t := strings.TrimSpace(string(b))
	if t == "null" {
		return nil
	}
	var str string
	if json.Unmarshal(b, &str) == nil {
		t = str
	}
	t = strings.TrimSpace(t)
	if fl, err := strconv.ParseFloat(t, 64); err == nil && fl == float64(int64(fl)) && !strings.ContainsAny(t, "eE") {
		t = strconv.FormatInt(int64(fl), 10)
	}
	d.s = t
	return nil
}

func (d docRef) MarshalJSON() ([]byte, error) { return json.Marshal(d.value()) }

// news 는 뉴스 기사인지 알려 준다.
func (d docRef) news() bool { return strings.HasPrefix(strings.ToLower(d.s), "news:") }

// check 는 사용자가 넣은 번호가 쓸 수 있는 모양인지 본다.
func (d docRef) check() error {
	if d.s == "" {
		return errors.New("documentId 값을 넣어 주세요")
	}
	if d.news() {
		if !newsIDRe.MatchString(strings.ToLower(d.s)) {
			return fmt.Errorf("뉴스 문서 번호는 news: 뒤에 16자리 영문·숫자가 붙은 모양입니다: %s", d.s)
		}
		return nil
	}
	if n, err := strconv.ParseInt(d.s, 10, 64); err != nil || n <= 0 {
		return fmt.Errorf("문서 번호는 양의 정수이거나 news: 로 시작하는 뉴스 번호여야 합니다: %s", d.s)
	}
	return nil
}

// value 는 결과에 싣는 모양이다. 숫자 번호는 숫자로, 뉴스 번호는 글로 낸다.
func (d docRef) value() any {
	if n, err := strconv.ParseInt(d.s, 10, 64); err == nil {
		return n
	}
	return d.s
}

// path 는 주소에 넣는 모양이다.
func (d docRef) path() string {
	if d.news() {
		return url.PathEscape(strings.ToLower(d.s))
	}
	return url.PathEscape(d.s)
}

// newsNote 는 뉴스에서 본문을 읽으려 할 때 알리는 말이다.
const newsNote = "뉴스 기사는 telescope에 요약과 원문 주소만 있고 본문 단위가 없어 이 도구로 읽지 못합니다. get_document 로 요약을 보고, 숫자는 공시와 IR 자료로 확인해 주세요."

func parse(args json.RawMessage, into any) error {
	if len(bytes.TrimSpace(args)) == 0 {
		return nil
	}
	if err := json.Unmarshal(args, into); err != nil {
		return fmt.Errorf("입력을 읽지 못했습니다: %v", err)
	}
	return nil
}

func need(name, v string) error {
	if strings.TrimSpace(v) == "" {
		return fmt.Errorf("%s 값을 넣어 주세요", name)
	}
	return nil
}

// window 는 [start, start+n) 을 total 안으로 자른다.
func window(total, start, n int) (lo, hi int) {
	if start > total {
		start = total
	}
	hi = start + n
	if hi > total {
		hi = total
	}
	return start, hi
}

func clip(s string, n int) string {
	r := []rune(s)
	if len(r) <= n {
		return s
	}
	return string(r[:n]) + "…"
}

// ---- 공시 표 ----

type hit struct {
	R     *int   `json:"r,omitempty"`
	Label string `json:"label,omitempty"`
	Grp   string `json:"grp,omitempty"`
	Why   string `json:"why,omitempty"`
}

type searchItem struct {
	TableID string       `json:"tableId"`
	Company string       `json:"company,omitempty"`
	Title   string       `json:"title,omitempty"`
	Basis   string       `json:"basis,omitempty"`
	Period  string       `json:"period,omitempty"`
	Unit    string       `json:"unit,omitempty"`
	Score   *json.Number `json:"score,omitempty"`
	Hits    []hit        `json:"hits,omitempty"`
}

func (s *svc) searchFilingTables(ctx context.Context, args json.RawMessage) (any, error) {
	var in struct {
		Q     string  `json:"q"`
		Limit flexInt `json:"limit"`
	}
	if err := parse(args, &in); err != nil {
		return nil, err
	}
	q := strings.TrimSpace(in.Q)
	if err := need("q", q); err != nil {
		return nil, err
	}
	if len([]rune(q)) > 200 {
		return nil, errors.New("검색어는 200자 안으로 넣어 주세요")
	}
	var items []searchItem
	if err := s.get(ctx, "/api/v1/filings/search", url.Values{"q": {q}}, &items); err != nil {
		return nil, err
	}
	if items == nil {
		items = []searchItem{}
	}
	total := len(items)
	if n := in.Limit.or(defSearch, maxSearch); total > n {
		items = items[:n]
	}
	for i := range items {
		if len(items[i].Hits) > 8 {
			items[i].Hits = items[i].Hits[:8]
		}
	}
	out := map[string]any{"total": total, "tables": items, "truncated": len(items) < total}
	if len(items) < total {
		out["note"] = fmt.Sprintf("찾은 표 %d개 가운데 앞의 %d개만 담았습니다. 검색어를 더 구체적으로 넣으면 범위가 좁아집니다.", total, len(items))
	}
	if total == 0 {
		out["note"] = "맞는 표를 찾지 못했습니다. 다른 낱말로 다시 찾아 보세요."
	}
	return out, nil
}

type dataset struct {
	Version       string `json:"version"`
	LoadedAt      string `json:"loadedAt"`
	DataVersionID *int64 `json:"dataVersionId"`
}

type colPeriod struct {
	Type  string `json:"type,omitempty"`
	Start string `json:"start,omitempty"`
	End   string `json:"end,omitempty"`
}

type tableRow struct {
	R      *int            `json:"r,omitempty"`
	Label  string          `json:"label"`
	Grp    string          `json:"grp,omitempty"`
	Depth  *int            `json:"depth,omitempty"`
	Notes  []string        `json:"notes,omitempty"`
	Values json.RawMessage `json:"values,omitempty"`
}

func (s *svc) getFilingTable(ctx context.Context, args json.RawMessage) (any, error) {
	var in struct {
		TableID  string  `json:"tableId"`
		StartRow flexInt `json:"startRow"`
		MaxRows  flexInt `json:"maxRows"`
	}
	if err := parse(args, &in); err != nil {
		return nil, err
	}
	id := strings.TrimSpace(in.TableID)
	if err := need("tableId", id); err != nil {
		return nil, err
	}
	if strings.Contains(id, "#") {
		return nil, errors.New("\"#\"이 들어 있는 번호는 원문 표입니다. get_document_table 로 읽어 주세요")
	}
	var t struct {
		TableID      string       `json:"tableId"`
		RceptNo      string       `json:"rceptNo"`
		Company      string       `json:"company"`
		Title        string       `json:"title"`
		NoteNo       string       `json:"noteNo"`
		RceptDate    string       `json:"rceptDate"`
		ReportCode   string       `json:"reportCode"`
		Basis        string       `json:"basis"`
		Period       string       `json:"period"`
		Unit         string       `json:"unit"`
		Caption      []string     `json:"caption"`
		Cols         []string     `json:"cols"`
		ColPeriods   []*colPeriod `json:"colPeriods"`
		Rows         []tableRow   `json:"rows"`
		Dataset      *dataset     `json:"dataset"`
		SupersededBy string       `json:"supersededBy"`
	}
	if err := s.get(ctx, "/api/v1/filings/tables/"+url.PathEscape(id), nil, &t); err != nil {
		return nil, err
	}
	if t.TableID == "" {
		t.TableID = id
	}
	if t.Rows == nil {
		t.Rows = []tableRow{}
	}
	if t.Cols == nil {
		t.Cols = []string{}
	}
	total := len(t.Rows)
	lo, hi := window(total, in.StartRow.offset(), in.MaxRows.or(defRows, maxRows))
	out := map[string]any{
		"tableId": t.TableID, "rceptNo": t.RceptNo, "company": t.Company, "title": t.Title,
		"basis": t.Basis, "period": t.Period, "unit": t.Unit, "cols": t.Cols,
		"rows": t.Rows[lo:hi], "totalRows": total, "startRow": lo, "truncated": hi < total,
	}
	putStr(out, "noteNo", t.NoteNo)
	putStr(out, "rceptDate", t.RceptDate)
	putStr(out, "reportCode", t.ReportCode)
	putStr(out, "supersededBy", t.SupersededBy)
	if len(t.Caption) > 0 {
		out["caption"] = t.Caption
	}
	if len(t.ColPeriods) > 0 {
		out["colPeriods"] = t.ColPeriods
	}
	putVersion(out, t.Dataset)
	if hi < total {
		out["nextStartRow"] = hi
		out["note"] = fmt.Sprintf("전체 %d행 가운데 %d~%d번째 행만 담았습니다. 이어서 읽으려면 startRow 에 %d 을 넣어 다시 불러 주세요.", total, lo+1, hi, hi)
	} else if lo == hi && total > 0 {
		out["note"] = fmt.Sprintf("startRow 가 전체 행 수(%d)를 넘어 담을 행이 없습니다.", total)
	}
	return out, nil
}

func (s *svc) listFilingTables(ctx context.Context, args json.RawMessage) (any, error) {
	var in struct {
		RceptNo string `json:"rceptNo"`
		NoteNo  string `json:"noteNo"`
		Basis   string `json:"basis"`
	}
	if err := parse(args, &in); err != nil {
		return nil, err
	}
	in.RceptNo, in.NoteNo, in.Basis = strings.TrimSpace(in.RceptNo), strings.TrimSpace(in.NoteNo), strings.TrimSpace(in.Basis)
	for _, p := range [][2]string{{"rceptNo", in.RceptNo}, {"noteNo", in.NoteNo}, {"basis", in.Basis}} {
		if err := need(p[0], p[1]); err != nil {
			return nil, err
		}
	}
	if !reRcept.MatchString(in.RceptNo) {
		return nil, errors.New("rceptNo 는 접수번호 14자리 숫자로 넣어 주세요")
	}
	if !reNote.MatchString(in.NoteNo) {
		return nil, errors.New("noteNo 는 \"12\" 또는 \"15-1\"처럼 숫자로 넣어 주세요")
	}
	if in.Basis != "연결" && in.Basis != "별도" {
		return nil, errors.New("basis 는 \"연결\" 또는 \"별도\"로 넣어 주세요")
	}
	var items []struct {
		TableID string `json:"tableId"`
		Title   string `json:"title,omitempty"`
		NoteNo  string `json:"noteNo,omitempty"`
		Basis   string `json:"basis,omitempty"`
		Source  string `json:"source,omitempty"`
		Origin  string `json:"origin,omitempty"`
	}
	q := url.Values{"rceptNo": {in.RceptNo}, "noteNo": {in.NoteNo}, "basis": {in.Basis}}
	if err := s.get(ctx, "/api/v1/filings/tables", q, &items); err != nil {
		return nil, err
	}
	out := map[string]any{"total": len(items), "tables": items}
	if len(items) == 0 {
		out["tables"] = []any{}
		out["note"] = "이 공시에서 그 주석 번호의 표를 찾지 못했습니다."
	}
	return out, nil
}

func (s *svc) getDocumentTable(ctx context.Context, args json.RawMessage) (any, error) {
	var in struct {
		TableID  string  `json:"tableId"`
		StartRow flexInt `json:"startRow"`
		MaxRows  flexInt `json:"maxRows"`
	}
	if err := parse(args, &in); err != nil {
		return nil, err
	}
	id := strings.TrimSpace(in.TableID)
	if err := need("tableId", id); err != nil {
		return nil, err
	}
	if !strings.Contains(id, "#") {
		return nil, errors.New("\"#\"이 없는 번호는 공시 표입니다. get_filing_table 로 읽어 주세요")
	}
	var t struct {
		TableID string     `json:"tableId"`
		Title   string     `json:"title"`
		Unit    string     `json:"unit"`
		Origin  string     `json:"origin"`
		Rows    [][]string `json:"rows"`
		Dataset *dataset   `json:"dataset"`
	}
	// 번호의 # 은 %23 으로 보낸다.
	if err := s.get(ctx, "/api/v1/filings/document-tables/"+url.PathEscape(id), nil, &t); err != nil {
		return nil, err
	}
	if t.TableID == "" {
		t.TableID = id
	}
	if t.Rows == nil {
		t.Rows = [][]string{}
	}
	total := len(t.Rows)
	lo, hi := window(total, in.StartRow.offset(), in.MaxRows.or(defRows, maxRows))
	// 행마다 표 전체에서의 행 번호 r 을 붙인다(0 은 머리 행). 카드와 계산의 행 번호는 이 r 이다.
	// startRow 로 이어 읽어도 번호가 어긋나지 않게 하고, 머리 행이 이 쪽에 없으면 header 로 따로 준다.
	rows := make([]map[string]any, 0, hi-lo)
	for i, r := range t.Rows[lo:hi] {
		cells := make([]string, len(r))
		for j := range r {
			cells[j] = clip(r[j], maxCellChars)
		}
		rows = append(rows, map[string]any{"r": lo + i, "cells": cells})
	}
	out := map[string]any{
		"tableId": t.TableID, "title": t.Title, "rows": rows,
		"totalRows": total, "startRow": lo, "truncated": hi < total, "verified": false,
	}
	if lo > 0 && total > 0 {
		head := make([]string, len(t.Rows[0]))
		for j := range t.Rows[0] {
			head[j] = clip(t.Rows[0][j], maxCellChars)
		}
		out["header"] = head
	}
	putStr(out, "unit", t.Unit)
	putStr(out, "origin", t.Origin)
	putVersion(out, t.Dataset)
	note := "원문에서 글자 그대로 읽은 표입니다. 숫자를 검산하지 않았습니다. 행의 r 은 표 전체에서의 행 번호이고(0 은 머리 행), 카드(add_table_card 의 rows)와 계산(doc_cell 의 row)에는 이 r 을 넣습니다."
	if hi < total {
		out["nextStartRow"] = hi
		note += fmt.Sprintf(" 전체 %d행 가운데 %d~%d번째 행만 담았습니다. 이어서 읽으려면 startRow 에 %d 을 넣어 다시 불러 주세요.", total, lo+1, hi, hi)
	}
	out["note"] = note
	return out, nil
}

// ---- 문서 ----

type serverDoc struct {
	ID          docRef          `json:"id"`
	Kind        string          `json:"kind"`
	Company     string          `json:"company"`
	Title       string          `json:"title"`
	Publisher   string          `json:"publisher"`
	Date        flexDate        `json:"date"`
	Summary     string          `json:"summary"`
	Figures     json.RawMessage `json:"figures"`
	Tags        json.RawMessage `json:"tags"`
	URL         string          `json:"url"`
	Uploaded    bool            `json:"uploaded"`
	DocumentKey string          `json:"documentKey"`
	// SummaryVersion 은 요약을 만든 프롬프트와 모델이다(#784, 예: dart-summary-1:모델). 요약이 없거나 이 칸을 모르는 판이면 비어 있다.
	SummaryVersion string `json:"summaryVersion"`
	// Pending 은 고른 뒤 아직 적재되지 않은 뉴스 기사라는 표시다(#768). 고른 원본으로 열어 준 것이다.
	Pending bool `json:"pending"`
}

// AutoSummaryNote 는 공시 원문의 요약에 붙이는 말이다. telescope 가 적재할 때 모델로 만든 요약이라(#645) 원문과 구분한다.
const AutoSummaryNote = "이 요약은 telescope 가 적재할 때 모델로 만든 자동 요약입니다. 문서를 고르는 데만 쓰고, 숫자와 사실은 list_document_units 와 get_document_unit 으로 원문을 읽거나 공시 표로 확인한 뒤 근거를 다세요."

// UploadSummaryNote 는 사용자가 telescope 에 올린 문서(kind internal)의 요약과 수치에 붙이는 말이다(#787, #791).
// 자료 준비 때 모델이 원문을 요약하고 표 칸을 읽어 낸 것이고, 업로드 문서는 원문 단위가 없어 대조할 수 없다.
const UploadSummaryNote = "이 요약과 수치(figures)는 사용자가 telescope 에 올린 자료를 모델이 요약하고 읽어 낸 자동 요약입니다. 업로드 문서는 원문 단위가 없어 대조할 수 없으니 사실로 인용하지 말고, 문서를 고르는 데만 쓰며, 숫자는 공시 표로 확인한 뒤 근거를 다세요."

// autoSummary 는 요약이 telescope 가 모델로 만든 자동 요약인지 본다. 새 판은 summaryVersion 으로 알리고(#784),
// 이 칸이 없는 옛 판은 공시 원문(dart)과 업로드 문서(자료 준비 때 모델이 만든 결과)에만 자동 요약이 있다.
func (d serverDoc) autoSummary() bool {
	return d.Summary != "" && (d.SummaryVersion != "" || d.Kind == "dart" || d.Uploaded)
}

// hasItems 는 JSON 목록이 비어 있지 않은지 본다.
func hasItems(raw json.RawMessage) bool {
	var xs []json.RawMessage
	return json.Unmarshal(raw, &xs) == nil && len(xs) > 0
}

// autoPreview 는 문서 목록에 붙일 자동 요약의 첫 문장이다. 문서를 열기 전에 고르기 쉽게 한다.
func (d serverDoc) autoPreview() string {
	if !d.autoSummary() {
		return ""
	}
	for _, l := range strings.Split(d.Summary, "\n") {
		if l = strings.TrimSpace(l); l != "" {
			return clip(l, 120)
		}
	}
	return ""
}

// card 는 목록과 단건이 함께 쓰는 문서의 추린 모양이다.
func (d serverDoc) card() map[string]any {
	out := map[string]any{"documentId": d.ID.value(), "kind": d.Kind, "company": d.Company, "title": d.Title}
	putStr(out, "publisher", d.Publisher)
	putStr(out, "date", string(d.Date))
	putStr(out, "url", d.URL)
	putStr(out, "documentKey", d.DocumentKey)
	return out
}

func (s *svc) listDocuments(ctx context.Context, args json.RawMessage) (any, error) {
	var in struct {
		Kind    json.RawMessage `json:"kind"`
		Company string          `json:"company"`
		Q       string          `json:"q"`
		Offset  flexInt         `json:"offset"`
		Limit   flexInt         `json:"limit"`
	}
	if err := parse(args, &in); err != nil {
		return nil, err
	}
	q := url.Values{}
	if k := kinds(in.Kind); k != "" {
		q.Set("kind", k)
	}
	if v := strings.TrimSpace(in.Company); v != "" {
		q.Set("company", v)
	}
	var note string
	if v := strings.TrimSpace(in.Q); v != "" {
		q.Set("q", v)
		// telescope 는 종류를 정하지 않으면 뉴스도 함께 찾는데, 뉴스 검색어는 10낱말·200자까지라 넘으면 목록 전체가 실패한다.
		if k := q.Get("kind"); (k == "" || strings.Contains(k, "news")) && (len(strings.Fields(v)) > 10 || len([]rune(v)) > 200) {
			if k == "news" {
				return nil, errors.New("뉴스 검색어는 10낱말, 200자까지입니다. 낱말을 줄여 다시 불러 주세요")
			}
			q.Set("kind", "dart,ir,prelim")
			note = "검색어가 길어 뉴스는 빼고 찾았습니다(뉴스 검색어는 10낱말, 200자까지). "
		}
	}
	var items []struct {
		Doc serverDoc `json:"doc"`
		Why string    `json:"why"`
	}
	if err := s.get(ctx, "/api/v1/documents", q, &items); err != nil {
		return nil, err
	}
	total := len(items)
	lo, hi := window(total, in.Offset.offset(), in.Limit.or(defDocs, maxDocs))
	docs := make([]map[string]any, 0, hi-lo)
	for _, it := range items[lo:hi] {
		c := it.Doc.card()
		if p := it.Doc.autoPreview(); p != "" {
			c["summaryPreview"] = p
		}
		putStr(c, "why", it.Why)
		docs = append(docs, c)
	}
	out := map[string]any{"total": total, "offset": lo, "documents": docs, "truncated": hi < total}
	if hi < total {
		out["nextOffset"] = hi
		out["note"] = fmt.Sprintf("문서 %d건 가운데 %d~%d번째만 담았습니다. 이어서 보려면 offset 에 %d 을 넣거나 kind, company, q 로 좁혀 주세요.", total, lo+1, hi, hi)
	}
	if total == 0 {
		out["note"] = "맞는 문서가 없습니다. 조건을 줄여 다시 찾아 보세요. 조건이 없는데도 비어 있다면 telescope에 적재된 문서가 아직 없는 것입니다."
	}
	if note != "" {
		n, _ := out["note"].(string)
		out["note"] = strings.TrimSpace(note + n)
	}
	return out, nil
}

// kinds 는 글("dart,ir")과 배열(["dart","ir"]) 모두 받아 쉼표 글로 만든다.
func kinds(raw json.RawMessage) string {
	if len(raw) == 0 || string(raw) == "null" {
		return ""
	}
	var list []string
	if json.Unmarshal(raw, &list) != nil {
		var one string
		if json.Unmarshal(raw, &one) != nil {
			return ""
		}
		list = strings.Split(one, ",")
	}
	var out []string
	for _, k := range list {
		if k = strings.ToLower(strings.TrimSpace(k)); k != "" {
			out = append(out, k)
		}
	}
	return strings.Join(out, ",")
}

func (s *svc) getDocument(ctx context.Context, args json.RawMessage) (any, error) {
	var in struct {
		DocumentID docRef `json:"documentId"`
	}
	if err := parse(args, &in); err != nil {
		return nil, err
	}
	if err := in.DocumentID.check(); err != nil {
		return nil, err
	}
	var d serverDoc
	if err := s.get(ctx, "/api/v1/documents/"+in.DocumentID.path(), nil, &d); err != nil {
		return nil, err
	}
	if d.ID.s == "" {
		d.ID = in.DocumentID
	}
	out := d.card()
	if d.ID.news() || d.Kind == "news" {
		out["note"] = "뉴스 기사입니다. telescope에는 요약과 원문 주소만 있고 본문은 없습니다. 흐름을 보는 데만 쓰고, 숫자는 공시와 IR 자료로 확인해 주세요."
		if d.Pending {
			// 고른 뒤 아직 적재되지 않은 기사다(#768). 근거 번호와 카드로 쓸 수 있지만, 적재되면 요약이 바뀔 수 있다.
			out["pending"] = true
			out["note"] = "고른 뒤 아직 적재되지 않은 뉴스 기사입니다(적재 전). 근거 번호와 카드로 쓸 수 있지만, 요약은 네이버 설명이고 본문은 없습니다. 흐름을 보는 데만 쓰고, 숫자는 공시와 IR 자료로 확인해 주세요."
		}
	} else {
		out["uploaded"] = d.Uploaded
	}
	if d.Summary != "" {
		out["summary"] = clip(d.Summary, maxSummary)
		if len([]rune(d.Summary)) > maxSummary {
			out["summaryTruncated"] = true
		}
		if d.autoSummary() && !d.Uploaded {
			out["summaryNote"] = AutoSummaryNote
		}
	}
	// 업로드 문서의 요약과 수치는 어느 판이든(summaryVersion 이 없는 main 과 #785 전에 만든 결과 포함) 모델이 만든 것이다.
	// 요약 없이 수치만 있어도 붙인다.
	if d.Uploaded && (d.Summary != "" || hasItems(d.Figures)) {
		out["summaryNote"] = UploadSummaryNote
	}
	putStr(out, "summaryVersion", d.SummaryVersion)
	putList(out, "figures", d.Figures, 40)
	putList(out, "tags", d.Tags, 40)
	return out, nil
}

// putList 는 빈 목록이 아니면 앞의 max 개만 담는다.
func putList(out map[string]any, key string, raw json.RawMessage, max int) {
	var xs []json.RawMessage
	if json.Unmarshal(raw, &xs) != nil || len(xs) == 0 {
		return
	}
	if len(xs) > max {
		out[key+"Total"] = len(xs)
		xs = xs[:max]
	}
	out[key] = xs
}

func (s *svc) listDocumentUnits(ctx context.Context, args json.RawMessage) (any, error) {
	var in struct {
		DocumentID docRef  `json:"documentId"`
		Offset     flexInt `json:"offset"`
		Limit      flexInt `json:"limit"`
	}
	if err := parse(args, &in); err != nil {
		return nil, err
	}
	if err := in.DocumentID.check(); err != nil {
		return nil, err
	}
	if in.DocumentID.news() {
		return map[string]any{"documentId": in.DocumentID.value(), "total": 0, "offset": 0, "units": []any{}, "truncated": false, "note": newsNote}, nil
	}
	var units []struct {
		UnitID  string `json:"unitId"`
		Title   string `json:"title,omitempty"`
		Page    *int   `json:"page,omitempty"`
		Preview string `json:"preview,omitempty"`
	}
	if err := s.get(ctx, "/api/v1/documents/"+in.DocumentID.path()+"/units", nil, &units); err != nil {
		return nil, err
	}
	total := len(units)
	lo, hi := window(total, in.Offset.offset(), in.Limit.or(defUnits, maxUnits))
	page := units[lo:hi]
	for i := range page {
		page[i].Preview = clip(page[i].Preview, 120)
	}
	out := map[string]any{"documentId": in.DocumentID.value(), "total": total, "offset": lo, "units": page, "truncated": hi < total}
	if len(page) == 0 {
		out["units"] = []any{}
	}
	if hi < total {
		out["nextOffset"] = hi
		out["note"] = fmt.Sprintf("단위 %d개 가운데 %d~%d번째만 담았습니다. 이어서 보려면 offset 에 %d 을 넣어 다시 불러 주세요.", total, lo+1, hi, hi)
	}
	if total == 0 {
		out["note"] = "이 문서에는 읽을 수 있는 본문 단위가 없습니다. 사용자가 올린 문서는 본문 단위를 제공하지 않습니다."
	}
	return out, nil
}

func (s *svc) getDocumentUnit(ctx context.Context, args json.RawMessage) (any, error) {
	var in struct {
		DocumentID docRef  `json:"documentId"`
		UnitID     string  `json:"unitId"`
		StartChar  flexInt `json:"startChar"`
		MaxChars   flexInt `json:"maxChars"`
	}
	if err := parse(args, &in); err != nil {
		return nil, err
	}
	if err := in.DocumentID.check(); err != nil {
		return nil, err
	}
	if in.DocumentID.news() {
		return nil, errors.New(newsNote)
	}
	unit := strings.TrimSpace(in.UnitID)
	if err := need("unitId", unit); err != nil {
		return nil, err
	}
	var u struct {
		UnitID   string   `json:"unitId"`
		Title    string   `json:"title"`
		Page     *int     `json:"page"`
		Text     string   `json:"text"`
		TableIDs []string `json:"tableIds"`
	}
	path := "/api/v1/documents/" + in.DocumentID.path() + "/units/" + url.PathEscape(unit)
	if err := s.get(ctx, path, nil, &u); err != nil {
		return nil, err
	}
	if u.UnitID == "" {
		u.UnitID = unit
	}
	text, byModel := plain(u.Text)
	r := []rune(text)
	total := len(r)
	lo, hi := window(total, in.StartChar.offset(), in.MaxChars.or(defChars, maxChars))
	if u.TableIDs == nil {
		u.TableIDs = []string{}
	}
	out := map[string]any{
		"documentId": in.DocumentID.value(), "unitId": u.UnitID, "title": u.Title,
		"text": string(r[lo:hi]), "tableIds": u.TableIDs,
		"totalChars": total, "startChar": lo, "truncated": hi < total,
	}
	if u.Page != nil {
		out["page"] = *u.Page
	}
	if byModel {
		out["reading"] = modelRead
	}
	if hi < total {
		out["nextStartChar"] = hi
		out["note"] = fmt.Sprintf("본문 %d자 가운데 %d~%d번째 글자만 담았습니다. 이어서 읽으려면 startChar 에 %d 을 넣어 다시 불러 주세요.", total, lo+1, hi, hi)
	}
	return out, nil
}

// vlmMark 는 telescope 가 그림을 모델로 읽은 줄마다 앞에 붙이는 표시다.
const vlmMark = "[VLM 판독, 확인 필요]"

const modelRead = "이 본문은 그림을 모델이 읽은 것이라 원문과 다를 수 있습니다. 중요한 숫자는 원문과 맞춰 볼 필요가 있다고 알려 주세요."

// plain 은 줄마다 되풀이되는 판독 표시를 떼어 낸다. 표시가 있었는지는 byModel 로 알려 결과에 한 번만 적는다.
func plain(text string) (out string, byModel bool) {
	if !strings.Contains(text, vlmMark) {
		return text, false
	}
	return strings.ReplaceAll(strings.ReplaceAll(text, vlmMark+" ", ""), vlmMark, ""), true
}

const (
	findWorkers  = 6   // 한 번에 읽는 단위 수
	findLines    = 6   // 단위 하나에서 돌려주는 줄 수
	findLineChar = 200 // 줄 하나의 글자 수
	findHits     = 40  // 돌려주는 단위 수
	findTables   = 6   // 단위 하나에서 번호까지 돌려주는 표의 수
)

func (s *svc) findInDocument(ctx context.Context, args json.RawMessage) (any, error) {
	var in struct {
		DocumentID docRef `json:"documentId"`
		Q          string `json:"q"`
	}
	if err := parse(args, &in); err != nil {
		return nil, err
	}
	if err := in.DocumentID.check(); err != nil {
		return nil, err
	}
	var words []string
	for _, w := range strings.FieldsFunc(in.Q, func(r rune) bool { return r == ',' || r == '\n' }) {
		if w = strings.ToLower(strings.TrimSpace(w)); w != "" {
			words = append(words, w)
		}
	}
	if len(words) == 0 {
		return nil, errors.New("q 에 찾을 낱말을 넣어 주세요")
	}
	if in.DocumentID.news() {
		return map[string]any{"documentId": in.DocumentID.value(), "words": words, "searchedUnits": 0, "hits": []any{}, "note": newsNote}, nil
	}
	var units []struct {
		UnitID string `json:"unitId"`
		Title  string `json:"title"`
		Page   *int   `json:"page"`
	}
	if err := s.get(ctx, "/api/v1/documents/"+in.DocumentID.path()+"/units", nil, &units); err != nil {
		return nil, err
	}
	out := map[string]any{"documentId": in.DocumentID.value(), "words": words, "searchedUnits": len(units)}
	if len(units) == 0 {
		out["hits"] = []any{}
		out["note"] = "이 문서에는 읽을 수 있는 본문 단위가 없습니다. 사용자가 올린 문서는 본문 단위를 제공하지 않습니다."
		return out, nil
	}
	if len(units) > maxUnits {
		out["note"] = fmt.Sprintf("단위 %d개 가운데 앞의 %d개만 찾았습니다.", len(units), maxUnits)
		out["searchedUnits"] = maxUnits
		units = units[:maxUnits]
	}

	type found struct {
		hit map[string]any
		err error
	}
	res := make([]found, len(units))
	jobs := make(chan int)
	var wg sync.WaitGroup
	for w := 0; w < findWorkers; w++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for i := range jobs {
				var u struct {
					Text     string   `json:"text"`
					TableIDs []string `json:"tableIds"`
				}
				path := "/api/v1/documents/" + in.DocumentID.path() + "/units/" + url.PathEscape(units[i].UnitID)
				if err := s.get(ctx, path, nil, &u); err != nil {
					res[i].err = err
					continue
				}
				text, _ := plain(u.Text)
				var lines []string
				more := 0
				for _, line := range strings.Split(text, "\n") {
					line = strings.TrimSpace(line)
					low := strings.ToLower(line)
					for _, w := range words {
						if strings.Contains(low, w) {
							if len(lines) < findLines {
								lines = append(lines, clip(line, findLineChar))
							} else {
								more++
							}
							break
						}
					}
				}
				if len(lines) == 0 {
					continue
				}
				h := map[string]any{"unitId": units[i].UnitID, "lines": lines}
				if units[i].Page != nil {
					h["page"] = *units[i].Page
				} else if units[i].Title != "" {
					h["title"] = units[i].Title
				}
				if more > 0 {
					h["moreLines"] = more
				}
				// 긴 절에는 표가 수십 개라 번호를 다 실으면 읽기 어렵다. 그때는 수만 알리고, 번호는 그 단위를 읽을 때 받는다.
				if n := len(u.TableIDs); n > 0 && n <= findTables {
					h["tableIds"] = u.TableIDs
				} else if n > findTables {
					h["tableCount"] = n
				}
				res[i].hit = h
			}
		}()
	}
	for i := range units {
		jobs <- i
	}
	close(jobs)
	wg.Wait()

	hits := []any{}
	failed, extra := 0, 0
	var firstErr error
	for _, r := range res {
		switch {
		case r.err != nil:
			failed++
			if firstErr == nil {
				firstErr = r.err
			}
		case r.hit != nil && len(hits) < findHits:
			hits = append(hits, r.hit)
		case r.hit != nil:
			extra++
		}
	}
	if failed == len(units) {
		return nil, firstErr
	}
	out["hits"] = hits
	if failed > 0 {
		// 읽지 못한 단위가 있으면 "없다"고 단정하지 못하게 알린다.
		out["unreadUnits"] = failed
		out["note"] = fmt.Sprintf("단위 %d개는 읽지 못했습니다. 그 안에 찾는 내용이 있을 수 있습니다.", failed)
	}
	if extra > 0 {
		out["moreUnits"] = extra
	}
	if len(hits) == 0 && failed == 0 {
		out["note"] = "이 문서의 본문에는 그 낱말이 나오지 않습니다. 표 안의 글자는 찾지 않았으니, 다른 낱말로 다시 찾거나 관련 쪽의 표를 읽어 확인해 주세요."
	}
	return out, nil
}

// ---- 문서 내용 검색 ----

// passage 는 GET /api/v1/documents/search 의 조각 하나다(research 의 DocumentSearchResponse.Hit).
type passage struct {
	DocumentID    int64    `json:"documentId"`
	DocumentKey   string   `json:"documentKey"`
	Company       string   `json:"company"`
	DocType       string   `json:"docType"`
	Period        string   `json:"period"`
	PublishedDate string   `json:"publishedDate"`
	UnitID        string   `json:"unitId"`
	Page          *int     `json:"page"`
	Section       string   `json:"section"`
	TableIDs      []string `json:"tableIds"`
	Text          string   `json:"text"`
	Score         float64  `json:"score"`
}

// searchCompany 는 회사 이름을 검색이 알아듣는 값으로 바꾼다.
// 검색 결과에는 SK브로드밴드가 "SKB"로 적히는데, 그 값을 회사 필터에 넣으면 오류 없이 빈 결과가 온다(서버에서 확인).
func searchCompany(name string) string {
	name = strings.TrimSpace(name)
	if strings.EqualFold(name, "SKB") {
		return "SK브로드밴드"
	}
	return name
}

func (s *svc) passages(ctx context.Context, q, company string, n int) (hits []passage, asOf string, missing int, err error) {
	v := url.Values{"q": {q}, "limit": {strconv.Itoa(n)}}
	if company != "" {
		v.Set("corpCode", company)
	}
	var r struct {
		AsOfDate string    `json:"asOfDate"`
		Hits     []passage `json:"hits"`
		Missing  int       `json:"missingDocuments"`
	}
	err = s.get(ctx, "/api/v1/documents/search", v, &r)
	return r.Hits, r.AsOfDate, r.Missing, err
}

func (s *svc) searchDocuments(ctx context.Context, args json.RawMessage) (any, error) {
	var in struct {
		Q       string  `json:"q"`
		Company string  `json:"company"`
		Limit   flexInt `json:"limit"`
	}
	if err := parse(args, &in); err != nil {
		return nil, err
	}
	q := strings.TrimSpace(in.Q)
	if err := need("q", q); err != nil {
		return nil, err
	}
	if len([]rune(q)) > 200-len([]rune(vlmMark))-1 {
		return nil, errors.New("q 가 너무 깁니다. 찾는 내용을 짧게 적어 주세요")
	}
	limit := in.Limit.or(defPassages, maxPassages)
	company := searchCompany(in.Company)
	// 같은 문장이 분기마다 되풀이되어 윗자리를 채우므로 넉넉히 받아 겹치는 것을 줄인다. 서버 상한은 50개다.
	fetch := limit * 3
	if fetch > 50 {
		fetch = 50
	}

	// 두 번 찾는다. 그림을 모델이 읽은 쪽은 줄마다 판독 표시가 붙은 채로 검색 저장소에 들어 있어서,
	// 평소 질문으로는 잘 나오지 않고 질문 앞에 같은 표시를 붙여야 나온다(서버에서 확인).
	// telescope 가 표시를 빼고 다시 적재하면 두 번째 검색은 없애도 된다.
	type res struct {
		hits    []passage
		asOf    string
		missing int
		err     error
	}
	read := make(chan res, 1)
	go func() {
		h, a, m, err := s.passages(ctx, vlmMark+" "+q, company, fetch)
		read <- res{h, a, m, err}
	}()
	plainHits, asOf, missing, err := s.passages(ctx, q, company, fetch)
	vr := <-read
	if err != nil {
		return nil, err
	}

	seen := map[string]int{} // 글 → out 의 자리
	var out []map[string]any
	add := func(p passage, byModel bool) {
		text, marked := plain(p.Text)
		text = strings.TrimSpace(text)
		key := strings.Join(strings.Fields(text), "")
		if i, ok := seen[key]; ok {
			// 같은 글이 다른 문서에도 있다. 더 최근 것을 남기고 몇 군데 더 있는지만 센다.
			if p.PublishedDate > str(out[i], "publishedDate") {
				n := out[i]["alsoIn"]
				out[i] = passageView(p, text, marked || byModel)
				out[i]["alsoIn"] = n
			}
			cnt, _ := out[i]["alsoIn"].(int)
			out[i]["alsoIn"] = cnt + 1
			return
		}
		seen[key] = len(out)
		out = append(out, passageView(p, text, marked || byModel))
	}
	// 두 결과의 점수는 서로 견줄 수 없으므로 번갈아 싣는다. 표시를 붙여 찾은 쪽에서는 판독 조각만 쓴다.
	var readHits []passage
	if vr.err == nil {
		for _, p := range vr.hits {
			if strings.Contains(p.Text, vlmMark) {
				readHits = append(readHits, p)
			}
		}
	}
	for i := 0; i < len(plainHits) || i < len(readHits); i++ {
		if i < len(plainHits) {
			add(plainHits[i], false)
		}
		if i < len(readHits) {
			add(readHits[i], true)
		}
	}
	if len(out) > limit {
		out = out[:limit]
	}
	result := map[string]any{"passages": out, "asOfDate": asOf}
	if out == nil {
		result["passages"] = []any{}
	}
	var notes []string
	if missing > 0 {
		result["missingDocuments"] = missing
		notes = append(notes, fmt.Sprintf("문서 %d건은 아직 검색할 수 없는 상태입니다. 그 안에 찾는 내용이 있을 수 있습니다.", missing))
	}
	switch {
	case len(out) == 0 && company != "":
		notes = append(notes, "맞는 대목이 없습니다. company 는 list_coverage 의 catalog 에 있는 회사 키여야 하고, 다른 값이면 오류 없이 빈 결과가 옵니다.")
	case len(out) == 0:
		notes = append(notes, "맞는 대목이 없습니다.")
	default:
		notes = append(notes, "가까운 대목 순이 아니라 두 가지 방법으로 찾은 것을 번갈아 실었습니다. 관련이 없는 대목이 섞일 수 있으니 글과 period 를 보고 판단해 주세요.")
	}
	if vr.err != nil {
		notes = append(notes, "그림을 읽은 쪽(일부 IR 자료)은 이번에 찾지 못했습니다. 그런 자료는 find_in_document 로 확인해 주세요.")
	}
	result["note"] = strings.Join(notes, " ")
	return result, nil
}

func str(m map[string]any, k string) string {
	v, _ := m[k].(string)
	return v
}

// passageView 는 조각 하나를 에이전트가 이어서 쓰기 좋은 모양으로 바꾼다.
func passageView(p passage, text string, byModel bool) map[string]any {
	unit := p.UnitID
	// 검색은 단위 번호를 "문서키#p3" 모양으로 주는데 본문을 여는 경로는 "p3" 만 받는다(서버에서 확인).
	if i := strings.LastIndex(unit, "#"); i >= 0 {
		unit = unit[i+1:]
	}
	v := map[string]any{"documentId": p.DocumentID, "company": p.Company, "docType": p.DocType, "unitId": unit,
		"text": clip(text, 600), "score": p.Score}
	putStr(v, "period", p.Period)
	putStr(v, "publishedDate", p.PublishedDate)
	putStr(v, "section", clip(p.Section, 80))
	if p.Page != nil {
		v["page"] = *p.Page
	}
	if len(p.TableIDs) > 0 {
		v["tableIds"] = p.TableIDs
	}
	if byModel {
		v["reading"] = "그림을 모델이 읽은 글입니다. 숫자는 원문과 맞춰 볼 필요가 있습니다."
	}
	return v
}

// ---- 회사와 기간의 범위 ----

// coverage 는 telescope 가 주요 지표를 주는 회사와 기간이다. 회사와 기간을 비우고 대시보드를 부르면
// telescope 가 정해 둔 회사 전체와 가진 기간 전체가 오므로, 그 응답에서 읽는다(research 의 DashboardQuery).
func (s *svc) coverage(ctx context.Context, _ json.RawMessage) (any, error) {
	var d struct {
		Values []struct {
			Company string `json:"company"`
			Period  string `json:"period"`
		} `json:"values"`
	}
	if err := s.get(ctx, "/api/v1/dashboard", url.Values{"metrics": {"rev"}}, &d); err != nil {
		return nil, err
	}
	var companies []string
	seenCo, seenYear := map[string]bool{}, map[int]bool{}
	latestQ := ""
	for _, v := range d.Values {
		if v.Company != "" && !seenCo[v.Company] {
			seenCo[v.Company] = true
			companies = append(companies, v.Company)
		}
		if len(v.Period) == 4 {
			if y, err := strconv.Atoi(v.Period); err == nil {
				seenYear[y] = true
			}
		} else if len(v.Period) == 6 && v.Period > latestQ {
			latestQ = v.Period
		}
	}
	years := make([]int, 0, len(seenYear))
	for y := range seenYear {
		years = append(years, y)
	}
	sort.Ints(years)
	out := map[string]any{"companies": companies, "years": years}
	if companies == nil {
		out["companies"] = []string{}
	}
	putStr(out, "latestQuarter", latestQ)
	if l, err := co.Load(ctx, s.c); err == nil {
		catalog := make([]map[string]any, 0, len(l))
		for _, c := range l {
			m := map[string]any{"company": c.Short, "listed": c.Listed}
			putStr(m, "name", c.Name)
			putStr(m, "industry", c.IndustryName)
			catalog = append(catalog, m)
		}
		out["catalog"] = catalog
	}
	if len(companies) == 0 || len(years) == 0 {
		out["note"] = "telescope 가 지표 값을 돌려주지 않아 범위를 알 수 없습니다."
	}
	return out, nil
}

// ---- 지표 이름 목록 ----

func (s *svc) listMetricKeys(ctx context.Context, _ json.RawMessage) (any, error) {
	var keys []struct {
		ID          string   `json:"id"`
		Name        string   `json:"name"`
		Kind        string   `json:"kind"`
		Quarterly   bool     `json:"quarterly"`
		SeparateFor []string `json:"separateFor"`
	}
	if err := s.get(ctx, "/api/v1/financials/metrics/keys", nil, &keys); err != nil {
		return nil, err
	}
	out := make([]map[string]any, 0, len(keys))
	for _, k := range keys {
		m := map[string]any{"id": k.ID, "name": k.Name, "kind": k.Kind, "quarterly": k.Quarterly}
		if len(k.SeparateFor) > 0 {
			m["separateFor"] = k.SeparateFor
		}
		out = append(out, m)
	}
	return map[string]any{"metrics": out, "note": "kind 가 none 인 지표는 값이 오지 않습니다."}, nil
}

// ---- 주요 지표 ----

// metricIDs 는 값이 오는 지표 이름을 쉼표 글로 돌려준다.
func (s *svc) metricIDs(ctx context.Context) (string, error) {
	var keys []struct {
		ID   string `json:"id"`
		Kind string `json:"kind"`
	}
	if err := s.get(ctx, "/api/v1/financials/metrics/keys", nil, &keys); err != nil {
		return "", err
	}
	var ids []string
	for _, k := range keys {
		if k.ID != "" && k.Kind != "none" {
			ids = append(ids, k.ID)
		}
	}
	if len(ids) == 0 {
		return "", errors.New("telescope에서 지표 이름 목록을 받지 못했습니다. metrics 에 지표 이름을 넣어 다시 불러 주세요")
	}
	return strings.Join(ids, ","), nil
}

func (s *svc) getDashboard(ctx context.Context, args json.RawMessage) (any, error) {
	var in struct {
		Companies string  `json:"companies"`
		Metrics   string  `json:"metrics"`
		From      string  `json:"from"`
		To        string  `json:"to"`
		Offset    flexInt `json:"offset"`
		Limit     flexInt `json:"limit"`
	}
	if err := parse(args, &in); err != nil {
		return nil, err
	}
	in.From, in.To = strings.ToUpper(strings.TrimSpace(in.From)), strings.ToUpper(strings.TrimSpace(in.To))
	for _, p := range [][2]string{{"from", in.From}, {"to", in.To}} {
		if p[1] != "" && !rePeriod.MatchString(p[1]) {
			return nil, fmt.Errorf("%s 는 \"2025\" 또는 \"2025Q1\" 모양으로 넣어 주세요", p[0])
		}
	}
	if in.From != "" && in.To != "" && periodBound(in.From, true) > periodBound(in.To, false) {
		return nil, errors.New("from 이 to 보다 뒤입니다. 기간의 순서를 확인해 주세요")
	}
	// 터미널 도구용 공개 조회(#540)는 회사와 지표를 꼭 받는다. 비었으면 웹 화면의 대시보드처럼
	// telescope 의 상장사 전부와 모든 지표로 채운다. 회사 목록은 telescope 에서 받는다.
	companies, metrics := s.companyKeys(ctx, csv(in.Companies)), csv(in.Metrics)
	if companies == "" {
		l, err := co.Load(ctx, s.c)
		if err != nil || len(l.Shorts(true)) == 0 {
			return nil, errors.New("telescope 의 회사 목록을 받지 못했습니다. companies 에 회사를 넣어 주세요(list_coverage 로 확인합니다)")
		}
		companies = strings.Join(l.Shorts(true), ",")
	}
	if metrics == "" {
		all, err := s.metricIDs(ctx)
		if err != nil {
			return nil, err
		}
		metrics = all
	}
	q := url.Values{}
	// 서버는 빈 항목이 든 쉼표 목록을 받지 않는다.
	for _, p := range [][2]string{{"companies", companies}, {"metrics", metrics}, {"from", in.From}, {"to", in.To}} {
		if p[1] != "" {
			q.Set(p[0], p[1])
		}
	}
	// derived 는 계산으로 낸 값(예: 4분기 = 연간 - 3분기 누적)이다. inputs 에 계산에 쓴 값과 근거 표 번호가 있다.
	type derived struct {
		Op     string `json:"op,omitempty"`
		Expr   string `json:"expr,omitempty"`
		Inputs []struct {
			Role    string       `json:"role,omitempty"`
			TableID string       `json:"tableId,omitempty"`
			Period  string       `json:"period,omitempty"`
			Value   *json.Number `json:"value,omitempty"`
		} `json:"inputs,omitempty"`
	}
	var d struct {
		Values []struct {
			Metric  string       `json:"metric"`
			Company string       `json:"company"`
			Basis   string       `json:"basis,omitempty"`
			Period  string       `json:"period"`
			Value   *json.Number `json:"value"`
			Unit    string       `json:"unit,omitempty"`
			TableID string       `json:"tableId,omitempty"`
			Member  string       `json:"member,omitempty"`
			Derived *derived     `json:"derived,omitempty"`
		} `json:"values"`
		Missing []struct {
			Metric  string `json:"metric"`
			Company string `json:"company"`
			Basis   string `json:"basis,omitempty"`
			Period  string `json:"period"`
			Reason  string `json:"reason,omitempty"`
		} `json:"missing"`
		Dataset *dataset `json:"dataset"`
	}
	if err := s.get(ctx, "/api/v1/financials/metrics", q, &d); err != nil {
		if strings.HasSuffix(err.Error(), "(C001)") {
			return nil, fmt.Errorf("입력값이 올바르지 않습니다. 회사(list_coverage 의 catalog 에 있는 상장사)와 지표 이름이 telescope에 있는 것인지 확인해 주세요. 지표 이름은 list_metric_keys 로 봅니다 (C001)")
		}
		return nil, err
	}
	total := len(d.Values)
	lo, hi := window(total, in.Offset.offset(), in.Limit.or(defValues, maxValues))
	out := map[string]any{"total": total, "offset": lo, "values": append(d.Values[:0:0], d.Values[lo:hi]...), "truncated": hi < total}
	if total == 0 {
		out["values"] = []any{}
	}
	var notes []string
	if hi < total {
		out["nextOffset"] = hi
		notes = append(notes, fmt.Sprintf("값 %d개 가운데 %d~%d번째만 담았습니다. companies, metrics, from, to 로 좁히거나 offset 에 %d 을 넣어 이어서 받아 주세요.", total, lo+1, hi, hi))
	}
	if n := len(d.Missing); n > 0 {
		out["missingTotal"] = n
		if n > maxMissing {
			d.Missing = d.Missing[:maxMissing]
			notes = append(notes, fmt.Sprintf("값이 없는 칸 %d개 가운데 앞의 %d개만 담았습니다.", n, maxMissing))
		}
		out["missing"] = d.Missing
	}
	if total == 0 {
		notes = append(notes, "조건에 맞는 값이 없습니다. 회사 표기, 지표 이름, 기간을 다시 확인해 주세요.")
	}
	if len(notes) > 0 {
		out["note"] = strings.Join(notes, " ")
	}
	putVersion(out, d.Dataset)
	return out, nil
}

func putStr(out map[string]any, key, v string) {
	if v != "" {
		out[key] = v
	}
}

// putVersion 은 이번 조회에 쓰인 데이터 판 번호를 붙인다.
func putVersion(out map[string]any, d *dataset) {
	if d != nil && d.DataVersionID != nil {
		out["dataVersionId"] = *d.DataVersionID
	}
}

var (
	reRcept  = regexp.MustCompile(`^[0-9]{14}$`)
	reNote   = regexp.MustCompile(`^[0-9]{1,3}(-[0-9]{1,3})?$`)
	rePeriod = regexp.MustCompile(`^[0-9]{4}(Q[1-4])?$`)
)

// periodBound 는 기간을 견줄 수 있는 수로 바꾼다. 연간은 아래쪽이 그해의 처음, 위쪽이 그해의 끝이다(서버와 같은 규칙).
func periodBound(p string, low bool) int {
	y, _ := strconv.Atoi(p[:4])
	if len(p) == 4 {
		if low {
			return y * 10
		}
		return y*10 + 9
	}
	return y*10 + int(p[5]-'0')
}

// csv 는 쉼표 목록에서 빈 항목과 겹친 항목을 뺀다.
// companyKeys 는 쉼표로 이은 회사들을 telescope 의 회사 키로 맞춘다("SK텔레콤" → "SKT").
// 목록에 없는 값은 그대로 두고 telescope 가 가리게 한다.
func (s *svc) companyKeys(ctx context.Context, v string) string {
	if v == "" {
		return ""
	}
	l, err := co.Load(ctx, s.c)
	if err != nil {
		return v
	}
	parts := strings.Split(v, ",")
	for i, p := range parts {
		if c, ok := l.Find(p); ok {
			parts[i] = c.Short
		}
	}
	return strings.Join(parts, ",")
}

func csv(v string) string {
	var out []string
	seen := map[string]bool{}
	for _, x := range strings.Split(v, ",") {
		if x = strings.TrimSpace(x); x != "" && !seen[x] {
			seen[x] = true
			out = append(out, x)
		}
	}
	return strings.Join(out, ",")
}

// flexDate 는 날짜를 글("2026-01-02")로도, 수의 배열([2026,1,2])로도 받는다.
type flexDate string

func (d *flexDate) UnmarshalJSON(b []byte) error {
	var s string
	if json.Unmarshal(b, &s) == nil {
		*d = flexDate(s)
		return nil
	}
	var a []int
	if json.Unmarshal(b, &a) == nil && len(a) == 3 {
		*d = flexDate(fmt.Sprintf("%04d-%02d-%02d", a[0], a[1], a[2]))
	}
	return nil
}
