// Package confirm 은 도구가 telescope 페이지에 글을 쓰기 전에 대화 화면의 사용자에게 되묻는 통로다.
//
// 도구는 대화 화면과 다른 프로세스에서 돌 수 있다(Claude Code 가 띄운 stella mcp). 그래서 대화 화면이
// 이 컴퓨터 안의 소켓을 열고 그 자리를 환경 변수로 넘기면, 도구가 그리로 쓰려는 글을 보내고 답을 기다린다.
// 물을지 말지(이 대화에서 사내 자료를 읽었는지)와 묻는 화면은 대화 화면이 정한다.
package confirm

import (
	"bufio"
	"context"
	"encoding/json"
	"errors"
	"net"
	"os"
	"path/filepath"
)

// Env 는 대화 화면이 연 소켓의 자리를 담는 환경 변수다. 없으면 물을 곳이 없는 실행이다.
const Env = "STELLA_CONFIRM"

// Request 는 쓰려는 글이다.
type Request struct {
	What  string   `json:"what"`  // 무엇을 하려는가. 예: 메모 추가
	Page  string   `json:"page"`  // 어느 페이지인가. 예: 1 「이름」(telescope 페이지)
	Texts []string `json:"texts"` // 서버에 저장될 글
}

type answer struct {
	Allow  bool   `json:"allow"`
	Reason string `json:"reason,omitempty"`
}

// ErrDenied 는 사용자가 올리지 않기로 했다는 뜻이다.
var ErrDenied = errors.New("사용자가 올리지 않기로 했습니다")

// Listen 은 소켓을 열고 요청마다 decide 를 부른다. decide 가 돌려준 reason 은 거절했을 때 도구에 전해진다.
// 돌려주는 path 를 Env 에 넣어 도구에 넘기고, 끝나면 stop 을 부른다.
func Listen(decide func(Request) (allow bool, reason string)) (path string, stop func(), err error) {
	dir, err := os.MkdirTemp("", "stella-")
	if err != nil {
		return "", nil, err
	}
	path = filepath.Join(dir, "s") // 소켓 경로는 길이 제한이 짧다
	ln, err := net.Listen("unix", path)
	if err != nil {
		_ = os.RemoveAll(dir)
		return "", nil, err
	}
	go func() {
		for {
			conn, err := ln.Accept()
			if err != nil {
				return
			}
			go func() {
				defer conn.Close()
				var req Request
				if json.NewDecoder(bufio.NewReader(conn)).Decode(&req) != nil {
					return
				}
				allow, reason := decide(req)
				_ = json.NewEncoder(conn).Encode(answer{Allow: allow, Reason: reason})
			}()
		}
	}()
	return path, func() { _ = ln.Close(); _ = os.RemoveAll(dir) }, nil
}

// Ask 는 대화 화면에 묻고 답을 기다린다. 물을 곳이 없으면(Env 가 비었으면) 그냥 허락한다.
// 물을 곳이 있는데 닿지 못하면 허락하지 않는다.
func Ask(ctx context.Context, req Request) error {
	path := os.Getenv(Env)
	if path == "" {
		return nil
	}
	var d net.Dialer
	conn, err := d.DialContext(ctx, "unix", path)
	if err != nil {
		return errors.New("대화 화면에 확인을 받지 못해 올리지 않았습니다")
	}
	defer conn.Close()
	done := make(chan struct{})
	defer close(done)
	go func() { // 기다리는 동안 멈추면(Ctrl-C) 바로 놓는다
		select {
		case <-ctx.Done():
			_ = conn.Close()
		case <-done:
		}
	}()
	if err := json.NewEncoder(conn).Encode(req); err != nil {
		return errors.New("대화 화면에 확인을 받지 못해 올리지 않았습니다")
	}
	var a answer
	if err := json.NewDecoder(bufio.NewReader(conn)).Decode(&a); err != nil {
		return errors.New("대화 화면에 확인을 받지 못해 올리지 않았습니다")
	}
	if a.Allow {
		return nil
	}
	if a.Reason != "" {
		return errors.New(a.Reason)
	}
	return ErrDenied
}
