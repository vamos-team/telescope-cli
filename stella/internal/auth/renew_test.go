package auth

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"sync"
	"syscall"
	"testing"
	"time"

	"stella/internal/api"
	"stella/internal/config"
)

// keepServer 는 로그인, 재발급, 로그아웃을 흉내 낸다. 유지 토큰은 한 번 쓰면 못 쓴다.
type keepServer struct {
	mu      sync.Mutex
	n       int
	valid   map[string]bool
	calls   []string
	refresh int
	removed bool // 계정 이용 중지(A009)
}

func (k *keepServer) issue() string {
	k.n++
	rt := "keep-" + string(rune('0'+k.n))
	k.valid[rt] = true
	return `{"data":{"accessToken":"tok-` + string(rune('0'+k.n)) + `","tokenType":"Bearer","expiresIn":3600,
		"refreshToken":"` + rt + `","refreshExpiresIn":1209600,
		"user":{"id":7,"employeeNo":"E1001","name":"홍길동","role":"USER","status":"APPROVED"}}}`
}

func (k *keepServer) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	k.mu.Lock()
	defer k.mu.Unlock()
	k.calls = append(k.calls, r.URL.Path)
	var body map[string]string
	b, _ := io.ReadAll(r.Body)
	_ = json.Unmarshal(b, &body)
	switch r.URL.Path {
	case "/api/v1/auth/login":
		_, _ = w.Write([]byte(k.issue()))
	case "/api/v1/auth/refresh":
		k.refresh++
		if k.removed {
			w.WriteHeader(http.StatusForbidden)
			_, _ = w.Write([]byte(`{"data":null,"error":{"code":"A009","message":"이용이 중지된 계정입니다. 같은 사번으로 다시 가입 신청할 수 있습니다."}}`))
			return
		}
		if !k.valid[body["refreshToken"]] {
			w.WriteHeader(http.StatusUnauthorized)
			_, _ = w.Write([]byte(`{"data":null,"error":{"code":"A011","message":"로그인이 만료되었습니다."}}`))
			return
		}
		delete(k.valid, body["refreshToken"])
		_, _ = w.Write([]byte(k.issue()))
	case "/api/v1/auth/logout":
		delete(k.valid, body["refreshToken"])
		_, _ = w.Write([]byte(`{"data":null}`))
	default:
		w.WriteHeader(http.StatusNotFound)
	}
}

func login(t *testing.T) (map[string]string, *keepServer, *config.Config) {
	t.Helper()
	store := fakeKeychain(t)
	k := &keepServer{valid: map[string]bool{}}
	srv := httptest.NewServer(k)
	t.Cleanup(srv.Close)
	now = func() time.Time { return time.Unix(1_000_000, 0) }
	t.Cleanup(func() { now = time.Now })
	cfg := &config.Config{}
	if err := Login(context.Background(), cfg, srv.URL, "E1001", "pw-secret-1"); err != nil {
		t.Fatal(err)
	}
	return store, k, cfg
}

func TestLoginKeepsRefreshTokenOnlyInKeychain(t *testing.T) {
	store, _, cfg := login(t)
	if store["access_token"] != "tok-1" || store["refresh_token"] != "keep-1" || len(store) != 2 {
		t.Errorf("키체인: %v", store)
	}
	if cfg.ExpiresAt != 1_003_600 || cfg.KeepUntil != 1_000_000+1209600 {
		t.Errorf("설정: %+v", cfg)
	}
	raw, _ := os.ReadFile(config.Path())
	if strings.Contains(string(raw), "keep-1") || strings.Contains(string(raw), "tok-1") {
		t.Errorf("설정 파일에 비밀 값이 들어갔다: %s", raw)
	}
}

func TestTokenIsRenewedBeforeItExpires(t *testing.T) {
	store, k, cfg := login(t)
	src := TokenSource(cfg)

	now = func() time.Time { return time.Unix(1_003_600-margin-1, 0) }
	if tok, err := src(); err != nil || tok != "tok-1" || k.refresh != 0 {
		t.Fatalf("아직 유효한데 새로 받았다: %q %v %d", tok, err, k.refresh)
	}
	now = func() time.Time { return time.Unix(1_003_600-margin, 0) }
	tok, err := src()
	if err != nil || tok != "tok-2" {
		t.Fatalf("새 토큰: %q %v", tok, err)
	}
	if store["access_token"] != "tok-2" || store["refresh_token"] != "keep-2" {
		t.Errorf("키체인: %v", store)
	}
	disk, _ := config.Load()
	if disk.ExpiresAt != cfg.ExpiresAt || disk.ExpiresAt != 1_003_600-margin+3600 || disk.EmployeeNo != "E1001" {
		t.Errorf("설정 파일: %+v", disk)
	}
	if tok, _ := src(); tok != "tok-2" || k.refresh != 1 {
		t.Errorf("한 번만 새로 받아야 한다: %q %d", tok, k.refresh)
	}
}

// 다른 stella 가 먼저 새로 받아 두었으면, 낡은 시각을 들고 있던 쪽은 서버를 부르지 않고 그 값을 쓴다.
func TestRenewUsesWhatAnotherProcessAlreadyGot(t *testing.T) {
	_, k, cfg := login(t)
	other := *cfg // 낡은 만료 시각을 기억하는 다른 프로세스
	now = func() time.Time { return time.Unix(1_003_700, 0) }
	if tok, err := TokenSource(cfg)(); err != nil || tok != "tok-2" {
		t.Fatalf("%q %v", tok, err)
	}
	tok, err := TokenSource(&other)()
	if err != nil || tok != "tok-2" || k.refresh != 1 || other.ExpiresAt != cfg.ExpiresAt {
		t.Errorf("다른 쪽: %q %v, 재발급 %d번, 시각 %d", tok, err, k.refresh, other.ExpiresAt)
	}
}

func TestRenewKeepsCanvasChosenMeanwhile(t *testing.T) {
	_, _, cfg := login(t)
	disk, _ := config.Load()
	disk.CanvasID, disk.CanvasName = "177", "새로 고른 페이지"
	if err := disk.Save(); err != nil {
		t.Fatal(err)
	}
	now = func() time.Time { return time.Unix(1_003_700, 0) }
	if _, err := TokenSource(cfg)(); err != nil {
		t.Fatal(err)
	}
	after, _ := config.Load()
	if after.CanvasID != "177" || after.CanvasName != "새로 고른 페이지" {
		t.Errorf("다른 쪽이 고른 페이지를 덮었다: %+v", after)
	}
}

func TestManyCallersRenewOnce(t *testing.T) {
	_, k, cfg := login(t)
	now = func() time.Time { return time.Unix(1_003_700, 0) }
	var wg sync.WaitGroup
	errs := make(chan error, 8)
	for i := 0; i < 8; i++ {
		c := *cfg
		wg.Add(1)
		go func() {
			defer wg.Done()
			tok, err := TokenSource(&c)()
			if err == nil && tok != "tok-2" {
				err = errors.New("토큰: " + tok)
			}
			errs <- err
		}()
	}
	wg.Wait()
	close(errs)
	for err := range errs {
		if err != nil {
			t.Error(err)
		}
	}
	if k.refresh != 1 {
		t.Errorf("재발급 %d번", k.refresh)
	}
}

func TestRenewFailsCleanlyWhenKeepTokenIsGone(t *testing.T) {
	store, k, cfg := login(t)
	k.valid = map[string]bool{} // 서버에서 지워짐(기한 지남, 강퇴 등)
	now = func() time.Time { return time.Unix(1_003_700, 0) }
	if _, err := TokenSource(cfg)(); !errors.Is(err, ErrExpired) {
		t.Fatalf("오류: %v", err)
	}
	if _, ok := store["refresh_token"]; ok {
		t.Errorf("못 쓰는 유지 토큰이 남았다")
	}
	if _, err := TokenSource(cfg)(); !errors.Is(err, ErrExpired) || k.refresh != 1 {
		t.Errorf("다시 불러도 서버를 부르지 않아야 한다: %v %d", err, k.refresh)
	}
	// 끊긴 로그인이 유지된다고 보이면 안 된다.
	disk, _ := config.Load()
	if cfg.KeepUntil != 0 || disk.KeepUntil != 0 || disk.EmployeeNo != "E1001" {
		t.Errorf("유지 기한이 남았다: %d %+v", cfg.KeepUntil, disk)
	}
}

// 그사이 다른 사람이나 다른 서버로 로그인이 바뀌었으면, 낡은 설정을 든 쪽은 유지 토큰을 쓰지 않는다.
func TestRenewStopsWhenLoginChangedMeanwhile(t *testing.T) {
	for _, change := range []func(*config.Config){
		func(c *config.Config) { c.EmployeeNo = "E2002" },
		func(c *config.Config) { c.Server = "https://other.example.test" },
	} {
		store, k, cfg := login(t)
		disk, _ := config.Load()
		change(disk)
		if err := disk.Save(); err != nil {
			t.Fatal(err)
		}
		now = func() time.Time { return time.Unix(1_003_700, 0) }
		if _, err := TokenSource(cfg)(); !errors.Is(err, ErrExpired) {
			t.Errorf("시각으로 부를 때: %v", err)
		}
		if _, err := Renewer(cfg)("tok-1"); !errors.Is(err, ErrExpired) {
			t.Errorf("서버가 거절한 뒤: %v", err)
		}
		after, _ := config.Load()
		if k.refresh != 0 || store["refresh_token"] != "keep-1" || !reflect.DeepEqual(*after, *disk) {
			t.Errorf("재발급 %d번, 키체인 %v, 설정 %+v", k.refresh, store, after)
		}
	}
}

// 다른 프로세스가 잠금을 쥐고 있는 동안에는 기다린다.
func TestRenewWaitsForAnotherProcess(t *testing.T) {
	_, k, cfg := login(t)
	now = func() time.Time { return time.Unix(1_003_700, 0) }
	f, err := os.OpenFile(filepath.Join(filepath.Dir(config.Path()), "login.lock"), os.O_CREATE|os.O_RDWR, 0o600)
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	if err := syscall.Flock(int(f.Fd()), syscall.LOCK_EX); err != nil {
		t.Fatal(err)
	}
	done := make(chan string, 1)
	go func() {
		tok, _ := TokenSource(cfg)()
		done <- tok
	}()
	select {
	case tok := <-done:
		t.Fatalf("잠금을 기다리지 않았다: %q", tok)
	case <-time.After(150 * time.Millisecond):
	}
	k.mu.Lock()
	n := k.refresh
	k.mu.Unlock()
	if n != 0 {
		t.Fatalf("잠금 중에 서버를 불렀다")
	}
	_ = syscall.Flock(int(f.Fd()), syscall.LOCK_UN)
	if tok := <-done; tok != "tok-2" {
		t.Errorf("잠금이 풀린 뒤: %q", tok)
	}
}

func TestRenewKeepsTokenWhenServerIsDown(t *testing.T) {
	store, _, cfg := login(t)
	cfg.Server = "http://127.0.0.1:1"
	_ = cfg.Save()
	now = func() time.Time { return time.Unix(1_003_700, 0) }
	if _, err := TokenSource(cfg)(); err == nil || errors.Is(err, ErrExpired) {
		t.Fatalf("연결 실패는 만료가 아니다: %v", err)
	}
	if store["refresh_token"] != "keep-1" {
		t.Errorf("연결이 안 됐다고 유지 토큰을 지웠다: %v", store)
	}
}

func TestRenewerAfterServerRejects(t *testing.T) {
	_, k, cfg := login(t)
	r := Renewer(cfg)
	tok, err := r("tok-1") // 시각은 아직 남았는데 서버가 만료라고 답한 경우
	if err != nil || tok != "tok-2" || k.refresh != 1 {
		t.Fatalf("%q %v %d", tok, err, k.refresh)
	}
	// 같은 낡은 토큰으로 또 부르면(다른 프로세스) 이미 받은 새 토큰을 돌려준다.
	if tok, err := r("tok-1"); err != nil || tok != "tok-2" || k.refresh != 1 {
		t.Errorf("%q %v %d", tok, err, k.refresh)
	}
}

func TestLogoutTellsServer(t *testing.T) {
	store, k, cfg := login(t)
	if err := Logout(cfg); err != nil {
		t.Fatal(err)
	}
	if len(store) != 0 || len(k.valid) != 0 || k.calls[len(k.calls)-1] != "/api/v1/auth/logout" {
		t.Errorf("키체인 %v, 서버 %v, 호출 %v", store, k.valid, k.calls)
	}
}

func TestClientRetriesOnceWithNewToken(t *testing.T) {
	var seen []string
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		seen = append(seen, r.Header.Get("Authorization"))
		if r.Header.Get("Authorization") != "Bearer new" {
			w.WriteHeader(http.StatusUnauthorized)
			_, _ = w.Write([]byte(`{"data":null,"error":{"code":"A003","message":"인증이 만료되었습니다."}}`))
			return
		}
		_, _ = w.Write([]byte(`{"data":{"ok":true}}`))
	}))
	defer srv.Close()
	c := api.New(srv.URL, func() (string, error) { return "old", nil })
	c.Renew = func(old string) (string, error) { return "new", nil }
	var out struct{ OK bool }
	if err := c.Do(context.Background(), "POST", "/api/v1/x", nil, map[string]int{"a": 1}, &out); err != nil || !out.OK {
		t.Fatalf("%v %+v", err, out)
	}
	if len(seen) != 2 {
		t.Errorf("호출: %v", seen)
	}
	c.Renew = func(old string) (string, error) { return "", ErrExpired }
	seen = nil
	if err := c.Do(context.Background(), "GET", "/api/v1/x", nil, nil, nil); !errors.Is(err, ErrExpired) || len(seen) != 1 {
		t.Errorf("새로 받지 못하면 그 오류를 돌려준다: %v %v", err, seen)
	}
	c.Renew = func(old string) (string, error) { return "still-bad", nil }
	seen = nil
	if err := c.Do(context.Background(), "GET", "/api/v1/x", nil, nil, nil); !api.IsCode(err, "A003") || len(seen) != 2 {
		t.Errorf("한 번만 다시 보내야 한다: %v %v", err, seen)
	}
}

// 이용이 중지된 계정은 재발급이 A009 로 거절된다. 서버가 유지 값을 지웠으므로 stella 도 지우고, 이유를 그대로 알린다.
func TestRenewRemovedAccount(t *testing.T) {
	store, k, cfg := login(t)
	k.removed = true
	now = func() time.Time { return time.Unix(1_003_600, 0) }
	_, err := TokenSource(cfg)()
	if err == nil || !strings.Contains(Explain(err), "이용이 중지된 계정") {
		t.Fatalf("오류 = %v", err)
	}
	if _, ok := store["refresh_token"]; ok || cfg.KeepUntil != 0 {
		t.Errorf("유지 값이 남았습니다: %v %+v", store, cfg)
	}
}
