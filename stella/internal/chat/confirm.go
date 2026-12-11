package chat

import (
	"encoding/json"
	"fmt"
	"strings"
	"sync"

	"stella/internal/prose"
)

// writeGuard 는 이 대화에서 사내 자료를 읽었는지와, 답을 기다리는 중에 사용자에게 되물을 때 쓸 것들이다.
type writeGuard struct {
	mu       sync.Mutex
	internal bool        // 이 대화에서 에이전트가 사내 자료(또는 내 컴퓨터 페이지)를 읽었다
	p        *progress   // 지금 돌고 있는 진행 표시. 답을 기다리는 중이 아니면 nil
	ed       *lineEditor // 대화 화면의 입력기. 질문 하나만 하고 끝내는 실행에는 없다
	live     bool
}

// readsInternal 은 에이전트가 부른 도구가 사내 자료를 모델에 읽혀 주는 것인지 본다.
// 내 컴퓨터 페이지에는 사내 자료가 담길 수 있으므로 그 페이지를 읽는 것도 같이 본다.
func (s *Session) readsInternal(tool string, in map[string]any) bool {
	switch tool {
	case "Read", "Grep", "Glob", "list_internal_files", "read_internal_file", "search_internal_files", "add_internal_file_card":
		return true
	case "calculate":
		b, _ := json.Marshal(in)
		return strings.Contains(string(b), `"internal":`)
	case "open_canvas", "canvas_changes":
		id := strings.TrimSpace(fmt.Sprint(in["canvas_id"]))
		if in["canvas_id"] == nil || id == "" {
			if s.Canvas != nil {
				id, _ = s.Canvas()
			}
		}
		return localID(id)
	}
	return false
}

const denyNoScreen = "사내 자료를 읽은 대화라서 사용자에게 확인받아야 하는데, 물을 화면이 없어 올리지 않았습니다(stella 대화 화면에서 다시 하면 됩니다)"

// ConfirmWrite 는 에이전트가 telescope 페이지에 글을 쓰려 할 때 불린다(다른 고루틴에서 온다).
// 이 대화에서 사내 자료를 읽지 않았으면 그냥 허락하고, 읽었으면 글을 보여 주고 사용자에게 묻는다.
func (s *Session) ConfirmWrite(what, page string, texts []string) (allow bool, reason string) {
	g := &s.wg
	g.mu.Lock()
	defer g.mu.Unlock()
	if !g.internal {
		return true, ""
	}
	if g.ed == nil || !g.live {
		return false, denyNoScreen
	}
	if g.p != nil {
		g.p.pause()
		defer g.p.resume()
	}
	st := newStyle(s.Color)
	w := max(30, cols()-1)
	fmt.Fprintf(s.Out, "\n  %s?%s 이 대화에서 사내 자료를 읽었습니다. 아래 글을 %s에 올리려고 합니다.\n", st.accent, st.reset, page)
	fmt.Fprintf(s.Out, "    %stelescope 페이지는 서버에 저장되고 함께 쓰는 사람에게 보입니다. 사내 자료의 내용이 없는지 봐 주세요.%s\n\n", st.dim, st.reset)
	fmt.Fprintf(s.Out, "    %s%s%s\n", st.bold, what, st.reset)
	for i, t := range texts {
		if i > 0 {
			fmt.Fprintf(s.Out, "    %s│%s\n", st.dim, st.reset)
		}
		for _, line := range strings.Split(t, "\n") {
			for _, l := range prose.Wrap(line, w-6, "") {
				fmt.Fprintf(s.Out, "    %s│%s %s\n", st.dim, st.reset, l)
			}
		}
	}
	fmt.Fprintln(s.Out)
	frame := g.ed.frame
	ans, ok := s.ask(g.ed, true, "올릴까요? (y 올림 · Enter 올리지 않음)", "")
	g.ed.frame = frame
	if a := strings.ToLower(strings.TrimSpace(ans)); ok && (a == "y" || a == "yes" || a == "ㅛ" || a == "예" || a == "네") {
		fmt.Fprintf(s.Out, "  %s✓%s 올립니다.\n\n", st.ok, st.reset)
		return true, ""
	}
	fmt.Fprintf(s.Out, "  %s· 올리지 않았습니다.%s\n\n", st.dim, st.reset)
	return false, ""
}
