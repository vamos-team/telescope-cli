package main

import (
	"context"
	"encoding/json"
	"fmt"
	"os"
	"strconv"
	"sync"

	"stella/internal/agent"
	"stella/internal/canvas"
	"stella/internal/config"
	"stella/internal/keychain"
	"stella/internal/llm"
)

// apiNote 는 OpenAI 호환 API 로 돌릴 때 지침 끝에 붙이는 말이다. Claude Code 가 대신 해 주던 기본 안내를 채운다.
const apiNote = `
[도구]
- 할 수 있는 일은 받은 도구(함수)가 전부입니다. 파일을 쓰거나 명령을 실행하거나 웹을 열 수 없습니다.
- 필요한 만큼 도구를 여러 번 부르고, 다 읽은 뒤에 답을 씁니다. 도구가 오류를 돌려주면 입력을 고쳐 다시 부릅니다.
- 사내 자료는 list_internal_files, search_internal_files, read_internal_file 로만 읽습니다(그 도구가 없으면 사내 자료 폴더가 정해지지 않은 것입니다).
- 답은 한국어로만 씁니다.
`

// apiTalks 는 API 로 이어 가는 대화들이다. 대화 기록은 이 실행의 메모리에만 두고 파일로 남기지 않는다
// (도구 결과에 사내 자료의 내용이 들어 있을 수 있다). stella 를 끄면 사라진다.
type apiTalks struct {
	mu    sync.Mutex
	next  int
	talks map[string][]llm.Message
}

// ask 는 질문 하나를 API 로 보내고 답을 받는다. resume 이 비면 새 대화다.
func (a *apiTalks) ask(ctx context.Context, cfg *config.Config, prompt, resume string, dialog bool, on func(agent.Event)) (agent.Result, error) {
	key, err := keychain.Get(apiKeyName)
	if err != nil {
		key = "" // 사내망의 열린 서버는 키 없이 받는다. 키가 필요한 서버면 서버가 거절하고 그때 안내한다
	}
	a.mu.Lock()
	if a.talks == nil {
		a.talks = map[string][]llm.Message{}
	}
	id := resume
	if _, ok := a.talks[id]; !ok || id == "" {
		a.next++
		id = "api-" + strconv.Itoa(a.next)
	}
	history := a.talks[id]
	a.mu.Unlock()

	// 질문 메모가 사용자가 친 글을 그대로 적도록 도구에 넘긴다. Claude Code 로 돌릴 때는 환경 변수로 물려주는데,
	// 여기서는 도구가 같은 프로세스에서 돌아 그 변수를 직접 채운다(질문은 한 번에 하나만 돈다).
	if qs := agent.QuestionsOf(ctx); len(qs) > 0 {
		if b, err := json.Marshal(qs); err == nil {
			os.Setenv(canvas.QuestionsEnv, string(b))
		}
	} else {
		os.Unsetenv(canvas.QuestionsEnv)
	}
	// 이어 가는 대화에서도 지금의 작업 페이지를 알도록 질문마다 앞에 붙인다(Claude Code 의 질문 훅과 같은 문장).
	fact := "작업 중인 페이지가 없습니다"
	if cfg.CanvasID != "" {
		fact = "작업 중인 페이지: " + canvas.Label(cfg.CanvasID, cfg.CanvasName)
	}
	res, err := llm.Run(ctx, llm.Options{
		Base: cfg.APIBase, Key: key, Model: cfg.APIModel, Extra: cfg.APIExtra,
		System:  agent.SystemPrompt(cfg.InternalDir) + agent.CanvasNote(!dialog) + apiNote,
		History: history,
		Prompt:  fmt.Sprintf("[%s]\n\n%s", fact, prompt),
		Tools:   tools(cfg, true), // 차례마다 새로 만든다(도구가 차례 안에서만 기억하는 값이 있다)
		On: func(tool string, input map[string]any, text string) {
			if on != nil {
				on(agent.Event{Tool: tool, Input: input, Text: text})
			}
		},
	})
	if res.History != nil {
		a.mu.Lock()
		a.talks[id] = res.History
		a.mu.Unlock()
	}
	model := res.Model
	if model == "" {
		model = cfg.APIModel
	}
	return agent.Result{Text: res.Text, SessionID: id, Model: model}, err
}
