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
	want := "PM 김준영 · Backend 윤혜정 · Infra 주윤겸 · AI 안중범 · Frontend 성민기 · AI 임진섭"
	if got := Line(); got != want {
		t.Fatalf("팀원이 바뀌었습니다:\n got %q\nwant %q", got, want)
	}
	for _, s := range []string{Text(), Prompt()} {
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
