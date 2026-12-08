package mcp

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"strings"
	"testing"

	"stella/internal/tool"
)

type reply struct {
	ID     json.RawMessage `json:"id"`
	Result json.RawMessage `json:"result"`
	Error  *rpcError       `json:"error"`
}

func testTools() []tool.Tool {
	return []tool.Tool{
		{Name: "echo", Description: "받은 글을 돌려줍니다.", Schema: tool.Object(map[string]any{"text": tool.Prop("string", "글")}, "text"),
			Run: func(_ context.Context, args json.RawMessage) (any, error) {
				var a struct {
					Text string `json:"text"`
				}
				if err := json.Unmarshal(args, &a); err != nil {
					return nil, err
				}
				return map[string]any{"text": a.Text, "len": len(a.Text)}, nil
			}},
		{Name: "fail", Description: "늘 실패합니다.",
			Run: func(context.Context, json.RawMessage) (any, error) {
				return nil, errors.New("찾지 못했습니다 (F002)")
			}},
		{Name: "boom", Description: "panic 을 냅니다.", Schema: tool.Object(nil),
			Run: func(context.Context, json.RawMessage) (any, error) { panic("펑") }},
	}
}

func run(t *testing.T, lines ...string) []reply {
	t.Helper()
	var out bytes.Buffer
	in := strings.NewReader(strings.Join(lines, "\n") + "\n")
	if err := Serve(context.Background(), in, &out, "stella", "0.0.1", testTools()); err != nil {
		t.Fatalf("Serve: %v", err)
	}
	var got []reply
	for _, l := range strings.Split(strings.TrimSpace(out.String()), "\n") {
		if l == "" {
			continue
		}
		var r reply
		if err := json.Unmarshal([]byte(l), &r); err != nil {
			t.Fatalf("프로토콜 메시지가 아닌 줄: %q", l)
		}
		got = append(got, r)
	}
	return got
}

func callOf(t *testing.T, r reply) callResult {
	t.Helper()
	if r.Error != nil {
		t.Fatalf("오류 응답: %+v", r.Error)
	}
	var c callResult
	if err := json.Unmarshal(r.Result, &c); err != nil {
		t.Fatal(err)
	}
	if len(c.Content) != 1 || c.Content[0].Type != "text" {
		t.Fatalf("content 모양: %+v", c)
	}
	return c
}

func TestHandshakeAndList(t *testing.T) {
	got := run(t,
		`{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2099-01-01","capabilities":{}}}`,
		`{"jsonrpc":"2.0","method":"notifications/initialized"}`,
		`{"jsonrpc":"2.0","id":"p","method":"ping"}`,
		`{"jsonrpc":"2.0","id":2,"method":"tools/list"}`,
		`{"jsonrpc":"2.0","method":"no/such"}`,
		`{"jsonrpc":"2.0","id":3,"method":"no/such"}`,
	)
	if len(got) != 4 {
		t.Fatalf("응답 수 %d, 4여야 한다", len(got))
	}
	var init struct {
		ProtocolVersion string                    `json:"protocolVersion"`
		Capabilities    map[string]map[string]any `json:"capabilities"`
		ServerInfo      map[string]string         `json:"serverInfo"`
	}
	if err := json.Unmarshal(got[0].Result, &init); err != nil {
		t.Fatal(err)
	}
	if init.ProtocolVersion != "2099-01-01" || init.ServerInfo["name"] != "stella" || init.ServerInfo["version"] != "0.0.1" {
		t.Fatalf("initialize: %s", got[0].Result)
	}
	if _, ok := init.Capabilities["tools"]; !ok {
		t.Fatalf("capabilities: %s", got[0].Result)
	}
	if string(got[1].ID) != `"p"` || string(got[1].Result) != `{}` {
		t.Fatalf("ping: %+v", got[1])
	}
	var list struct {
		Tools []struct {
			Name        string         `json:"name"`
			Description string         `json:"description"`
			InputSchema map[string]any `json:"inputSchema"`
		} `json:"tools"`
	}
	if err := json.Unmarshal(got[2].Result, &list); err != nil {
		t.Fatal(err)
	}
	if len(list.Tools) != 3 || list.Tools[0].Name != "echo" || list.Tools[0].Description == "" {
		t.Fatalf("tools/list: %s", got[2].Result)
	}
	for _, tl := range list.Tools {
		if tl.InputSchema["type"] != "object" {
			t.Fatalf("%s 의 inputSchema: %v", tl.Name, tl.InputSchema)
		}
	}
	if got[3].Error == nil || got[3].Error.Code != -32601 {
		t.Fatalf("모르는 메서드: %+v", got[3])
	}
}

func TestToolsCall(t *testing.T) {
	got := run(t,
		`{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"echo","arguments":{"text":"가나"}}}`,
		`{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"fail","arguments":{}}}`,
		`{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"nope","arguments":{}}}`,
		`{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"boom"}}`,
		`이건 JSON 이 아니다`,
		`{"jsonrpc":"2.0","id":5,"method":"ping"}`,
	)
	if len(got) != 6 {
		t.Fatalf("응답 수 %d", len(got))
	}
	ok := callOf(t, got[0])
	var v map[string]any
	if ok.IsError || json.Unmarshal([]byte(ok.Content[0].Text), &v) != nil || v["text"] != "가나" {
		t.Fatalf("성공: %+v", ok)
	}
	if c := callOf(t, got[1]); !c.IsError || !strings.Contains(c.Content[0].Text, "F002") {
		t.Fatalf("오류: %+v", c)
	}
	if got[2].Error == nil || got[2].Error.Code != -32602 || !strings.Contains(got[2].Error.Message, "nope") {
		t.Fatalf("모르는 도구: %+v", got[2])
	}
	if c := callOf(t, got[3]); !c.IsError || !strings.Contains(c.Content[0].Text, "펑") {
		t.Fatalf("panic: %+v", c)
	}
	if got[4].Error == nil || got[4].Error.Code != -32700 {
		t.Fatalf("깨진 줄: %+v", got[4])
	}
	if string(got[5].ID) != "5" {
		t.Fatalf("panic 과 깨진 줄 뒤에도 돌아야 한다: %+v", got[5])
	}
}

func TestLargeLine(t *testing.T) {
	big := strings.Repeat("가", 1<<20) // 약 3MB
	req, _ := json.Marshal(map[string]any{"jsonrpc": "2.0", "id": 1, "method": "tools/call",
		"params": map[string]any{"name": "echo", "arguments": map[string]any{"text": big}}})
	got := run(t, string(req))
	if len(got) != 1 {
		t.Fatalf("응답 수 %d", len(got))
	}
	var v struct {
		Len int `json:"len"`
	}
	if err := json.Unmarshal([]byte(callOf(t, got[0]).Content[0].Text), &v); err != nil || v.Len != len(big) {
		t.Fatalf("큰 줄: len=%d err=%v", v.Len, err)
	}
}

func TestNotificationsAndClientResponses(t *testing.T) {
	ran := false
	tools := []tool.Tool{{Name: "mark", Description: "표시합니다.",
		Run: func(context.Context, json.RawMessage) (any, error) {
			ran = true
			return map[string]any{"html": "<a&b>"}, nil
		}}}
	in := strings.NewReader(strings.Join([]string{
		`{"jsonrpc":"2.0","method":"tools/call","params":{"name":"mark"}}`, // id 없음: 실행하지 않는다
		`{"jsonrpc":"2.0","id":9,"result":{}}`,                             // 클라이언트의 응답: 버린다
		`{"jsonrpc":"2.0","id":10,"error":{"code":-1,"message":"x"}}`,
	}, "\n") + "\n")
	var out bytes.Buffer
	if err := Serve(context.Background(), in, &out, "stella", "0.0.1", tools); err != nil {
		t.Fatal(err)
	}
	if ran || out.Len() != 0 {
		t.Fatalf("ran=%v out=%q", ran, out.String())
	}
	out.Reset()
	in = strings.NewReader(`{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"mark"}}` + "\n")
	if err := Serve(context.Background(), in, &out, "stella", "0.0.1", tools); err != nil {
		t.Fatal(err)
	}
	var r struct {
		Result callResult `json:"result"`
	}
	if err := json.Unmarshal(out.Bytes(), &r); err != nil {
		t.Fatal(err)
	}
	if !ran || len(r.Result.Content) != 1 || r.Result.Content[0].Text != `{"html":"<a&b>"}` {
		t.Fatalf("결과: %+v", r.Result)
	}
}
