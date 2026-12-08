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

// ErrNotLoggedIn 은 저장된 토큰이 없을 때다. stella login 을 안내한다.
var ErrNotLoggedIn = errors.New("로그인이 필요합니다. stella login 을 실행해 주세요")

// UserAgent 는 모든 요청에 붙는 이름이다.
var UserAgent = "stella"

// telescope 는 페이지 변경을 보낸 곳을 이 헤더로 구분한다(브라우저는 web). 이 도구의 예전 이름인 "stela" 로 정해져 있어,
// 이름을 stella 로 바꾼 뒤에도 값은 그대로 보낸다. 바꾸면 telescope 가 브라우저에서 한 변경으로 기록한다.
const (
	sourceHeader = "X-Client-Source"
	sourceValue  = "stela"
)

// Client 는 한 서버에 대한 호출기다. Token 이 nil 이거나 빈 글을 주면 인증 헤더 없이 부른다.
type Client struct {
	BaseURL string // 예: https://host  (뒤에 /api/v1 을 붙이지 않는다)
	Token   func() (string, error)
	// Renew 는 서버가 토큰이 만료되었다고 답했을 때(A003) 새 토큰을 받아 온다. old 는 방금 거절된 토큰이다.
	// nil 이면 다시 시도하지 않는다.
	Renew func(old string) (string, error)
	HTTP  *http.Client
}

// New 는 기본 시간 제한(60초)을 가진 호출기를 만든다.
func New(baseURL string, token func() (string, error)) *Client {
	return &Client{BaseURL: strings.TrimRight(baseURL, "/"), Token: token, HTTP: &http.Client{Timeout: 60 * time.Second}}
}

// send 는 요청을 한 번 보내고 봉투를 돌려준다. 서버가 거절하면 *Error 다.
func (c *Client) send(ctx context.Context, method, u string, payload []byte, tok string) (*envelope, error) {
	var rd io.Reader
	if payload != nil {
		rd = bytes.NewReader(payload)
	}
	req, err := http.NewRequestWithContext(ctx, method, u, rd)
	if err != nil {
		return nil, err
	}
	if payload != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	req.Header.Set("Accept", "application/json")
	req.Header.Set("User-Agent", UserAgent)
	req.Header.Set(sourceHeader, sourceValue)
	if tok != "" {
		req.Header.Set("Authorization", "Bearer "+tok)
	}
	hc := c.HTTP
	if hc == nil {
		hc = http.DefaultClient
	}
	resp, err := hc.Do(req)
	if err != nil {
		return nil, fmt.Errorf("telescope 서버에 연결하지 못했습니다: %w", err)
	}
	defer resp.Body.Close()
	raw, err := io.ReadAll(io.LimitReader(resp.Body, 32<<20))
	if err != nil {
		return nil, err
	}
	var env envelope
	_ = json.Unmarshal(raw, &env)
	if resp.StatusCode >= 400 || env.Error != nil {
		e := &Error{Status: resp.StatusCode, RetryAfter: resp.Header.Get("Retry-After"), Data: env.Data}
		if env.Error != nil {
			e.Code, e.Message = env.Error.Code, env.Error.Message
		}
		return nil, e
	}
	return &env, nil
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
	var payload []byte
	if body != nil {
		b, err := json.Marshal(body)
		if err != nil {
			return err
		}
		payload = b
	}
	tok := ""
	if c.Token != nil {
		t, err := c.Token()
		if err != nil {
			return err
		}
		tok = t
	}
	env, err := c.send(ctx, method, u, payload, tok)
	var e *Error
	if errors.As(err, &e) && e.Status == http.StatusUnauthorized && e.Code == "A003" && c.Renew != nil && tok != "" {
		// 만료 시각을 잘못 알고 있었던 경우다. 새 토큰을 받아 한 번만 다시 보낸다.
		t, rerr := c.Renew(tok)
		if rerr != nil {
			return rerr
		}
		env, err = c.send(ctx, method, u, payload, t)
	}
	if err != nil {
		return err
	}
	if out == nil {
		return nil
	}
	if len(env.Data) == 0 || string(env.Data) == "null" {
		return nil
	}
	return json.Unmarshal(env.Data, out)
}
