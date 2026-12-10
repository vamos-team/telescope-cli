package main

import (
	"context"
	"encoding/json"
	"errors"
	"path/filepath"
	"strings"
	"testing"

	"stella/internal/config"
	"stella/internal/tool"
)

func TestPromptHook(t *testing.T) {
	for _, c := range []struct {
		cfg  *config.Config
		want string
	}{
		{&config.Config{CanvasID: "321", CanvasName: "테스트"}, "작업 중인 페이지: 321 「테스트」(telescope 페이지)"},
		{&config.Config{CanvasID: "L7f3a9c12", CanvasName: "사내 검토"}, "작업 중인 페이지: L7f3a9c12 「사내 검토」(내 컴퓨터 페이지)"},
		{&config.Config{CanvasID: "5"}, "작업 중인 페이지: 5(telescope 페이지)"},
		{&config.Config{}, "작업 중인 페이지가 없습니다"},
	} {
		var out struct {
			H struct {
				Event   string `json:"hookEventName"`
				Context string `json:"additionalContext"`
			} `json:"hookSpecificOutput"`
		}
		b := promptHook(c.cfg, nil)
		if err := json.Unmarshal(b, &out); err != nil {
			t.Fatalf("JSON 이 아니다: %s", b)
		}
		if out.H.Event != "UserPromptSubmit" || out.H.Context != c.want {
			t.Errorf("%+v: %s", c.cfg, b)
		}
	}
	// 설정을 읽지 못해도 올바른 JSON 을 알림 없이 낸다
	if b := promptHook(nil, errors.New("x")); string(b) != "{}" {
		t.Errorf("실패 때 %s", b)
	}
}

// 도구 서버는 작업 중인 페이지를 부를 때마다 설정 파일에서 새로 읽는다(대화 중에 사용자가 /page 로 바꿀 수 있다).
func TestAgentToolsReadWorkingPageFresh(t *testing.T) {
	path := filepath.Join(t.TempDir(), "config.json")
	t.Setenv("STELLA_CONFIG", path)
	cfg := &config.Config{Server: "http://127.0.0.1:9", CanvasID: "7", CanvasName: "처음 판"}
	if err := cfg.Save(); err != nil {
		t.Fatal(err)
	}
	var memo tool.Tool
	for _, x := range tools(cfg, true) {
		if x.Name == "add_memo" {
			memo = x
		}
	}
	// 사용자가 다른 페이지로 바꿨다
	if err := (&config.Config{Server: cfg.Server, CanvasID: "8", CanvasName: "바꾼 판"}).Save(); err != nil {
		t.Fatal(err)
	}
	_, err := memo.Run(context.Background(), json.RawMessage(`{"canvas_id":"7","text":"메모"}`))
	if err == nil || !strings.Contains(err.Error(), "8 「바꾼 판」") {
		t.Fatalf("바뀐 작업 중인 페이지를 읽지 않았습니다: %v", err)
	}
}
