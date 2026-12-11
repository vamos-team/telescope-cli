package chat

import (
	"bufio"
	"bytes"
	"strings"
	"testing"
)

func TestReadsInternal(t *testing.T) {
	s := &Session{Canvas: func() (string, string) { return "L0123abcd", "사내 검토" }}
	yes := []struct {
		tool string
		in   map[string]any
	}{
		{"Read", nil}, {"Grep", nil}, {"read_internal_file", nil}, {"search_internal_files", nil},
		{"calculate", map[string]any{"rows": []any{map[string]any{"internal": map[string]any{"path": "a.csv"}}}}},
		{"open_canvas", nil}, // 작업 중인 페이지가 내 컴퓨터 페이지다
		{"open_canvas", map[string]any{"canvas_id": "Lffff0000"}},
	}
	for _, c := range yes {
		if !s.readsInternal(c.tool, c.in) {
			t.Errorf("%s %v: 사내 자료를 읽는 것으로 봐야 합니다", c.tool, c.in)
		}
	}
	no := []struct {
		tool string
		in   map[string]any
	}{
		{"search_documents", nil}, {"add_memo", map[string]any{"text": "internal"}},
		{"calculate", map[string]any{"rows": []any{}}}, {"open_canvas", map[string]any{"canvas_id": "7"}},
	}
	for _, c := range no {
		if s.readsInternal(c.tool, c.in) {
			t.Errorf("%s %v: 사내 자료를 읽는 것이 아닙니다", c.tool, c.in)
		}
	}
}

func TestConfirmWrite(t *testing.T) {
	var out bytes.Buffer
	s := &Session{Out: &out}
	// 사내 자료를 읽지 않은 대화는 묻지 않는다
	if ok, _ := s.ConfirmWrite("메모 추가", "7", []string{"글"}); !ok || out.Len() != 0 {
		t.Fatalf("읽지 않았는데 물었습니다: %q", out.String())
	}
	// 읽었는데 물을 화면이 없으면 올리지 않는다
	s.wg.internal = true
	if ok, why := s.ConfirmWrite("메모 추가", "7", []string{"글"}); ok || !strings.Contains(why, "대화 화면") {
		t.Fatalf("물을 화면이 없는데 허락했습니다: %v %q", ok, why)
	}
	// 글을 보여 주고 묻는다. y 만 올린다
	for in, want := range map[string]bool{"y\n": true, "\n": false, "n\n": false, "": false} {
		out.Reset()
		s.wg.ed, s.wg.live = &lineEditor{in: bufio.NewReader(strings.NewReader(in)), out: &out}, true
		ok, _ := s.ConfirmWrite("메모 추가", "7 「검토 판」(telescope 페이지)", []string{"첫 줄\n둘째 줄", "다른 글"})
		if ok != want {
			t.Errorf("입력 %q: 허락 = %v", in, ok)
		}
		for _, w := range []string{"사내 자료를 읽었습니다", "7 「검토 판」", "메모 추가", "첫 줄", "둘째 줄", "다른 글", "올릴까요"} {
			if !strings.Contains(out.String(), w) {
				t.Errorf("입력 %q: 화면에 %q 가 없습니다:\n%s", in, w, out.String())
			}
		}
	}
}
