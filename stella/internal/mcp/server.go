// Package mcp 는 표준 입출력으로 도는 최소 MCP 서버다.
// JSON-RPC 2.0 메시지를 한 줄에 하나씩 주고받는다.
package mcp

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"

	"stella/internal/tool"
)

// 클라이언트가 판을 보내지 않았을 때 돌려주는 프로토콜 판.
const defaultProtocol = "2025-06-18"

// 한 줄의 최대 크기. 큰 도구 입력도 읽는다.
const maxLine = 64 << 20

const (
	codeParse    = -32700
	codeInvalid  = -32600
	codeNoMethod = -32601
	codeParams   = -32602
)

type request struct {
	JSONRPC string          `json:"jsonrpc"`
	ID      json.RawMessage `json:"id,omitempty"`
	Method  string          `json:"method"`
	Params  json.RawMessage `json:"params,omitempty"`
	// 클라이언트가 보낸 응답을 가려내는 데만 쓴다.
	Result json.RawMessage `json:"result,omitempty"`
	Error  json.RawMessage `json:"error,omitempty"`
}

type rpcError struct {
	Code    int    `json:"code"`
	Message string `json:"message"`
}

type response struct {
	JSONRPC string          `json:"jsonrpc"`
	ID      json.RawMessage `json:"id"`
	Result  any             `json:"result,omitempty"`
	Error   *rpcError       `json:"error,omitempty"`
}

type content struct {
	Type string `json:"type"`
	Text string `json:"text"`
}

type callResult struct {
	Content []content `json:"content"`
	IsError bool      `json:"isError"`
}

// Serve 는 in 이 끝나거나 ctx 가 끝날 때까지 요청을 읽고 out 에 응답만 쓴다.
func Serve(ctx context.Context, in io.Reader, out io.Writer, name, version string, tools []tool.Tool) error {
	sc := bufio.NewScanner(in)
	sc.Buffer(make([]byte, 0, 64<<10), maxLine)
	w := bufio.NewWriter(out)
	send := func(r response) error {
		r.JSONRPC = "2.0"
		b, err := json.Marshal(r)
		if err != nil {
			return err
		}
		if _, err := w.Write(append(b, '\n')); err != nil {
			return err
		}
		return w.Flush()
	}
	for sc.Scan() {
		if err := ctx.Err(); err != nil {
			return err
		}
		line := sc.Bytes()
		if len(trimSpace(line)) == 0 {
			continue
		}
		var req request
		if err := json.Unmarshal(line, &req); err != nil {
			if err := send(response{ID: json.RawMessage("null"), Error: &rpcError{codeParse, "JSON 을 읽지 못했습니다"}}); err != nil {
				return err
			}
			continue
		}
		if req.Method == "" && (len(req.Result) > 0 || len(req.Error) > 0) {
			continue // 클라이언트의 응답이다. 서버는 요청을 보내지 않으므로 버린다
		}
		if len(req.ID) == 0 || string(req.ID) == "null" {
			continue // 알림에는 답하지 않고, 도구도 실행하지 않는다
		}
		result, rerr := handle(ctx, req, name, version, tools)
		resp := response{ID: req.ID, Result: result, Error: rerr}
		if rerr == nil && result == nil {
			resp.Result = map[string]any{}
		}
		if err := send(resp); err != nil {
			return err
		}
	}
	return sc.Err()
}

func handle(ctx context.Context, req request, name, version string, tools []tool.Tool) (any, *rpcError) {
	if req.Method == "" {
		return nil, &rpcError{codeInvalid, "method 가 없습니다"}
	}
	switch req.Method {
	case "initialize":
		var p struct {
			ProtocolVersion string `json:"protocolVersion"`
		}
		_ = json.Unmarshal(req.Params, &p)
		if p.ProtocolVersion == "" {
			p.ProtocolVersion = defaultProtocol
		}
		return map[string]any{
			"protocolVersion": p.ProtocolVersion,
			"capabilities":    map[string]any{"tools": map[string]any{}},
			"serverInfo":      map[string]any{"name": name, "version": version},
		}, nil
	case "notifications/initialized":
		return nil, nil
	case "ping":
		return map[string]any{}, nil
	case "tools/list":
		list := make([]map[string]any, 0, len(tools))
		for _, t := range tools {
			schema := t.Schema
			if schema == nil {
				schema = tool.Object(nil)
			}
			list = append(list, map[string]any{"name": t.Name, "description": t.Description, "inputSchema": schema})
		}
		return map[string]any{"tools": list}, nil
	case "tools/call":
		var p struct {
			Name      string          `json:"name"`
			Arguments json.RawMessage `json:"arguments"`
		}
		if err := json.Unmarshal(req.Params, &p); err != nil || p.Name == "" {
			return nil, &rpcError{codeParams, "도구 이름이 없습니다"}
		}
		for _, t := range tools {
			if t.Name == p.Name {
				return call(ctx, t, p.Arguments), nil
			}
		}
		return nil, &rpcError{codeParams, "모르는 도구입니다: " + p.Name}
	}
	return nil, &rpcError{codeNoMethod, "지원하지 않는 메서드입니다: " + req.Method}
}

// call 은 도구를 실행하고 결과를 글 하나로 바꾼다. panic 도 오류 결과가 된다.
func call(ctx context.Context, t tool.Tool, args json.RawMessage) (res callResult) {
	fail := func(msg string) callResult {
		return callResult{Content: []content{{Type: "text", Text: msg}}, IsError: true}
	}
	defer func() {
		if r := recover(); r != nil {
			res = fail(fmt.Sprintf("도구를 실행하다 문제가 생겼습니다: %v", r))
		}
	}()
	if t.Run == nil {
		return fail("이 도구는 실행할 수 없습니다")
	}
	if len(trimSpace(args)) == 0 || string(trimSpace(args)) == "null" {
		args = json.RawMessage("{}")
	}
	v, err := t.Run(ctx, args)
	if err != nil {
		msg := err.Error()
		if msg == "" {
			msg = "도구가 실패했습니다"
		}
		return fail(msg)
	}
	var text string
	if s, ok := v.(string); ok {
		text = s
	} else {
		// <, >, & 를 \u003c 같은 글자로 바꾸지 않는다. 에이전트가 읽는 글이다.
		var buf bytes.Buffer
		enc := json.NewEncoder(&buf)
		enc.SetEscapeHTML(false)
		if err := enc.Encode(v); err != nil {
			return fail("결과를 JSON 으로 바꾸지 못했습니다: " + err.Error())
		}
		text = string(bytes.TrimRight(buf.Bytes(), "\n"))
	}
	return callResult{Content: []content{{Type: "text", Text: text}}}
}

func trimSpace(b []byte) []byte {
	i, j := 0, len(b)
	for i < j && (b[i] == ' ' || b[i] == '\t' || b[i] == '\r' || b[i] == '\n') {
		i++
	}
	for j > i && (b[j-1] == ' ' || b[j-1] == '\t' || b[j-1] == '\r' || b[j-1] == '\n') {
		j--
	}
	return b[i:j]
}
