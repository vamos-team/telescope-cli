// stela 는 telescope-cli 의 실행 파일이다.
// 공개 데이터는 telescope 에서 찾고, 사내 자료는 내 컴퓨터에서만 읽고, 결과를 telescope 캔버스에 정리한다.
package main

import (
	"bufio"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/url"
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
	"stela/internal/chat"
	"stela/internal/config"
	"stela/internal/local"
	"stela/internal/mcp"
	"stela/internal/telescope"
	"stela/internal/tool"
	"stela/internal/view"
)

const version = "0.6.0"
const defaultServer = "https://p3-1.skala-ai.com"

func main() {
	api.UserAgent = "stela/" + version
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
	case "view":
		err = runView()
	case "canvas":
		err = runCanvas(args[1:])
	case "model":
		err = runModel(args[1:])
	case "statusline":
		runStatusline()
	case "claude":
		err = runClaude()
	case "version", "--version", "-v":
		fmt.Println("stela (telescope-cli) " + version)
	case "help", "--help", "-h":
		usage()
	default:
		// 명령이 아니면 질문으로 보고 한 번 답한 뒤 끝낸다. 질문이 없으면 대화를 시작한다
		err = runChat(chatArgs(args))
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
  stela view         작업 중인 캔버스를 터미널 화면으로 엽니다 (대화 중에는 /view)
  stela canvas       내 캔버스 목록을 보여 줍니다 (* 는 지금 작업 중인 캔버스)
  stela canvas 177   작업할 캔버스를 정합니다. 이후의 카드와 메모는 이 캔버스에 올라갑니다
  stela canvas none  작업 중인 캔버스를 비웁니다
  stela --canvas 177 "질문"   그 캔버스로 바꿔서 질문합니다
  stela model        지금 모델을 보여 줍니다
  stela model sonnet 모델을 정합니다 (opus, sonnet, haiku. default 는 Claude Code 기본값)
  stela --model haiku "질문"  이번 한 번만 그 모델로 답합니다
  stela login        telescope 계정으로 로그인합니다 (다른 서버: stela login --server <주소>)
  stela logout       로그인 정보를 지웁니다
  stela status       로그인과 연결 상태를 보여 줍니다
  stela tools        에이전트가 쓸 수 있는 도구 목록을 보여 줍니다
`)
}

// tools 는 에이전트에게 주는 도구 묶음이다.
func tools(cfg *config.Config) []tool.Tool {
	c := api.New(cfg.Server, auth.TokenSource(cfg))
	c.Renew = auth.Renewer(cfg)
	current := func() string { return cfg.CanvasID }
	setCurrent := func(id string) error {
		if cfg.CanvasID != id {
			cfg.CanvasName = "" // 이름은 다음 실행 때 다시 채운다
		}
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

// keepText 는 비밀번호 없이 로그인이 언제까지 이어지는지 알려 주는 말이다.
func keepText(cfg *config.Config) string {
	if cfg.KeepUntil > 0 {
		return " (" + time.Unix(cfg.KeepUntil, 0).Format("1월 2일 15:04") + "까지 로그인이 유지됩니다)"
	}
	if cfg.ExpiresAt > 0 {
		return fmt.Sprintf(" (%s 남음)", time.Until(time.Unix(cfg.ExpiresAt, 0)).Round(time.Minute))
	}
	return ""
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
		fmt.Printf("로그인      %s%s\n", cfg.EmployeeNo, keepText(cfg))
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

// modelName 은 입력한 모델 이름을 다듬는다. default 와 빈 글은 Claude Code 기본값이다.
func modelName(s string) (string, error) {
	s = strings.TrimSpace(s)
	if s == "" || s == "default" || s == "기본" {
		return "", nil
	}
	for _, r := range s {
		if !(r >= 'a' && r <= 'z' || r >= 'A' && r <= 'Z' || r >= '0' && r <= '9' || r == '-' || r == '.' || r == '[' || r == ']') {
			return "", errors.New("모델 이름은 opus, sonnet, haiku 또는 모델 번호(예: claude-sonnet-5-5)로 적어 주세요")
		}
	}
	return s, nil
}

func runModel(args []string) error {
	cfg, err := config.Load()
	if err != nil {
		return err
	}
	if len(args) == 0 {
		if cfg.Model == "" {
			fmt.Println("모델: Claude Code 기본값")
		} else {
			fmt.Println("모델: " + cfg.Model)
		}
		fmt.Println("바꾸려면: stela model opus | sonnet | haiku | default")
		return nil
	}
	m, err := modelName(args[0])
	if err != nil {
		return err
	}
	cfg.Model = m
	if err := cfg.Save(); err != nil {
		return err
	}
	if m == "" {
		fmt.Println("✓ 이제 Claude Code 기본 모델로 답합니다.")
	} else {
		fmt.Printf("✓ 이제 %s 모델로 답합니다.\n", m)
	}
	return nil
}

// chatOpts 는 대화에 넘기는 인자다.
type chatOpts struct {
	prompt string
	canvas string // --canvas 로 준 번호. 비면 설정의 캔버스
	model  string // --model 로 준 모델. 이번 실행에만 쓴다
}

func chatArgs(args []string) chatOpts {
	var o chatOpts
	var rest []string
	for i := 0; i < len(args); i++ {
		if args[i] == "--canvas" && i+1 < len(args) {
			o.canvas = args[i+1]
			i++
			continue
		}
		if args[i] == "--model" && i+1 < len(args) {
			o.model = args[i+1]
			i++
			continue
		}
		rest = append(rest, args[i])
	}
	o.prompt = strings.Join(rest, " ")
	return o
}

// callTool 은 도구 하나를 이름으로 불러 결과를 map 으로 받는다.
func callTool(cfg *config.Config, name string, args map[string]any) (map[string]any, error) {
	for _, t := range tools(cfg) {
		if t.Name != name {
			continue
		}
		raw, _ := json.Marshal(args)
		ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
		defer cancel()
		v, err := t.Run(ctx, raw)
		if err != nil {
			return nil, err
		}
		b, _ := json.Marshal(v)
		out := map[string]any{}
		_ = json.Unmarshal(b, &out)
		return out, nil
	}
	return nil, errors.New("도구를 찾지 못했습니다: " + name)
}

func canvasList(cfg *config.Config) ([]map[string]any, error) {
	out, err := callTool(cfg, "list_canvases", map[string]any{})
	if err != nil {
		return nil, err
	}
	var list []map[string]any
	if arr, ok := out["canvases"].([]any); ok {
		for _, x := range arr {
			if m, ok := x.(map[string]any); ok {
				list = append(list, m)
			}
		}
	}
	return list, nil
}

// canvasLabel 은 번호에 이름을 붙인 글이다. 목록에 없으면 빈 글.
func canvasLabel(list []map[string]any, id string) string {
	for _, m := range list {
		if fmt.Sprint(m["canvas_id"]) == id {
			return fmt.Sprintf("%s번 「%v」", id, m["name"])
		}
	}
	return ""
}

// runStatusline 은 대화 화면 아래 한 줄을 낸다: [캔버스] telescope · 사용자. 서버를 부르지 않고 저장해 둔 값만 쓴다.
func runStatusline() {
	cfg, err := config.Load()
	if err != nil {
		return
	}
	canvas := "캔버스 없음"
	if cfg.CanvasID != "" {
		canvas = cfg.CanvasID + "번"
		if cfg.CanvasName != "" {
			canvas += " " + cfg.CanvasName
		}
	}
	who := cfg.UserName
	if who == "" {
		who = cfg.EmployeeNo
	}
	line := "[" + canvas + "] telescope · " + who
	end := cfg.ExpiresAt
	if cfg.KeepUntil > end {
		end = cfg.KeepUntil
	}
	if left := time.Until(time.Unix(end, 0)); end > 0 && left < 10*time.Minute {
		if left <= 0 {
			line += " · 로그인 만료됨 (stela login)"
		} else {
			line += fmt.Sprintf(" · 로그인 %d분 남음", int(left.Minutes())+1)
		}
	}
	fmt.Println(line)
}

func canvasName(list []map[string]any, id string) string {
	for _, m := range list {
		if fmt.Sprint(m["canvas_id"]) == id {
			return fmt.Sprint(m["name"])
		}
	}
	return ""
}

func runCanvas(args []string) error {
	cfg, err := config.Load()
	if err != nil {
		return err
	}
	if cfg.Server == "" {
		return api.ErrNotLoggedIn
	}
	list, err := canvasList(cfg)
	if err != nil {
		return err
	}
	if len(args) == 0 {
		if len(list) == 0 {
			fmt.Println("아직 캔버스가 없습니다. stela 에서 \"새 캔버스를 만들어 줘\"라고 하면 만들어 줍니다.")
			return nil
		}
		for _, m := range list {
			mark := " "
			if fmt.Sprint(m["canvas_id"]) == cfg.CanvasID {
				mark = "*"
			}
			fmt.Printf("%s %4v  %v  (%v, 카드 %v장, %v)\n", mark, m["canvas_id"], m["name"], m["quarter"], m["card_count"], m["my_role"])
		}
		if cfg.CanvasID == "" {
			fmt.Println("\n작업할 캔버스를 정하려면: stela canvas <번호>")
		}
		return nil
	}
	if args[0] == "none" {
		cfg.CanvasID, cfg.CanvasName = "", ""
		if err := cfg.Save(); err != nil {
			return err
		}
		fmt.Println("작업 중인 캔버스를 비웠습니다.")
		return nil
	}
	label := canvasLabel(list, args[0])
	if label == "" {
		return errors.New("그 번호의 캔버스를 찾지 못했습니다. stela canvas 로 목록을 확인해 주세요")
	}
	cfg.CanvasID = args[0]
	cfg.CanvasName = canvasName(list, args[0])
	if err := cfg.Save(); err != nil {
		return err
	}
	fmt.Printf("✓ 이제 %s 캔버스에서 작업합니다.\n", label)
	return nil
}

func runChat(o chatOpts) error {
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
	// 작업 중인 캔버스: --canvas 가 있으면 그 캔버스로 바꾼다. 지워졌거나 볼 수 없으면 비운다
	if o.canvas != "" {
		list, err := canvasList(cfg)
		if err != nil {
			return err
		}
		if canvasLabel(list, o.canvas) == "" {
			return errors.New("그 번호의 캔버스를 찾지 못했습니다. stela canvas 로 목록을 확인해 주세요")
		}
		cfg.CanvasID, cfg.CanvasName = o.canvas, canvasName(list, o.canvas)
		if err := cfg.Save(); err != nil {
			return err
		}
	}
	// current 는 설정을 다시 읽어 지금 캔버스를 돌려준다(에이전트가 대화 중에 바꿀 수 있다). 이름이 비면 한 번 채운다
	current := func() (string, string) {
		c, err := config.Load()
		if err != nil || c.CanvasID == "" {
			return "", ""
		}
		if c.CanvasName == "" {
			if list, err := canvasList(c); err == nil {
				if name := canvasName(list, c.CanvasID); name != "" {
					c.CanvasName = name
					_ = c.Save()
				} else {
					c.CanvasID = ""
					_ = c.Save()
					return "", ""
				}
			}
		}
		return c.CanvasID, c.CanvasName
	}
	current()
	once, err := modelName(o.model)
	if err != nil {
		return err
	}
	// model 은 설정을 다시 읽는다(대화 중에 /model 로 바꿀 수 있다). --model 이 있으면 그것이 이긴다
	model := func() string {
		if once != "" {
			return once
		}
		if c, err := config.Load(); err == nil {
			return c.Model
		}
		return ""
	}
	name := cfg.UserName
	if name == "" {
		name = cfg.EmployeeNo
	}
	tty := isTTY(os.Stdout)
	dialog := o.prompt == ""
	sess := &chat.Session{
		Version: version, User: name, Server: cfg.Server, Dir: cfg.InternalDir,
		Color: tty && os.Getenv("NO_COLOR") == "", In: os.Stdin, Out: os.Stdout,
		Canvas: current,
		Model:  model,
		Ask: func(ctx context.Context, prompt, resume string, on func(agent.Event)) (agent.Result, error) {
			label := ""
			if id, nm := current(); id != "" {
				label = fmt.Sprintf("%s번 「%s」", id, nm)
			}
			return agent.Stream(ctx, agent.Options{Self: self, InternalDir: cfg.InternalDir, Prompt: prompt,
				Canvas: label, Resume: resume, Dialog: dialog, Model: model()}, on)
		},
		Command: func(cmd string, args []string) (string, bool) {
			switch cmd {
			case "canvas":
				return capture(func() error { return runCanvas(args) }), true
			case "status":
				return capture(runStatus), true
			case "model":
				once = "" // 대화 중에 바꾸면 --model 보다 새 선택이 이긴다
				return capture(func() error { return runModel(args) }), true
			}
			return "", false
		},
		Explain: auth.Explain,
		View:    openView,
	}
	if !dialog {
		ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt)
		defer stop()
		return sess.Once(ctx, o.prompt, tty)
	}
	return sess.Run(tty)
}

// openView 는 지금 작업 중인 캔버스를 터미널 화면으로 연다. 설정을 다시 읽어, 대화 중에 바뀐 캔버스를 따른다.
func openView() (string, error) {
	cfg, err := config.Load()
	if err != nil {
		return "", err
	}
	if cfg.Server == "" {
		return "", api.ErrNotLoggedIn
	}
	if cfg.CanvasID == "" {
		return "", errors.New("작업 중인 캔버스가 없습니다. /canvas 로 목록을 보고 /canvas <번호> 로 정해 주세요")
	}
	c := api.New(cfg.Server, auth.TokenSource(cfg))
	c.Renew = auth.Renewer(cfg)
	id := cfg.CanvasID
	user := canvas.ForUser(c)
	lookup := telescope.Tools(c)
	src := view.Source{
		Canvas: func(ctx context.Context) (map[string]any, error) { return user.Read(ctx, id) },
		Tool: func(ctx context.Context, name string, args map[string]any) (map[string]any, error) {
			for _, t := range lookup {
				if t.Name != name {
					continue
				}
				raw, _ := json.Marshal(args)
				v, err := t.Run(ctx, raw)
				if err != nil {
					return nil, err
				}
				b, err := json.Marshal(v)
				if err != nil {
					return nil, err
				}
				var m map[string]any
				return m, json.Unmarshal(b, &m)
			}
			return nil, errors.New("없는 도구입니다: " + name)
		},
		AddTable: func(ctx context.Context, tableID string, rows, cols []int) error {
			return user.AddTable(ctx, id, tableID, rows, cols)
		},
		AddDoc:  func(ctx context.Context, docID string) error { return user.AddDoc(ctx, id, docID) },
		Remove:  func(ctx context.Context, cardID string) error { return user.Remove(ctx, id, cardID) },
		Explain: auth.Explain,
	}
	return view.Run(view.Options{Src: src, In: os.Stdin, Out: os.Stdout,
		Color: os.Getenv("NO_COLOR") == "",
		Open:  func() error { return exec.Command("open", cfg.Server+"/#/canvas/"+url.PathEscape(id)).Run() },
	})
}

// runView 는 캔버스 화면만 연다. 화면에서 카드를 골라 질문을 적으면 그 질문에 답하고 끝낸다.
func runView() error {
	if !isTTY(os.Stdout) {
		return errors.New("캔버스 화면은 터미널에서 직접 실행했을 때만 열 수 있습니다")
	}
	ask, err := openView()
	if err != nil || ask == "" {
		return err
	}
	fmt.Println("› " + ask)
	return runChat(chatOpts{prompt: ask})
}

// runClaude 는 Claude Code 의 화면을 그대로 띄운다(stela 의 도구가 연결된 채로). 문제를 살필 때 쓴다.
func runClaude() error {
	cfg, err := config.Load()
	if err != nil {
		return err
	}
	self, err := os.Executable()
	if err != nil {
		return err
	}
	label := ""
	if cfg.CanvasID != "" {
		label = fmt.Sprintf("%s번 「%s」", cfg.CanvasID, cfg.CanvasName)
	}
	cmd, cleanup, err := agent.Command(agent.Options{Self: self, InternalDir: cfg.InternalDir, Canvas: label})
	if err != nil {
		return err
	}
	defer cleanup()
	cmd.Stdin, cmd.Stdout, cmd.Stderr = os.Stdin, os.Stdout, os.Stderr
	signal.Ignore(os.Interrupt)
	err = cmd.Run()
	var ee *exec.ExitError
	if errors.As(err, &ee) {
		os.Exit(ee.ExitCode())
	}
	return err
}

func isTTY(f *os.File) bool {
	st, err := f.Stat()
	return err == nil && st.Mode()&os.ModeCharDevice != 0
}

// capture 는 표준 출력에 쓰는 함수를 돌리고 그 글을 돌려준다.
func capture(fn func() error) string {
	old := os.Stdout
	r, w, err := os.Pipe()
	if err != nil {
		return ""
	}
	os.Stdout = w
	ferr := fn()
	_ = w.Close()
	os.Stdout = old
	b, _ := io.ReadAll(r)
	text := strings.TrimRight(string(b), "\n")
	if ferr != nil {
		if text != "" {
			text += "\n"
		}
		text += auth.Explain(ferr)
	}
	return text
}
