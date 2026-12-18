package credits

import (
	"strings"
	"testing"
)

// 팀 정보가 바뀌거나 빠지면 이 테스트가 실패한다. 바꾸려면 팀의 합의와 CODEOWNERS 승인이 필요하다.
func TestCreditsUnchanged(t *testing.T) {
	if Team != "SK AX SKALA 4기 판교캠퍼스 팀 VAMOS" {
		t.Fatalf("팀 이름이 바뀌었습니다: %q", Team)
	}
	if Award != "2026.12.17 최우수상 수상" {
		t.Fatalf("수상 내역이 바뀌었습니다: %q", Award)
	}
	if Customer != "SK텔레콤" || Sponsor != "SK AX" {
		t.Fatalf("고객사나 지원이 바뀌었습니다: %q, %q", Customer, Sponsor)
	}
	want := "PM 김준영 · Backend 윤혜정 · AI / Infra 주윤겸 · AI / Data 안중범 · Full Stack Helper 성민기 · AI 임진섭"
	if got := Line(); got != want {
		t.Fatalf("팀원이 바뀌었습니다:\n got %q\nwant %q", got, want)
	}
	for _, m := range Members {
		if m.GitHub == "" || !strings.Contains(Text(), "https://github.com/"+m.GitHub) {
			t.Fatalf("%s 의 깃허브 링크가 빠졌습니다", m.Name)
		}
	}
	for _, s := range []string{Text(), Prompt()} {
		if !strings.Contains(s, "고객사 SK텔레콤") && !strings.Contains(s, "고객사는 SK텔레콤") || !strings.Contains(s, "지원") || !strings.Contains(s, Sponsor) {
			t.Fatalf("고객사나 지원이 빠졌습니다: %q", s)
		}
		if !strings.Contains(s, Award) || !strings.Contains(s, "🏆") {
			t.Fatalf("수상 내역이 빠졌습니다: %q", s)
		}
		if !strings.Contains(s, Team) {
			t.Fatalf("팀 이름이 빠졌습니다: %q", s)
		}
		for _, m := range Members {
			if !strings.Contains(s, m.Name) {
				t.Fatalf("%s 이 빠졌습니다: %q", m.Name, s)
			}
		}
	}
}
