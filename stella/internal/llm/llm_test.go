package llm

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"stella/internal/tool"
)

// server 는 정해 둔 답을 차례로 돌려주는 가짜 모델 서버다. 받은 요청을 적어 둔다.
func server(t *testing.T, replies ...any) (*httptest.Server, *[]map[string]any) {
	var reqs []map[string]any
	i := 0
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/v1/chat/completions" || r.Method != http.MethodPost {
			t.Errorf("요청 = %s %s", r.Method, r.URL.Path)
		}
		if r.Header.Get("Authorization") != "Bearer test-key" {
			t.Errorf("인증 머리글 = %q", r.Header.Get("Authorization"))
		}
		var body map[string]any
		_ = json.NewDecoder(r.Body).Decode(&body)
		reqs = append(reqs, body)
		if i >= len(replies) {
			t.Errorf("답이 모자랍니다(%d번째 요청)", i+1)
			return
		}
		rep := replies[i]
		i++
		if code, ok := rep.(int); ok {
			w.WriteHeader(code)
			_, _ = w.Write([]byte(`{"error":{"message":"거절"}}`))
			return
		}
		_ = json.NewEncoder(w).Encode(map[string]any{"model": "시험-모델-1", "choices": []any{map[string]any{"message": rep}}})
	}))
	t.Cleanup(srv.Close)
	return srv, &reqs
}

func tools(calls *[]string) []tool.Tool {
	return []tool.Tool{{
		Name: "get_number", Description: "숫자를 읽습니다", Schema: tool.Object(map[string]any{"name": tool.Prop("string", "이름")}, "name"),
		Run: func(_ context.Context, args json.RawMessage) (any, error) {
			*calls = append(*calls, string(args))
			var in struct {
				Name string `json:"name"`
			}
			_ = json.Unmarshal(args, &in)
			if in.Name == "없음" {
				return nil, errors.New("그 이름의 값이 없습니다")
			}
			return map[string]any{"value": 1234, "big": strings.Repeat("가", maxToolChars+10)}, nil
		},
	}}
}

func TestRunCallsToolsUntilAnswer(t *testing.T) {
	call := func(id, name string, args any) map[string]any {
		return map[string]any{"id": id, "type": "function", "function": map[string]any{"name": name, "arguments": args}}
	}
	srv, reqs := server(t,
		// 1) 혼잣말과 함께 도구 둘을 청한다. 하나는 입력이 JSON 글, 하나는 객체이고 번호가 없다
		map[string]any{"content": "<think>생각 중</think>먼저 값을 읽겠습니다.", "tool_calls": []any{
			call("c1", "get_number", `{"name":"매출"}`), call("", "get_number", map[string]any{"name": "없음"})}},
		// 2) 없는 도구를 청한다
		map[string]any{"content": nil, "tool_calls": []any{call("c3", "run_shell", `{"cmd":"ls"}`)}},
		// 3) 답
		map[string]any{"content": "<think>정리</think>매출은 1,234입니다."},
	)
	var calls, events []string
	res, err := Run(context.Background(), Options{
		Base: srv.URL + "/v1/", Key: "test-key", Model: "시험-모델", Extra: map[string]any{"temperature": 1.0, "model": "바꿔치기"},
		System: "지침", Prompt: "매출이 얼마야", Tools: tools(&calls),
		On: func(tool string, in map[string]any, text string) { events = append(events, tool+"|"+text) },
	})
	if err != nil {
		t.Fatal(err)
	}
	if res.Text != "매출은 1,234입니다." || res.Model != "시험-모델-1" {
		t.Errorf("결과 = %+v", res)
	}
	if len(calls) != 2 || calls[0] != `{"name":"매출"}` || calls[1] != `{"name":"없음"}` {
		t.Errorf("도구 호출 = %v", calls)
	}
	if strings.Join(events, ",") != "|먼저 값을 읽겠습니다.,get_number|,get_number|" {
		t.Errorf("진행 알림 = %v", events)
	}
	r := *reqs
	if len(r) != 3 || r[0]["model"] != "시험-모델" || r[0]["temperature"] != 1.0 || len(r[0]["tools"].([]any)) != 1 {
		t.Fatalf("요청 = %v", r[0])
	}
	// 둘째 요청: 지침, 질문, 도구를 청한 답, 도구 결과 둘
	msgs := r[1]["messages"].([]any)
	if len(msgs) != 5 || msgs[0].(map[string]any)["content"] != "지침" || msgs[1].(map[string]any)["content"] != "매출이 얼마야" {
		t.Fatalf("둘째 요청의 대화 = %v", msgs)
	}
	asst := msgs[2].(map[string]any)
	if strings.Contains(asst["content"].(string), "think") || asst["tool_calls"].([]any)[1].(map[string]any)["id"] == "" {
		t.Errorf("도구를 청한 답 = %v", asst)
	}
	first, second := msgs[3].(map[string]any), msgs[4].(map[string]any)
	if first["tool_call_id"] != "c1" || !strings.Contains(first["content"].(string), "결과가 길어") || len([]rune(first["content"].(string))) > maxToolChars+100 {
		t.Errorf("긴 결과를 줄이지 않았습니다: %d자", len([]rune(first["content"].(string))))
	}
	if !strings.Contains(second["content"].(string), "오류: 그 이름의 값이 없습니다") {
		t.Errorf("도구 오류 = %v", second["content"])
	}
	// 셋째 요청: 없는 도구는 실행하지 않고 오류를 돌려준다
	last := r[2]["messages"].([]any)
	if c := last[len(last)-1].(map[string]any)["content"].(string); !strings.Contains(c, "run_shell 라는 도구는 없습니다") {
		t.Errorf("없는 도구의 결과 = %q", c)
	}
	// 대화 기록은 지침을 빼고, 다음 차례에 그대로 이어 쓸 수 있다
	if len(res.History) != 7 || res.History[0].Role != "user" || res.History[6].Content != "매출은 1,234입니다." {
		t.Errorf("대화 기록 = %d마디", len(res.History))
	}
}

func TestRunErrors(t *testing.T) {
	var calls []string
	run := func(steps int, replies ...any) error {
		srv, _ := server(t, replies...)
		_, err := Run(context.Background(), Options{Base: srv.URL + "/v1", Key: "test-key", Model: "m", Prompt: "질문", Tools: tools(&calls), Steps: steps})
		return err
	}
	if err := run(0, 401); err == nil || !strings.Contains(err.Error(), "stella api key") {
		t.Errorf("401 = %v", err)
	}
	if err := run(0, 404); err == nil || !strings.Contains(err.Error(), "모델 이름") {
		t.Errorf("404 = %v", err)
	}
	if err := run(0, 400); err == nil || !strings.Contains(err.Error(), "거절") {
		t.Errorf("400 = %v", err)
	}
	if err := run(0, map[string]any{"content": "<think>혼잣말만</think>"}); err == nil || !strings.Contains(err.Error(), "빈 답") {
		t.Errorf("빈 답 = %v", err)
	}
	loop := map[string]any{"content": "", "tool_calls": []any{map[string]any{"id": "c", "function": map[string]any{"name": "get_number", "arguments": `{"name":"매출"}`}}}}
	if err := run(2, loop, loop); err == nil || !strings.Contains(err.Error(), "멈췄습니다") {
		t.Errorf("상한 = %v", err)
	}
	if _, err := Run(context.Background(), Options{Prompt: "질문"}); err == nil || !strings.Contains(err.Error(), "stella api") {
		t.Errorf("설정 없음 = %v", err)
	}
}

func TestShrinkOldToolResults(t *testing.T) {
	big := strings.Repeat("가", maxChars/3)
	var hist []Message
	for i := 0; i < 12; i++ {
		hist = append(hist, Message{Role: "tool", Content: big})
	}
	shrink(hist)
	if !strings.Contains(hist[0].Content, "줄였습니다") || hist[11].Content != big {
		t.Errorf("오래된 것부터 줄이고 최근 것은 남겨야 합니다: 첫 %d자, 끝 %d자", len(hist[0].Content), len(hist[11].Content))
	}
}
