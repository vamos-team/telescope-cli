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
	out, err := exec.Command("/usr/bin/security", args...).Output()
	return string(out), err
}

func Get(name string) (string, error) {
	out, err := Run("find-generic-password", "-s", service, "-a", name, "-w")
	if err != nil {
		return "", ErrNotFound
	}
	return strings.TrimSpace(out), nil
}

// Set 은 값을 넣거나 바꾼다. 값이 잠깐 프로세스 인자로 보이는 것은 받아들인다.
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
