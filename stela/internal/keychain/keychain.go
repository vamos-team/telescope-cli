// Package keychain 은 비밀 값을 macOS 키체인에 두고 읽는다. 값은 파일이나 로그에 쓰지 않는다.
package keychain

import (
	"errors"
	"os/exec"
	"runtime"
	"strings"
)

const service = "stela"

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
	if err != nil {
		return "", ErrNotFound
	}
	return strings.TrimSpace(out), nil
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
	_, err := Run("delete-generic-password", "-s", service, "-a", name)
	if err != nil {
		return ErrNotFound
	}
	return nil
}
