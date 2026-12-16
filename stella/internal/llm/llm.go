// Package llm 은 OpenAI 호환 대화 API(chat completions)로 에이전트를 돌린다.
// 모델을 부르고, 모델이 청한 도구를 실행해 결과를 돌려주는 일을 답이 나올 때까지 되풀이한다.
// 모델이 쓸 수 있는 것은 넘겨받은 도구뿐이다. 파일 쓰기, 명령 실행, 웹 접근은 없다.
package llm

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"time"

	"stella/internal/tool"
)

// Message 는 대화의 한 마디다. 서버에 그대로 보내는 모양이다.
type Message struct {
	Role       string     `json:"role"` // system, user, assistant, tool
	Content    string     `json:"content"`
	ToolCalls  []ToolCall `json:"tool_calls,omitempty"`
	ToolCallID string     `json:"tool_call_id,omitempty"`
}

// ToolCall 은 모델이 청한 도구 호출 하나다.
type ToolCall struct {
	ID       string   `json:"id"`
	Type     string   `json:"type"`
	Function Function `json:"function"`
}

type Function struct {
	Name      string `json:"name"`
	Arguments string `json:"arguments"` // JSON 글
}

// Options 는 한 차례의 설정이다.
type Options struct {
	Base    string         // 주소. 예: https://host/v1
	Key     string         // API 키. 비면 인증 머리글을 붙이지 않는다(사내망의 열린 서버)
	Model   string         // 모델 이름
	Extra   map[string]any // 요청에 그대로 더할 값(temperature, top_p, reasoning_effort 등)
	System  string         // 지침
	History []Message      // 앞선 차례들(지침은 빼고)
	Prompt  string         // 이번 질문
	Tools   []tool.Tool
	Steps   int          // 모델을 부르는 횟수의 상한. 0 이면 기본값
	Client  *http.Client // nil 이면 기본값
	// On 은 진행을 알린다: 도구를 부르기 시작했거나(tool, input), 도구 사이에 모델이 말을 했다(text).
	On func(tool string, input map[string]any, text string)
}

// Result 는 한 차례의 결과다.
type Result struct {
	Text    string    // 마지막 답
	Model   string    // 서버가 알려 준 모델 이름
	History []Message // 이번 차례까지의 대화(다음 차례의 History 로 넘긴다)
}

const (
	defaultSteps = 60      // 끝없이 도구만 부르는 것을 막는 안전장치다. 걸리면 사용자에게 그대로 알린다
	maxToolChars = 60_000  // 도구 결과 하나를 모델에 돌려줄 때의 글자 수 상한
	maxChars     = 400_000 // 대화 전체의 글자 수가 이보다 커지면 오래된 도구 결과부터 줄인다
)

// noReasoning 은 추론 강도를 꺼야 도구를 받는다고 알려 온 서버와 모델이다(이 실행 동안만 기억한다).
var noReasoning sync.Map

var thinkRe = regexp.MustCompile(`(?s)<think>.*?</think>`)

// clean 은 답에서 모델의 혼잣말 구간을 뺀다.
func clean(s string) string {
	s = thinkRe.ReplaceAllString(s, "")
	if i := strings.Index(s, "</think>"); i >= 0 { // 여는 표시 없이 닫는 표시만 오는 서버가 있다
		s = s[i+len("</think>"):]
	}
	return strings.TrimSpace(s)
}

// Run 은 질문 하나에 답이 나올 때까지 모델과 도구를 오간다.
func Run(ctx context.Context, o Options) (Result, error) {
	if strings.TrimSpace(o.Base) == "" || strings.TrimSpace(o.Model) == "" {
		return Result{}, errors.New("API 주소와 모델 이름이 정해지지 않았습니다. stella api <주소> <모델> 로 정해 주세요")
	}
	steps := o.Steps
	if steps <= 0 {
		steps = defaultSteps
	}
	byName := map[string]tool.Tool{}
	defs := make([]map[string]any, 0, len(o.Tools))
	for _, t := range o.Tools {
		byName[t.Name] = t
		defs = append(defs, map[string]any{"type": "function", "function": map[string]any{
			"name": t.Name, "description": t.Description, "parameters": t.Schema}})
	}
	hist := append(append([]Message{}, o.History...), Message{Role: "user", Content: o.Prompt})
	res := Result{}
	for step := 0; step < steps; step++ {
		shrink(hist)
		msgs := append([]Message{{Role: "system", Content: o.System}}, hist...)
		reply, model, err := call(ctx, o, msgs, defs)
		if err != nil {
			return res, err
		}
		if model != "" {
			res.Model = model
		}
		text := clean(reply.Content)
		if len(reply.ToolCalls) == 0 {
			if text == "" {
				return res, errors.New("모델이 빈 답을 돌려주었습니다. 다시 물어봐 주세요")
			}
			hist = append(hist, Message{Role: "assistant", Content: text})
			res.Text, res.History = text, hist
			return res, nil
		}
		if text != "" && o.On != nil {
			o.On("", nil, text)
		}
		for i := range reply.ToolCalls {
			if reply.ToolCalls[i].ID == "" { // 번호를 주지 않는 서버가 있다
				reply.ToolCalls[i].ID = "call_" + strconv.Itoa(step) + "_" + strconv.Itoa(i)
			}
			reply.ToolCalls[i].Type = "function"
		}
		hist = append(hist, Message{Role: "assistant", Content: text, ToolCalls: reply.ToolCalls})
		for _, tc := range reply.ToolCalls {
			if err := ctx.Err(); err != nil {
				return res, err
			}
			hist = append(hist, Message{Role: "tool", ToolCallID: tc.ID, Content: runTool(ctx, byName, tc, o.On)})
		}
	}
	res.History = hist
	return res, fmt.Errorf("도구를 %d번 넘게 오갔지만 답을 맺지 못해 멈췄습니다. 질문을 좁혀 다시 물어봐 주세요", steps)
}

// runTool 은 도구 하나를 실행하고 모델에 돌려줄 글을 만든다. 실패도 글로 돌려줘 모델이 고쳐 부르게 한다.
func runTool(ctx context.Context, byName map[string]tool.Tool, tc ToolCall, on func(string, map[string]any, string)) string {
	t, ok := byName[tc.Function.Name]
	if !ok {
		return "오류: " + tc.Function.Name + " 라는 도구는 없습니다. 받은 도구 목록에 있는 이름만 불러 주세요"
	}
	args := strings.TrimSpace(tc.Function.Arguments)
	if args == "" {
		args = "{}"
	}
	var input map[string]any
	if err := json.Unmarshal([]byte(args), &input); err != nil {
		return "오류: 입력이 JSON 객체가 아닙니다. 도구의 입력 모양에 맞춰 다시 불러 주세요"
	}
	if on != nil {
		on(t.Name, input, "")
	}
	v, err := t.Run(ctx, json.RawMessage(args))
	if err != nil {
		return "오류: " + err.Error()
	}
	b, err := json.Marshal(v)
	if err != nil {
		return "오류: 결과를 글로 바꾸지 못했습니다"
	}
	if r := []rune(string(b)); len(r) > maxToolChars {
		return string(r[:maxToolChars]) + "\n(결과가 길어 여기까지만 담았습니다. 범위를 좁혀 다시 불러 주세요)"
	}
	return string(b)
}

// shrink 는 대화가 너무 길어지면 오래된 도구 결과부터 한 줄로 줄인다. 마지막 여덟 마디는 그대로 둔다.
func shrink(hist []Message) {
	total := 0
	for _, m := range hist {
		total += len(m.Content)
	}
	for i := 0; i < len(hist)-8 && total > maxChars; i++ {
		if hist[i].Role == "tool" && len(hist[i].Content) > 200 {
			total -= len(hist[i].Content)
			hist[i].Content = "(앞선 조회 결과입니다. 대화가 길어져 줄였습니다. 다시 필요하면 같은 도구를 다시 불러 주세요)"
			total += len(hist[i].Content)
		}
	}
}

// wire 는 서버가 주는 답의 모양이다. 서버마다 조금씩 달라 느슨하게 읽는다.
type wire struct {
	Model   string `json:"model"`
	Choices []struct {
		Message struct {
			Content   json.RawMessage `json:"content"`
			ToolCalls []struct {
				ID       string `json:"id"`
				Function struct {
					Name      string          `json:"name"`
					Arguments json.RawMessage `json:"arguments"`
				} `json:"function"`
			} `json:"tool_calls"`
		} `json:"message"`
	} `json:"choices"`
	Error json.RawMessage `json:"error"`
}

// text 는 글이거나 글 조각 배열인 content 를 글로 만든다.
func text(raw json.RawMessage) string {
	var s string
	if json.Unmarshal(raw, &s) == nil {
		return s
	}
	var parts []struct {
		Text string `json:"text"`
	}
	if json.Unmarshal(raw, &parts) == nil {
		var b strings.Builder
		for _, p := range parts {
			b.WriteString(p.Text)
		}
		return b.String()
	}
	return ""
}

func call(ctx context.Context, o Options, msgs []Message, defs []map[string]any) (Message, string, error) {
	body := map[string]any{}
	for k, v := range o.Extra {
		body[k] = v
	}
	body["model"], body["messages"] = o.Model, msgs
	if _, set := body["reasoning_effort"]; !set {
		if _, off := noReasoning.Load(o.Base + "\x00" + o.Model); off {
			body["reasoning_effort"] = "none"
		}
	}
	if len(defs) > 0 {
		body["tools"] = defs
	}
	payload, err := json.Marshal(body)
	if err != nil {
		return Message{}, "", err
	}
	client := o.Client
	if client == nil {
		client = &http.Client{Timeout: 10 * time.Minute}
	}
	url := strings.TrimRight(strings.TrimSpace(o.Base), "/") + "/chat/completions"
	var last error
	for try := 0; try < 3; try++ {
		if try > 0 {
			select {
			case <-ctx.Done():
				return Message{}, "", ctx.Err()
			case <-time.After(time.Duration(try*3) * time.Second):
			}
		}
		req, err := http.NewRequestWithContext(ctx, http.MethodPost, url, bytes.NewReader(payload))
		if err != nil {
			return Message{}, "", errors.New("API 주소가 올바르지 않습니다. stella api 로 확인해 주세요")
		}
		req.Header.Set("Content-Type", "application/json")
		if o.Key != "" {
			req.Header.Set("Authorization", "Bearer "+o.Key)
		}
		resp, err := client.Do(req)
		if err != nil {
			if ctx.Err() != nil {
				return Message{}, "", ctx.Err()
			}
			last = errors.New("모델 서버에 연결하지 못했습니다. 주소와 네트워크를 확인해 주세요")
			continue
		}
		raw, _ := io.ReadAll(io.LimitReader(resp.Body, 64<<20))
		resp.Body.Close()
		var w wire
		_ = json.Unmarshal(raw, &w)
		if resp.StatusCode >= 300 {
			msg := serverMessage(w.Error, raw)
			switch {
			case resp.StatusCode == 401 || resp.StatusCode == 403:
				return Message{}, "", fmt.Errorf("모델 서버가 API 키를 받지 않았습니다(%d). stella api key 로 키를 다시 넣어 주세요. 서버의 말: %s", resp.StatusCode, msg)
			case modelMissing(resp.StatusCode, msg):
				return Message{}, "", fmt.Errorf("모델 서버가 %s 모델을 모릅니다. 대화에서는 /model 로 서버의 목록에서 고르고, 대화 밖에서는 stella api <주소> <모델> 로 다시 정해 주세요. 서버의 말: %s", o.Model, msg)
			case resp.StatusCode == 404:
				return Message{}, "", errors.New("모델 서버에서 주소나 모델 이름을 찾지 못했습니다. stella api 로 확인해 주세요: " + msg)
			case noCredit(resp.StatusCode, w.Error, msg):
				// 잔액이나 지출 한도가 바닥난 것은 다시 보내도 풀리지 않는다
				return Message{}, "", fmt.Errorf("모델 서버가 이 API 키로는 더 답하지 않습니다(%d). 키가 속한 조직이나 프로젝트의 잔액과 지출 한도를 확인하거나, 다른 키를 stella api key 로 넣어 주세요. 서버의 말: %s", resp.StatusCode, msg)
			case resp.StatusCode == 429 || resp.StatusCode >= 500:
				last = fmt.Errorf("모델 서버가 지금 답하지 못합니다(%d): %s", resp.StatusCode, msg)
				continue
			}
			// 추론 강도를 켠 채로는 도구를 받지 않는 모델이 있다(서버가 none 으로 두라고 알려 준다). 그대로 따라 한 번 더 보낸다.
			if _, set := body["reasoning_effort"]; resp.StatusCode == 400 && !set && strings.Contains(msg, "reasoning_effort") && strings.Contains(msg, "none") {
				noReasoning.Store(o.Base+"\x00"+o.Model, true)
				body["reasoning_effort"] = "none"
				if payload, err = json.Marshal(body); err == nil {
					try--
					continue
				}
			}
			if e, ok := o.Extra["reasoning_effort"]; ok && resp.StatusCode == 400 {
				// 서버마다 받는 추론 강도가 달라(EXAONE 은 low·high·max) 거절해도 까닭을 적지 않는 서버가 있다
				return Message{}, "", fmt.Errorf("모델 서버가 요청을 받지 않았습니다(%d): %s\n  정해 둔 추론 강도(%v)를 이 서버가 받지 않는 것일 수 있습니다. /effort 로 다른 값이나 기본값을 골라 주세요", resp.StatusCode, msg, e)
			}
			return Message{}, "", fmt.Errorf("모델 서버가 요청을 받지 않았습니다(%d): %s", resp.StatusCode, msg)
		}
		if len(w.Choices) == 0 {
			return Message{}, "", errors.New("모델 서버의 답을 읽지 못했습니다: " + serverMessage(w.Error, raw))
		}
		m := w.Choices[0].Message
		out := Message{Role: "assistant", Content: text(m.Content)}
		for _, tc := range m.ToolCalls {
			args := string(tc.Function.Arguments)
			var s string
			if json.Unmarshal(tc.Function.Arguments, &s) == nil { // 보통은 JSON 글이 따옴표에 싸여 온다
				args = s
			}
			out.ToolCalls = append(out.ToolCalls, ToolCall{ID: tc.ID, Type: "function", Function: Function{Name: tc.Function.Name, Arguments: args}})
		}
		return out, w.Model, nil
	}
	return Message{}, "", last
}

// modelMissing 은 서버가 모델 이름을 몰라서 거절했는지다. 서버마다 404, 400, 422 로 다르게 답하고 문구도 달라서,
// 오류 글에 "model" 과 "없다"는 문구가 함께 있을 때만 그렇게 본다. 이름만 보고 정하면
// "이 모델은 도구를 받지 않는다"처럼 이름이 든 다른 거절까지 잘못 알리게 된다.
// 추론 강도(reasoning_effort)를 거절한 글은 따로 다시 보내므로 여기서 빼낸다.
func modelMissing(status int, msg string) bool {
	if status != 400 && status != 404 && status != 422 {
		return false
	}
	m := strings.ToLower(msg)
	if !strings.Contains(m, "model") || strings.Contains(m, "reasoning_effort") {
		return false
	}
	for _, w := range []string{"model_not_found", "not found", "does not exist", "invalid model", "unknown model", "no such model", "not a valid model"} {
		if strings.Contains(m, w) {
			return true
		}
	}
	return false
}

// serverMessage 는 서버의 오류 글을 짧게 돌려준다. 키 같은 값은 서버가 되돌려 주지 않는 한 들어 있지 않다.
// noCredit 는 잔액이나 지출 한도가 바닥나 거절한 것인지 본다. OpenAI 는 이것도 429 로 보내지만
// 잠깐 몰린 것(rate limit)과 달리 기다려도 풀리지 않는다. 오류의 code·type 을 먼저 보고, 없으면 글을 본다.
func noCredit(status int, e json.RawMessage, msg string) bool {
	if status != 429 && status != 402 {
		return false
	}
	var obj struct {
		Code any    `json:"code"`
		Type string `json:"type"`
	}
	_ = json.Unmarshal(e, &obj)
	code, _ := obj.Code.(string)
	for _, s := range []string{code, obj.Type} {
		switch s {
		case "insufficient_quota", "credit_balance_exhausted", "billing_hard_limit_reached",
			"project_spend_limit_exceeded", "organization_spend_limit_exceeded":
			return true
		}
	}
	m := strings.ToLower(msg)
	for _, w := range []string{"no credits", "exceeded your current quota", "insufficient_quota", "billing", "spend limit"} {
		if strings.Contains(m, w) {
			return true
		}
	}
	return status == 402
}

func serverMessage(e json.RawMessage, raw []byte) string {
	var obj struct {
		Message string `json:"message"`
	}
	msg := ""
	if json.Unmarshal(e, &obj) == nil && obj.Message != "" {
		msg = obj.Message
	} else if json.Unmarshal(e, &msg) != nil || msg == "" {
		msg = strings.TrimSpace(string(raw))
	}
	if r := []rune(msg); len(r) > 300 {
		msg = string(r[:300]) + "…"
	}
	if msg == "" {
		msg = "서버가 이유를 알려 주지 않았습니다"
	}
	return msg
}

// Probe 는 주소와 키로 모델 서버에 닿는지 보고, 모델 이름이 목록에 있는지 확인한다.
// 돌려주는 글은 사용자에게 그대로 보인다. 목록을 주지 않는 서버도 있어, 그때는 ok 를 참으로 두고 그렇게 알린다.
func Probe(ctx context.Context, base, key, model string) (string, bool) {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, strings.TrimRight(strings.TrimSpace(base), "/")+"/models", nil)
	if err != nil {
		return "주소가 올바르지 않습니다. https://host/v1 모양으로 넣어 주세요.", false
	}
	if key != "" {
		req.Header.Set("Authorization", "Bearer "+key)
	}
	resp, err := (&http.Client{Timeout: 15 * time.Second}).Do(req)
	if err != nil {
		return "모델 서버에 연결하지 못했습니다. 주소와 네트워크를 확인해 주세요.", false
	}
	defer resp.Body.Close()
	raw, _ := io.ReadAll(io.LimitReader(resp.Body, 8<<20))
	switch {
	case resp.StatusCode == 401 || resp.StatusCode == 403:
		if key == "" {
			return "모델 서버가 키를 요구합니다. /api 에서 API 키를 넣어 주세요.", false
		}
		return "모델 서버가 API 키를 받지 않았습니다. 키가 만료됐거나 다른 서버의 키일 수 있습니다.", false
	case resp.StatusCode >= 300:
		return "모델 서버에 닿았지만 모델 목록은 확인하지 못했습니다. 질문을 해 보면 되는지 알 수 있습니다.", true
	}
	var list struct {
		Data []struct {
			ID string `json:"id"`
		} `json:"data"`
	}
	if json.Unmarshal(raw, &list) != nil || len(list.Data) == 0 {
		return "모델 서버에 연결했습니다. 모델 목록은 받지 못해 이름은 확인하지 못했습니다.", true
	}
	for _, m := range list.Data {
		if m.ID == model {
			return "모델 서버에 연결했고 " + model + " 모델이 있습니다.", true
		}
	}
	return "모델 서버에는 연결했지만 " + model + " 라는 모델이 목록에 없습니다. /api 에서 이름을 확인해 주세요.", false
}

// Models 가 돌려주는 오류다. 부르는 쪽이 상황에 맞는 안내를 붙인다.
var (
	ErrKey    = errors.New("모델 서버가 API 키를 받지 않았습니다") // 401, 403
	ErrNoList = errors.New("모델 서버가 모델 목록을 주지 않았습니다") // 목록을 주지 않는 서버
)

// Models 는 모델 서버가 주는 모델 이름 목록이다. 목록을 주지 않는 서버면 ErrNoList, 키를 받지 않으면 ErrKey 다.
func Models(ctx context.Context, base, key string) ([]string, error) {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, strings.TrimRight(strings.TrimSpace(base), "/")+"/models", nil)
	if err != nil {
		return nil, errors.New("API 주소가 올바르지 않습니다")
	}
	if key != "" {
		req.Header.Set("Authorization", "Bearer "+key)
	}
	resp, err := (&http.Client{Timeout: 15 * time.Second}).Do(req)
	if err != nil {
		return nil, errors.New("모델 서버에 연결하지 못했습니다. 주소와 네트워크를 확인해 주세요")
	}
	defer resp.Body.Close()
	raw, _ := io.ReadAll(io.LimitReader(resp.Body, 8<<20))
	if resp.StatusCode == 401 || resp.StatusCode == 403 {
		return nil, ErrKey
	}
	var list struct {
		Data []struct {
			ID string `json:"id"`
		} `json:"data"`
	}
	if resp.StatusCode >= 300 || json.Unmarshal(raw, &list) != nil || len(list.Data) == 0 {
		return nil, ErrNoList
	}
	out := make([]string, 0, len(list.Data))
	for _, m := range list.Data {
		if m.ID != "" {
			out = append(out, m.ID)
		}
	}
	return out, nil
}
