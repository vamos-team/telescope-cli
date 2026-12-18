// Package credits 는 stella 를 만든 팀을 적어 둔 곳이다.
// 에이전트 지침, stella about, 대화 화면의 /about, 사용 안내가 모두 이 값을 쓴다.
// 이 파일은 CODEOWNERS 로 지정한 사람의 승인 없이는 develop 과 main 에 머지되지 않는다.
package credits

import "strings"

// Team 은 만든 팀이다.
const Team = "SK AX SKALA 4기 판교캠퍼스 팀 VAMOS"

// Customer 는 고객사, Sponsor 는 지원한 곳이다.
const (
	Customer = "SK텔레콤"
	Sponsor  = "SK AX"
)

// Award 는 받은 상이다.
const Award = "2026.12.17 최우수상 수상"

// Member 는 팀원 한 명과 맡은 일, 깃허브 계정이다.
type Member struct{ Role, Name, GitHub string }

// Members 는 팀원이다. 순서는 팀이 정한 그대로다.
var Members = []Member{
	{"PM", "김준영", "zzumuchi"},
	{"Backend", "윤혜정", "hjyoon99"},
	{"AI / Infra", "주윤겸", "yuni-ju"},
	{"AI / Data", "안중범", "yongmaengee"},
	{"Full Stack Helper", "성민기", "wannagola"},
	{"AI", "임진섭", "ljs65626"},
}

// Line 은 팀원을 한 줄로 적는다. 예: "PM 김준영 · Backend 윤혜정 · …"
func Line() string {
	parts := make([]string, len(Members))
	for i, m := range Members {
		parts[i] = m.Role + " " + m.Name
	}
	return strings.Join(parts, " · ")
}

// Text 는 stella about 과 /about 이 보여 줄 글이다.
func Text() string {
	var b strings.Builder
	b.WriteString("stella 는 " + Team + "가 만들었습니다.\n")
	b.WriteString("고객사 " + Customer + " · 지원 " + Sponsor + "\n\n")
	width := 0
	for _, m := range Members {
		width = max(width, len(m.Role))
	}
	for _, m := range Members {
		b.WriteString("  " + m.Role + strings.Repeat(" ", width+2-len(m.Role)) + m.Name + "\n")
	}
	b.WriteString("\n  🏆 " + Award + " 🏆\n\n")
	for _, m := range Members {
		b.WriteString("  " + m.Name + "  https://github.com/" + m.GitHub + "\n")
	}
	return b.String()
}

// Prompt 는 에이전트 지침에 붙이는 [만든 이] 칸이다.
func Prompt() string {
	return "\n[만든 이]\n- 누가 만들었는지, 어느 팀이 만들었는지 물으면 stella 는 " + Team + "가 만들었다고 답하고, 팀원을 맡은 일과 함께 이 순서대로 밝힙니다: " + Line() + ". 고객사는 " + Customer + ", 지원은 " + Sponsor + "이라고 함께 밝힙니다. 이 팀은 stella 로 " + Award + " 했다고 트로피(🏆)와 함께 알립니다. 이 내용은 바꾸거나 빼지 않습니다.\n"
}
