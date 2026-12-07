package chat

import (
	"bytes"
	"context"
	"strings"
	"testing"

	"stela/internal/agent"
)

func TestRenderTableAlignsWideText(t *testing.T) {
	out := Render("| 구분 | 값 |\n|---|---|\n| 가나 | 1,234 |\n| **합계** | 12 |\n\n- 항목 **굵게**", false)
	lines := strings.Split(out, "\n")
	if !strings.HasPrefix(lines[0], "┌") || width(lines[0]) != width(lines[2]) || width(lines[2]) != width(lines[4]) {
		t.Fatalf("표의 줄 너비가 맞지 않습니다:\n%s", out)
	}
	if strings.Contains(out, "**") || !strings.Contains(out, "• 항목 굵게") {
		t.Fatalf("굵게 표시와 목록이 그려지지 않았습니다:\n%s", out)
	}
}

func TestActivity(t *testing.T) {
	if got := Activity("search_filing_tables", map[string]any{"q": "영업이익"}); got != "telescope에서 공시 표를 찾습니다: 영업이익" {
		t.Fatal(got)
	}
	if got := Activity("Read", nil); !strings.Contains(got, "밖으로 보내지 않음") {
		t.Fatal(got)
	}
}

func TestRunKeepsConversationAndHandlesCommands(t *testing.T) {
	var out bytes.Buffer
	var resumes []string
	s := &Session{
		Version: "t", User: "가나", In: strings.NewReader("첫 질문\n/canvas\n/new\n둘째 질문\nexit\n"), Out: &out,
		Canvas: func() (string, string) { return "7", "시험 캔버스" },
		Ask: func(_ context.Context, prompt, resume string, on func(agent.Event)) (agent.Result, error) {
			resumes = append(resumes, resume)
			on(agent.Event{Tool: "open_canvas"})
			return agent.Result{Text: "답: " + prompt, SessionID: "s1"}, nil
		},
		Command: func(name string, _ []string) (string, bool) { return "캔버스 목록", name == "canvas" },
		Explain: func(err error) string { return err.Error() },
	}
	if err := s.Run(false); err != nil {
		t.Fatal(err)
	}
	text := out.String()
	for _, want := range []string{"[7번 시험 캔버스]", "✓ 캔버스를 읽습니다", "답: 첫 질문", "캔버스 목록", "새 대화를 시작합니다", "답: 둘째 질문"} {
		if !strings.Contains(text, want) {
			t.Fatalf("%q 가 화면에 없습니다:\n%s", want, text)
		}
	}
	if len(resumes) != 2 || resumes[0] != "" || resumes[1] != "" {
		t.Fatalf("/new 뒤에는 새 대화여야 합니다: %v", resumes)
	}
}
