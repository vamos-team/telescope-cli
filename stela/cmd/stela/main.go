// stela 는 telescope-cli 의 실행 파일이다.
// 공개 데이터는 telescope 에서 찾고, 사내 자료는 내 컴퓨터에서만 읽고, 결과를 telescope 캔버스에 정리한다.
package main

import (
	"bufio"
	"context"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"strings"
	"time"

	"stela/internal/agent"
	"stela/internal/api"
	"stela/internal/auth"
	"stela/internal/canvas"
	"stela/internal/config"
	"stela/internal/local"
	"stela/internal/mcp"
	"stela/internal/telescope"
	"stela/internal/tool"
)

const version = "0.4.0"
const defaultServer = "https://p3-1.skala-ai.com"

func main() {
	args := os.Args[1:]
	cmd := ""
	if len(args) > 0 {
		cmd = args[0]
	}
	var err error
	switch cmd {
	case "login":
		err = runLogin()
	case "logout":
		err = runLogout()
	case "status":
		err = runStatus()
	case "mcp":
		err = runMCP()
	case "tools":
		err = runTools()
	case "version", "--version", "-v":
		fmt.Println("stela (telescope-cli) " + version)
	case "help", "--help", "-h":
		usage()
	case "":
		err = runChat("")
	default:
		// 명령이 아니면 질문으로 보고 한 번 답한 뒤 끝낸다
		err = runChat(strings.Join(args, " "))
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, auth.Explain(err))
		os.Exit(1)
	}
}

func usage() {
	fmt.Print(`stela (telescope-cli) ` + version + `

  stela              대화를 시작합니다
  stela "질문"        질문 하나에 답하고 끝냅니다
  stela login        telescope 계정으로 로그인합니다 (다른 서버: stela login --server <주소>)
  stela logout       로그인 정보를 지웁니다
  stela status       로그인과 연결 상태를 보여 줍니다
  stela tools        에이전트가 쓸 수 있는 도구 목록을 보여 줍니다
`)
}

// tools 는 에이전트에게 주는 도구 묶음이다.
func tools(cfg *config.Config) []tool.Tool {
	c := api.New(cfg.Server, auth.TokenSource(cfg))
	current := func() string { return cfg.CanvasID }
	setCurrent := func(id string) error {
		cfg.CanvasID = id
		return cfg.Save()
	}
	var out []tool.Tool
	out = append(out, telescope.Tools(c)...)
	out = append(out, canvas.Tools(c, current, setCurrent)...)
	out = append(out, local.Tools(cfg.InternalDir)...)
	return out
}

func ask(r *bufio.Reader, label, def string) string {
	if def != "" {
		fmt.Printf("%s [%s]: ", label, def)
	} else {
		fmt.Printf("%s: ", label)
	}
	line, _ := r.ReadString('\n')
	line = strings.TrimSpace(line)
	if line == "" {
		return def
	}
	return line
}

// askSecret 은 화면에 보이지 않게 한 줄을 받는다.
func askSecret(r *bufio.Reader, label string) string {
	fmt.Printf("%s: ", label)
	off := exec.Command("stty", "-echo")
	off.Stdin = os.Stdin
	hidden := off.Run() == nil
	line, _ := r.ReadString('\n')
	if hidden {
		on := exec.Command("stty", "echo")
		on.Stdin = os.Stdin
		_ = on.Run()
		fmt.Println()
	}
	return strings.TrimRight(line, "\r\n")
}

func runLogin() error {
	cfg, err := config.Load()
	if err != nil {
		return err
	}
	r := bufio.NewReader(os.Stdin)
	// 주소는 묻지 않는다. 다른 서버에 붙을 때만 stela login --server <주소> 로 준다
	server := cfg.Server
	if server == "" || !strings.Contains(server, ".") && !strings.Contains(server, "localhost") {
		server = defaultServer
	}
	for i, a := range os.Args {
		if a == "--server" && i+1 < len(os.Args) {
			server = os.Args[i+1]
		}
	}
	fmt.Printf("telescope 에 로그인합니다 (%s)\n", server)
	emp := ask(r, "사번", cfg.EmployeeNo)
	if emp == "" {
		return errors.New("사번을 입력해 주세요")
	}
	pw := askSecret(r, "비밀번호")
	if pw == "" {
		return errors.New("비밀번호를 입력해 주세요")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	if err := auth.Login(ctx, cfg, server, emp, pw); err != nil {
		return err
	}
	name := cfg.UserName
	if name == "" {
		name = cfg.EmployeeNo
	}
	fmt.Printf("✓ %s 님, 로그인되었습니다. 로그인 정보는 이 컴퓨터에만 저장됩니다.\n\n", name)
	fmt.Println("사내 자료가 있는 폴더를 알려 주세요. 없으면 Enter 를 누르세요.")
	dir := ask(r, "폴더", cfg.InternalDir)
	if dir != "" {
		if strings.HasPrefix(dir, "~/") {
			home, _ := os.UserHomeDir()
			dir = filepath.Join(home, dir[2:])
		}
		st, err := os.Stat(dir)
		if err != nil || !st.IsDir() {
			fmt.Println("! 그 폴더를 찾지 못했습니다. 사내 자료 없이 시작합니다. 나중에 stela login 으로 다시 정할 수 있습니다.")
			dir = ""
		} else {
			fmt.Println("✓ 이 폴더의 파일만 읽습니다. 파일 내용은 밖으로 보내지 않습니다.")
		}
	}
	cfg.InternalDir = dir
	if err := cfg.Save(); err != nil {
		return err
	}
	fmt.Println("\n이제 stela 를 입력하면 대화를 시작합니다.")
	return nil
}

func runLogout() error {
	cfg, err := config.Load()
	if err != nil {
		return err
	}
	if err := auth.Logout(cfg); err != nil {
		return err
	}
	fmt.Println("로그아웃했습니다.")
	return nil
}

func runStatus() error {
	cfg, err := config.Load()
	if err != nil {
		return err
	}
	if cfg.Server == "" {
		fmt.Println("아직 로그인하지 않았습니다. stela login 을 실행해 주세요.")
		return nil
	}
	fmt.Printf("telescope   %s\n", cfg.Server)
	if _, err := auth.TokenSource(cfg)(); err != nil {
		fmt.Printf("로그인      %s\n", auth.Explain(err))
	} else {
		left := time.Until(time.Unix(cfg.ExpiresAt, 0)).Round(time.Minute)
		fmt.Printf("로그인      %s (%s 남음)\n", cfg.EmployeeNo, left)
	}
	if cfg.InternalDir != "" {
		fmt.Printf("사내 자료   %s\n", cfg.InternalDir)
	} else {
		fmt.Println("사내 자료   정하지 않음")
	}
	switch {
	case !agent.Available():
		fmt.Println("에이전트    Claude Code 를 찾지 못했습니다. 설치한 뒤 다시 실행해 주세요.")
	default:
		if ok := agent.LoggedIn(); ok != nil && !*ok {
			fmt.Println("에이전트    Claude Code 에 로그인되어 있지 않습니다. claude auth login 을 실행해 주세요.")
		} else {
			fmt.Println("에이전트    Claude Code")
		}
	}
	return nil
}

func runTools() error {
	cfg, err := config.Load()
	if err != nil {
		return err
	}
	for _, t := range tools(cfg) {
		first := strings.SplitN(t.Description, "\n", 2)[0]
		fmt.Printf("%-24s %s\n", t.Name, first)
	}
	return nil
}

func runMCP() error {
	cfg, err := config.Load()
	if err != nil {
		return err
	}
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt)
	defer stop()
	return mcp.Serve(ctx, os.Stdin, os.Stdout, "stela", version, tools(cfg))
}

func runChat(prompt string) error {
	cfg, err := config.Load()
	if err != nil {
		return err
	}
	if cfg.Server == "" {
		return api.ErrNotLoggedIn
	}
	if _, err := auth.TokenSource(cfg)(); err != nil {
		return err
	}
	if !agent.Available() {
		// 미정: Claude Code 가 없을 때 모델 API 를 직접 부르는 방식은 다음 단계에서 넣는다
		return errors.New("Claude Code 를 찾지 못했습니다. Claude Code 를 설치한 뒤 다시 실행해 주세요")
	}
	if ok := agent.LoggedIn(); ok != nil && !*ok {
		return errors.New("Claude Code 에 로그인되어 있지 않습니다. 터미널에서 claude auth login 을 한 번 실행해 주세요")
	}
	self, err := os.Executable()
	if err != nil {
		return err
	}
	cmd, cleanup, err := agent.Command(agent.Options{Self: self, InternalDir: cfg.InternalDir, Prompt: prompt})
	if err != nil {
		return err
	}
	defer cleanup()
	cmd.Stdin, cmd.Stdout, cmd.Stderr = os.Stdin, os.Stdout, os.Stderr
	if prompt == "" {
		name := cfg.UserName
		if name == "" {
			name = cfg.EmployeeNo
		}
		fmt.Printf("%s 님 · telescope 연결됨", name)
		if cfg.InternalDir != "" {
			fmt.Printf(" · 사내 자료 %s", cfg.InternalDir)
		}
		fmt.Println()
	}
	signal.Ignore(os.Interrupt) // Ctrl-C 는 Claude Code 가 받는다
	err = cmd.Run()
	var ee *exec.ExitError
	if errors.As(err, &ee) {
		os.Exit(ee.ExitCode())
	}
	return err
}
