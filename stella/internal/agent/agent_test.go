package agent

import (
	"context"
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"reflect"
	"slices"
	"strings"
	"testing"

	"stella/internal/canvas"
)

func fakeClaude(t *testing.T, found bool) {
	t.Helper()
	old := lookPath
	t.Cleanup(func() { lookPath = old })
	lookPath = func(name string) (string, error) {
		if name != "claude" || !found {
			return "", errors.New("없음")
		}
		return "/fake/bin/claude", nil
	}
}

// 플래그 바로 뒤의 값을 찾는다.
func flag(t *testing.T, args []string, name string) string {
	t.Helper()
	i := slices.Index(args, name)
	if i < 0 || i+1 >= len(args) {
		t.Fatalf("%s 가 없다: %v", name, args)
	}
	return args[i+1]
}

func TestCleanEnv(t *testing.T) {
	in := []string{
		"PATH=/usr/bin", "CLAUDECODE=1", "CLAUDE_CODE_ENTRYPOINT=cli", "CLAUDE_CODE_OAUTH_TOKEN=tok",
		"CLAUDE_AGENT_SDK_VERSION=1", "ANTHROPIC_BASE_URL=http://x", "ANTHROPIC_API_KEY=k",
		"ANTHROPIC_AUTH_TOKEN=a", "ANTHROPIC_MODEL=m", "CLAUDE_CONFIG_DIR=/c", "HOME=/h",
	}
	want := []string{"PATH=/usr/bin", "CLAUDE_CODE_OAUTH_TOKEN=tok", "ANTHROPIC_MODEL=m", "CLAUDE_CONFIG_DIR=/c", "HOME=/h"}
	if got := CleanEnv(in); !reflect.DeepEqual(got, want) {
		t.Fatalf("CleanEnv = %v", got)
	}
}

func TestAvailable(t *testing.T) {
	fakeClaude(t, true)
	if !Available() {
		t.Fatal("있어야 한다")
	}
	fakeClaude(t, false)
	if Available() {
		t.Fatal("없어야 한다")
	}
	if _, _, err := Command(Options{Self: "/opt/stella"}); err == nil {
		t.Fatal("claude 가 없으면 오류여야 한다")
	}
}

func TestLoggedIn(t *testing.T) {
	fakeClaude(t, true)
	old := authStatus
	t.Cleanup(func() { authStatus = old })
	for _, c := range []struct {
		out  string
		err  error
		want any
	}{
		{`{"loggedIn":true,"authMethod":"x"}`, nil, true},
		{`{"loggedIn":false}`, errors.New("exit 1"), false},
		{``, errors.New("exit 1"), nil},
		{`글`, nil, nil},
		{`{}`, nil, nil},
	} {
		authStatus = func(context.Context, string) ([]byte, error) { return []byte(c.out), c.err }
		got := LoggedIn()
		switch {
		case c.want == nil && got != nil, c.want != nil && (got == nil || *got != c.want.(bool)):
			t.Fatalf("%q: %v", c.out, got)
		}
	}
	fakeClaude(t, false)
	if LoggedIn() != nil {
		t.Fatal("claude 가 없으면 nil")
	}
}

func TestCommandWithInternalDir(t *testing.T) {
	fakeClaude(t, true)
	t.Setenv("CLAUDECODE", "1")
	t.Setenv("ANTHROPIC_API_KEY", "k")
	dir, err := filepath.EvalSymlinks(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	cmd, cleanup, err := Command(Options{Self: "/opt/stella", InternalDir: dir, Prompt: "안내 문장. 매출 추이를 정리해 주세요", Questions: []string{"매출 추이를 정리해 주세요", "", " SKT 매출 \x00"}, Model: "sonnet", Effort: "low"})
	if err != nil {
		t.Fatal(err)
	}
	if cmd.Path != "/fake/bin/claude" {
		t.Fatalf("Path = %s", cmd.Path)
	}
	args := cmd.Args[1:]
	if flag(t, args, "-p") != "안내 문장. 매출 추이를 정리해 주세요" || flag(t, args, "--model") != "sonnet" || flag(t, args, "--effort") != "low" || flag(t, args, "--add-dir") != dir || cmd.Dir != dir {
		t.Fatalf("args = %v", args)
	}
	if !slices.Contains(args, "--strict-mcp-config") {
		t.Fatal("--strict-mcp-config 가 없다")
	}
	if got := flag(t, args, "--allowedTools"); got != "mcp__stella" {
		t.Fatalf("allowedTools = %s", got) // Read 를 이름만 허용하면 폴더 밖도 묻지 않고 읽는다
	}
	if got := flag(t, args, "--tools"); got != "Read,Grep,Glob" || !slices.Contains(args, "--restricted") {
		t.Fatalf("args = %v", args)
	}
	if got := flag(t, args, "--disallowedTools"); got != "Bash,Edit,Write,NotebookEdit,WebFetch,WebSearch,Read(./**/.*),Read(./**/.*/**)" {
		t.Fatalf("disallowedTools = %s", got) // 폴더 안의 숨김 파일(.env 등)도 막는다
	}
	if got := flag(t, args, "--append-system-prompt"); !strings.HasPrefix(got, SystemPrompt(dir)) || !strings.Contains(got, "[지금 작업 중인 페이지]") {
		t.Fatal("시스템 지침이 다르다")
	}
	// 질문 하나로 끝내는 실행에도 질문마다 작업 중인 페이지를 알리는 훅을 건다(화면 아래 줄은 없다)
	hook, status := settingsOf(t, flag(t, args, "--settings"))
	if hook != "'/opt/stella' hook prompt" || status != "" {
		t.Fatalf("settings: hook %q, statusLine %q", hook, status)
	}
	path := flag(t, args, "--mcp-config")
	b, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	var cfg struct {
		MCPServers map[string]struct {
			Command string   `json:"command"`
			Args    []string `json:"args"`
		} `json:"mcpServers"`
	}
	if err := json.Unmarshal(b, &cfg); err != nil {
		t.Fatal(err)
	}
	s, ok := cfg.MCPServers["stella"]
	if !ok || len(cfg.MCPServers) != 1 || s.Command != "/opt/stella" || !reflect.DeepEqual(s.Args, []string{"mcp"}) {
		t.Fatalf("설정 파일: %s", b)
	}
	for _, kv := range cmd.Env {
		if strings.HasPrefix(kv, "CLAUDECODE=") || strings.HasPrefix(kv, "ANTHROPIC_API_KEY=") {
			t.Fatalf("환경에 남았다: %s", kv)
		}
	}
	if !slices.Contains(cmd.Env, canvas.QuestionsEnv+`=["매출 추이를 정리해 주세요","",""]`) {
		t.Fatal("최근 질문이 도구 서버에 넘어가지 않는다") // 질문 메모가 고른 차례의 글을 그대로 적는다
	}
	cleanup()
	if _, err := os.Stat(path); !os.IsNotExist(err) {
		t.Fatal("임시 파일이 남았다")
	}
}

func TestCommandInteractiveNoDir(t *testing.T) {
	fakeClaude(t, true)
	t.Setenv(canvas.QuestionsEnv, `["바깥에서 남은 질문"]`)
	t.Setenv("STELLA_QUESTION", "예전 이름으로 남은 질문")
	cmd, cleanup, err := Command(Options{Self: "/opt/stella"})
	if err != nil {
		t.Fatal(err)
	}
	defer cleanup()
	args := cmd.Args[1:]
	for _, f := range []string{"-p", "--model", "--effort", "--add-dir"} {
		if slices.Contains(args, f) {
			t.Fatalf("%s 가 있으면 안 된다: %v", f, args)
		}
	}
	if got := flag(t, args, "--allowedTools"); got != "mcp__stella" {
		t.Fatalf("allowedTools = %s", got)
	}
	if got := flag(t, args, "--tools"); got != "" || !slices.Contains(args, "--restricted") || cmd.Dir != "" {
		t.Fatalf("폴더가 없으면 내장 도구가 없어야 한다: %v", args)
	}
	if got := flag(t, args, "--disallowedTools"); got != "Bash,Edit,Write,NotebookEdit,WebFetch,WebSearch" {
		t.Fatalf("disallowedTools = %s", got)
	}
	hook, status := settingsOf(t, flag(t, args, "--settings"))
	if hook != "'/opt/stella' hook prompt" || status != "'/opt/stella' statusline" {
		t.Fatalf("settings: hook %q, statusLine %q", hook, status)
	}
	for _, kv := range cmd.Env {
		if strings.HasPrefix(kv, canvas.QuestionsEnv+"=") || strings.HasPrefix(kv, "STELLA_QUESTION=") {
			t.Fatalf("대화형 실행에 바깥 질문이 남았다: %s", kv)
		}
	}
	if _, _, err := Command(Options{}); err == nil {
		t.Fatal("Self 가 비면 오류여야 한다")
	}
}

func TestSystemPrompt(t *testing.T) {
	with := SystemPrompt("/data/inhouse")
	if !strings.Contains(with, "[만든 이]") || !strings.Contains(with, "팀 VAMOS") || !strings.Contains(SystemPrompt(""), "팀 VAMOS") {
		t.Fatal("지침에 만든 이가 없습니다")
	}
	for _, w := range []string{"/data/inhouse", "밖의 파일", "telescope", "canvas_changes", "open_canvas", "지어내지", "찾지 못했다고", "합니다"} {
		if !strings.Contains(with, w) {
			t.Fatalf("지침에 %q 가 없다", w)
		}
	}
	if strings.Contains(SystemPrompt(""), "/data/inhouse") {
		t.Fatal("폴더가 없는데 경로가 들어갔다")
	}
}

func TestCommandBadDirAndDashPrompt(t *testing.T) {
	fakeClaude(t, true)
	file := filepath.Join(t.TempDir(), "a.txt")
	if err := os.WriteFile(file, []byte("x"), 0o600); err != nil {
		t.Fatal(err)
	}
	for _, d := range []string{file, filepath.Join(t.TempDir(), "없는폴더")} {
		if _, _, err := Command(Options{Self: "/opt/stella", InternalDir: d}); err == nil {
			t.Fatalf("%s: 오류여야 한다", d)
		}
	}
	// 링크는 실제 경로로 바꾼다.
	real, err := filepath.EvalSymlinks(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	link := filepath.Join(t.TempDir(), "link")
	if err := os.Symlink(real, link); err != nil {
		t.Skip(err)
	}
	cmd, cleanup, err := Command(Options{Self: "/opt/stella", InternalDir: link, Prompt: "--help 가 뭔가요"})
	if err != nil {
		t.Fatal(err)
	}
	defer cleanup()
	if cmd.Dir != real || flag(t, cmd.Args, "--add-dir") != real {
		t.Fatalf("Dir = %s", cmd.Dir)
	}
	if got := flag(t, cmd.Args, "-p"); strings.HasPrefix(got, "-") || strings.TrimSpace(got) != "--help 가 뭔가요" {
		t.Fatalf("질문 = %q", got)
	}
}

// settingsOf 는 --settings 값에서 질문마다 부르는 훅 명령과 화면 아래 줄 명령을 꺼낸다.
func settingsOf(t *testing.T, raw string) (hook, status string) {
	t.Helper()
	var st struct {
		Hooks struct {
			UserPromptSubmit []struct {
				Hooks []struct {
					Type    string `json:"type"`
					Command string `json:"command"`
				} `json:"hooks"`
			} `json:"UserPromptSubmit"`
		} `json:"hooks"`
		StatusLine *struct {
			Command string `json:"command"`
		} `json:"statusLine"`
	}
	if err := json.Unmarshal([]byte(raw), &st); err != nil {
		t.Fatalf("settings 를 읽지 못했다: %v (%s)", err, raw)
	}
	if len(st.Hooks.UserPromptSubmit) != 1 || len(st.Hooks.UserPromptSubmit[0].Hooks) != 1 || st.Hooks.UserPromptSubmit[0].Hooks[0].Type != "command" {
		t.Fatalf("UserPromptSubmit 훅 모양이 다르다: %s", raw)
	}
	hook = st.Hooks.UserPromptSubmit[0].Hooks[0].Command
	if st.StatusLine != nil {
		status = st.StatusLine.Command
	}
	return hook, status
}

func TestCanvasNoteHasNoPage(t *testing.T) {
	for _, one := range []bool{true, false} {
		n := CanvasNote(one)
		for _, w := range []string{"작업 중인 페이지: …", "/page", "/new", "거절", "/page delete", "stella page rename", "직접 하지 말고"} {
			if !strings.Contains(n, w) {
				t.Fatalf("oneShot=%v: %q 가 없다", one, w)
			}
		}
	}
}
