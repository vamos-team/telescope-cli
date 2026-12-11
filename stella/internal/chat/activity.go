package chat

import (
	"fmt"
	"strings"
)

func arg(in map[string]any, keys ...string) string {
	for _, k := range keys {
		if v, ok := in[k]; ok && v != nil {
			s := strings.TrimSpace(fmt.Sprint(v))
			if s != "" && s != "<nil>" {
				if len([]rune(s)) > 40 {
					s = string([]rune(s)[:40]) + "…"
				}
				return s
			}
		}
	}
	return ""
}

func with(base, detail string) string {
	if detail == "" {
		return base
	}
	return base + ": " + detail
}

// Activity 는 에이전트가 부른 도구를 사용자가 읽는 한 줄로 바꾼다.
func Activity(tool string, in map[string]any) string {
	switch tool {
	case "search_filing_tables":
		return with("telescope에서 공시 표를 찾습니다", arg(in, "q"))
	case "get_filing_table":
		return "공시 표를 읽습니다"
	case "list_filing_tables":
		return with("주석 표를 찾습니다", arg(in, "noteNo"))
	case "get_document_table":
		return "문서 안의 표를 읽습니다"
	case "list_documents":
		return with("telescope에서 문서를 찾습니다", strings.TrimSpace(arg(in, "company")+" "+arg(in, "q")))
	case "search_live_news":
		return with("네이버에서 적재 전 최신 뉴스를 찾습니다", strings.TrimSpace(arg(in, "company")+" "+arg(in, "q")))
	case "pick_live_news":
		return "근거로 쓸 기사를 골라 telescope 에 남깁니다"
	case "get_document":
		return "문서 정보를 확인합니다"
	case "list_document_units":
		return "문서의 목차를 봅니다"
	case "get_document_unit":
		return "문서 본문을 읽습니다"
	case "write_report":
		return with("보고서를 만듭니다", arg(in, "title"))
	case "search_documents":
		return with("telescope의 문서에서 내용을 찾습니다", strings.TrimSpace(arg(in, "company")+" "+arg(in, "q")))
	case "list_coverage":
		return "telescope 가 가진 회사와 기간을 확인합니다"
	case "list_metric_keys":
		return "지표 이름을 확인합니다"
	case "find_in_document":
		return with("문서 안에서 찾습니다", arg(in, "q"))
	case "get_dashboard":
		return with("주요 지표를 받습니다", strings.TrimSpace(arg(in, "companies")+" "+arg(in, "metrics")))
	case "calculate":
		return with("계산합니다", arg(in, "title"))
	case "add_calc_card":
		return "계산 카드를 페이지에 올립니다"
	case "find_people":
		return with("사람을 찾습니다", arg(in, "q"))
	case "list_canvas_members":
		return "공유 명단을 봅니다"
	case "share_canvas":
		if arg(in, "role") == "none" {
			return "공유 명단에서 뺍니다"
		}
		return "페이지에 초대합니다"
	case "list_canvases":
		return "페이지 목록을 봅니다"
	case "create_canvas":
		if arg(in, "where") == "local" {
			return with("내 컴퓨터 페이지를 만듭니다", arg(in, "name"))
		}
		return with("새 페이지를 만듭니다", arg(in, "name"))
	case "add_internal_file_card":
		return with("내 컴퓨터 페이지에 사내 자료를 올립니다", arg(in, "path"))
	case "open_canvas":
		return "페이지를 읽습니다"
	case "add_table_card":
		return "페이지에 표를 올립니다"
	case "add_document_card":
		return "페이지에 문서를 올립니다"
	case "add_dashboard_card":
		return "페이지에 차트를 올립니다"
	case "add_memo":
		return "페이지에 메모를 남깁니다"
	case "get_analyst_view", "get_analyst_insight":
		return "예측모델의 애널리스트 의견을 읽습니다"
	case "start_analyst_view":
		return "telescope 에서 애널리스트 의견을 만듭니다(1~2분)"
	case "add_question_memo":
		return "질문의 주제를 메모로 남기고 시작 카드와 잇습니다"
	case "add_summary_memo":
		return with("고른 카드를 요약 메모로 정리하고 잇습니다", arg(in, "title"))
	case "create_compare_card":
		return "비교 카드를 만듭니다"
	case "link_cards":
		return "카드를 연결합니다"
	case "unlink_cards":
		return "카드의 연결을 끊습니다"
	case "move_card":
		return "카드를 옮깁니다"
	case "remove_card":
		return "카드를 지웁니다"
	case "update_memo":
		return "메모를 고칩니다"
	case "mark_card":
		return "카드에 근거와 눈여겨볼 곳을 칠해 둡니다"
	case "send_canvas_events":
		return "페이지를 고칩니다"
	case "canvas_changes":
		return "페이지에서 바뀐 내용을 확인합니다"
	case "list_internal_files", "Glob":
		return "사내 자료 폴더를 봅니다 (에이전트 모델로 전달, telescope로는 보내지 않음)"
	case "read_internal_file", "Read":
		return "사내 자료를 읽습니다 (에이전트 모델로 전달, telescope로는 보내지 않음)"
	case "search_internal_files", "Grep":
		return with("사내 자료에서 찾습니다 (에이전트 모델로 전달, telescope로는 보내지 않음)", arg(in, "query", "pattern"))
	}
	return "작업 중입니다"
}
