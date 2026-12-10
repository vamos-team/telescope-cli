// Package auth 는 telescope 로그인과 토큰 보관을 맡는다. 비밀번호는 저장하지 않는다.
package auth

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"

	"stella/internal/api"
	"stella/internal/config"
	"stella/internal/keychain"
)

// 키체인에 두는 값의 이름이다. keepName 은 비밀번호 없이 토큰을 다시 받을 때 쓰는 로그인 유지 토큰이다.
const (
	tokenName = "access_token"
	keepName  = "refresh_token"
)

// margin 은 만료 직전에 보낸 요청이 거절되지 않게 미리 새로 받는 여유(초)다.
const margin = 60

// ErrExpired 는 로그인 유지 기한까지 지나 비밀번호로 다시 로그인해야 할 때다.
var ErrExpired = errors.New("로그인이 만료되었습니다. stella login 을 다시 실행해 주세요")

// now 는 시험에서 바꿔 끼운다.
var now = time.Now

// loginResult 는 POST /api/v1/auth/login 의 data 다(services/auth 의 LoginResponse, UserResponse).
type loginResult struct {
	AccessToken string `json:"accessToken"`
	TokenType   string `json:"tokenType"`
	ExpiresIn   int64  `json:"expiresIn"` // 초
	// 로그인 유지 토큰과 그 유효 기간(초). 한 번 쓰면 서버가 지우고 새것을 준다.
	RefreshToken     string `json:"refreshToken"`
	RefreshExpiresIn int64  `json:"refreshExpiresIn"`
	User             struct {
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
	c := noRedirect(base, 60*time.Second)
	if err := c.Do(ctx, http.MethodPost, "/api/v1/auth/login", nil, body, &res); err != nil {
		return err
	}
	if res.AccessToken == "" {
		return errors.New("서버에서 로그인 결과를 받지 못했습니다. 서버 주소가 맞는지 확인해 주세요")
	}
	// 다른 stella 가 토큰을 새로 받는 중이면 끝나기를 기다렸다가 쓴다. 섞이면 토큰과 설정이 서로 다른 사람 것이 된다.
	unlock := lock()
	defer unlock()
	if kept, err := store(&res); err != nil {
		return err
	} else if !kept {
		res.RefreshToken = ""
	}
	old := *cfg
	no := res.User.EmployeeNo
	if no == "" {
		no = employeeNo
	}
	// 서버나 사람이 바뀌면 보던 페이지는 잊는다.
	if cfg.Server != base || cfg.EmployeeNo != no {
		cfg.CanvasID = ""
	}
	cfg.Server = base
	cfg.EmployeeNo = no
	cfg.UserName = res.User.Name
	cfg.ExpiresAt, cfg.KeepUntil = until(&res)
	if err := cfg.Save(); err != nil {
		// 설정을 쓰지 못하면 토큰도 남기지 않는다.
		*cfg = old
		_ = keychain.Delete(tokenName)
		_ = keychain.Delete(keepName)
		return errors.New("로그인 정보를 설정 파일에 저장하지 못했습니다. 설정 폴더에 쓸 수 있는지 확인해 주세요")
	}
	return nil
}

// store 는 받은 토큰을 키체인에 넣는다. kept 는 유지 토큰까지 넣었는지다.
// 유지 토큰은 한 번만 쓸 수 있어 잃지 않도록 먼저 넣고, 넣지 못해도 방금 받은 접속 토큰은 쓸 수 있게 한다.
func store(res *loginResult) (kept bool, err error) {
	if res.RefreshToken != "" {
		kept = keychain.Set(keepName, res.RefreshToken) == nil || keychain.Set(keepName, res.RefreshToken) == nil
	}
	if !kept {
		// 예전 유지 토큰이 남아 있으면 서버에서는 이미 못 쓰는 값이다.
		_ = keychain.Delete(keepName)
	}
	return kept, keychain.Set(tokenName, res.AccessToken)
}

// until 은 토큰 만료 시각과 로그인 유지 기한을 유닉스 초로 돌려준다. 서버가 주지 않은 값은 0 이다.
func until(res *loginResult) (expiresAt, keepUntil int64) {
	if res.ExpiresIn > 0 {
		expiresAt = now().Unix() + res.ExpiresIn
	}
	if res.RefreshToken != "" && res.RefreshExpiresIn > 0 {
		keepUntil = now().Unix() + res.RefreshExpiresIn
	}
	return
}

// noRedirect 는 비밀 값이 다른 주소로 다시 보내지지 않게 리다이렉트를 따라가지 않는 호출기를 만든다.
func noRedirect(base string, timeout time.Duration) *api.Client {
	c := api.New(base, nil)
	c.HTTP.Timeout = timeout
	c.HTTP.CheckRedirect = func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }
	return c
}

// Logout 은 서버에 유지 토큰을 지워 달라고 하고, 토큰을 지우고 설정의 로그인 정보를 비운다. 서버 주소는 남긴다.
// 서버에 닿지 못해도 이 컴퓨터의 값은 지운다.
func Logout(cfg *config.Config) error {
	if cfg == nil {
		return errors.New("설정을 읽지 못해 로그아웃할 수 없습니다")
	}
	unlock := lock()
	defer unlock()
	if rt, err := keychain.Get(keepName); err == nil && rt != "" && cfg.Server != "" {
		ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		_ = noRedirect(cfg.Server, 10*time.Second).Do(ctx, http.MethodPost, "/api/v1/auth/logout", nil, map[string]string{"refreshToken": rt}, nil)
		cancel()
	}
	if err := keychain.Delete(keepName); err != nil && !errors.Is(err, keychain.ErrNotFound) {
		return err
	}
	if err := keychain.Delete(tokenName); err != nil && !errors.Is(err, keychain.ErrNotFound) {
		return err
	}
	for _, name := range []string{keepName, tokenName} {
		if v, err := keychain.Get(name); err == nil && v != "" {
			return errors.New("키체인에서 로그인 정보를 지우지 못했습니다. 키체인 잠금을 풀고 다시 로그아웃해 주세요")
		}
	}
	cfg.EmployeeNo = ""
	cfg.UserName = ""
	cfg.ExpiresAt = 0
	cfg.KeepUntil = 0
	cfg.CanvasID = ""
	if err := cfg.Save(); err != nil {
		return errors.New("로그아웃은 했지만 설정 파일을 고치지 못했습니다. 설정 폴더에 쓸 수 있는지 확인해 주세요")
	}
	return nil
}

// TokenSource 는 api.Client 의 Token 으로 쓸 함수를 만든다. 토큰이 곧 만료되면 유지 토큰으로 새로 받아 돌려준다.
func TokenSource(cfg *config.Config) func() (string, error) {
	return func() (string, error) {
		tok, err := keychain.Get(tokenName)
		if err != nil || tok == "" {
			return "", api.ErrNotLoggedIn
		}
		if cfg == nil || cfg.ExpiresAt == 0 || now().Unix() < cfg.ExpiresAt-margin {
			return tok, nil
		}
		return renew(cfg, "")
	}
}

// Renewer 는 api.Client 의 Renew 로 쓸 함수를 만든다. 서버가 토큰이 만료되었다고 답했을 때 불린다.
func Renewer(cfg *config.Config) func(old string) (string, error) {
	return func(old string) (string, error) {
		if cfg == nil || old == "" {
			return "", ErrExpired
		}
		return renew(cfg, old)
	}
}

var mu sync.Mutex

// lock 은 stella 가 여러 개 떠 있어도 토큰을 한 번에 하나만 새로 받게 한다. 유지 토큰은 한 번만 쓸 수 있어서,
// 대화 화면과 도구 서버가 동시에 쓰면 한쪽이 로그인이 끊긴다. 잠금 파일을 못 만들면 이 프로세스 안에서만 막는다.
func lock() (unlock func()) {
	mu.Lock()
	p := filepath.Join(filepath.Dir(config.Path()), "login.lock")
	_ = os.MkdirAll(filepath.Dir(p), 0o700)
	f, err := os.OpenFile(p, os.O_CREATE|os.O_RDWR, 0o600)
	if err != nil {
		return mu.Unlock
	}
	if err := syscall.Flock(int(f.Fd()), syscall.LOCK_EX); err != nil {
		f.Close()
		return mu.Unlock
	}
	return func() {
		_ = syscall.Flock(int(f.Fd()), syscall.LOCK_UN)
		f.Close()
		mu.Unlock()
	}
}

// renew 는 유지 토큰으로 새 토큰을 받는다. rejected 는 서버가 방금 거절한 토큰이고, 시각만 보고 부를 때는 빈 글이다.
// 잠금을 잡은 뒤 다른 stella 가 이미 새로 받아 두었으면 그것을 쓴다.
func renew(cfg *config.Config, rejected string) (string, error) {
	unlock := lock()
	defer unlock()

	cur, err := keychain.Get(tokenName)
	if err != nil || cur == "" {
		return "", api.ErrNotLoggedIn
	}
	disk, derr := config.Load()
	if derr != nil {
		return "", errors.New("설정 파일을 읽지 못해 로그인을 이어 가지 못했습니다. 잠시 후 다시 시도해 주세요")
	}
	same := disk.Server == cfg.Server && disk.EmployeeNo == cfg.EmployeeNo
	if !same && (disk.Server != "" || disk.EmployeeNo != "") {
		// 그사이 다른 서버나 다른 사람으로 로그인이 바뀌었다. 지금 설정으로는 이어 갈 수 없다.
		return "", ErrExpired
	}
	if same {
		fresh := disk.ExpiresAt == 0 || now().Unix() < disk.ExpiresAt-margin
		if (rejected == "" && fresh) || (rejected != "" && cur != rejected) {
			cfg.ExpiresAt, cfg.KeepUntil = disk.ExpiresAt, disk.KeepUntil
			return cur, nil
		}
	}

	rt, err := keychain.Get(keepName)
	if err != nil || rt == "" {
		saveTimes(cfg, cfg.ExpiresAt, 0)
		return "", ErrExpired
	}
	var res loginResult
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	err = noRedirect(cfg.Server, 30*time.Second).Do(ctx, http.MethodPost, "/api/v1/auth/refresh", nil, map[string]string{"refreshToken": rt}, &res)
	if err != nil {
		if api.IsCode(err, "A011") || api.IsCode(err, "A007") || api.IsCode(err, "A008") || api.IsCode(err, "A009") {
			// 유지 기한이 지났거나 서버에서 지워졌다. 계정을 쓸 수 없게 된 때(A007~A009)도 서버가 유지 값을 지운다.
			// 쓸 수 없는 값은 남기지 않고, 유지된다고 보이지도 않게 한다.
			if v, gerr := keychain.Get(keepName); gerr == nil && v == rt {
				_ = keychain.Delete(keepName)
			}
			saveTimes(cfg, cfg.ExpiresAt, 0)
			if api.IsCode(err, "A011") {
				return "", ErrExpired
			}
			return "", err // 계정 상태는 Explain 이 그대로 알린다
		}
		return "", err
	}
	if res.AccessToken == "" {
		return "", errors.New("서버에서 새 로그인 정보를 받지 못했습니다. 잠시 후 다시 시도해 주세요")
	}
	kept, err := store(&res)
	if err != nil {
		return "", err
	}
	if !kept {
		res.RefreshToken = ""
	}
	exp, keep := until(&res)
	saveTimes(cfg, exp, keep)
	return res.AccessToken, nil
}

// saveTimes 는 만료 시각과 유지 기한을 메모리와 설정 파일에 적는다. 잠금을 잡은 채 부른다.
// 다른 stella 가 그사이 바꾼 설정(작업 중인 페이지 등)을 덮지 않도록, 파일을 지금 다시 읽어 시각만 고쳐 쓴다.
// 그사이 다른 서버나 다른 사람으로 로그인이 바뀌었으면 파일은 건드리지 않는다.
func saveTimes(cfg *config.Config, expiresAt, keepUntil int64) {
	cfg.ExpiresAt, cfg.KeepUntil = expiresAt, keepUntil
	disk, err := config.Load()
	if err != nil {
		_ = cfg.Save()
		return
	}
	if disk.Server == cfg.Server && disk.EmployeeNo == cfg.EmployeeNo {
		disk.ExpiresAt, disk.KeepUntil = expiresAt, keepUntil
		_ = disk.Save()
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
		msg = "로그인 정보를 확인할 수 없습니다. stella login 을 다시 실행해 주세요"
	case "A003":
		msg = "로그인이 만료되었습니다. stella login 을 다시 실행해 주세요"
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
	case "A011":
		return ErrExpired.Error() + " (A011)"
	case "A010":
		msg = "지금 회원 상태에서는 할 수 없는 작업입니다"
	case "":
		switch {
		case e.Status == http.StatusUnauthorized:
			return "로그인 정보를 확인할 수 없습니다. stella login 을 다시 실행해 주세요 (HTTP 401)"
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
