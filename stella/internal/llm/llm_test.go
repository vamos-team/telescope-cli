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

// 추론 강도를 켠 채로는 도구를 받지 않는 서버는 안내대로 none 으로 한 번 더 보내고, 그 뒤로는 처음부터 none 으로 보낸다.
func TestReasoningEffortFallback(t *testing.T) {
	var bodies []map[string]any
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var body map[string]any
		_ = json.NewDecoder(r.Body).Decode(&body)
		bodies = append(bodies, body)
		if body["reasoning_effort"] != "none" {
			w.WriteHeader(400)
			_, _ = w.Write([]byte(`{"error":{"message":"Function tools with reasoning_effort are not supported. Set reasoning_effort to 'none'."}}`))
			return
		}
		_ = json.NewEncoder(w).Encode(map[string]any{"choices": []any{map[string]any{"message": map[string]any{"content": "답"}}}})
	}))
	defer srv.Close()
	var calls []string
	for i := 0; i < 2; i++ {
		res, err := Run(context.Background(), Options{Base: srv.URL + "/v1", Model: "추론모델", Prompt: "질문", Tools: tools(&calls)})
		if err != nil || res.Text != "답" {
			t.Fatalf("%d번째: %v %+v", i+1, err, res)
		}
	}
	if len(bodies) != 3 || bodies[0]["reasoning_effort"] != nil || bodies[1]["reasoning_effort"] != "none" || bodies[2]["reasoning_effort"] != "none" {
		t.Errorf("요청 %d번: %v", len(bodies), bodies)
	}
}

func TestProbe(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer test-key" {
			w.WriteHeader(401)
			return
		}
		_, _ = w.Write([]byte(`{"data":[{"id":"모델-가"},{"id":"모델-나"}]}`))
	}))
	defer srv.Close()
	for _, c := range []struct {
		key, model, want string
		ok               bool
	}{{"test-key", "모델-나", "모델-나 모델이 있습니다", true}, {"test-key", "없는모델", "목록에 없습니다", false}, {"틀린키", "모델-나", "키를 받지 않았습니다", false}, {"", "모델-나", "키를 요구합니다", false}} {
		text, ok := Probe(context.Background(), srv.URL+"/v1", c.key, c.model)
		if ok != c.ok || !strings.Contains(text, c.want) {
			t.Errorf("Probe(%q, %q) = %q, %v", c.key, c.model, text, ok)
		}
	}
}

func TestModelMissing(t *testing.T) {
	for _, c := range []struct {
		status int
		msg    string
		want   bool
	}{
		{404, "The model `gpt5` does not exist or you do not have access to it.", true},                                   // OpenAI, vLLM
		{400, "Invalid model name passed in model=gpt-5. Call `/v1/models` to view available models for your key.", true}, // LiteLLM
		{404, `model "llama9" not found, try pulling it first`, true},                                                     // Ollama
		{404, "404 page not found", false},                                                                                // 주소가 틀림
		{400, "The model gpt-5.2 does not support tools.", false},                                                         // 이름이 들었지만 다른 거절
		{400, "This model's maximum context length is 128000 tokens.", false},
		{400, "Unsupported value: 'reasoning_effort' does not exist for this model.", false},
		{500, "model not found", false},
	} {
		if got := modelMissing(c.status, c.msg); got != c.want {
			t.Errorf("modelMissing(%d, %q) = %v", c.status, c.msg, got)
		}
	}
}

// 질문하다가 서버가 모델 이름을 모른다고 하면, 다시 묻지 않고 바로 고치는 길을 알린다.
func TestRunExplainsUnknownModel(t *testing.T) {
	tries := 0
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		tries++
		w.WriteHeader(http.StatusBadRequest)
		_, _ = w.Write([]byte(`{"error":{"message":"Invalid model name passed in model=gpt-5","code":"400"}}`))
	}))
	defer srv.Close()
	_, err := Run(context.Background(), Options{Base: srv.URL + "/v1", Model: "gpt-5", Prompt: "질문"})
	if err == nil || !strings.Contains(err.Error(), "모델 서버가 gpt-5 모델을 모릅니다") || !strings.Contains(err.Error(), "/model") || tries != 1 {
		t.Errorf("오류 = %v, 보낸 횟수 %d", err, tries)
	}
}

func TestRunStopsOnNoCredit(t *testing.T) {
	tries := 0
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		tries++
		w.WriteHeader(http.StatusTooManyRequests)
		_, _ = w.Write([]byte(`{"error":{"message":"You have no credits remaining. Add credits to continue using the API.","type":"insufficient_quota","code":"credit_balance_exhausted"}}`))
	}))
	defer srv.Close()
	_, err := Run(context.Background(), Options{Base: srv.URL + "/v1", Model: "gpt-6.2-sol", Prompt: "질문"})
	if err == nil || !strings.Contains(err.Error(), "잔액과 지출 한도") || tries != 1 {
		t.Errorf("오류 = %v, 보낸 횟수 %d", err, tries)
	}
}

func TestNoCredit(t *testing.T) {
	cases := []struct {
		status int
		body   string
		msg    string
		want   bool
	}{
		{429, `{"code":"credit_balance_exhausted"}`, "", true},
		{429, `{"type":"insufficient_quota","code":null}`, "", true},
		{429, `{}`, "You exceeded your current quota, please check your plan and billing details.", true},
		{429, `{"code":"rate_limit_exceeded"}`, "Rate limit reached for requests", false},
		{402, `{}`, "Payment required", true},
		{500, `{"code":"credit_balance_exhausted"}`, "", false},
	}
	for _, c := range cases {
		if got := noCredit(c.status, json.RawMessage(c.body), c.msg); got != c.want {
			t.Errorf("noCredit(%d, %s, %q) = %v", c.status, c.body, c.msg, got)
		}
	}
}

func TestRunHintsEffortOnBadRequest(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusBadRequest)
		_, _ = w.Write([]byte(`{"result_code":400,"description":"invalid request to model"}`))
	}))
	defer srv.Close()
	_, err := Run(context.Background(), Options{Base: srv.URL + "/v1", Model: "k-exaone", Prompt: "질문", Extra: map[string]any{"reasoning_effort": "medium"}})
	if err == nil || !strings.Contains(err.Error(), "정해 둔 추론 강도(medium)") {
		t.Errorf("오류 = %v", err)
	}
	_, err = Run(context.Background(), Options{Base: srv.URL + "/v1", Model: "k-exaone", Prompt: "질문"})
	if err == nil || strings.Contains(err.Error(), "추론 강도") {
		t.Errorf("정하지 않았는데 추론 강도를 탓합니다: %v", err)
	}
}
