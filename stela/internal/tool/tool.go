// Package tool 은 에이전트가 부르는 도구 하나의 모양을 정한다.
// 도구 묶음은 Claude Code(MCP)와 API 직접 호출이 함께 쓴다.
package tool

import (
	"context"
	"encoding/json"
)

// Tool 은 도구 하나다. Name 은 영문 소문자와 밑줄만 쓴다.
// Schema 는 입력의 JSON Schema(type: object)다. Run 은 JSON 으로 바꿀 수 있는 값을 돌려준다.
type Tool struct {
	Name        string
	Description string
	Schema      map[string]any
	Run         func(ctx context.Context, args json.RawMessage) (any, error)
}

// Object 는 입력 스키마를 짧게 쓰는 도우미다.
func Object(props map[string]any, required ...string) map[string]any {
	if props == nil {
		props = map[string]any{}
	}
	if required == nil {
		required = []string{}
	}
	return map[string]any{"type": "object", "properties": props, "required": required}
}

// Prop 은 속성 하나의 스키마다. kind 는 string, integer, number, boolean, array, object.
func Prop(kind, description string) map[string]any {
	return map[string]any{"type": kind, "description": description}
}
