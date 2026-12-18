// stella 는 telescope-cli 의 실행 파일이다.
// 공개 데이터는 telescope 에서 찾고, 사내 자료는 내 컴퓨터에서만 읽고, 결과를 telescope 페이지에 정리한다.
package main

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"slices"
	"sort"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"

	"runtime"
	"stella/internal/agent"
	"stella/internal/analyst"
	"stella/internal/api"
	"stella/internal/auth"
	"stella/internal/calc"
	"stella/internal/canvas"
	"stella/internal/chat"
	"stella/internal/config"
	"stella/internal/confirm"
	"stella/internal/credits"
	"stella/internal/keychain"
	"stella/internal/llm"
	"stella/internal/local"
	"stella/internal/mcp"
	"stella/internal/report"
	"stella/internal/telescope"
	"stella/internal/tool"
	"stella/internal/view"
	"stella/internal/web"
)

const version = "1.2.10"
const defaultServer = "https://p3-1.skala-ai.com"

func main() {
	api.UserAgent = "stella/" + version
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
	case "uninstall":
		err = runUninstall(args[1:])
	case "status":
		err = runStatus()
	case "mcp":
		err = runMCP()
	case "tools":
		err = runTools()
	case "view":
		err = runView()
	case "share":
		err = runShare(args[1:])
	case "page", "canvas": // canvas 는 예전 이름
		err = runPage(args[1:])
	case "model":
		err = runModel(args[1:])
	case "effort":
		err = runEffort(args[1:])
	case "api":
		err = runAPI(args[1:])
	case "statusline":
		runStatusline()
	case "hook": // Claude Code 가 질문마다 부른다(사용 안내에는 보이지 않는다)
		runHook(args[1:])
	case "claude":
		err = runClaude()
	case "about", "credits", "만든이":
		fmt.Print(credits.Text())
	case "version", "--version", "-v":
		fmt.Println("stella (telescope-cli) " + version)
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
	fmt.Print("stella " + version + " · telescope-cli\n" + `터미널에서 평소 말하듯 물으면 telescope의 공시와 재무 자료를 찾아 답하고,
telescope 페이지에 정리합니다.

시작하기
  stella login                  telescope 계정으로 로그인합니다 (한 번 하면 한동안 유지되고, 기한은 stella status 에 보입니다)
  stella                        대화를 시작합니다
  stella "질문"                 질문 하나에 답하고 끝냅니다

페이지
  stella page                   내 페이지 목록을 봅니다 (* 가 작업 중인 페이지)
  stella page 통신              이름의 일부나 번호로 작업할 페이지를 정합니다
  stella page none              작업 중인 페이지를 비웁니다
  stella page open              작업 중인 페이지를 브라우저에서 엽니다 (내 컴퓨터 페이지는 이 컴퓨터 안에서만 열림)
  stella page rename 통신 "새 이름"
                                페이지 이름을 바꿉니다 (빈칸이 든 이름은 따옴표로 감쌉니다)
  stella page quarter 통신 2026년 3분기
                                페이지의 기준 분기를 바꿉니다 (만든 사람만)
  stella page delete 통신       페이지를 지웁니다 (만든 사람만. 이름을 그대로 입력해 확인합니다.
                                telescope 페이지는 되돌릴 수 없고, 내 컴퓨터 페이지는 휴지통 폴더로 옮깁니다.
                                터미널이 아닌 곳에서는 끝에 --yes 를 붙여야 지웁니다)
  stella view                   작업 중인 페이지를 터미널 화면으로 엽니다
  stella "…보고서로 만들어 줘"  그림과 표가 든 보고서 파일을 만들어 브라우저에 띄웁니다
  stella --page 통신 "질문"     그 페이지로 바꿔서 질문합니다

함께 쓰기
  stella share                  이 페이지를 함께 쓰는 사람을 봅니다
  stella share add 홍길동       찾아서 편집 권한으로 초대합니다 (보기 권한은 끝에 view)
  stella share remove 홍길동    공유 명단에서 뺍니다

설정
  stella model                  지금 모델을 봅니다
  stella model sonnet           모델을 정합니다 (opus, sonnet, haiku. default 는 Claude Code 기본값)
  stella effort high            추론 강도를 정합니다 (Claude Code 는 low~max, API 는 서버가 받는 값. default 는 기본값)
  stella --model haiku "질문"   이번 한 번만 그 모델로 답합니다
  stella api                    에이전트를 OpenAI 호환 API 로 돌리는 설정을 봅니다
  stella api <주소> <모델>      그 주소와 모델로 돌립니다 (예: stella api https://host/v1 모델이름)
                                모델 이름은 서버의 목록과 맞춰 봅니다. 목록에 나오지 않는 별칭이나
                                배포 이름은 끝에 --force 를 붙입니다
  stella api key                API 키를 키체인에 넣습니다 (화면에 보이지 않습니다)
  stella api set 이름=값        요청에 더할 값을 정합니다 (예: temperature=1.0)
  stella api off                다시 Claude Code 로 돌립니다 (API 설정과 키는 남겨 둡니다)
  stella api key delete         API 키를 키체인에서 지웁니다
  stella api reset              API 주소, 모델, 더하는 값과 키를 모두 지우고 Claude Code 로 돌립니다
  stella status                 로그인과 연결 상태를 봅니다
  stella logout                 로그아웃합니다
  stella uninstall              이 컴퓨터에서 stella 를 지웁니다 (로그인 정보, 설정, 캐시, 프로그램.
                                보고서와 Claude Code 에 남은 대화 기록은 따로 묻습니다)
                                (대화 안에서도 /login, /folder 로 로그인과 폴더를 정할 수 있습니다)
  stella login --server <주소>  다른 telescope 서버에 로그인합니다
  stella tools                  에이전트가 쓸 수 있는 도구 목록을 봅니다
  stella about                  stella 를 만든 팀을 봅니다

대화 안에서는 / 를 치면 쓸 수 있는 명령이 뜹니다.

🏆 ` + credits.Award + ` · 만든 팀: ` + credits.Team + ` · 고객사 ` + credits.Customer + ` · 지원 ` + credits.Sponsor + `
`)
}

// tools 는 도구 묶음이다. agent 가 참이면 에이전트에게 주는 묶음이라, 작업 중인 페이지를 사용자만 바꾸게 막는다.
// 작업 중인 페이지는 부를 때마다 설정 파일에서 새로 읽는다(도구 서버가 떠 있는 동안 사용자가 /page, /new 로 바꿀 수 있다).
// confirmWrite 는 telescope 페이지에 글을 쓰기 전에 대화 화면에 묻는다. 대화 화면 밖의 실행이면 그냥 지나간다.
func confirmWrite(ctx context.Context, what, page string, texts []string) error {
	return confirm.Ask(ctx, confirm.Request{What: what, Page: page, Texts: texts})
}

func tools(cfg *config.Config, agent bool) []tool.Tool {
	c := api.New(cfg.Server, auth.TokenSource(cfg))
	c.Renew = auth.Renewer(cfg)
	current := func() (string, string) {
		if f, err := config.Load(); err == nil {
			return f.CanvasID, f.CanvasName
		}
		return cfg.CanvasID, cfg.CanvasName
	}
	set := func(id, name string) error {
		f, err := config.Load()
		if err != nil {
			return err
		}
		f.CanvasID, f.CanvasName = id, name
		if err := f.Save(); err != nil {
			return err
		}
		cfg.CanvasID, cfg.CanvasName = id, name
		return nil
	}
	var out []tool.Tool
	out = append(out, telescope.Tools(c)...)
	out = append(out, canvas.Tools(c, localPages(cfg), canvas.Pages{Current: current, Set: set, Agent: agent, Confirm: confirmWrite})...)
	out = append(out, analyst.Tools(c)...)
	out = append(out, calc.Tools(c, calc.Options{Internal: canvas.InternalLine(cfg.Internal())})...)
	out = append(out, local.Tools(cfg.Internal())...)
	out = append(out, report.Tools(c, report.Options{Dir: reportDir(cfg), Open: openFile, CalcInternal: canvas.InternalLine(cfg.Internal()), Page: func(ctx context.Context) (*report.Page, error) {
		id, _ := current()
		if id == "" {
			return nil, nil
		}
		return reportPage(ctx, c, localPages(cfg), id)
	}})...)
	return out
}

// reportPage 는 보고서 끝에 붙일 페이지의 이름과 카드를 읽는다.
func reportPage(ctx context.Context, c *api.Client, loc canvas.Local, id string) (*report.Page, error) {
	d, err := canvas.ForUser(c, loc).Read(ctx, id)
	if err != nil {
		return nil, err
	}
	p := &report.Page{Local: canvas.IsLocal(id)}
	if m, ok := d["canvas"].(map[string]any); ok {
		p.Name, _ = m["name"].(string)
	}
	cards, _ := d["cards"].([]any)
	for _, x := range cards {
		m, ok := x.(map[string]any)
		if !ok {
			continue
		}
		get := func(k string) string { v, _ := m[k].(string); return v }
		text := get("text")
		if text == "" {
			text = get("memo")
		}
		path := get("path")
		if path != "" {
			from, _ := m["from"].(float64)
			to, _ := m["to"].(float64)
			path += view.LineRange(int(from), int(to))
		}
		p.Cards = append(p.Cards, report.Source{Kind: get("kind"), TableID: get("table_id"), DocID: get("doc_id"), Panel: get("panel"), Text: text, Path: path})
	}
	return p, nil
}

// reportDir 은 보고서를 두는 폴더다. 정해 둔 폴더가 없으면 사용자 문서 폴더 아래에 둔다.
func reportDir(cfg *config.Config) string {
	if d := os.Getenv("STELLA_REPORT_DIR"); d != "" {
		return d
	}
	if cfg != nil && cfg.ReportDir != "" {
		return cfg.ReportDir
	}
	home, err := os.UserHomeDir()
	if err != nil {
		return ""
	}
	return filepath.Join(home, "Documents", "stella")
}

// loginServer 는 로그인할 telescope 주소다. 따로 정한 적이 없으면 기본 주소를 쓴다.
func loginServer(cfg *config.Config) string {
	server := cfg.Server
	if server == "" || !strings.Contains(server, ".") && !strings.Contains(server, "localhost") {
		server = defaultServer
	}
	return server
}

// cleanDir 는 사용자가 적거나 고른 폴더를 확인한다. ~ 는 홈 폴더로 풀고, 없는 폴더는 받지 않는다.
func cleanDir(dir string) (string, error) {
	dir = strings.TrimSpace(dir)
	if dir == "~" || strings.HasPrefix(dir, "~/") {
		home, err := os.UserHomeDir()
		if err != nil {
			return "", errors.New("홈 폴더를 찾지 못했습니다")
		}
		dir = filepath.Join(home, strings.TrimPrefix(dir[1:], "/"))
	}
	abs, err := filepath.Abs(dir)
	if err != nil {
		return "", errors.New("그 폴더를 찾지 못했습니다")
	}
	st, err := os.Stat(abs)
	if err != nil || !st.IsDir() {
		return "", errors.New("그 폴더를 찾지 못했습니다: " + dir)
	}
	return abs, nil
}

// setFolder 는 사내 자료 폴더(internal)나 보고서 저장 폴더(report)를 정한다. dir 이 none 이면 지운다.
func setFolder(kind, dir string) (string, error) {
	cfg, err := config.Load()
	if err != nil {
		return "", err
	}
	clear := strings.EqualFold(strings.TrimSpace(dir), "none") || strings.TrimSpace(dir) == "없음"
	if !clear {
		if dir, err = cleanDir(dir); err != nil {
			return "", err
		}
	}
	var text string
	switch kind {
	case "internal":
		if clear {
			cfg.InternalDir, text = "", "사내 자료 폴더를 지웠습니다. 이제 컴퓨터의 파일은 읽지 않습니다."
		} else {
			cfg.InternalDir = dir
			text = "✓ 사내 자료 폴더를 정했습니다: " + dir + "\n  이 폴더의 파일만 읽습니다. 파일 내용은 telescope 서버로 보내지 않습니다.\n  다만 에이전트가 읽은 내용은 답을 만들기 위해 에이전트 모델(Claude)로 전달됩니다."
		}
	case "report":
		if clear {
			cfg.ReportDir = ""
			text = "보고서 저장 폴더를 기본값으로 되돌렸습니다: " + reportDir(cfg)
		} else {
			cfg.ReportDir, text = dir, "✓ 보고서를 이 폴더에 저장합니다: "+dir
		}
	default:
		return "", errors.New("정할 수 없는 폴더입니다")
	}
	if err := cfg.Save(); err != nil {
		return "", err
	}
	return text, nil
}

// quarterNow 는 오늘이 속한 분기를 telescope 가 받는 모양으로 적는다.
func quarterNow() string {
	now := time.Now()
	return fmt.Sprintf("%d년 %d분기", now.Year(), (int(now.Month())-1)/3+1)
}

// openFile 은 파일을 기본 프로그램(보고서는 브라우저)으로 띄운다.
func openFile(path string) error {
	if os.Getenv("STELLA_NO_OPEN") != "" {
		return errors.New("띄우지 않음")
	}
	switch runtime.GOOS {
	case "darwin":
		return exec.Command("open", path).Start()
	case "windows":
		return exec.Command("rundll32", "url.dll,FileProtocolHandler", path).Start()
	}
	return exec.Command("xdg-open", path).Start()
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
	// 주소는 묻지 않는다. 다른 서버에 붙을 때만 stella login --server <주소> 로 준다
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
			fmt.Println("! 그 폴더를 찾지 못했습니다. 사내 자료 없이 시작합니다. 나중에 stella login 으로 다시 정할 수 있습니다.")
			dir = ""
		} else {
			fmt.Println("✓ 이 폴더의 파일만 읽습니다. 파일 내용은 telescope 서버로 보내지 않습니다.\n  다만 에이전트가 읽은 내용은 답을 만들기 위해 에이전트 모델(Claude)로 전달됩니다.")
		}
	}
	cfg.InternalDir = dir
	if err := cfg.Save(); err != nil {
		return err
	}
	fmt.Println("\n이제 stella 를 입력하면 대화를 시작합니다.")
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
		fmt.Println("아직 로그인하지 않았습니다. stella login 을 실행해 주세요.")
		return nil
	}
	fmt.Printf("telescope   %s\n", cfg.Server)
	if _, err := auth.TokenSource(cfg)(); err != nil {
		fmt.Printf("로그인      %s\n", auth.Explain(err))
	} else {
		fmt.Printf("로그인      %s%s\n", cfg.EmployeeNo, keepText(cfg))
	}
	if cfg.InternalGone() {
		fmt.Printf("사내 자료   %s (폴더를 찾지 못해 읽지 않습니다. 대화에서 /folder 로 다시 정해 주세요)\n", cfg.InternalDir)
	} else if cfg.InternalDir != "" {
		fmt.Printf("사내 자료   %s\n", cfg.InternalDir)
	} else {
		fmt.Println("사내 자료   정하지 않음")
	}
	fmt.Printf("보고서 폴더 %s\n", reportDir(cfg))
	switch {
	case cfg.UseAPI():
		fmt.Printf("에이전트    OpenAI 호환 API · %s · %s\n", cfg.APIModel, apiHost(cfg.APIBase))
		if _, err := keychain.Get(apiKeyName); err != nil {
			fmt.Println("            API 키가 없습니다. stella api key 로 넣어 주세요.")
		}
		fmt.Println("            조회한 내용과 사내 자료에서 읽은 내용이 이 서버로 전송됩니다.")
		if e, _ := cfg.APIExtra["reasoning_effort"].(string); e != "" {
			fmt.Println("추론 강도   " + e)
		}
	case !agent.Available():
		fmt.Println("에이전트    Claude Code 를 찾지 못했습니다. 설치한 뒤 다시 실행해 주세요.")
	default:
		if ok := agent.LoggedIn(); ok != nil && !*ok {
			fmt.Println("에이전트    Claude Code 에 로그인되어 있지 않습니다. claude auth login 을 실행해 주세요.")
		} else {
			fmt.Println("에이전트    Claude Code")
		}
		if cfg.Effort != "" {
			fmt.Println("추론 강도   " + cfg.Effort)
		}
	}
	return nil
}

// useAPI 는 에이전트를 그 주소와 모델의 OpenAI 호환 API 로 돌리도록 정하고, 알릴 글을 돌려준다.
// key 는 모델 목록을 받을 때 쓸 키다. 비면 키 없이 받는다. 사용자가 이 서버에 쓰겠다고 한 키만 넘긴다
// (앞서 쓰던 서버의 키를 새 주소로 먼저 보내지 않게).
// force 면 서버 목록과 맞춰 보지 않고 넣은 이름 그대로 정한다(목록에 나오지 않는 별칭이나 배포 이름).
// 목록에 맞는 이름이 없으면 *chat.UnknownModel 을 돌려주고 설정은 바꾸지 않는다.
func useAPI(base, model, key string, force bool) (string, error) {
	cfg, err := config.Load()
	if err != nil {
		return "", err
	}
	base, model = strings.TrimRight(strings.TrimSpace(base), "/"), strings.TrimSpace(model)
	u, err := llm.CheckBase(base)
	if err != nil {
		return "", err
	}
	if model == "" {
		return "", errors.New("모델 이름을 넣어 주세요")
	}
	note := keptNote
	if !force {
		var got string
		got, note, err = checkModel(base, model, key)
		var unknown *chat.UnknownModel
		if errors.As(err, &unknown) {
			unknown.Keep = func() (string, error) { return useAPI(base, model, key, true) }
		}
		if err != nil {
			return "", err
		}
		model = got
	}
	cfg.Backend, cfg.APIBase, cfg.APIModel = "api", base, model
	if err := cfg.Save(); err != nil {
		return "", err
	}
	text := fmt.Sprintf("✓ 이제 %s 의 %s 모델로 답합니다.\n  조회한 내용과 사내 자료에서 읽은 내용이 이 서버로 전송됩니다.", u.Host, model)
	if note != "" {
		text += "\n" + note
	}
	if llm.PlainHTTP(u) {
		text += "\n! http 주소라 질문과 자료, API 키가 암호화되지 않고 전송됩니다. 사내망이 아니면 https 를 써 주세요."
	}
	return text, nil
}

// keptNote 는 서버 목록과 맞춰 보지 않고 넣은 이름 그대로 정했을 때 붙이는 말이다.
const keptNote = "· 서버 목록과 맞춰 보지 않고 넣은 이름 그대로 정했습니다. 이름이 틀렸으면 질문할 때 알려 드립니다."

// apiKey 는 키체인에 넣어 둔 API 키다. 없으면 빈 글이다(시험에서 바꿔 끼운다).
var apiKey = func() string {
	key, _ := keychain.Get(apiKeyName)
	return key
}

// listCache 는 마지막으로 받은 모델 목록이다. 이 실행의 메모리에만 둔다.
// /model 목록에서 고른 이름을 다시 맞춰 볼 때나, 비슷한 이름을 고른 뒤 다시 정할 때 서버를 또 기다리지 않게 한다.
var listCache struct {
	sync.Mutex
	base, key string
	at        time.Time
	ids       []string
}

// modelList 는 모델 서버의 모델 목록이다. 같은 주소와 키로 2분 안에 받은 목록이 있으면 그것을 쓴다.
func modelList(base, key string) ([]string, error) {
	listCache.Lock()
	if listCache.ids != nil && listCache.base == base && listCache.key == key && time.Since(listCache.at) < 2*time.Minute {
		ids := listCache.ids
		listCache.Unlock()
		return ids, nil
	}
	listCache.Unlock()
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
	defer cancel()
	ids, err := llm.Models(ctx, base, key)
	if err == nil {
		listCache.Lock()
		listCache.base, listCache.key, listCache.at, listCache.ids = base, key, time.Now(), ids
		listCache.Unlock()
	}
	return ids, err
}

// forgetModelList 는 받아 둔 목록을 버린다. 키나 주소를 지웠을 때 지난 키로 받은 목록이 남지 않게 한다.
func forgetModelList() {
	listCache.Lock()
	listCache.base, listCache.key, listCache.ids = "", "", nil
	listCache.Unlock()
}

// checkModel 은 모델 이름을 서버의 모델 목록과 맞춘다. 쓸 이름과, 알릴 말(이름을 고쳤거나 확인하지 못했을 때)을 돌려준다.
// 알릴 말은 줄 머리가 "! "(주의), "· "(참고), "  "(앞 줄에 덧붙임) 가운데 하나다.
// 목록에 맞는 이름이 없으면 *chat.UnknownModel 오류를 돌려주고, 부르는 쪽은 설정을 바꾸지 않는다.
// 목록을 받지 못하면(키가 없거나 맞지 않음, 목록을 주지 않는 서버, 연결 안 됨) 넣은 이름을 그대로 쓰고 그렇게 알린다.
func checkModel(base, model, key string) (string, string, error) {
	ids, err := modelList(base, key)
	switch {
	case errors.Is(err, llm.ErrKey) && key == "" && apiKey() != "":
		// 키체인에 키가 있어도 주소가 바뀌었으면 보내지 않는다(앞서 쓰던 서버의 키를 새 서버에 먼저 내보내지 않게)
		return model, "! 키체인의 API 키는 앞서 쓰던 서버의 것이라 이 서버로 보내지 않아, 모델 이름이 맞는지는 확인하지 못했습니다. 이 서버의 키를 stella api key 로 넣으면 그때 확인합니다.", nil
	case errors.Is(err, llm.ErrKey) && key == "":
		return model, "! 이 서버의 API 키를 아직 넣지 않아 모델 이름이 맞는지는 확인하지 못했습니다. 키를 넣으면 그때 확인합니다.", nil
	case errors.Is(err, llm.ErrKey):
		return model, "! 모델 서버가 API 키를 받지 않아 모델 이름이 맞는지는 확인하지 못했습니다. 이 서버의 키인지 확인해 주세요.", nil
	case errors.Is(err, llm.ErrNoList):
		return model, "· 이 서버는 모델 목록을 주지 않아 이름이 맞는지는 확인하지 못했습니다.", nil
	case err != nil:
		return model, "! " + err.Error() + ". 모델 이름이 맞는지도 확인하지 못했습니다.", nil
	}
	got, near := llm.Match(ids, model)
	switch {
	case got == model:
		return got, "", nil
	case got != "":
		return got, fmt.Sprintf("  서버에 적힌 이름 %s 로 맞췄습니다(넣은 이름: %s).", got, model), nil
	}
	ids = append([]string{}, ids...)
	sort.Strings(ids)
	return "", "", &chat.UnknownModel{Name: model, Host: apiHost(base), Similar: chatModels(near), Known: chatModels(ids)}
}

// recheckModel 은 API 키를 새로 넣은 뒤, 정해 둔 모델 이름을 그 키로 서버 목록과 다시 맞춰 보고 알릴 글을 돌려준다.
// 대소문자나 이음 기호만 다른 이름이면 서버에 적힌 이름으로 고쳐 저장한다. 목록에 없으면 바꾸지 않고 알리기만 한다.
func recheckModel(cfg *config.Config, key string) string {
	got, note, err := checkModel(cfg.APIBase, cfg.APIModel, key)
	var unknown *chat.UnknownModel
	switch {
	case errors.As(err, &unknown):
		text := fmt.Sprintf("! %s 에는 정해 둔 %s 모델이 없습니다.", unknown.Host, cfg.APIModel)
		if n := unknown.Names(); n != "" {
			text += " " + n
		}
		return text + "\n  stella api <주소> <모델> 로 다시 정해 주세요(목록에 없는 별칭이면 끝에 --force)."
	case err != nil:
		return "! " + err.Error()
	case got != cfg.APIModel:
		before := cfg.APIModel
		cfg.APIModel = got
		if err := cfg.Save(); err != nil {
			return "! " + err.Error()
		}
		return fmt.Sprintf("✓ 모델 이름을 서버에 적힌 이름 %s 로 맞췄습니다(전에 넣은 이름: %s).", got, before)
	case note != "":
		return note
	}
	return fmt.Sprintf("✓ 모델 이름 %s 도 서버 목록에서 확인했습니다.", got)
}

// chatModels 는 이름만 봐도 대화에 쓰지 않는 모델(임베딩, 음성, 그림 등)을 뺀 목록이다.
func chatModels(ids []string) []string {
	var out []string
	for _, id := range ids {
		if !notChatModel(id) {
			out = append(out, id)
		}
	}
	return out
}

// useClaude 는 에이전트를 Claude Code 로 돌리도록 정한다. API 설정과 키는 남겨 둔다.
func useClaude() (string, error) {
	cfg, err := config.Load()
	if err != nil {
		return "", err
	}
	cfg.Backend = "claude"
	if err := cfg.Save(); err != nil {
		return "", err
	}
	text := "✓ 이제 Claude Code 로 답합니다."
	if !agent.Available() {
		text += "\n  ! Claude Code 가 설치되어 있지 않습니다. 설치하거나 /api 에서 OpenAI 호환 API 를 골라 주세요."
	}
	return text, nil
}

// notChatModel 은 이름만 봐도 대화에 쓰지 않는 모델인지다. 목록을 줄이는 데만 쓰고, 이름을 직접 넣으면 무엇이든 쓸 수 있다.
func notChatModel(id string) bool {
	l := strings.ToLower(id)
	for _, w := range []string{"embed", "tts", "whisper", "transcribe", "audio", "realtime", "image", "dall-e", "sora", "moderation", "rerank"} {
		if strings.Contains(l, w) {
			return true
		}
	}
	return false
}

// apiKeyName 은 키체인에서 API 키를 찾는 이름이다.
const apiKeyName = "api-key"

// deleteAPIKey 는 키체인의 API 키를 지운다.
func deleteAPIKey() (string, error) {
	if _, err := keychain.Get(apiKeyName); err != nil {
		return "지울 API 키가 없습니다.", nil
	}
	if err := keychain.Delete(apiKeyName); err != nil {
		return "", err
	}
	forgetModelList()
	return "✓ API 키를 키체인에서 지웠습니다.", nil
}

// resetAPI 는 API 설정(주소, 모델, 더하는 값)과 키를 모두 지우고 Claude Code 로 돌린다.
func resetAPI() (string, error) {
	cfg, err := config.Load()
	if err != nil {
		return "", err
	}
	cfg.APIBase, cfg.APIModel, cfg.APIExtra = "", "", nil
	if cfg.Backend == "api" {
		cfg.Backend = "claude"
	}
	if err := cfg.Save(); err != nil {
		return "", err
	}
	if _, err := keychain.Get(apiKeyName); err == nil {
		if err := keychain.Delete(apiKeyName); err != nil {
			return "", err
		}
	}
	forgetModelList()
	text := "✓ API 주소, 모델, 더하는 값과 키를 모두 지웠습니다. 이제 Claude Code 로 답합니다."
	if !agent.Available() {
		text += "\n  ! Claude Code 가 설치되어 있지 않습니다. 설치하거나 /api 에서 OpenAI 호환 API 를 다시 정해 주세요."
	}
	return text, nil
}

// apiHost 는 주소에서 서버 이름만 돌려준다(화면에 보일 때 쓴다).
func apiHost(base string) string {
	u, err := url.Parse(strings.TrimSpace(base))
	if err != nil || u.Host == "" {
		return base
	}
	return u.Host
}

// runAPI 는 에이전트를 OpenAI 호환 API 로 돌리는 설정을 보거나 바꾼다.
func runAPI(args []string) error {
	cfg, err := config.Load()
	if err != nil {
		return err
	}
	show := func() {
		if !cfg.UseAPI() {
			fmt.Println("에이전트: Claude Code")
			if cfg.APIBase != "" {
				fmt.Printf("저장된 API 설정: %s · %s (stella api on 으로 다시 켭니다)\n", cfg.APIBase, cfg.APIModel)
			}
		} else {
			fmt.Printf("에이전트: OpenAI 호환 API\n주소: %s\n모델: %s\n", cfg.APIBase, cfg.APIModel)
		}
		if len(cfg.APIExtra) > 0 {
			b, _ := json.Marshal(cfg.APIExtra)
			fmt.Println("더하는 값: " + string(b))
		}
		if _, err := keychain.Get(apiKeyName); err != nil {
			fmt.Println("API 키: 없음 (stella api key 로 넣습니다)")
		} else {
			fmt.Println("API 키: 키체인에 있음")
		}
	}
	if len(args) == 0 {
		show()
		fmt.Println("\n정하려면: stella api <주소> <모델> · 키: stella api key · 끄려면: stella api off · 모두 지우려면: stella api reset")
		return nil
	}
	switch args[0] {
	case "off", "claude":
		text, err := useClaude()
		if err != nil {
			return err
		}
		fmt.Println(text + " API 설정과 키는 남겨 두었습니다.")
		return nil
	case "on":
		if cfg.APIBase == "" || cfg.APIModel == "" {
			return errors.New("먼저 주소와 모델을 정해 주세요: stella api <주소> <모델>")
		}
		cfg.Backend = "api"
		if err := cfg.Save(); err != nil {
			return err
		}
		fmt.Printf("✓ 이제 %s 의 %s 모델로 답합니다.\n", apiHost(cfg.APIBase), cfg.APIModel)
		return nil
	case "reset", "초기화":
		text, err := resetAPI()
		if err != nil {
			return err
		}
		fmt.Println(text)
		return nil
	case "key":
		if len(args) > 1 && (args[1] == "delete" || args[1] == "지우기") {
			text, err := deleteAPIKey()
			if err != nil {
				return err
			}
			fmt.Println(text)
			return nil
		}
		key := ""
		if isTTY(os.Stdin) {
			key = askSecret(bufio.NewReader(os.Stdin), "API 키")
		} else { // 다른 명령의 출력을 이어 받을 때(키를 화면에 띄우지 않고 넣을 때)
			b, _ := io.ReadAll(io.LimitReader(os.Stdin, 8192))
			key = string(b)
		}
		key = strings.TrimSpace(key)
		if key == "" {
			return errors.New("API 키를 입력해 주세요")
		}
		if err := keychain.Set(apiKeyName, key); err != nil {
			return err
		}
		fmt.Println("✓ API 키를 키체인에 넣었습니다. 설정 파일에는 적지 않습니다.")
		if cfg.APIBase != "" && cfg.APIModel != "" {
			fmt.Println(recheckModel(cfg, key))
		}
		return nil
	case "set":
		if len(args) < 2 {
			return errors.New("이름=값 모양으로 넣어 주세요. 예: stella api set temperature=1.0 (지우려면 값을 비웁니다)")
		}
		for _, kv := range args[1:] {
			k, v, ok := strings.Cut(kv, "=")
			k = strings.TrimSpace(k)
			if !ok || k == "" {
				return errors.New("이름=값 모양으로 넣어 주세요: " + kv)
			}
			if k == "model" || k == "messages" || k == "tools" {
				return errors.New(k + " 는 여기서 정하지 않습니다")
			}
			if strings.TrimSpace(v) == "" {
				delete(cfg.APIExtra, k)
				continue
			}
			var val any
			if json.Unmarshal([]byte(v), &val) != nil {
				val = v // 숫자나 참·거짓이 아니면 글로 넣는다
			}
			if cfg.APIExtra == nil {
				cfg.APIExtra = map[string]any{}
			}
			cfg.APIExtra[k] = val
		}
		if err := cfg.Save(); err != nil {
			return err
		}
		show()
		return nil
	}
	force := false
	var rest []string
	for _, a := range args {
		if a == "--force" {
			force = true
		} else {
			rest = append(rest, a)
		}
	}
	if len(rest) < 2 {
		return errors.New("주소와 모델을 함께 넣어 주세요: stella api <주소> <모델>")
	}
	// 모델 목록은 앞서 같은 주소에 쓰던 키로만 받는다. 주소가 바뀌었으면 키 없이 받는다(그 키는 다른 서버의 것일 수 있다).
	same := strings.TrimRight(strings.TrimSpace(rest[0]), "/") == strings.TrimRight(cfg.APIBase, "/")
	key := ""
	if same {
		key = apiKey()
	}
	text, err := useAPI(rest[0], rest[1], key, force)
	var unknown *chat.UnknownModel
	if errors.As(err, &unknown) {
		return fmt.Errorf("%s\n  서버 목록에 나오지 않는 이름(별칭, 배포 이름)을 그래도 쓰려면 끝에 --force 를 붙입니다", err)
	}
	if err != nil {
		return err
	}
	fmt.Println(text)
	switch {
	case apiKey() == "":
		fmt.Println("  API 키가 아직 없습니다. stella api key 로 넣어 주세요.")
	case !same && cfg.APIBase != "" && !strings.Contains(text, "앞서 쓰던 서버"):
		fmt.Println("  키체인의 API 키는 앞서 쓰던 서버의 것일 수 있습니다. 이 서버의 키가 따로 있으면 stella api key 로 넣어 주세요.")
	}
	return nil
}

func runTools() error {
	cfg, err := config.Load()
	if err != nil {
		return err
	}
	for _, t := range tools(cfg, true) {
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
	return mcp.Serve(ctx, os.Stdin, os.Stdout, "stella", version, tools(cfg, true))
}

// modelName 은 입력한 모델 이름을 다듬는다. default 와 빈 글은 Claude Code 기본값이다.
func modelName(s string) (string, error) {
	s = strings.TrimSpace(s)
	if s == "" || s == "default" || s == "기본" {
		return "", nil
	}
	for _, r := range s {
		if !(r >= 'a' && r <= 'z' || r >= 'A' && r <= 'Z' || r >= '0' && r <= '9' || r == '-' || r == '.' || r == '[' || r == ']' || r == '/' || r == ':' || r == '_') {
			return "", errors.New("모델 이름은 opus, sonnet, haiku 또는 모델 번호(예: claude-sonnet-5-5)로, API 로 돌릴 때는 서버에 적힌 이름(예: gpt-6.2-sol)으로 적어 주세요")
		}
	}
	return s, nil
}

func runModel(args []string) error {
	cfg, err := config.Load()
	if err != nil {
		return err
	}
	if cfg.UseAPI() {
		fmt.Printf("모델: %s (OpenAI 호환 API · %s)\n", cfg.APIModel, apiHost(cfg.APIBase))
		fmt.Println("모델이나 답하는 방식을 바꾸려면 대화 안에서 /api 를 씁니다(대화 밖에서는 stella api).")
		return nil
	}
	if len(args) == 0 {
		if cfg.Model == "" {
			fmt.Println("모델: Claude Code 기본값")
		} else {
			fmt.Println("모델: " + cfg.Model)
		}
		fmt.Println("바꾸려면: stella model opus | sonnet | haiku | default")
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

// claudeEfforts 는 Claude Code 가 받는 추론 강도다(claude --effort).
var claudeEfforts = []string{"low", "medium", "high", "xhigh", "max"}

// effortLevels 는 지금 답하는 쪽에서 고를 만한 추론 강도와 지금 값, 그리고 어디에 적용되는지를 돌려준다.
// API 는 서버마다 받는 값이 달라, 알려진 서버(EXAONE)만 그 값을 쓰고 나머지는 OpenAI 의 값을 보인다.
// 목록은 고르기 쉽게 보이는 것일 뿐이고, API 면 목록에 없는 값도 그대로 넣을 수 있다.
func effortLevels(cfg *config.Config) (levels []string, current, where string) {
	if !cfg.UseAPI() {
		return claudeEfforts, cfg.Effort, "Claude Code"
	}
	current, _ = cfg.APIExtra["reasoning_effort"].(string)
	where = apiHost(cfg.APIBase) + " · " + cfg.APIModel
	if strings.Contains(strings.ToLower(cfg.APIBase), "exaone") {
		return []string{"low", "high", "max"}, current, where
	}
	return []string{"low", "medium", "high"}, current, where
}

// setEffort 는 추론 강도를 정한다. 비우거나 default·기본이면 서버(또는 Claude Code)의 기본값으로 돌린다.
// Claude Code 면 claude --effort 로, API 면 요청의 reasoning_effort 로 넘긴다.
func setEffort(level string) (string, error) {
	cfg, err := config.Load()
	if err != nil {
		return "", err
	}
	level = strings.ToLower(strings.TrimSpace(level))
	reset := level == "" || level == "default" || level == "기본"
	levels, _, where := effortLevels(cfg)
	if cfg.UseAPI() {
		if reset {
			delete(cfg.APIExtra, "reasoning_effort")
		} else {
			if strings.ContainsAny(level, " \t\"'") {
				return "", errors.New("추론 강도는 한 낱말로 적어 주세요. 예: " + strings.Join(levels, ", "))
			}
			if cfg.APIExtra == nil {
				cfg.APIExtra = map[string]any{}
			}
			cfg.APIExtra["reasoning_effort"] = level
		}
	} else {
		if !reset && !slices.Contains(claudeEfforts, level) {
			return "", errors.New("Claude Code 의 추론 강도는 " + strings.Join(claudeEfforts, ", ") + " 가운데 하나입니다")
		}
		if reset {
			level = ""
		}
		cfg.Effort = level
	}
	if err := cfg.Save(); err != nil {
		return "", err
	}
	if reset {
		return fmt.Sprintf("✓ 추론 강도를 기본값으로 돌렸습니다 (%s).", where), nil
	}
	text := fmt.Sprintf("✓ 추론 강도를 %s 로 정했습니다 (%s).", level, where)
	if cfg.UseAPI() && !slices.Contains(levels, level) {
		text += "\n  ! 이 서버가 받는 값인지 확인하지 못했습니다. 서버가 거절하면 /effort 로 다른 값을 골라 주세요."
	}
	return text, nil
}

// runEffort 는 대화 밖에서 추론 강도를 보거나 바꾼다.
func runEffort(args []string) error {
	if len(args) == 0 {
		cfg, err := config.Load()
		if err != nil {
			return err
		}
		levels, cur, where := effortLevels(cfg)
		if cur == "" {
			cur = "기본값"
		}
		fmt.Printf("추론 강도: %s (%s)\n바꾸려면: stella effort %s | default\n", cur, where, strings.Join(levels, " | "))
		return nil
	}
	text, err := setEffort(args[0])
	if err != nil {
		return err
	}
	fmt.Println(text)
	return nil
}

// chatOpts 는 대화에 넘기는 인자다.
type chatOpts struct {
	prompt string
	canvas string // --page 로 준 번호. 비면 설정의 페이지
	model  string // --model 로 준 모델. 이번 실행에만 쓴다
}

func chatArgs(args []string) chatOpts {
	var o chatOpts
	var rest []string
	for i := 0; i < len(args); i++ {
		if (args[i] == "--page" || args[i] == "--canvas") && i+1 < len(args) {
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

// callTool 은 도구 하나를 이름으로 불러 결과를 map 으로 받는다. 사용자가 한 일(/new, 페이지 목록)에 쓴다.
func callTool(cfg *config.Config, name string, args map[string]any) (map[string]any, error) {
	for _, t := range tools(cfg, false) {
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

// localList 는 내 컴퓨터 페이지만 담은 목록이다(서버 목록을 받지 못했을 때 내 컴퓨터 페이지를 고르는 데 쓴다).
func localList(cfg *config.Config) ([]map[string]any, error) {
	out, err := callTool(cfg, "list_canvases", map[string]any{"filter": "mine"})
	if err != nil {
		return nil, err
	}
	var list []map[string]any
	arr, _ := out["canvases"].([]any)
	for _, x := range arr {
		if m, ok := x.(map[string]any); ok && canvas.IsLocal(fmt.Sprint(m["canvas_id"])) {
			list = append(list, m)
		}
	}
	return list, nil
}

func canvasList(cfg *config.Config) ([]map[string]any, error) {
	out, err := callTool(cfg, "list_canvases", map[string]any{})
	if err != nil {
		return nil, err
	}
	if e, _ := out["server_error"].(string); e != "" {
		// 서버 목록 없이 고르거나 지우면 작업 중인 telescope 페이지를 잃을 수 있다.
		return nil, errors.New(e)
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
			return pageTag(id, fmt.Sprint(m["name"]))
		}
	}
	return ""
}

// localPages 는 내 컴퓨터 페이지를 둘 곳이다. 설정 파일 옆의 pages 폴더라 사내 자료 폴더(에이전트가 읽는 곳) 밖에 있다.
func localPages(cfg *config.Config) canvas.Local {
	return canvas.Local{Dir: filepath.Join(filepath.Dir(config.Path()), "pages"), InternalDir: cfg.InternalDir, User: cfg.UserName}
}

// pageTag 는 에이전트와 사용자에게 알리는 페이지 이름이다.
func pageTag(id, name string) string {
	if canvas.IsLocal(id) {
		return fmt.Sprintf("내 컴퓨터 페이지 %s 「%s」", id, name)
	}
	return fmt.Sprintf("%s번 「%s」", id, name)
}

// runStatusline 은 대화 화면 아래 한 줄을 낸다: [페이지] telescope · 사용자. 서버를 부르지 않고 저장해 둔 값만 쓴다.
func runStatusline() {
	cfg, err := config.Load()
	if err != nil {
		return
	}
	canvas := "페이지 없음"
	if cfg.CanvasID != "" {
		canvas = cfg.CanvasID + "번"
		if cfg.CanvasName != "" {
			canvas += " " + cfg.CanvasName
		}
		if isLocalID(cfg.CanvasID) {
			canvas = cfg.CanvasName + " " + localMark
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
			line += " · 로그인 만료됨 (stella login)"
		} else {
			line += fmt.Sprintf(" · 로그인 %d분 남음", int(left.Minutes())+1)
		}
	}
	fmt.Println(line)
}

// runHook 은 Claude Code 의 훅으로 불린다. "prompt"(질문을 보낼 때)면 작업 중인 페이지를 알리는 글을 낸다.
// 서버를 부르지 않고 설정에 저장한 값만 쓴다. 무엇이 잘못돼도 질문을 막지 않게 늘 올바른 JSON 을 내고 0 으로 끝낸다.
func runHook(args []string) {
	defer func() {
		if recover() != nil {
			fmt.Println("{}")
		}
	}()
	if len(args) == 0 || args[0] != "prompt" {
		fmt.Println("{}")
		return
	}
	cfg, err := config.Load()
	fmt.Println(string(promptHook(cfg, err)))
}

// promptHook 은 질문마다 붙는 알림(UserPromptSubmit 의 additionalContext)이다. 설정을 읽지 못했으면 알림 없이 낸다.
func promptHook(cfg *config.Config, err error) []byte {
	if err != nil || cfg == nil {
		return []byte("{}")
	}
	fact := "작업 중인 페이지가 없습니다"
	if cfg.CanvasID != "" {
		fact = "작업 중인 페이지: " + canvas.Label(cfg.CanvasID, cfg.CanvasName)
	}
	b, err := json.Marshal(map[string]any{"hookSpecificOutput": map[string]any{
		"hookEventName": "UserPromptSubmit", "additionalContext": fact}})
	if err != nil {
		return []byte("{}")
	}
	return b
}

func canvasName(list []map[string]any, id string) string {
	for _, m := range list {
		if fmt.Sprint(m["canvas_id"]) == id {
			return fmt.Sprint(m["name"])
		}
	}
	return ""
}

// roleName 은 페이지에서의 내 권한을 사람이 읽는 말로 바꾼다.
func roleName(role string) string {
	switch role {
	case "owner":
		return "내가 만든 페이지"
	case "edit":
		return "편집"
	case "view":
		return "보기"
	}
	return role
}

// findPage 는 번호나 이름의 일부로 페이지를 찾는다. 번호가 꼭 맞으면 그 페이지이고, 아니면 이름에 그 글이 든 페이지들이다.
func findPage(list []map[string]any, text string) []map[string]any {
	text = strings.TrimSpace(text)
	var found []map[string]any
	for _, m := range list {
		if fmt.Sprint(m["canvas_id"]) == text {
			return []map[string]any{m}
		}
		if text != "" && strings.Contains(strings.ToLower(fmt.Sprint(m["name"])), strings.ToLower(text)) {
			found = append(found, m)
		}
	}
	return found
}

// pickPage 는 번호나 이름으로 페이지 하나를 정한다. 없거나 여럿이면 무엇을 해야 할지 알려 주는 오류를 돌려준다.
func pickPage(list []map[string]any, text string) (map[string]any, error) {
	found := findPage(list, text)
	switch len(found) {
	case 0:
		return nil, fmt.Errorf("\"%s\"에 맞는 페이지를 찾지 못했습니다. stella page 로 목록을 확인해 주세요", text)
	case 1:
		return found[0], nil
	}
	var names []string
	for _, m := range found {
		names = append(names, fmt.Sprintf("  %v  %v", m["canvas_id"], m["name"]))
	}
	return nil, fmt.Errorf("\"%s\"에 맞는 페이지가 %d개입니다. 이름을 더 자세히 넣거나 번호를 넣어 주세요.\n%s", text, len(found), strings.Join(names, "\n"))
}

// runPage 는 내 페이지 목록을 보여 주거나, 번호나 이름으로 작업할 페이지를 정한다.
func runPage(args []string) error {
	cfg, err := config.Load()
	if err != nil {
		return err
	}
	if cfg.Server == "" {
		return api.ErrNotLoggedIn
	}
	if len(args) == 1 && args[0] == "open" {
		return pageOpen(true)
	}
	list, err := canvasList(cfg)
	if err != nil {
		// 서버에 닿지 않아도 내 컴퓨터 페이지는 이름을 바꾸거나 지울 수 있다
		if len(args) < 2 || !isManage(args[0]) || !canvas.IsLocal(args[1]) {
			return err
		}
		if list, err = localList(cfg); err != nil {
			return err
		}
	}
	if ok, err := managePage(cfg, list, args); ok {
		return err
	}
	if len(args) == 0 {
		if len(list) == 0 {
			fmt.Println("아직 페이지가 없습니다. stella 대화 화면에서 /new 로 만들 수 있습니다.")
			return nil
		}
		for _, m := range list {
			mark := " "
			if fmt.Sprint(m["canvas_id"]) == cfg.CanvasID {
				mark = "*"
			}
			fmt.Printf("%s %9v  %v  (%v카드 %v장, %v)\n", mark, m["canvas_id"], markName(m), quarterOf(m), m["card_count"], roleName(fmt.Sprint(m["my_role"])))
		}
		if cfg.CanvasID == "" {
			fmt.Println("\n작업할 페이지를 정하려면: stella page <이름이나 번호>")
		}
		return nil
	}
	if args[0] == "none" {
		cfg.CanvasID, cfg.CanvasName = "", ""
		if err := cfg.Save(); err != nil {
			return err
		}
		fmt.Println("작업 중인 페이지를 비웠습니다.")
		return nil
	}
	m, err := pickPage(list, strings.Join(args, " "))
	if err != nil {
		return err
	}
	cfg.CanvasID, cfg.CanvasName = fmt.Sprint(m["canvas_id"]), fmt.Sprint(m["name"])
	if err := cfg.Save(); err != nil {
		return err
	}
	fmt.Printf("✓ 이제 「%s」 페이지에서 작업합니다.\n", cfg.CanvasName)
	return nil
}

func runChat(o chatOpts) error {
	cfg, err := config.Load()
	if err != nil {
		return err
	}
	// 질문 하나만 하고 끝내는 실행은 로그인이 되어 있어야 한다. 대화 화면은 로그인 전에도 켜서 그 안에서 로그인하게 한다.
	loggedIn := func() bool {
		c, err := config.Load()
		if err != nil || c.Server == "" {
			return false
		}
		_, err = auth.TokenSource(c)()
		return err == nil
	}
	if o.prompt != "" {
		if cfg.Server == "" {
			return api.ErrNotLoggedIn
		}
		if _, err := auth.TokenSource(cfg)(); err != nil {
			return err
		}
		if cfg.InternalGone() { // 대화 화면은 첫 화면에서 알린다
			fmt.Fprintf(os.Stderr, "! 사내 자료 폴더를 찾지 못해 이번에는 읽지 않습니다: %s\n  대화에서 /folder 로 다시 정해 주세요.\n", cfg.InternalDir)
		}
	}
	// 대화 화면은 답하는 모델이 준비되지 않았어도 켠다. 그 안에서 /api 로 고르고 키를 넣을 수 있다.
	// 질문 하나만 하고 끝내는 실행은 여기서 미리 확인한다.
	if o.prompt != "" {
		switch {
		case cfg.UseAPI() && (cfg.APIBase == "" || cfg.APIModel == ""):
			return errors.New("API 주소와 모델 이름이 정해지지 않았습니다. stella api <주소> <모델> 로 정하거나 stella api off 로 Claude Code 로 돌려 주세요")
		case cfg.UseAPI():
		case !agent.Available():
			return errors.New("Claude Code 를 찾지 못했습니다. Claude Code 를 설치하거나, stella api <주소> <모델> 로 OpenAI 호환 API 를 정해 주세요")
		default:
			if ok := agent.LoggedIn(); ok != nil && !*ok {
				return errors.New("Claude Code 에 로그인되어 있지 않습니다. 터미널에서 claude auth login 을 한 번 실행해 주세요")
			}
		}
	}
	self, err := os.Executable()
	if err != nil {
		return err
	}
	// 작업 중인 페이지: --page 가 있으면 그 페이지로 바꾼다. 지워졌거나 볼 수 없으면 비운다
	if o.canvas != "" {
		list, err := canvasList(cfg)
		if err != nil {
			return err
		}
		m, err := pickPage(list, o.canvas)
		if err != nil {
			return err
		}
		cfg.CanvasID, cfg.CanvasName = fmt.Sprint(m["canvas_id"]), fmt.Sprint(m["name"])
		if err := cfg.Save(); err != nil {
			return err
		}
	}
	// current 는 설정을 다시 읽어 작업 중인 페이지를 돌려준다(대화 중에 /page, /new 로 바꿀 수 있다). 화면을 그릴 때마다 부르므로 서버를 부르지 않는다
	current := func() (string, string) {
		c, err := config.Load()
		if err != nil || c.CanvasID == "" || c.Server == "" {
			return "", ""
		}
		return c.CanvasID, c.CanvasName
	}
	// verify 는 작업 중인 페이지가 아직 있는지 그 페이지를 직접 읽어 확인하고 이름을 채운다. 켤 때와 질문마다 한 번 부른다.
	// 목록은 최근 200개까지만 오므로 쓰지 않는다. 지워졌거나 더는 볼 수 없으면 비우고, 확인하지 못했으면 그대로 둔다
	verify := func() {
		c, err := config.Load()
		if err != nil || c.CanvasID == "" || c.Server == "" {
			return
		}
		ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
		defer cancel()
		name, gone, err := pageUser(c).Check(ctx, c.CanvasID)
		if err != nil {
			return
		}
		id := c.CanvasID
		if gone {
			id, name = "", ""
		}
		if c.CanvasID != id || c.CanvasName != name {
			c.CanvasID, c.CanvasName = id, name
			_ = c.Save()
		}
	}
	verify()
	once, err := modelName(o.model)
	if err != nil {
		return err
	}
	// model 은 설정을 다시 읽는다(대화 중에 /model 로 바꿀 수 있다). --model 이 있으면 그것이 이긴다
	// (API 로 돌릴 때도 같다. 저장된 모델은 그대로 두고 이번 실행에만 쓴다)
	model := func() string {
		if once != "" {
			return once
		}
		c, err := config.Load()
		if err == nil && c.UseAPI() {
			return c.APIModel
		}
		if err == nil {
			return c.Model
		}
		return ""
	}
	talks := &apiTalks{}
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
			// 작업 중인 페이지가 지워졌으면 이번 질문의 알림(stella hook prompt)이 "없습니다"가 되게 먼저 비운다
			verify()
			dir := cfg.Internal() // 대화 중에 /folder 로 바꿀 수 있으니 다시 읽는다. 폴더가 없어졌으면 사내 자료 없이 답한다
			if c, err := config.Load(); err == nil {
				dir = c.Internal()
			}
			if c, err := config.Load(); err == nil && c.UseAPI() {
				c.APIModel = model() // --model 은 이번 실행에만 쓰고 파일에는 남기지 않는다(c 는 저장하지 않는다)
				return talks.ask(ctx, c, prompt, resume, dialog, on)
			}
			effort := ""
			if c, err := config.Load(); err == nil {
				effort = c.Effort
			}
			return agent.Stream(ctx, agent.Options{Self: self, InternalDir: dir, Prompt: prompt,
				Resume: resume, Dialog: dialog, Model: model(), Effort: effort, Questions: agent.QuestionsOf(ctx)}, on)
		},
		Account: func() chat.Account {
			c, err := config.Load()
			if err != nil {
				return chat.Account{}
			}
			a := chat.Account{LoggedIn: loggedIn(), User: c.UserName, Employee: c.EmployeeNo, Dir: c.InternalDir, ReportDir: reportDir(c)}
			if a.User == "" {
				a.User = c.EmployeeNo
			}
			return a
		},
		Login: func(emp, pw string) (string, error) {
			c, err := config.Load()
			if err != nil {
				return "", err
			}
			ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
			defer cancel()
			before := c.EmployeeNo
			if err := auth.Login(ctx, c, loginServer(c), emp, pw); err != nil {
				return "", err
			}
			if before != "" && before != c.EmployeeNo && c.CanvasID != "" {
				// 다른 사람으로 바꿨으면 앞사람이 보던 페이지를 이어 쓰지 않는다.
				c.CanvasID, c.CanvasName = "", ""
				if err := c.Save(); err != nil {
					return "", err
				}
			}
			who := c.UserName
			if who == "" {
				who = c.EmployeeNo
			}
			return "✓ " + who + " 님, 로그인되었습니다. 로그인 정보는 이 컴퓨터에만 저장됩니다.", nil
		},
		LoginIssue: func(err error) (bool, bool) {
			var e *api.Error
			if errors.As(err, &e) {
				return e.Code == "A001", false // 사번 또는 비밀번호가 틀렸을 때만 다시 묻는다
			}
			var ue *url.Error
			return false, errors.As(err, &ue)
		},
		SetFolder: setFolder,
		NewPage: func(name string, local bool, from string) (string, error) {
			c, err := config.Load()
			if err != nil {
				return "", err
			}
			args := map[string]any{"name": name, "quarter": quarterNow()}
			if local {
				args["where"] = "local"
				if from != "" {
					args["from_canvas_id"] = from
				}
			}
			m, err := callTool(c, "create_canvas", args)
			if err != nil {
				return "", err
			}
			if local {
				text := fmt.Sprintf("✓ 내 컴퓨터 페이지를 만들고 작업 중인 페이지로 정했습니다: 「%v」\n  이 페이지는 이 컴퓨터에만 저장되고 telescope 서버로 보내지 않습니다. 사내 자료를 메모와 카드로 올릴 수 있습니다.", m["name"])
				if from != "" {
					text += fmt.Sprintf("\n  %s번 페이지에서 카드 %v장을 복사해 왔습니다. 원래 페이지는 그대로입니다.", from, m["card_count"])
				}
				return text, nil
			}
			return fmt.Sprintf("✓ 새 페이지를 만들고 작업 중인 페이지로 정했습니다: %v번 「%v」 (%v)", m["canvas_id"], m["name"], m["quarter"]), nil
		},
		Engine: func() string {
			c, err := config.Load()
			if err != nil {
				return ""
			}
			if c.UseAPI() {
				return c.APIModel + " · " + apiHost(c.APIBase)
			}
			m := model()
			if m == "" {
				m = "기본 모델"
			}
			return "Claude Code · " + m
		},
		Models: func() ([]chat.Page, string, string, error) {
			c, err := config.Load()
			if err != nil {
				return nil, "", "", err
			}
			if !c.UseAPI() {
				cur := c.Model
				if cur == "" {
					cur = "default"
				}
				return []chat.Page{
					// Claude Code 는 고를 수 있는 모델 목록을 내주지 않는다. 그래서 Claude Code 가 받는 별칭만 보이고,
					// 별칭이 실제로 어느 모델인지는 Claude Code 가 정한다(답한 뒤 "○○ 모델이 답했습니다"에 실제 이름이 나온다).
					{ID: "default", Name: "default", Info: "Claude Code 에 정해 둔 모델"},
					{ID: "opus", Name: "opus"},
					{ID: "sonnet", Name: "sonnet"},
					{ID: "haiku", Name: "haiku"},
				}, cur, "Claude Code 로 답합니다. 별칭이 가리키는 실제 모델은 Claude Code 가 정합니다", nil
			}
			title := fmt.Sprintf("%s 의 모델을 고릅니다 (지금: %s)", apiHost(c.APIBase), c.APIModel)
			ids, err := modelList(c.APIBase, apiKey())
			if errors.Is(err, llm.ErrKey) {
				err = fmt.Errorf("%w. /api 에서 키를 다시 넣어 주세요", err)
			}
			if err != nil {
				return nil, c.APIModel, title, err
			}
			ids = append([]string{}, ids...)
			sort.Strings(ids)
			items := make([]chat.Page, 0, len(ids))
			for _, id := range ids {
				// 대화용이 아닌 것이 이름에 드러난 모델(임베딩, 음성, 그림 등)은 목록에서 뺀다. 지금 쓰는 모델은 늘 보인다.
				if id != c.APIModel && notChatModel(id) {
					continue
				}
				items = append(items, chat.Page{ID: id, Name: id})
			}
			return items, c.APIModel, title, nil
		},
		Efforts: func() ([]string, string, string) {
			c, err := config.Load()
			if err != nil {
				return nil, "", ""
			}
			return effortLevels(c)
		},
		SetEffort: setEffort,
		SetModel: func(id string) (string, error) {
			c, err := config.Load()
			if err != nil {
				return "", err
			}
			if c.UseAPI() {
				id = strings.TrimSpace(id)
				if id == "" {
					return "", errors.New("모델 이름을 넣어 주세요")
				}
				save := func(name, note string) (string, error) {
					c, err := config.Load()
					if err != nil {
						return "", err
					}
					c.APIModel = name
					if err := c.Save(); err != nil {
						return "", err
					}
					text := fmt.Sprintf("✓ 이제 %s 의 %s 모델로 답합니다.", apiHost(c.APIBase), name)
					if note != "" {
						text += "\n" + note
					}
					return text, nil
				}
				got, note, err := checkModel(c.APIBase, id, apiKey())
				var unknown *chat.UnknownModel
				if errors.As(err, &unknown) {
					unknown.Keep = func() (string, error) { return save(id, keptNote) }
				}
				if err != nil {
					return "", err
				}
				return save(got, note)
			}
			once = "" // 대화 중에 바꾸면 --model 보다 새 선택이 이긴다
			return chatWords(capture(func() error { return runModel([]string{id}) })), nil
		},
		Agent: &chat.AgentSetup{
			State: func() chat.AgentState {
				st := chat.AgentState{ClaudeOK: agent.Available()}
				if c, err := config.Load(); err == nil {
					st.Kind, st.Base, st.Model = c.Backend, c.APIBase, c.APIModel
				}
				_, err := keychain.Get(apiKeyName)
				st.HasKey = err == nil
				return st
			},
			UseClaude: useClaude,
			// 대화의 /api 는 키를 먼저 묻는다. 비워 두었으면(넣어 둔 키를 그대로 쓰기) 그 키로 목록을 받는다.
			UseAPI: func(base, model, key string) (string, error) {
				if key == "" {
					key = apiKey()
				}
				return useAPI(base, model, key, false)
			},
			SetKey: func(key string) (string, error) {
				if err := keychain.Set(apiKeyName, key); err != nil {
					return "", err
				}
				forgetModelList()
				return "✓ API 키를 키체인에 넣었습니다. 설정 파일에는 적지 않습니다.", nil
			},
			DeleteKey: deleteAPIKey,
			Reset:     resetAPI,
			Check: func() (string, bool) {
				c, err := config.Load()
				if err != nil {
					return "설정을 읽지 못했습니다.", false
				}
				key, _ := keychain.Get(apiKeyName)
				ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
				defer cancel()
				return llm.Probe(ctx, c.APIBase, key, c.APIModel)
			},
		},
		Cites: func(ctx context.Context, cites []chat.Cite) []chat.Evidence {
			ctx, cancel := context.WithTimeout(ctx, 15*time.Second)
			defer cancel()
			cfg, err := config.Load() // 대화 중에 로그인했을 수 있으니 다시 읽는다
			if err != nil {
				return nil
			}
			c := api.New(cfg.Server, auth.TokenSource(cfg))
			c.Renew = auth.Renewer(cfg)
			refs := make([]telescope.Ref, len(cites))
			for i, x := range cites {
				refs[i] = telescope.Ref{Table: x.Table, Row: x.Row, Col: x.Col, Doc: x.Doc, Unit: x.Unit}
			}
			out := make([]chat.Evidence, len(cites))
			for i, p := range telescope.Describe(ctx, c, refs) {
				out[i] = chat.Evidence{Text: p.Text, OK: p.OK}
			}
			return out
		},
		Command: func(cmd string, args []string) (string, bool) {
			switch cmd {
			case "open", "열기":
				if len(args) > 0 && isManage(args[0]) {
					// /open 은 페이지를 고르고 열기만 한다. 이름 바꾸기와 지우기는 확인을 받는 /page 로만 한다
					return "/open 으로는 페이지를 고치거나 지우지 않습니다. 이름 바꾸기와 지우기는 /page rename, /page delete 로, 분기 바꾸기는 /page quarter 로 해 주세요.", true
				}
				if len(args) > 0 { // "/open 통신": 그 페이지로 바꾼 뒤 연다
					text := chatWords(capture(func() error { return runPage(args) }))
					if !strings.HasPrefix(text, "✓ ") {
						return text, true
					}
					return text + "\n" + chatWords(capture(func() error { return pageOpen(false) })), true
				}
				return chatWords(capture(func() error { return pageOpen(false) })), true
			case "page", "canvas":
				if len(args) == 1 && args[0] == "open" { // 대화 화면이 켜져 있는 동안 브라우저 화면도 떠 있게 기다리지 않는다
					return chatWords(capture(func() error { return pageOpen(false) })), true
				}
				if len(args) > 0 && (args[0] == "delete" || args[0] == "rm") {
					// 대화 화면의 지우기는 이름을 입력받는 /page delete 로만 한다(여기로 오면 --yes 로 확인 없이 지울 수 있다)
					return "여기서는 페이지를 지울 수 없습니다. 대화 밖에서 stella page delete <번호> 를 실행해 주세요.", true
				}
				return chatWords(capture(func() error { return runPage(args) })), true
			case "status":
				return chatWords(capture(runStatus)), true
			case "share":
				if len(args) > 0 {
					return "대화 중에는 \"홍길동 님을 이 페이지에 초대해 줘\"처럼 말로 부탁해 주세요. 직접 하려면 대화 밖에서 stella share add <이름> 을 씁니다.", true
				}
				return chatWords(capture(func() error { return runShare(nil) })), true
			case "model":
				once = "" // 대화 중에 바꾸면 --model 보다 새 선택이 이긴다
				return chatWords(capture(func() error { return runModel(args) })), true
			case "effort":
				return chatWords(capture(func() error { return runEffort(args) })), true
			}
			return "", false
		},
		Explain: func(err error) string { return chatWords(auth.Explain(err)) },
		View:    openView,
		Home:    home,
		Pages: func() ([]chat.Page, string, error) {
			c, err := config.Load()
			if err != nil {
				return nil, "", err
			}
			list, err := canvasList(c)
			if err != nil {
				return nil, "", err
			}
			var out []chat.Page
			for _, m := range list {
				out = append(out, chat.Page{ID: fmt.Sprint(m["canvas_id"]), Name: markName(m),
					Info: fmt.Sprintf("%v카드 %v장 · %v", quarterOf(m), m["card_count"], roleName(fmt.Sprint(m["my_role"])))})
			}
			return out, c.CanvasID, nil
		},
		Reports: func() ([]chat.Page, string, error) {
			cfg, _ := config.Load()
			dir := reportDir(cfg)
			list, err := listReports(dir, 30)
			return list, dir, err
		},
		OpenFile: openFile,
		SetPage:  func(id string) (string, error) { return capture(func() error { return runPage([]string{id}) }), nil },
		Logout: func() error {
			c, err := config.Load()
			if err != nil {
				return err
			}
			return auth.Logout(c)
		},
	}
	chatPages(sess)
	// 에이전트가 telescope 페이지에 글을 쓰기 전에 이 화면에 물을 수 있게 통로를 연다.
	// 자리는 환경 변수로 넘어가 Claude Code 가 띄운 도구 서버와 이 프로세스 안의 도구가 함께 쓴다.
	if path, stop, err := confirm.Listen(func(r confirm.Request) (bool, string) {
		return sess.ConfirmWrite(r.What, r.Page, r.Texts)
	}); err == nil {
		os.Setenv(confirm.Env, path)
		defer func() { os.Unsetenv(confirm.Env); stop() }()
	} else {
		os.Unsetenv(confirm.Env) // 열지 못했으면 바깥에서 들어온 값도 쓰지 않는다
	}
	if !dialog {
		ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt)
		defer stop()
		return sess.Once(ctx, o.prompt, tty)
	}
	return sess.Run(tty)
}

// runShare 는 작업 중인 페이지의 공유 명단을 보여 주거나, 사람을 초대하거나 뺀다.
func runShare(args []string) error {
	cfg, err := config.Load()
	if err != nil {
		return err
	}
	if cfg.Server == "" {
		return api.ErrNotLoggedIn
	}
	if cfg.CanvasID == "" {
		return errors.New("작업 중인 페이지가 없습니다. stella page <번호> 로 먼저 정해 주세요")
	}
	if canvas.IsLocal(cfg.CanvasID) {
		return errors.New("지금 작업 중인 페이지는 내 컴퓨터 페이지라서 다른 사람과 함께 쓰지 않습니다. 공유하려면 telescope 페이지로 바꿔 주세요")
	}
	c := api.New(cfg.Server, auth.TokenSource(cfg))
	c.Renew = auth.Renewer(cfg)
	user := canvas.ForUser(c, localPages(cfg))
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	id := cfg.CanvasID
	title := id + "번"
	if cfg.CanvasName != "" {
		title += " 「" + cfg.CanvasName + "」"
	}
	show := func(sh *canvas.Shares) {
		fmt.Printf("%s 페이지를 함께 쓰는 사람\n", title)
		fmt.Printf("  소유자  %s\n", sh.OwnerName())
		for _, m := range sh.Members {
			fmt.Printf("  %-4s  %s\n", canvas.RoleName(m.Role), who(m.Name, m.Dept, ""))
		}
		if len(sh.Members) == 0 {
			fmt.Println("  아직 초대한 사람이 없습니다. 초대하려면: stella share add <이름>")
		}
	}
	if len(args) == 0 {
		sh, err := user.Shares(ctx, id)
		if err != nil {
			return err
		}
		show(sh)
		return nil
	}
	yes := false
	var rest []string
	for _, a := range args[1:] {
		if a == "-y" || a == "--yes" {
			yes = true
		} else {
			rest = append(rest, a)
		}
	}
	switch args[0] {
	case "add":
		role := "edit"
		if n := len(rest); n > 0 {
			switch strings.ToLower(rest[n-1]) {
			case "view", "보기":
				role, rest = "view", rest[:n-1]
			case "edit", "편집":
				rest = rest[:n-1]
			}
		}
		q := strings.Join(rest, " ")
		if q == "" {
			return errors.New("초대할 사람의 이름이나 부서를 넣어 주세요. 예: stella share add 홍길동")
		}
		people, err := user.People(ctx, q)
		if err != nil {
			return err
		}
		sh, err := user.Shares(ctx, id)
		if err != nil {
			return err
		}
		var names []string
		var ids []int64
		for _, p := range people {
			if p.ID == sh.OwnerID {
				continue // 소유자는 초대 대상이 아니다
			}
			names = append(names, who(p.Name, p.Dept, p.Job))
			ids = append(ids, p.ID)
		}
		if len(ids) == 0 && len(people) > 0 {
			return errors.New("찾은 사람이 이 페이지의 소유자입니다. 소유자는 초대할 필요가 없습니다")
		}
		if len(ids) == 0 {
			return fmt.Errorf("\"%s\"에 맞는 사람을 찾지 못했습니다. 이름의 일부나 부서로 다시 찾아 보세요", q)
		}
		i, err := choose(names, fmt.Sprintf("%s 페이지에 %s 권한으로 초대할까요?", title, canvas.RoleName(role)), yes)
		if err != nil || i < 0 {
			return err
		}
		after, what, err := user.Share(ctx, id, ids[i], role)
		if err != nil {
			return err
		}
		switch what {
		case "same":
			fmt.Printf("%s 님은 이미 %s 권한입니다. 바꾼 것이 없습니다.\n\n", names[i], canvas.RoleName(role))
		case "changed":
			fmt.Printf("✓ %s 님의 권한을 %s(으)로 바꿨습니다.\n\n", names[i], canvas.RoleName(role))
		default:
			fmt.Printf("✓ %s 님을 %s 권한으로 초대했습니다.\n\n", names[i], canvas.RoleName(role))
		}
		show(after)
		return nil
	case "remove", "rm":
		q := strings.Join(rest, " ")
		if q == "" {
			return errors.New("뺄 사람의 이름을 넣어 주세요. 예: stella share remove 홍길동")
		}
		sh, err := user.Shares(ctx, id)
		if err != nil {
			return err
		}
		var names []string
		var ids []int64
		for _, m := range sh.Members {
			if strings.Contains(m.Name, q) || strings.Contains(m.Dept, q) {
				names = append(names, who(m.Name, m.Dept, ""))
				ids = append(ids, m.UserID)
			}
		}
		if len(ids) == 0 {
			return fmt.Errorf("공유 명단에 \"%s\"에 맞는 사람이 없습니다. stella share 로 명단을 확인해 주세요", q)
		}
		i, err := choose(names, title+" 페이지의 공유 명단에서 뺄까요? 빼면 이 페이지를 더 볼 수 없게 됩니다.", yes)
		if err != nil || i < 0 {
			return err
		}
		after, _, err := user.Share(ctx, id, ids[i], "none")
		if err != nil {
			return err
		}
		fmt.Printf("✓ %s 님을 공유 명단에서 뺐습니다.\n\n", names[i])
		show(after)
		return nil
	}
	return errors.New("쓸 수 있는 명령: stella share, stella share add <이름> [view], stella share remove <이름>")
}

// who 는 사람을 "이름 (부서, 직무)" 로 적는다.
func who(name, dept, job string) string {
	var extra []string
	for _, v := range []string{dept, job} {
		if v != "" {
			extra = append(extra, v)
		}
	}
	if name == "" {
		name = "(이름 없음)"
	}
	if len(extra) == 0 {
		return name
	}
	return name + " (" + strings.Join(extra, ", ") + ")"
}

// choose 는 후보 가운데 한 명을 고르게 하고 확인을 받는다. 고르지 않았으면 -1 을 돌려준다.
// yes 가 참이면 묻지 않지만, 후보가 여럿이면 고를 수 없으므로 멈춘다.
func choose(names []string, question string, yes bool) (int, error) {
	tty := isTTY(os.Stdin) && isTTY(os.Stdout)
	in := bufio.NewReader(os.Stdin)
	i := 0
	if len(names) > 1 {
		fmt.Printf("%d명이 맞습니다.\n", len(names))
		for n, name := range names {
			fmt.Printf("  %d. %s\n", n+1, name)
		}
		if !tty || yes {
			return -1, errors.New("누구인지 정할 수 없습니다. 이름을 더 자세히 넣어 주세요")
		}
		fmt.Print("몇 번인가요? (그만두려면 Enter) ")
		line, _ := in.ReadString('\n')
		n, err := strconv.Atoi(strings.TrimSpace(line))
		if err != nil || n < 1 || n > len(names) {
			fmt.Println("그만두었습니다.")
			return -1, nil
		}
		i = n - 1
	}
	if yes {
		return i, nil
	}
	if !tty {
		return -1, fmt.Errorf("%s 님이 맞는지 확인할 수 없습니다. 맞다면 끝에 -y 를 붙여 다시 실행해 주세요", names[i])
	}
	fmt.Printf("%s\n  %s\n계속하려면 y 를 눌러 주세요. [y/N] ", question, names[i])
	line, _ := in.ReadString('\n')
	if a := strings.ToLower(strings.TrimSpace(line)); a != "y" && a != "yes" && a != "ㅛ" && a != "네" && a != "예" {
		fmt.Println("그만두었습니다.")
		return -1, nil
	}
	return i, nil
}

// home 은 첫 화면에 보일 정보를 모은다. 받지 못한 것은 비워 두어 첫 화면이 막히지 않게 한다.
func home() chat.Home {
	var h chat.Home
	cfg, err := config.Load()
	if err != nil || cfg.Server == "" {
		return h
	}
	if cfg.KeepUntil > 0 {
		h.Keep = time.Unix(cfg.KeepUntil, 0).Format("1월 2일") + "까지 로그인 유지"
	}
	c := api.New(cfg.Server, auth.TokenSource(cfg))
	c.Renew = auth.Renewer(cfg)
	user := canvas.ForUser(c, localPages(cfg))
	ctx, cancel := context.WithTimeout(context.Background(), 4*time.Second)
	defer cancel()
	// 연결은 페이지 종류와 상관없이 telescope 에 실제로 물어 확인한 뒤에만 "연결됨"이라고 한다.
	// 페이지 도구를 거치지 않고 바로 묻는다. 페이지 도구는 내 컴퓨터 페이지가 있으면 서버 오류를 삼키고,
	// 오류를 풀어 쓰면서 서버가 준 코드를 버려 로그인 문제와 연결 문제를 가를 수 없기 때문이다.
	var mine json.RawMessage
	if err := c.Do(ctx, http.MethodGet, "/api/v1/canvases", url.Values{"filter": {"mine"}}, nil, &mine); err != nil {
		h.Err = homeErr(err)
	} else {
		h.Online = true
	}
	if cfg.CanvasID == "" {
		return h
	}
	local := canvas.IsLocal(cfg.CanvasID)
	unread := &chat.CanvasInfo{ID: cfg.CanvasID, Name: cfg.CanvasName, With: -1}
	if !local && !h.Online {
		// telescope 에 닿지 않았으면 페이지도 읽을 수 없다. 같은 기다림을 두 번 하지 않는다.
		h.Canvas = unread
		return h
	}
	data, err := user.Read(ctx, cfg.CanvasID)
	if err != nil {
		// 페이지를 읽지 못했으면 카드 수를 모른다. "카드가 없다"로 보이지 않게 오류를 넘긴다.
		// 연결이 이미 문제라면 그 말을 그대로 둔다.
		if h.Err == "" {
			if local {
				h.Err = "내 컴퓨터 페이지를 읽지 못했습니다 · /page 로 다시 고릅니다"
			} else {
				h.Err = pageErr(err)
			}
		}
		h.Canvas = unread
		return h
	}
	info := &chat.CanvasInfo{ID: cfg.CanvasID, Name: cfg.CanvasName, Kinds: map[string]int{}, With: -1}
	if cv, ok := data["canvas"].(map[string]any); ok {
		if name, _ := cv["name"].(string); name != "" {
			info.Name = name
		}
		// 서버가 준 시각을 그대로 적는다(시간대를 짐작해 "몇 시간 전"으로 바꾸지 않는다).
		if at, _ := cv["updated_at"].(string); len(at) >= 16 {
			if t, err := time.Parse("2006-01-02T15:04", at[:16]); err == nil {
				info.Updated = t.Format("1월 2일 15:04") + " 고침"
			}
		}
	}
	cards, _ := data["cards"].([]any)
	for _, x := range cards {
		if m, ok := x.(map[string]any); ok {
			if k, _ := m["kind"].(string); k != "" {
				info.Kinds[k]++
			}
		}
	}
	if canvas.IsLocal(cfg.CanvasID) {
		info.With = 0
	} else if sh, err := user.Shares(ctx, cfg.CanvasID); err == nil {
		// 소유자와 명단을 합친 사람 가운데 나를 뺀 수다. 내가 소유자든 초대받은 사람이든 명단의 수와 같다.
		info.With = len(sh.Members)
	}
	h.Canvas = info
	return h
}

// homeErr 는 첫 화면에서 telescope 에 물었으나 답을 받지 못했을 때 보일 한 줄이다. " · " 뒤는 할 수 있는 일이다.
// 서버가 답은 했으나 거절한 것은 연결 문제로 말하지 않는다.
func homeErr(err error) string {
	if errors.Is(err, api.ErrNotLoggedIn) || errors.Is(err, auth.ErrExpired) {
		return "로그인을 확인하지 못했습니다 · /login 으로 다시 로그인합니다"
	}
	var e *api.Error
	if !errors.As(err, &e) {
		return "telescope 에 연결하지 못했습니다 · /status 로 확인합니다"
	}
	switch {
	case e.Status == 401 || e.Code == "A002" || e.Code == "A003" || e.Code == "A011":
		return "로그인을 확인하지 못했습니다 · /login 으로 다시 로그인합니다"
	case e.Code == "A007" || e.Code == "A008" || e.Code == "A009":
		return "telescope 계정을 지금 쓸 수 없습니다 · /status 로 확인합니다"
	case e.Status >= 500:
		return "telescope 가 지금 답하지 못합니다 · /status 로 확인합니다"
	}
	return "telescope 에서 페이지를 읽지 못했습니다 · /page 로 다시 고릅니다"
}

// pageErr 는 telescope 에는 닿았으나 작업 중인 페이지를 읽지 못했을 때 보일 한 줄이다.
// 페이지 도구는 서버의 오류 코드를 풀어 쓴 글로 돌려주므로, 연결이 끊긴 것만 따로 가른다.
func pageErr(err error) string {
	var ue *url.Error
	if errors.As(err, &ue) || errors.Is(err, context.DeadlineExceeded) || errors.Is(err, context.Canceled) {
		return "telescope 에 연결하지 못했습니다 · /status 로 확인합니다"
	}
	var e *api.Error
	if errors.As(err, &e) {
		return homeErr(err)
	}
	return "telescope 에서 페이지를 읽지 못했습니다 · /page 로 다시 고릅니다"
}

// openView 는 지금 작업 중인 페이지를 터미널 화면으로 연다. 설정을 다시 읽어, 대화 중에 바뀐 페이지를 따른다.
func openView() (string, error) {
	cfg, err := config.Load()
	if err != nil {
		return "", err
	}
	if cfg.Server == "" {
		return "", api.ErrNotLoggedIn
	}
	if cfg.CanvasID == "" {
		return "", errors.New("작업 중인 페이지가 없습니다. /page 로 목록을 보고 /page <번호> 로 정해 주세요")
	}
	c := api.New(cfg.Server, auth.TokenSource(cfg))
	c.Renew = auth.Renewer(cfg)
	id := cfg.CanvasID
	user := canvas.ForUser(c, localPages(cfg))
	run := toolRunner(c, cfg)
	var open func() error
	if canvas.IsLocal(id) {
		open = func() error { return openLocalPage(id, user, run, report.ChartFetcher(c), calcRunner(c)) }
	} else {
		open = func() error { return openFile(cfg.Server + "/#/canvas/" + url.PathEscape(id)) }
	}
	src := view.Source{
		Canvas: func(ctx context.Context) (map[string]any, error) { return user.Read(ctx, id) },
		Tool:   run,
		AddTable: func(ctx context.Context, tableID string, rows, cols []int) error {
			return user.AddTable(ctx, id, tableID, rows, cols)
		},
		AddDoc:  func(ctx context.Context, docID string) error { return user.AddDoc(ctx, id, docID) },
		Remove:  func(ctx context.Context, cardID string) error { return user.Remove(ctx, id, cardID) },
		Explain: auth.Explain,
	}
	return view.Run(view.Options{Src: src, In: os.Stdin, Out: os.Stdout,
		Color: os.Getenv("NO_COLOR") == "",
		Open:  open,
	})
}

// runView 는 페이지 화면만 연다. 화면에서 카드를 골라 질문을 적으면 그 질문에 답하고 끝낸다.
func runView() error {
	if !isTTY(os.Stdout) {
		return errors.New("페이지 화면은 터미널에서 직접 실행했을 때만 열 수 있습니다")
	}
	ask, err := openView()
	if err == nil && ask != "" {
		fmt.Println("› " + ask)
		err = runChat(chatOpts{prompt: ask})
	}
	waitPageServers()
	return err
}

// waitPageServers 는 페이지 화면에서 o 로 띄운 브라우저 화면이 있으면 Ctrl+C 까지 띄워 둔다(stella view 가 바로 끝나 화면이 닫히지 않게).
func waitPageServers() {
	pageServersMu.Lock()
	var open []*web.Server
	for _, s := range pageServers {
		select {
		case <-s.Done():
		default:
			open = append(open, s)
		}
	}
	pageServersMu.Unlock()
	if len(open) == 0 {
		return
	}
	fmt.Println("브라우저 화면이 열려 있습니다. 다 보셨으면 Ctrl+C 를 눌러 닫아 주세요.")
	sig := make(chan os.Signal, 1)
	signal.Notify(sig, os.Interrupt, syscall.SIGTERM)
	defer signal.Stop(sig)
	<-sig
	for _, s := range open {
		_ = s.Close()
	}
	fmt.Println("브라우저 화면을 닫았습니다.")
}

// runClaude 는 Claude Code 의 화면을 그대로 띄운다(stella 의 도구가 연결된 채로). 문제를 살필 때 쓴다.
func runClaude() error {
	cfg, err := config.Load()
	if err != nil {
		return err
	}
	self, err := os.Executable()
	if err != nil {
		return err
	}
	cmd, cleanup, err := agent.Command(agent.Options{Self: self, InternalDir: cfg.Internal(), Effort: cfg.Effort})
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
		text += "! " + auth.Explain(ferr) // 대화 화면이 오류 모양으로 보인다
	}
	return text
}

// chatWords 는 터미널 명령(stella page 등)으로 적힌 안내를 대화 화면에서 칠 명령(/page 등)으로 바꾼다.
// 같은 안내를 대화 밖(stella page 처럼 바로 실행)과 대화 안(/page) 두 곳에서 보이기 때문이다.
func chatWords(text string) string {
	return chatWordsR.Replace(text)
}

var chatWordsR = strings.NewReplacer(
	"초대하려면: stella share add <이름>", "초대하려면 \"홍길동 님을 이 페이지에 초대해 줘\"처럼 말로 부탁해 주세요",
	"stella page open", "/open",
	"stella page", "/page",
	"stella model", "/model",
	"stella login", "/login",
	"stella status", "/status",
	"stella share", "/share",
)

// isLocalID 는 canvas.IsLocal 이다. runStatusline 처럼 canvas 라는 이름의 변수가 패키지를 가리는 곳에서 쓴다.
func isLocalID(id string) bool { return canvas.IsLocal(id) }

// quarterOf 는 목록 한 줄의 분기를 "2026년 1분기, " 모양으로 돌려준다. 분기가 없는 내 컴퓨터 페이지는 빈 글이다.
func quarterOf(m map[string]any) string {
	if q, _ := m["quarter"].(string); q != "" {
		return q + ", "
	}
	return ""
}

// localMark 는 내 컴퓨터 페이지의 이름 뒤에 붙여 telescope 페이지와 갈라 보이게 한다.
const localMark = "(내 컴퓨터)"

// markName 은 페이지 목록의 이름이다. 내 컴퓨터 페이지에는 이름 뒤에 (내 컴퓨터)를 붙인다.
func markName(m map[string]any) string {
	name := fmt.Sprint(m["name"])
	if isLocalID(fmt.Sprint(m["canvas_id"])) {
		return name + " " + localMark
	}
	return name
}

// toolRunner 는 이름으로 조회 도구를 불러 결과를 JSON 모양 그대로 돌려준다. 페이지 화면이 쓴다.
func toolRunner(c *api.Client, cfg *config.Config) func(ctx context.Context, name string, args map[string]any) (map[string]any, error) {
	// 페이지 화면은 정해 둔 폴더를 그대로 넘긴다. 폴더가 없어졌으면 카드마다 "폴더가 있는지 확인해 주세요"로 알리게 된다.
	lookup := append(telescope.Tools(c), local.Tools(cfg.InternalDir)...)
	lookup = append(lookup, calc.Tools(c, calc.Options{Internal: canvas.InternalLine(cfg.InternalDir)})...)
	return func(ctx context.Context, name string, args map[string]any) (map[string]any, error) {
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
	}
}

// pageServers 는 이 stella 가 띄운 브라우저 화면이다. 같은 페이지는 한 번만 띄우고 다시 열 때 그 주소를 쓴다.
var (
	pageServersMu sync.Mutex
	pageServers   = map[string]*web.Server{}
)

// startLocalPage 는 내 컴퓨터 페이지의 브라우저 화면을 띄운다(이미 떠 있으면 그것을 쓴다).
func startLocalPage(id string, user *canvas.User, run func(ctx context.Context, name string, args map[string]any) (map[string]any, error), chart func(ctx context.Context, req map[string]any) (*report.Spec, error), calcRun func(ctx context.Context, sp *calc.Spec, o calc.Options) (*calc.Result, error)) (*web.Server, error) {
	pageServersMu.Lock()
	defer pageServersMu.Unlock()
	if s, ok := pageServers[id]; ok {
		select {
		case <-s.Done():
		default:
			return s, nil
		}
	}
	dir := func() string {
		cfg, err := config.Load()
		if err != nil {
			return ""
		}
		return cfg.InternalDir // 없어진 폴더도 그대로 넘겨, 카드에 "정해져 있지 않다"가 아니라 "찾지 못했다"가 보이게 한다
	}
	s, err := web.Start(web.Options{ID: id, Page: user, Tool: run, ReadFile: local.ReadText, Dir: dir, Explain: auth.Explain, Chart: chart, Calc: calcRun})
	if err != nil {
		return nil, err
	}
	pageServers[id] = s
	return s, nil
}

func openLocalPage(id string, user *canvas.User, run func(ctx context.Context, name string, args map[string]any) (map[string]any, error), chart func(ctx context.Context, req map[string]any) (*report.Spec, error), calcRun func(ctx context.Context, sp *calc.Spec, o calc.Options) (*calc.Result, error)) error {
	s, err := startLocalPage(id, user, run, chart, calcRun)
	if err != nil {
		return err
	}
	return openFile(s.URL)
}

// pageOpen 은 작업 중인 페이지를 브라우저로 연다. 내 컴퓨터 페이지는 이 컴퓨터 안에 화면을 띄운다.
// wait 이면(stella page open) Ctrl+C 까지 기다렸다 닫고, 아니면(대화 화면의 /page open) stella 가 꺼질 때까지 둔다.
func pageOpen(wait bool) error {
	cfg, err := config.Load()
	if err != nil {
		return err
	}
	if cfg.Server == "" {
		return api.ErrNotLoggedIn
	}
	id := cfg.CanvasID
	if id == "" {
		return errors.New("작업 중인 페이지가 없습니다. stella page 로 목록을 보고 stella page <번호> 로 정해 주세요(대화 화면에서는 /open <이름이나 번호> 로 바로 열 수 있습니다)")
	}
	if !canvas.IsLocal(id) {
		if err := openFile(cfg.Server + "/#/canvas/" + url.PathEscape(id)); err != nil {
			return errors.New("브라우저를 열지 못했습니다")
		}
		fmt.Println("✓ telescope 페이지를 브라우저에서 열었습니다.")
		return nil
	}
	c := api.New(cfg.Server, auth.TokenSource(cfg))
	c.Renew = auth.Renewer(cfg)
	user := canvas.ForUser(c, localPages(cfg))
	s, err := startLocalPage(id, user, toolRunner(c, cfg), report.ChartFetcher(c), calcRunner(c))
	if err != nil {
		return err
	}
	if err := openFile(s.URL); err != nil {
		fmt.Println("브라우저를 열지 못했습니다. 아래 주소를 브라우저에 붙여 넣어 주세요(이 컴퓨터에서만 열립니다).")
		fmt.Println(s.URL)
	} else {
		fmt.Printf("✓ 「%s」 내 컴퓨터 페이지를 브라우저에서 열었습니다.\n", cfg.CanvasName)
	}
	if !wait {
		fmt.Println("  stella 를 끄면 브라우저 화면도 닫힙니다.")
		return nil
	}
	defer s.Close()
	fmt.Println("  이 창을 닫거나 Ctrl+C 를 누르면 브라우저 화면도 닫힙니다.")
	sig := make(chan os.Signal, 1)
	signal.Notify(sig, os.Interrupt, syscall.SIGTERM)
	defer signal.Stop(sig)
	select {
	case <-sig:
	case <-s.Done():
	}
	fmt.Println("브라우저 화면을 닫았습니다.")
	return nil
}

// calcRunner 는 브라우저 화면의 계산 카드가 telescope 에서 값을 읽어 계산하는 함수다.
func calcRunner(c *api.Client) func(ctx context.Context, sp *calc.Spec, o calc.Options) (*calc.Result, error) {
	return func(ctx context.Context, sp *calc.Spec, o calc.Options) (*calc.Result, error) {
		return calc.Run(ctx, c, sp, o)
	}
}

// listReports 는 보고서 폴더의 .html 을 고친 시각이 새것부터 n 개 돌려준다. 이름은 파일 이름에서 날짜와 확장자를 뺀 것이다.
// 사내 자료가 든 보고서는 앞부분에 적힌 표시로 가려 "사내 자료 포함"을 붙인다(내용은 읽어 쓰지 않는다).
func listReports(dir string, n int) ([]chat.Page, error) {
	ents, err := os.ReadDir(dir)
	if errors.Is(err, os.ErrNotExist) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	type rep struct {
		path, name string
		mod        time.Time
	}
	var rs []rep
	for _, e := range ents {
		if e.IsDir() || !strings.HasSuffix(strings.ToLower(e.Name()), ".html") || strings.HasPrefix(e.Name(), ".") {
			continue
		}
		fi, err := e.Info()
		if err != nil {
			continue
		}
		name := strings.TrimSuffix(e.Name(), filepath.Ext(e.Name()))
		if len(name) > 11 && name[4] == '-' && name[7] == '-' && name[10] == ' ' {
			name = name[11:]
		}
		rs = append(rs, rep{filepath.Join(dir, e.Name()), name, fi.ModTime()})
	}
	sort.Slice(rs, func(i, j int) bool { return rs[i].mod.After(rs[j].mod) })
	if len(rs) > n {
		rs = rs[:n]
	}
	out := make([]chat.Page, len(rs))
	for i, r := range rs {
		info := fmt.Sprintf("%d월 %d일 %02d:%02d", r.mod.Month(), r.mod.Day(), r.mod.Hour(), r.mod.Minute())
		if reportHasInternal(r.path) {
			info += " · 사내 자료 포함"
		}
		out[i] = chat.Page{ID: r.path, Name: r.name, Info: info}
	}
	return out, nil
}

// reportHasInternal 은 보고서 앞부분에 "사내 자료 포함" 표시가 있는지만 본다.
func reportHasInternal(path string) bool {
	f, err := os.Open(path)
	if err != nil {
		return false
	}
	defer f.Close()
	buf := make([]byte, 256<<10)
	k, _ := io.ReadFull(f, buf)
	return bytes.Contains(buf[:k], []byte(`class="flag">사내 자료 포함`))
}
