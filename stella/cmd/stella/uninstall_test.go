package main

import (
	"bufio"
	"bytes"
	"io"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"stella/internal/config"
	"stella/internal/keychain"
)

// fakeKeychain 은 security 명령 대신 쓰는 키체인이다. 서비스마다 계정 이름을 적어 둔다.
func fakeKeychain(t *testing.T, items map[string][]string) map[string][]string {
	old := keychain.Run
	t.Cleanup(func() { keychain.Run = old })
	keychain.Run = func(args ...string) (string, error) {
		var svc, acct string
		for i := 1; i+1 < len(args); i++ {
			switch args[i] {
			case "-s":
				svc = args[i+1]
			case "-a":
				acct = args[i+1]
			}
		}
		list := items[svc]
		at := -1
		for i, a := range list {
			if acct == "" || a == acct {
				at = i
				break
			}
		}
		switch args[0] {
		case "find-generic-password":
			if at < 0 {
				return "", os.ErrNotExist
			}
			return "값", nil
		case "delete-generic-password":
			if at < 0 {
				return "", os.ErrNotExist
			}
			items[svc] = append(list[:at:at], list[at+1:]...)
			return "", nil
		case "add-generic-password":
			if at < 0 {
				items[svc] = append(list, acct)
			}
			return "", nil
		}
		return "", os.ErrInvalid
	}
	return items
}

func write(t *testing.T, path, body string) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(path), 0o700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, []byte(body), 0o600); err != nil {
		t.Fatal(err)
	}
}

func exists(path string) bool { _, err := os.Lstat(path); return err == nil }

// testPlace 는 임시 폴더에 stella 가 남기는 것을 흉내 내어 만든다.
func testPlace(t *testing.T) uninstallPlace {
	root := t.TempDir()
	p := uninstallPlace{
		home:       root,
		configFile: filepath.Join(root, ".config", "stella", "config.json"),
		oldConfigs: []string{filepath.Join(root, ".config", "stela"), filepath.Join(root, ".config", "telescope-cli")},
		caches:     []string{filepath.Join(root, "Caches", "stella"), filepath.Join(root, "Caches", "stela")},
		reports:    filepath.Join(root, "Documents", "stella"),
		claude:     filepath.Join(root, ".claude"),
	}
	t.Setenv("STELLA_CONFIG", p.configFile)
	write(t, p.configFile, `{"server":""}`)
	write(t, filepath.Join(root, ".config", "stella", "pages", ".trash", "L1-20261215", "L1.json"), "{}")
	write(t, filepath.Join(root, ".config", "stela", "config.json"), "{}")
	write(t, filepath.Join(root, "Caches", "stella", "canvas-3.json"), "{}")
	write(t, filepath.Join(p.reports, "2026-12-14 보고서.html"), "<html>")
	write(t, filepath.Join(p.reports, "2026-12-14 보고서 (2).html"), "<html>")
	write(t, filepath.Join(p.reports, "메모.txt"), "사용자가 둔 파일")
	// stella 가 띄운 대화(도구를 부름)와, 사용자가 stella 코드를 이야기한 대화(글 안에 인용만 됨)
	write(t, filepath.Join(p.claude, "projects", "-a", "s1.jsonl"), `{"type":"tool_use","name":"mcp__stella__search_documents"}`)
	write(t, filepath.Join(p.claude, "projects", "-a", "s1", "tool-results", "x.txt"), "결과")
	write(t, filepath.Join(p.claude, "projects", "-a", "s2.jsonl"), `{"text":"{\"name\":\"mcp__stella__search_documents\"}"}`)
	return p
}

func noBrew(t *testing.T) *int {
	calls := 0
	old := brewUninstall
	brewUninstall = func(io.Writer) error { calls++; return nil }
	t.Cleanup(func() { brewUninstall = old })
	return &calls
}

func TestUninstallAsksAndRemoves(t *testing.T) {
	p := testPlace(t)
	kc := fakeKeychain(t, map[string][]string{"stella": {"access_token", "refresh_token", "api-key"}, "telescope-cli": {"TELE_DART_KEY"}})
	brew := noBrew(t)
	var out bytes.Buffer
	// 보고서는 지우고, 대화 기록은 남긴다
	in := bufio.NewReader(strings.NewReader("y\nn\n지우기\n"))
	if err := uninstall(&out, in, true, false, p, &config.Config{}, true, "/x/stella"); err != nil {
		t.Fatalf("%v\n%s", err, out.String())
	}
	for _, gone := range []string{filepath.Dir(p.configFile), p.oldConfigs[0], p.caches[0], filepath.Join(p.reports, "2026-12-14 보고서.html"), filepath.Join(p.reports, "2026-12-14 보고서 (2).html")} {
		if exists(gone) {
			t.Errorf("남았습니다: %s", gone)
		}
	}
	for _, kept := range []string{filepath.Join(p.reports, "메모.txt"), filepath.Join(p.claude, "projects", "-a", "s1.jsonl"), filepath.Join(p.claude, "projects", "-a", "s2.jsonl")} {
		if !exists(kept) {
			t.Errorf("지우면 안 됩니다: %s", kept)
		}
	}
	for svc, list := range kc {
		if len(list) > 0 {
			t.Errorf("키체인 %s 에 남았습니다: %v", svc, list)
		}
	}
	if *brew != 1 {
		t.Errorf("brew uninstall 을 %d번 불렀습니다", *brew)
	}
	got := out.String()
	for _, want := range []string{"보고서 2개(~/Documents/stella, 12B)도 지울까요?", "대화 기록 1개(64B)도 지울까요?", "telescope 서버의 페이지와 메모", "✓ 지웠습니다: 키체인의 로그인 정보와 API 키", "✓ 다 지웠습니다."} {
		if !strings.Contains(got, want) {
			t.Errorf("화면에 %q 가 없습니다:\n%s", want, got)
		}
	}
}

func TestUninstallCancelKeepsEverything(t *testing.T) {
	p := testPlace(t)
	kc := fakeKeychain(t, map[string][]string{"stella": {"access_token"}})
	brew := noBrew(t)
	var out bytes.Buffer
	if err := uninstall(&out, bufio.NewReader(strings.NewReader("y\ny\n아니요\n")), true, false, p, &config.Config{}, true, ""); err != nil {
		t.Fatal(err)
	}
	if !exists(p.configFile) || !exists(filepath.Join(p.reports, "2026-12-14 보고서.html")) || len(kc["stella"]) != 1 || *brew != 0 {
		t.Errorf("그만두었는데 지웠습니다:\n%s", out.String())
	}
	if !strings.Contains(out.String(), "지우지 않았습니다.") {
		t.Errorf("화면:\n%s", out.String())
	}
}

// 터미널이 아니면 --yes 가 있어야 지우고, 그때는 보고서와 stella 대화 기록까지 지운다.
func TestUninstallWithoutTerminal(t *testing.T) {
	p := testPlace(t)
	fakeKeychain(t, map[string][]string{})
	noBrew(t)
	var out bytes.Buffer
	if err := uninstall(&out, bufio.NewReader(strings.NewReader("")), false, false, p, &config.Config{}, false, ""); err == nil || !exists(p.configFile) {
		t.Fatalf("확인 없이 지웠습니다: %v", err)
	}
	out.Reset()
	if err := uninstall(&out, bufio.NewReader(strings.NewReader("")), false, true, p, &config.Config{}, false, filepath.Join(p.home, "bin", "stella")); err != nil {
		t.Fatalf("%v\n%s", err, out.String())
	}
	s1 := filepath.Join(p.claude, "projects", "-a", "s1")
	if exists(s1+".jsonl") || exists(s1) || !exists(filepath.Join(p.claude, "projects", "-a", "s2.jsonl")) {
		t.Errorf("stella 대화 기록만 골라 지워야 합니다")
	}
	if !strings.Contains(out.String(), "이 실행 파일(~/bin/stella)은 직접 설치한 것이라 지우지 않습니다") {
		t.Errorf("화면:\n%s", out.String())
	}
}

// STELLA_CONFIG 로 정한 폴더에는 다른 파일이 있을 수 있어 stella 의 것만 지운다.
func TestUninstallOwnConfigFolder(t *testing.T) {
	p := testPlace(t)
	p.ownConfig = true
	other := filepath.Join(filepath.Dir(p.configFile), "다른 파일.txt")
	write(t, other, "x")
	fakeKeychain(t, map[string][]string{})
	noBrew(t)
	var out bytes.Buffer
	if err := uninstall(&out, nil, false, true, p, &config.Config{}, false, ""); err != nil {
		t.Fatal(err)
	}
	if exists(p.configFile) || exists(filepath.Join(filepath.Dir(p.configFile), "pages")) || !exists(other) {
		t.Errorf("stella 의 것만 지워야 합니다")
	}
}

func TestUninstallNothingLeft(t *testing.T) {
	root := t.TempDir()
	fakeKeychain(t, map[string][]string{})
	var out bytes.Buffer
	p := uninstallPlace{home: root, configFile: filepath.Join(root, "없음", "config.json"), reports: filepath.Join(root, "없음2")}
	if err := uninstall(&out, nil, false, false, p, &config.Config{}, false, ""); err != nil || !strings.Contains(out.String(), "지울 것이 없습니다") {
		t.Errorf("%v\n%s", err, out.String())
	}
}

// 조각 사이에 걸친 표시도 찾는다.
func TestFileHasAcrossChunks(t *testing.T) {
	path := filepath.Join(t.TempDir(), "s.jsonl")
	body := strings.Repeat("a", 1<<20-5) + string(sessionMark) + strings.Repeat("b", 10)
	write(t, path, body)
	if !fileHas(path, sessionMark) {
		t.Error("조각 사이의 표시를 놓쳤습니다")
	}
	write(t, path, strings.Repeat("a", 3<<20))
	if fileHas(path, sessionMark) {
		t.Error("없는 표시를 찾았습니다")
	}
}
