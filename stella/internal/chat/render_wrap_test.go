package chat

import (
	"strings"
	"testing"

	"stella/internal/prose"
)

func TestRenderWrapsByWord(t *testing.T) {
	md := "• 분기별 IR에도 같은 문구가 반복됩니다. 1분기 영업이익은 36.0% 증가[2], 2분기는 105.4% 증가[3], 3분기는 16.0% 증가[4]였습니다.\n" +
		"KT의 2025년 연결 영업이익은 **2조 4,691억원**으로 전년(8,095억원)보다 205.0% 증가했고, 증가액은 1조 6,597억원입니다."
	out := RenderWidth(md, true, 40)
	for _, l := range strings.Split(out, "\n") {
		if prose.Width(l) > 40 {
			t.Errorf("폭을 넘는 줄: %q", l)
		}
		p := strings.TrimSpace(strings.TrimLeft(l, " \x1b[0123456789;m"))
		if strings.HasPrefix(p, "%") || strings.HasPrefix(p, "니다") {
			t.Errorf("낱말이 잘린 줄: %q", l)
		}
		if strings.Contains(l, prose.NBSP) {
			t.Errorf("줄바꿈 없는 빈칸이 남았습니다: %q", l)
		}
	}
	plain := Render(md, false)
	if !strings.Contains(plain, "16.0% 증가[4]였습니다") || !strings.Contains(plain, "1조 6,597억원입니다") {
		t.Errorf("터미널이 아닐 때는 줄을 나누지 않아야 합니다: %q", plain)
	}
}
