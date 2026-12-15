// Package keychain 은 비밀 값을 macOS 키체인에 두고 읽는다. 값은 파일이나 로그에 쓰지 않는다.
package keychain

import (
	"errors"
	"os/exec"
	"runtime"
	"strings"
)

const service = "stella"

// oldService 는 이 도구의 예전 이름이다. 그 이름으로 넣어 둔 값이 있으면 처음 읽을 때 새 이름으로 옮긴다.
const oldService = "stela"

// ErrNotFound 는 그 이름의 값이 없을 때다.
var ErrNotFound = errors.New("키체인에 값이 없습니다")

// Run 은 security 명령을 부른다. 시험에서 바꿔 끼운다.
var Run = func(args ...string) (string, error) {
	if runtime.GOOS != "darwin" {
		return "", errors.New("키체인은 macOS 에서만 씁니다")
	}
	if len(args) > 0 && args[0] == "add-generic-password" {
		// 넣을 값이 다른 사용자의 프로세스 목록에 보이지 않게, 인자가 아니라 표준 입력으로 넘긴다.
		line, err := quote(args)
		if err != nil {
			return "", err
		}
		cmd := exec.Command("/usr/bin/security", "-i")
		cmd.Stdin = strings.NewReader(line + "\n")
		out, err := cmd.Output()
		return string(out), err
	}
	out, err := exec.Command("/usr/bin/security", args...).Output()
	return string(out), err
}

// quote 는 인자들을 security -i 가 읽는 한 줄로 만든다. 줄을 깨뜨릴 수 있는 글자가 든 값은 받지 않는다.
func quote(args []string) (string, error) {
	parts := make([]string, len(args))
	for i, a := range args {
		if strings.ContainsFunc(a, func(r rune) bool { return r < 0x20 || r == 0x7f || r == '"' || r == '\\' }) {
			return "", errors.New("키체인에 넣을 수 없는 글자가 들어 있습니다")
		}
		parts[i] = `"` + a + `"`
	}
	return strings.Join(parts, " "), nil
}

func Get(name string) (string, error) {
	out, err := Run("find-generic-password", "-s", service, "-a", name, "-w")
	if err == nil {
		return strings.TrimSpace(out), nil
	}
	// 예전 이름으로 넣어 둔 값이 있으면 새 이름으로 옮기고 예전 것은 지운다. 다시 로그인하지 않아도 되게 한다.
	old, oerr := Run("find-generic-password", "-s", oldService, "-a", name, "-w")
	v := strings.TrimSpace(old)
	if oerr != nil || v == "" {
		return "", ErrNotFound
	}
	if Set(name, v) == nil {
		_, _ = Run("delete-generic-password", "-s", oldService, "-a", name)
	}
	return v, nil
}

// Set 은 값을 넣거나 바꾼다.
func Set(name, value string) error {
	_, err := Run("add-generic-password", "-U", "-s", service, "-a", name, "-w", value)
	if err != nil {
		return errors.New("키체인에 저장하지 못했습니다")
	}
	return nil
}

func Delete(name string) error {
	// 예전 이름으로 남은 값도 지운다. 남겨 두면 다음에 읽을 때 되살아난다.
	_, _ = Run("delete-generic-password", "-s", oldService, "-a", name)
	_, err := Run("delete-generic-password", "-s", service, "-a", name)
	if err != nil {
		return ErrNotFound
	}
	return nil
}

// Services 는 이 도구가 키체인에 값을 둔 서비스 이름이다. 지금 이름, 예전 Go 판의 이름(stela),
// 더 예전 Python 판(tele)의 이름(telescope-cli) 순서다. stella uninstall 이 모두 지운다.
var Services = []string{service, oldService, "telescope-cli"}

// Has 는 그 서비스 이름으로 넣어 둔 값이 하나라도 있는지다. 값은 읽지 않는다.
func Has(svc string) bool {
	_, err := Run("find-generic-password", "-s", svc)
	return err == nil
}

// DeleteService 는 그 서비스 이름으로 넣어 둔 값을 모두 지우고, 지운 수를 돌려준다.
func DeleteService(svc string) int {
	n := 0
	for n < 100 { // security 는 한 번에 하나씩 지운다. 지울 것이 없으면 오류로 끝난다
		if _, err := Run("delete-generic-password", "-s", svc); err != nil {
			break
		}
		n++
	}
	return n
}
