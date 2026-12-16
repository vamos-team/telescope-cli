// Package agent 는 설치된 Claude Code 를 stella 의 도구 묶음에 연결해 실행한다.
package agent

import (
	"context"
	"encoding/json"
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"strings"
	"time"

	"stella/internal/canvas"
)

// 테스트에서 바꿔 끼운다.
var (
	lookPath   = exec.LookPath
	authStatus = func(ctx context.Context, bin string) ([]byte, error) {
		cmd := exec.CommandContext(ctx, bin, "auth", "status", "--json")
		cmd.Env = CleanEnv(os.Environ())
		return cmd.Output()
	}
)

// Available 은 claude 명령이 설치되어 있는지 본다.
func Available() bool {
	_, err := lookPath("claude")
	return err == nil
}

// LoggedIn 은 Claude Code 의 로그인 상태다. 알 수 없으면 nil 이다.
func LoggedIn() *bool {
	bin, err := lookPath("claude")
	if err != nil {
		return nil
	}
	ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	defer cancel()
	out, _ := authStatus(ctx, bin)
	// 로그인하지 않았을 때 종료 코드가 0이 아니어도 JSON 이 나오면 읽는다.
	if len(out) == 0 {
		return nil
	}
	var st struct {
		LoggedIn *bool `json:"loggedIn"`
	}
	if json.Unmarshal(out, &st) != nil {
		return nil
	}
	return st.LoggedIn
}

// CleanEnv 는 바깥 Claude Code 세션과 API 설정이 안쪽 실행에 섞이지 않게 변수를 뺀다.
// CLAUDE_CODE_OAUTH_TOKEN 은 로그인에 쓰이므로 남긴다.
func CleanEnv(env []string) []string {
	drop := []string{"CLAUDECODE", "CLAUDE_CODE_", "CLAUDE_AGENT_SDK_", "ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"}
	out := make([]string, 0, len(env))
next:
	for _, kv := range env {
		key, _, _ := strings.Cut(kv, "=")
		if key != "CLAUDE_CODE_OAUTH_TOKEN" {
			for _, p := range drop {
				if strings.HasPrefix(key, p) {
					continue next
				}
			}
		}
		out = append(out, kv)
	}
	return out
}

// Options 는 실행 한 번의 설정이다.
type Options struct {
	Self        string // stella 실행 파일 경로
	InternalDir string // 사내 자료 폴더. 비면 파일 읽기 도구를 주지 않는다. 있으면 claude 를 이 폴더에서 실행한다
	Prompt      string // 비면 대화형
	Model       string
	Effort      string   // 추론 강도(--effort). 비면 Claude Code 의 기본값
	Stream      bool     // 진행 사건을 한 줄씩 JSON 으로 받는다(stella 의 대화 화면이 쓴다). Prompt 가 있어야 한다
	Resume      string   // 이어 갈 대화 번호. 비면 새 대화
	Dialog      bool     // 대화 화면에서 부르는 것인가(되묻기 지침이 달라진다)
	Questions   []string // 이 대화에서 사용자가 직접 친 최근 글. 0 번이 이번 차례다. 질문 메모가 고른 차례의 글을 그대로 적는다. stella 가 덧붙인 안내는 넣지 않는다
}

type questionKey struct{}

// WithQuestions 는 사용자가 이 대화에서 직접 친 최근 글을 ctx 에 싣는다(대화 화면 → 에이전트 실행).
// 0 번이 이번 차례이고, 질문이 아닌 차례는 빈 글이다.
func WithQuestions(ctx context.Context, qs []string) context.Context {
	return context.WithValue(ctx, questionKey{}, qs)
}

// QuestionsOf 는 WithQuestions 로 실은 글을 꺼낸다. 없으면 nil 이다.
func QuestionsOf(ctx context.Context) []string {
	qs, _ := ctx.Value(questionKey{}).([]string)
	return qs
}

// 주지 않는 도구: 쓰기, 실행, 웹.
var denied = []string{"Bash", "Edit", "Write", "NotebookEdit", "WebFetch", "WebSearch"}

// hiddenDenied 는 사내 자료 폴더 안의 숨김 파일과 숨김 폴더(.env, .git 등)를 막는 규칙이다.
// stella 의 사내 자료 도구는 숨김 경로를 읽지 않는데, 내장 Read, Grep, Glob 은 --restricted 만으로는 읽는다.
// Read 규칙은 Grep, Glob 에도 걸린다. 경로는 작업 폴더(사내 자료 폴더) 기준이다.
var hiddenDenied = []string{"Read(./**/.*)", "Read(./**/.*/**)"}

// resolveDir 는 사내 자료 폴더를 실제 절대 경로로 바꾼다. 폴더가 아니면 오류다.
func resolveDir(dir string) (string, error) {
	if strings.TrimSpace(dir) == "" {
		return "", nil
	}
	abs, err := filepath.Abs(dir)
	if err == nil {
		abs, err = filepath.EvalSymlinks(abs)
	}
	if err != nil {
		return "", errors.New("사내 자료 폴더를 찾지 못했습니다: " + dir)
	}
	if st, err := os.Stat(abs); err != nil || !st.IsDir() {
		return "", errors.New("사내 자료 폴더가 폴더가 아닙니다: " + dir)
	}
	return abs, nil
}

// Command 는 claude 실행 명령을 만든다. 둘째 값은 임시 설정 파일을 지우는 함수다.
//
// 파일 도구가 사내 자료 폴더 밖을 읽지 못하게 세 가지를 한다.
//   - --restricted: 파일 도구를 작업 폴더(--add-dir 포함) 안으로 가두고 사용자·프로젝트 설정의 허용 규칙과 훅을 무시한다.
//   - --tools: 내장 도구를 Read, Grep, Glob 만 남긴다. 폴더가 없으면 내장 도구를 모두 뺀다.
//   - 작업 폴더를 사내 자료 폴더로 둔다. stella 를 실행한 폴더가 함께 열리지 않게 한다.
//
// 폴더 안의 숨김 경로는 hiddenDenied 로 막는다.
//
// Read, Grep, Glob 은 --allowedTools 에 넣지 않는다. 이름만 넣으면 어느 경로든 묻지 않고 읽게 된다.
// 작업 폴더 안의 읽기는 허용 규칙 없이도 된다.
func Command(opt Options) (*exec.Cmd, func(), error) {
	if opt.Self == "" {
		return nil, nil, errors.New("stella 실행 파일 경로를 알 수 없습니다")
	}
	bin, err := lookPath("claude")
	if err != nil {
		return nil, nil, errors.New("Claude Code 를 찾지 못했습니다. claude 명령을 설치하거나, /api 에서 OpenAI 호환 API 를 골라 주세요")
	}
	dir, err := resolveDir(opt.InternalDir)
	if err != nil {
		return nil, nil, err
	}
	cfg, err := json.Marshal(map[string]any{"mcpServers": map[string]any{
		"stella": map[string]any{"command": opt.Self, "args": []string{"mcp"}},
	}})
	if err != nil {
		return nil, nil, err
	}
	f, err := os.CreateTemp("", "stella-mcp-*.json")
	if err != nil {
		return nil, nil, errors.New("임시 설정 파일을 만들지 못했습니다: " + err.Error())
	}
	path := f.Name()
	cleanup := func() { _ = os.Remove(path) }
	_, werr := f.Write(cfg)
	if cerr := f.Close(); werr == nil {
		werr = cerr
	}
	if werr != nil {
		cleanup()
		return nil, nil, errors.New("임시 설정 파일을 쓰지 못했습니다: " + werr.Error())
	}

	builtin := "" // 내장 도구 없음
	deny := denied
	if dir != "" {
		builtin = "Read,Grep,Glob"
		deny = append(slices.Clone(denied), hiddenDenied...)
	}
	var args []string
	// 여러 값을 받는 플래그가 질문을 삼키지 않게 질문을 맨 앞에 둔다.
	if prompt := strings.TrimSpace(opt.Prompt); prompt != "" {
		if strings.HasPrefix(prompt, "-") {
			prompt = " " + prompt // 옵션으로 읽히지 않게 한다
		}
		args = append(args, "-p", prompt)
	}
	args = append(args,
		"--mcp-config", path, "--strict-mcp-config",
		"--restricted",
		"--tools", builtin,
		"--append-system-prompt", SystemPrompt(dir)+CanvasNote(strings.TrimSpace(opt.Prompt) != "" && !opt.Dialog),
		"--allowedTools", "mcp__stella",
		"--disallowedTools", strings.Join(deny, ","),
	)
	args = append(args, "--settings", Settings(opt.Self, strings.TrimSpace(opt.Prompt) == ""))
	if opt.Stream && strings.TrimSpace(opt.Prompt) != "" {
		args = append(args, "--output-format", "stream-json", "--verbose")
	}
	if opt.Resume != "" {
		args = append(args, "--resume", opt.Resume)
	}
	if dir != "" {
		args = append(args, "--add-dir", dir)
	}
	if opt.Model != "" {
		args = append(args, "--model", opt.Model)
	}
	if opt.Effort != "" {
		args = append(args, "--effort", opt.Effort)
	}
	cmd := exec.Command(bin, args...)
	cmd.Env = withQuestions(CleanEnv(os.Environ()), opt.Questions)
	cmd.Dir = dir // 비면 지금 폴더. 그때는 파일 도구가 없다
	return cmd, cleanup, nil
}

// Settings 는 claude 에 넘기는 설정이다.
//
// 질문마다 작업 중인 페이지를 알리는 훅(stella hook prompt)을 건다. 이어 가는 대화(--resume)는 처음 덧붙인
// 시스템 지침을 그대로 쓰므로, 사용자가 대화 중에 페이지를 바꾸면 지침의 페이지가 낡는다. 훅의 알림은 차례마다 새로 붙는다.
// 대화형이면 화면 아래 줄에 작업 중인 페이지를 늘 보이게 한다.
func Settings(self string, interactive bool) string {
	m := map[string]any{"hooks": map[string]any{"UserPromptSubmit": []any{
		map[string]any{"hooks": []any{map[string]any{"type": "command", "command": shellQuote(self) + " hook prompt", "timeout": 10}}},
	}}}
	if interactive {
		m["statusLine"] = map[string]any{"type": "command", "command": shellQuote(self) + " statusline"}
	}
	b, _ := json.Marshal(m)
	return string(b)
}

// legacyQuestionEnv 는 예전에 이번 질문 하나만 넘기던 환경 변수다. 바깥에 남아 있으면 뺀다.
const legacyQuestionEnv = "STELLA_QUESTION"

// maxQuestionRunes 는 넘기는 글 하나의 최대 길이다. 질문 메모는 이보다 짧게 잘라 적는다.
const maxQuestionRunes = 4000

// withQuestions 는 이 대화의 최근 질문들을 JSON 배열로 도구 서버에 넘긴다(질문 메모가 고른 차례의 글을 그대로 적는다).
// 바깥에서 들어온 같은 이름의 값은 늘 빼서, 대화형 실행에서는 질문이 없게 한다.
func withQuestions(env []string, qs []string) []string {
	out := make([]string, 0, len(env)+1)
	for _, kv := range env {
		if key, _, _ := strings.Cut(kv, "="); key != canvas.QuestionsEnv && key != legacyQuestionEnv {
			out = append(out, kv)
		}
	}
	list := make([]string, len(qs))
	has := false
	for i, q := range qs {
		q = strings.TrimSpace(q)
		if strings.ContainsRune(q, 0) {
			q = ""
		}
		if r := []rune(q); len(r) > maxQuestionRunes {
			q = string(r[:maxQuestionRunes])
		}
		list[i] = q
		has = has || q != ""
	}
	if !has {
		return out
	}
	b, err := json.Marshal(list)
	if err != nil {
		return out
	}
	return append(out, canvas.QuestionsEnv+"="+string(b))
}

// shellQuote 는 경로를 셸에서 한 낱말로 읽히게 감싼다.
func shellQuote(s string) string {
	return "'" + strings.ReplaceAll(s, "'", `'\''`) + "'"
}
