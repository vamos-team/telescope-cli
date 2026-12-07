// Package auth 는 telescope 로그인과 토큰 보관을 맡는다. 비밀번호는 저장하지 않는다.
package auth

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"time"

	"stela/internal/api"
	"stela/internal/config"
	"stela/internal/keychain"
)

// tokenName 은 키체인에 두는 토큰의 이름이다.
const tokenName = "access_token"

// ErrExpired 는 저장된 토큰의 만료 시각이 지났을 때다.
var ErrExpired = errors.New("로그인이 만료되었습니다. stela login 을 다시 실행해 주세요")

// now 는 시험에서 바꿔 끼운다.
var now = time.Now

// loginResult 는 POST /api/v1/auth/login 의 data 다(services/auth 의 LoginResponse, UserResponse).
type loginResult struct {
	AccessToken string `json:"accessToken"`
	TokenType   string `json:"tokenType"`
	ExpiresIn   int64  `json:"expiresIn"` // 초
	User        struct {
		ID         int64  `json:"id"`
		EmployeeNo string `json:"employeeNo"`
		Name       string `json:"name"`
		Dept       string `json:"dept"`
		Job        string `json:"job"`
		Role       string `json:"role"`
		Status     string `json:"status"`
	} `json:"user"`
}

// NormalizeServer 는 서버 주소를 다듬는다. https:// 가 없으면 붙이고 끝의 / 를 뗀다.
// http:// 는 localhost 와 127.0.0.1 일 때만 받는다.
func NormalizeServer(server string) (string, error) {
	s := strings.TrimSpace(server)
	if s == "" {
		return "", errors.New("서버 주소를 입력해 주세요")
	}
	if !strings.Contains(s, "://") {
		s = "https://" + s
	}
	u, err := url.Parse(s)
	if err != nil || u.Hostname() == "" {
		return "", errors.New("서버 주소를 알아볼 수 없습니다. 예: https://telescope.example.com")
	}
	if u.User != nil {
		return "", errors.New("서버 주소에 계정 정보를 넣을 수 없습니다")
	}
	switch u.Scheme {
	case "https":
	case "http":
		if h := strings.ToLower(u.Hostname()); h != "localhost" && h != "127.0.0.1" {
			return "", errors.New("http:// 주소는 localhost 나 127.0.0.1 일 때만 쓸 수 있습니다. https:// 주소를 입력해 주세요")
		}
	default:
		return "", errors.New("서버 주소는 https:// 로 시작해야 합니다")
	}
	if u.RawQuery != "" || u.Fragment != "" {
		return "", errors.New("서버 주소에는 ? 나 # 뒤의 내용을 넣을 수 없습니다")
	}
	return u.Scheme + "://" + strings.ToLower(u.Host) + strings.TrimRight(u.Path, "/"), nil
}

// Login 은 사번과 비밀번호로 로그인하고 토큰을 키체인에, 나머지를 설정에 넣는다.
func Login(ctx context.Context, cfg *config.Config, server, employeeNo, password string) error {
	if cfg == nil {
		return errors.New("설정을 읽지 못해 로그인할 수 없습니다")
	}
	base, err := NormalizeServer(server)
	if err != nil {
		return err
	}
	employeeNo = strings.TrimSpace(employeeNo)
	if employeeNo == "" || password == "" {
		return errors.New("사번과 비밀번호를 모두 입력해 주세요")
	}
	var res loginResult
	body := map[string]string{"employeeNo": employeeNo, "password": password}
	c := api.New(base, nil)
	// 비밀번호가 다른 주소로 다시 보내지지 않게 리다이렉트를 따라가지 않는다.
	c.HTTP.CheckRedirect = func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }
	if err := c.Do(ctx, http.MethodPost, "/api/v1/auth/login", nil, body, &res); err != nil {
		return err
	}
	if res.AccessToken == "" {
		return errors.New("서버에서 로그인 결과를 받지 못했습니다. 서버 주소가 맞는지 확인해 주세요")
	}
	if err := keychain.Set(tokenName, res.AccessToken); err != nil {
		return err
	}
	old := *cfg
	no := res.User.EmployeeNo
	if no == "" {
		no = employeeNo
	}
	// 서버나 사람이 바뀌면 보던 캔버스는 잊는다.
	if cfg.Server != base || cfg.EmployeeNo != no {
		cfg.CanvasID = ""
	}
	cfg.Server = base
	cfg.EmployeeNo = no
	cfg.UserName = res.User.Name
	cfg.ExpiresAt = 0
	if res.ExpiresIn > 0 {
		cfg.ExpiresAt = now().Unix() + res.ExpiresIn
	}
	if err := cfg.Save(); err != nil {
		// 설정을 쓰지 못하면 토큰도 남기지 않는다.
		*cfg = old
		_ = keychain.Delete(tokenName)
		return errors.New("로그인 정보를 설정 파일에 저장하지 못했습니다. 설정 폴더에 쓸 수 있는지 확인해 주세요")
	}
	return nil
}

// Logout 은 토큰을 지우고 설정의 로그인 정보를 비운다. 서버 주소는 남긴다(서버에는 로그아웃 호출이 없다).
func Logout(cfg *config.Config) error {
	if cfg == nil {
		return errors.New("설정을 읽지 못해 로그아웃할 수 없습니다")
	}
	if err := keychain.Delete(tokenName); err != nil && !errors.Is(err, keychain.ErrNotFound) {
		return err
	}
	cfg.EmployeeNo = ""
	cfg.UserName = ""
	cfg.ExpiresAt = 0
	cfg.CanvasID = ""
	if err := cfg.Save(); err != nil {
		return errors.New("로그아웃은 했지만 설정 파일을 고치지 못했습니다. 설정 폴더에 쓸 수 있는지 확인해 주세요")
	}
	return nil
}

// TokenSource 는 api.Client 의 Token 으로 쓸 함수를 만든다.
func TokenSource(cfg *config.Config) func() (string, error) {
	return func() (string, error) {
		tok, err := keychain.Get(tokenName)
		if err != nil || tok == "" {
			return "", api.ErrNotLoggedIn
		}
		if cfg != nil && cfg.ExpiresAt > 0 && now().Unix() >= cfg.ExpiresAt {
			return "", ErrExpired
		}
		return tok, nil
	}
}

// Explain 은 오류를 사용자에게 보일 한국어 한 줄로 바꾼다. 서버 오류 코드는 끝에 남긴다.
func Explain(err error) string {
	if err == nil {
		return ""
	}
	if errors.Is(err, api.ErrNotLoggedIn) || errors.Is(err, ErrExpired) {
		return err.Error()
	}
	if errors.Is(err, context.Canceled) {
		return "요청을 취소했습니다"
	}
	var e *api.Error
	if !errors.As(err, &e) {
		var ue *url.Error
		if errors.As(err, &ue) {
			if ue.Timeout() {
				return "telescope 서버가 제때 답하지 않았습니다. 잠시 후 다시 시도해 주세요"
			}
			return "telescope 서버에 연결하지 못했습니다. 서버 주소와 네트워크를 확인해 주세요"
		}
		return err.Error()
	}
	msg := ""
	switch e.Code {
	case "A001":
		msg = "사번 또는 비밀번호가 올바르지 않습니다. 다시 확인해 주세요"
	case "A002":
		msg = "로그인 정보를 확인할 수 없습니다. stela login 을 다시 실행해 주세요"
	case "A003":
		msg = "로그인이 만료되었습니다. stela login 을 다시 실행해 주세요"
	case "A004":
		msg = "이 작업을 할 권한이 없습니다"
	case "A005":
		msg = "이미 가입된 사번입니다"
	case "A006":
		msg = "로그인을 여러 번 실패해 잠시 잠겼습니다. " + waitText(e.RetryAfter) + " 다시 시도해 주세요"
	case "A007":
		msg = "관리자 승인을 기다리고 있습니다. 승인된 뒤에 로그인할 수 있습니다"
	case "A008":
		msg = "가입이 거절되었습니다. telescope 화면에서 같은 사번으로 다시 가입 신청할 수 있습니다"
	case "A009":
		msg = "이용이 중지된 계정입니다. telescope 화면에서 같은 사번으로 다시 가입 신청할 수 있습니다"
	case "A010":
		msg = "지금 회원 상태에서는 할 수 없는 작업입니다"
	case "":
		switch {
		case e.Status == http.StatusUnauthorized:
			return "로그인 정보를 확인할 수 없습니다. stela login 을 다시 실행해 주세요 (HTTP 401)"
		case e.Status == http.StatusNotFound:
			return "서버에서 요청한 주소를 찾지 못했습니다. 서버 주소가 맞는지 확인해 주세요 (HTTP 404)"
		case e.Status >= 500:
			return fmt.Sprintf("telescope 서버에 문제가 생겼습니다. 잠시 후 다시 시도해 주세요 (HTTP %d)", e.Status)
		}
		return fmt.Sprintf("서버가 요청을 받아들이지 않았습니다 (HTTP %d)", e.Status)
	default:
		// 서버가 준 글은 한 줄로 만든다.
		msg = strings.TrimRight(strings.Join(strings.Fields(e.Message), " "), ".")
		if msg == "" {
			msg = "서버가 요청을 받아들이지 않았습니다"
		}
	}
	return msg + " (" + e.Code + ")"
}

// waitText 는 Retry-After(초)를 "약 3분 20초 뒤에" 같은 말로 바꾼다.
func waitText(retryAfter string) string {
	sec, err := strconv.Atoi(strings.TrimSpace(retryAfter))
	if err != nil || sec <= 0 {
		return "잠시 후"
	}
	m, s := sec/60, sec%60
	switch {
	case m == 0:
		return fmt.Sprintf("%d초 뒤에", s)
	case s == 0:
		return fmt.Sprintf("%d분 뒤에", m)
	}
	return fmt.Sprintf("%d분 %d초 뒤에", m, s)
}
