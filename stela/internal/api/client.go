// Package api 는 telescope 공개 API(/api/v1/...)를 부르는 바탕이다.
// 응답은 {"data": ..., "error": {"code": ..., "message": ...}} 모양이다.
package api

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"strings"
	"time"
)

// Error 는 서버가 돌려준 실패다. Code 는 A001, F002, K003 같은 서버의 오류 코드다.
type Error struct {
	Status     int
	Code       string
	Message    string
	RetryAfter string          // 429일 때의 Retry-After 헤더
	Data       json.RawMessage // 실패와 함께 온 data(예: 충돌 때의 현재 판)
}

func (e *Error) Error() string {
	if e.Code != "" {
		return fmt.Sprintf("%s (%s)", e.Message, e.Code)
	}
	return fmt.Sprintf("서버가 %d 로 답했습니다", e.Status)
}

// IsCode 는 err 가 그 오류 코드의 서버 실패인지 본다.
func IsCode(err error, code string) bool {
	var e *Error
	return errors.As(err, &e) && e.Code == code
}

// ErrNotLoggedIn 은 저장된 토큰이 없을 때다. stela login 을 안내한다.
var ErrNotLoggedIn = errors.New("로그인이 필요합니다. stela login 을 실행해 주세요")

// UserAgent 는 모든 요청에 붙는 이름이다. telescope 쪽에서 브라우저가 아니라 stela 가 보낸 요청임을 알아볼 수 있게 한다.
var UserAgent = "stela"

// Client 는 한 서버에 대한 호출기다. Token 이 nil 이거나 빈 글을 주면 인증 헤더 없이 부른다.
type Client struct {
	BaseURL string // 예: https://host  (뒤에 /api/v1 을 붙이지 않는다)
	Token   func() (string, error)
	HTTP    *http.Client
}

// New 는 기본 시간 제한(60초)을 가진 호출기를 만든다.
func New(baseURL string, token func() (string, error)) *Client {
	return &Client{BaseURL: strings.TrimRight(baseURL, "/"), Token: token, HTTP: &http.Client{Timeout: 60 * time.Second}}
}

type envelope struct {
	Data  json.RawMessage `json:"data"`
	Error *struct {
		Code    string `json:"code"`
		Message string `json:"message"`
	} `json:"error"`
}

// Do 는 path(예: "/api/v1/filings/search")를 부르고 data 를 out 에 푼다.
// query 와 body 는 nil 일 수 있다. out 이 nil 이면 data 를 버린다.
func (c *Client) Do(ctx context.Context, method, path string, query url.Values, body, out any) error {
	u := c.BaseURL + path
	if len(query) > 0 {
		u += "?" + query.Encode()
	}
	var rd io.Reader
	if body != nil {
		b, err := json.Marshal(body)
		if err != nil {
			return err
		}
		rd = bytes.NewReader(b)
	}
	req, err := http.NewRequestWithContext(ctx, method, u, rd)
	if err != nil {
		return err
	}
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	req.Header.Set("Accept", "application/json")
	req.Header.Set("User-Agent", UserAgent)
	if c.Token != nil {
		tok, err := c.Token()
		if err != nil {
			return err
		}
		if tok != "" {
			req.Header.Set("Authorization", "Bearer "+tok)
		}
	}
	hc := c.HTTP
	if hc == nil {
		hc = http.DefaultClient
	}
	resp, err := hc.Do(req)
	if err != nil {
		return fmt.Errorf("telescope 서버에 연결하지 못했습니다: %w", err)
	}
	defer resp.Body.Close()
	raw, err := io.ReadAll(io.LimitReader(resp.Body, 32<<20))
	if err != nil {
		return err
	}
	var env envelope
	_ = json.Unmarshal(raw, &env)
	if resp.StatusCode >= 400 || env.Error != nil {
		e := &Error{Status: resp.StatusCode, RetryAfter: resp.Header.Get("Retry-After"), Data: env.Data}
		if env.Error != nil {
			e.Code, e.Message = env.Error.Code, env.Error.Message
		}
		return e
	}
	if out == nil {
		return nil
	}
	if len(env.Data) == 0 || string(env.Data) == "null" {
		return nil
	}
	return json.Unmarshal(env.Data, out)
}
