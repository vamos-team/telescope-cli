package agent

import (
	"bufio"
	"context"
	"encoding/json"
	"errors"
	"strings"
)

// Event 는 한 차례의 대화에서 생기는 일 하나다.
type Event struct {
	Tool  string         // 도구를 부르기 시작했다(이름에서 mcp__stella__ 를 뗀 것)
	Input map[string]any // 그 도구의 입력
	Text  string         // 도구를 부르는 사이에 에이전트가 한 말
}

// Result 는 한 차례의 결과다.
type Result struct {
	Text      string // 마지막 답
	SessionID string // 다음 차례에 Resume 로 넘기면 대화가 이어진다
	Model     string // 실제로 답한 모델 이름
}

// Stream 은 질문 하나를 보내고, 진행 사건을 on 으로 넘기면서 끝까지 기다린다. opt.Prompt 가 있어야 한다.
func Stream(ctx context.Context, opt Options, on func(Event)) (Result, error) {
	opt.Stream = true
	cmd, cleanup, err := Command(opt)
	if err != nil {
		return Result{}, err
	}
	defer cleanup()
	c := commandContext(ctx, cmd)
	out, err := c.StdoutPipe()
	if err != nil {
		return Result{}, err
	}
	var stderr strings.Builder
	c.Stderr = &stderr
	if err := c.Start(); err != nil {
		return Result{}, errors.New("Claude Code 를 실행하지 못했습니다: " + err.Error())
	}
	var res Result
	failed := ""
	sc := bufio.NewScanner(out)
	sc.Buffer(make([]byte, 0, 1<<20), 64<<20)
	for sc.Scan() {
		var ev struct {
			Type      string `json:"type"`
			Subtype   string `json:"subtype"`
			SessionID string `json:"session_id"`
			IsError   bool   `json:"is_error"`
			Model     string `json:"model"`
			Result    string `json:"result"`
			Message   struct {
				Content []struct {
					Type  string         `json:"type"`
					Name  string         `json:"name"`
					Text  string         `json:"text"`
					Input map[string]any `json:"input"`
				} `json:"content"`
			} `json:"message"`
		}
		if json.Unmarshal(sc.Bytes(), &ev) != nil {
			continue
		}
		if ev.SessionID != "" {
			res.SessionID = ev.SessionID
		}
		if ev.Type == "system" && ev.Subtype == "init" && ev.Model != "" {
			res.Model = ev.Model
		}
		switch ev.Type {
		case "assistant":
			for _, b := range ev.Message.Content {
				switch b.Type {
				case "tool_use":
					if on != nil {
						on(Event{Tool: strings.TrimPrefix(b.Name, "mcp__stella__"), Input: b.Input})
					}
				case "text":
					if on != nil && strings.TrimSpace(b.Text) != "" {
						on(Event{Text: b.Text})
					}
				}
			}
		case "result":
			res.Text = ev.Result
			if ev.IsError {
				failed = ev.Result
			}
		}
	}
	werr := c.Wait()
	if ctx.Err() != nil {
		return res, ctx.Err()
	}
	if failed != "" || (werr != nil && res.Text == "") {
		msg := failed
		if msg == "" {
			msg = strings.TrimSpace(stderr.String())
		}
		low := strings.ToLower(msg)
		if strings.Contains(low, "authenticate") || strings.Contains(low, "auth login") {
			return res, errors.New("Claude Code 에 로그인되어 있지 않습니다. 터미널에서 claude auth login 을 한 번 실행해 주세요")
		}
		if len(msg) > 300 {
			msg = msg[:300]
		}
		return res, errors.New("답을 받지 못했습니다: " + msg)
	}
	return res, nil
}
