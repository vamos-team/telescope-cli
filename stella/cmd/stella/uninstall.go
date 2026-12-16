package main

import (
	"bufio"
	"bytes"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"strings"

	"stella/internal/auth"
	"stella/internal/config"
	"stella/internal/keychain"
)

// stella uninstall 은 이 컴퓨터에서 stella 를 지운다. Homebrew 는 지울 때 정리 단계를 돌려 주지 않으므로,
// 키체인과 설정·캐시 폴더처럼 brew uninstall 이 남기는 것을 먼저 지우고, brew 로 설치했으면 brew uninstall 까지 부른다.
// 보고서와 Claude Code 에 남은 대화 기록은 사용자가 만든 결과물이라 따로 묻는다.
// telescope 서버의 페이지와 공유는 함께 쓰는 사람에게도 영향이 있어 지우지 않고 남는다고만 알린다.

// uninstallPlace 는 지울 자료가 있는 곳이다. 시험에서는 임시 폴더로 바꿔 끼운다.
type uninstallPlace struct {
	home       string
	configFile string   // 설정 파일
	ownConfig  bool     // 설정 파일 위치를 STELLA_CONFIG 로 따로 정했는지. 그러면 폴더째 지우지 않는다
	oldConfigs []string // 예전 판의 설정 폴더
	caches     []string // 캐시 폴더
	reports    string   // 보고서 폴더
	claude     string   // Claude Code 설정 폴더
}

func uninstallPlaces(cfg *config.Config) uninstallPlace {
	home, _ := os.UserHomeDir()
	p := uninstallPlace{home: home, configFile: config.Path(), ownConfig: os.Getenv("STELLA_CONFIG") != "", reports: reportDir(cfg)}
	base := os.Getenv("XDG_CONFIG_HOME")
	if base == "" && home != "" {
		base = filepath.Join(home, ".config")
	}
	if base != "" {
		p.oldConfigs = []string{filepath.Join(base, "stela"), filepath.Join(base, "telescope-cli")}
	}
	if c, err := os.UserCacheDir(); err == nil {
		p.caches = []string{filepath.Join(c, "stella"), filepath.Join(c, "stela")}
	}
	p.claude = os.Getenv("CLAUDE_CONFIG_DIR")
	if p.claude == "" && home != "" {
		p.claude = filepath.Join(home, ".claude")
	}
	return p
}

// removal 은 지울 묶음 하나다. ask 가 있으면 따로 묻고, 그렇다고 답했을 때만 지운다. ask 의 {크기}는 묶음의 크기로 바뀐다.
type removal struct {
	label string
	where string // 화면에 보일 위치
	paths []string
	size  int64
	ask   string
	empty []string // 지운 뒤 비었으면 함께 지울 폴더
}

// reportName 은 stella 가 만든 보고서 파일 이름이다("2026-12-14 제목.html", 같은 이름이 있으면 " (2)").
var reportName = regexp.MustCompile(`^\d{4}-\d{2}-\d{2} .+\.html$`)

// sessionMark 는 Claude Code 대화 기록에서 stella 도구를 부른 자리다. 글 안에 인용된 것은 따옴표가 \" 로 바뀌어 걸리지 않는다.
var sessionMark = []byte(`"name":"mcp__stella__`)

func (p uninstallPlace) plan() []removal {
	var out []removal
	add := func(r removal) {
		for _, path := range r.paths {
			r.size += diskSize(path)
		}
		r.ask = strings.ReplaceAll(r.ask, "{크기}", humanSize(r.size))
		if len(r.paths) > 0 {
			out = append(out, r)
		}
	}
	// 설정 폴더. STELLA_CONFIG 로 정한 곳이면 다른 파일이 섞여 있을 수 있어 stella 의 것만 지운다
	dir := filepath.Dir(p.configFile)
	if p.ownConfig {
		r := removal{label: "설정과 내 컴퓨터 페이지(휴지통 포함)", where: p.short(dir), empty: []string{dir}}
		r.paths = existing(p.configFile, filepath.Join(dir, "login.lock"), filepath.Join(dir, "pages"))
		add(r)
	} else {
		add(removal{label: "설정과 내 컴퓨터 페이지(휴지통 포함)", where: p.short(dir), paths: existing(dir)})
	}
	old := existing(p.oldConfigs...)
	add(removal{label: "예전 판(stela, tele)의 설정", where: p.shortAll(old), paths: old})
	caches := existing(p.caches...)
	add(removal{label: "페이지 캐시와 고른 뉴스 기록", where: p.shortAll(caches), paths: caches})

	if p.reports != "" {
		var files []string
		entries, _ := os.ReadDir(p.reports)
		for _, e := range entries {
			if !e.IsDir() && reportName.MatchString(e.Name()) {
				files = append(files, filepath.Join(p.reports, e.Name()))
			}
		}
		add(removal{label: fmt.Sprintf("보고서 %d개", len(files)), where: p.short(p.reports), paths: files, empty: []string{p.reports},
			ask: fmt.Sprintf("보고서 %d개(%s, {크기})도 지울까요?", len(files), p.short(p.reports))})
	}
	if s := stellaSessions(p.claude); len(s) > 0 {
		add(removal{label: fmt.Sprintf("Claude Code 에 남은 stella 대화 기록 %d개", countJSONL(s)), where: p.short(filepath.Join(p.claude, "projects")), paths: s,
			ask: fmt.Sprintf("Claude Code 에 남은 stella 대화 기록 %d개({크기})도 지울까요? 질문과 답, 사내 자료에서 읽은 내용이 들어 있습니다.", countJSONL(s))})
	}
	return out
}

// stellaSessions 는 Claude Code 대화 기록 가운데 stella 도구를 부른 것과, 그 기록에 딸린 폴더(같은 이름)다.
// 사용자가 직접 쓴 Claude Code 기록은 같은 폴더에 섞여 있어 건드리지 않는다.
func stellaSessions(claude string) []string {
	if claude == "" {
		return nil
	}
	files, _ := filepath.Glob(filepath.Join(claude, "projects", "*", "*.jsonl"))
	var out []string
	for _, f := range files {
		if !fileHas(f, sessionMark) {
			continue
		}
		out = append(out, f)
		if st, err := os.Stat(strings.TrimSuffix(f, ".jsonl")); err == nil && st.IsDir() {
			out = append(out, strings.TrimSuffix(f, ".jsonl"))
		}
	}
	return out
}

func countJSONL(paths []string) int {
	n := 0
	for _, p := range paths {
		if strings.HasSuffix(p, ".jsonl") {
			n++
		}
	}
	return n
}

// fileHas 는 파일에 그 글이 있는지 본다. 큰 파일도 한꺼번에 읽지 않는다.
func fileHas(path string, pat []byte) bool {
	f, err := os.Open(path)
	if err != nil {
		return false
	}
	defer f.Close()
	buf := make([]byte, 1<<20)
	keep := 0
	for {
		n, err := f.Read(buf[keep:])
		if bytes.Contains(buf[:keep+n], pat) {
			return true
		}
		if err != nil {
			return false
		}
		// 조각 사이에 걸친 글을 놓치지 않게 끝부분을 남긴다
		if keep+n >= len(pat) {
			keep = copy(buf, buf[keep+n-len(pat)+1:keep+n])
		} else {
			keep += n
		}
	}
}

func existing(paths ...string) []string {
	var out []string
	for _, p := range paths {
		if _, err := os.Lstat(p); err == nil {
			out = append(out, p)
		}
	}
	return out
}

func diskSize(path string) int64 {
	var n int64
	_ = filepath.WalkDir(path, func(_ string, d fs.DirEntry, err error) error {
		if err == nil && !d.IsDir() {
			if info, err := d.Info(); err == nil {
				n += info.Size()
			}
		}
		return nil
	})
	return n
}

func (p uninstallPlace) short(path string) string {
	if p.home != "" && (path == p.home || strings.HasPrefix(path, p.home+string(filepath.Separator))) {
		return "~" + strings.TrimPrefix(path, p.home)
	}
	return path
}

func (p uninstallPlace) shortAll(paths []string) string {
	out := make([]string, len(paths))
	for i, path := range paths {
		out[i] = p.short(path)
	}
	return strings.Join(out, ", ")
}

func humanSize(n int64) string {
	switch {
	case n >= 1<<20:
		return fmt.Sprintf("%.1fMB", float64(n)/(1<<20))
	case n >= 1<<10:
		return fmt.Sprintf("%dKB", n/(1<<10))
	}
	return fmt.Sprintf("%dB", n)
}

// brewKeg 는 이 실행 파일이 Homebrew 로 설치한 telescope-cli 인지다.
func brewKeg() bool {
	exe, err := os.Executable()
	if err == nil {
		if real, err := filepath.EvalSymlinks(exe); err == nil {
			exe = real
		}
	}
	return err == nil && strings.Contains(exe, "/Cellar/telescope-cli/")
}

// brewUninstall 은 brew uninstall telescope-cli 를 부른다. 시험에서 바꿔 끼운다.
var brewUninstall = func(out io.Writer) error {
	brew, err := exec.LookPath("brew")
	if err != nil {
		for _, p := range []string{"/opt/homebrew/bin/brew", "/usr/local/bin/brew"} {
			if _, serr := os.Stat(p); serr == nil {
				brew, err = p, nil
				break
			}
		}
	}
	if err != nil {
		return errors.New("brew 를 찾지 못했습니다. brew uninstall telescope-cli 를 직접 실행해 주세요")
	}
	cmd := exec.Command(brew, "uninstall", "telescope-cli")
	cmd.Stdout, cmd.Stderr = out, out
	return cmd.Run()
}

func runUninstall(args []string) error {
	yes := false
	for _, a := range args {
		switch a {
		case "--yes", "-y":
			yes = true
		default:
			return fmt.Errorf("알 수 없는 옵션입니다: %s (stella uninstall [--yes])", a)
		}
	}
	cfg, err := config.Load()
	if err != nil {
		cfg = &config.Config{} // 설정 파일이 깨졌어도 지울 수는 있어야 한다
	}
	exe, _ := os.Executable()
	return uninstall(os.Stdout, bufio.NewReader(os.Stdin), isTTY(os.Stdin), yes, uninstallPlaces(cfg), cfg, brewKeg(), exe)
}

// uninstall 은 지울 것을 보이고 확인을 받은 뒤 지운다. tty 가 아니면 yes 일 때만 지운다(그때는 보고서와 대화 기록까지 모두).
func uninstall(w io.Writer, r *bufio.Reader, tty, yes bool, p uninstallPlace, cfg *config.Config, keg bool, exe string) error {
	var keys []string
	for _, svc := range keychain.Services {
		if keychain.Has(svc) {
			keys = append(keys, svc)
		}
	}
	plan := p.plan()
	fmt.Fprintln(w, "stella 를 이 컴퓨터에서 지웁니다.")
	if len(keys) == 0 && len(plan) == 0 && !keg {
		fmt.Fprintln(w, "  지울 것이 없습니다.")
		return nil
	}
	if !tty && !yes {
		return errors.New("터미널이 아니라 확인을 받을 수 없어 지우지 않았습니다. 보고서와 대화 기록까지 모두 지우려면 끝에 --yes 를 붙여 다시 실행해 주세요")
	}
	if len(keys) > 0 {
		fmt.Fprintln(w, "  · 로그인 정보와 API 키(키체인). telescope 서버에도 로그아웃을 알립니다")
	}
	var asks []int
	for i, x := range plan {
		if x.ask != "" {
			asks = append(asks, i)
			continue
		}
		fmt.Fprintf(w, "  · %s  %s  %s\n", x.label, x.where, humanSize(x.size))
	}
	if keg {
		fmt.Fprintln(w, "  · 프로그램(brew uninstall telescope-cli)")
	}
	chosen := make([]bool, len(plan))
	for i, x := range plan {
		chosen[i] = x.ask == "" || yes
	}
	if !yes {
		for _, i := range asks {
			fmt.Fprintf(w, "%s [y/N]: ", plan[i].ask)
			line, _ := r.ReadString('\n')
			a := strings.ToLower(strings.TrimSpace(line))
			chosen[i] = a == "y" || a == "yes" || a == "네" || a == "예"
		}
	} else {
		for _, i := range asks {
			fmt.Fprintf(w, "  · %s  %s  %s\n", plan[i].label, plan[i].where, humanSize(plan[i].size))
		}
	}
	fmt.Fprintln(w, "  telescope 서버의 페이지와 메모, 공유는 그대로 남습니다. 지우려면 먼저 stella page delete 로 지워 주세요.")
	if !keg && exe != "" {
		fmt.Fprintf(w, "  이 실행 파일(%s)은 직접 설치한 것이라 지우지 않습니다.\n", p.short(exe))
	}
	if !yes {
		fmt.Fprint(w, "지우면 되돌릴 수 없습니다. 지우려면 \"지우기\"를 입력해 주세요: ")
		line, _ := r.ReadString('\n')
		if strings.TrimSpace(line) != "지우기" {
			fmt.Fprintln(w, "지우지 않았습니다.")
			return nil
		}
	}

	var failed []string
	if len(keys) > 0 {
		if keychain.Has("stella") || keychain.Has("stela") {
			if err := auth.Logout(cfg); err != nil { // 서버의 로그인 유지 토큰을 폐기한다. 설정 파일은 아래에서 지운다
				failed = append(failed, err.Error())
			}
		}
		for _, svc := range keychain.Services {
			keychain.DeleteService(svc)
		}
		left := false
		for _, svc := range keychain.Services {
			left = left || keychain.Has(svc)
		}
		if left {
			failed = append(failed, "키체인 값을 모두 지우지 못했습니다. 키체인 잠금을 풀고 다시 실행해 주세요")
		} else {
			fmt.Fprintln(w, "✓ 지웠습니다: 키체인의 로그인 정보와 API 키")
		}
	}
	for i, x := range plan {
		if !chosen[i] {
			continue
		}
		ok := true
		for _, path := range x.paths {
			if err := os.RemoveAll(path); err != nil {
				ok = false
				failed = append(failed, fmt.Sprintf("지우지 못했습니다: %s (%v)", p.short(path), err))
			}
		}
		for _, d := range x.empty {
			_ = os.Remove(d) // 비었을 때만 지워진다
		}
		if ok {
			fmt.Fprintf(w, "✓ 지웠습니다: %s\n", x.label)
		}
	}
	if keg {
		fmt.Fprintln(w, "프로그램을 지웁니다(brew uninstall telescope-cli).")
		if err := brewUninstall(w); err != nil {
			failed = append(failed, err.Error())
		}
	}
	if len(failed) > 0 {
		return errors.New("다 지우지 못했습니다.\n  " + strings.Join(failed, "\n  "))
	}
	fmt.Fprintln(w, "✓ 다 지웠습니다.")
	return nil
}
