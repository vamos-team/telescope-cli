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
	"strings"
	"sync"
	"testing"
	"time"

	"stella/internal/api"
	"stella/internal/config"
	"stella/internal/keychain"
)

// fakeKeychain 은 security 명령을 메모리로 바꾼다.
func fakeKeychain(t *testing.T) map[string]string {
	t.Helper()
	store := map[string]string{}
	old := keychain.Run
	var mu sync.Mutex // 실제 키체인처럼 여러 곳에서 동시에 불러도 되게 한다
	keychain.Run = func(args ...string) (string, error) {
		mu.Lock()
		defer mu.Unlock()
		name := ""
		for i, a := range args {
			if a == "-a" && i+1 < len(args) {
				name = args[i+1]
			}
		}
		switch args[0] {
		case "add-generic-password":
			store[name] = args[len(args)-1]
			return "", nil
		case "find-generic-password":
			v, ok := store[name]
			if !ok {
				return "", errors.New("없음")
			}
			return v + "\n", nil
		case "delete-generic-password":
			if _, ok := store[name]; !ok {
				return "", errors.New("없음")
			}
			delete(store, name)
			return "", nil
		}
		return "", errors.New("모르는 명령")
	}
	t.Cleanup(func() { keychain.Run = old })
	t.Setenv("STELLA_CONFIG", filepath.Join(t.TempDir(), "config.json"))
	return store
}

func TestNormalizeServer(t *testing.T) {
	ok := map[string]string{
		"host.example.test":            "https://host.example.test",
		"https://host.example.test///": "https://host.example.test",
		" host.example.test:8443/ ":    "https://host.example.test:8443",
		"http://localhost:8080/":       "http://localhost:8080",
		"http://127.0.0.1:8080":        "http://127.0.0.1:8080",
		"https://host.example.test/t/": "https://host.example.test/t",
	}
	for in, want := range ok {
		got, err := NormalizeServer(in)
		if err != nil || got != want {
			t.Errorf("%q → %q, %v (바란 값 %q)", in, got, err, want)
		}
	}
	for _, in := range []string{"", "http://host.example.test", "ftp://host.example.test", "http://localhost.example.test",
		"https://u:p@host.example.test", "https://host.example.test/?a=1", "https://"} {
		if got, err := NormalizeServer(in); err == nil {
			t.Errorf("%q 는 거부해야 하는데 %q 를 받았다", in, got)
		}
	}
}

func TestLoginStoresTokenNotPassword(t *testing.T) {
	store := fakeKeychain(t)
	var gotPath, gotAuth string
	var gotBody map[string]any
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		gotPath, gotAuth = r.Method+" "+r.URL.Path, r.Header.Get("Authorization")
		b, _ := io.ReadAll(r.Body)
		_ = json.Unmarshal(b, &gotBody)
		_, _ = w.Write([]byte(`{"data":{"accessToken":"tok-1","tokenType":"Bearer","expiresIn":3600,
			"user":{"id":7,"employeeNo":"E1001","name":"홍길동","dept":null,"job":null,"role":"USER","status":"APPROVED"}}}`))
	}))
	defer srv.Close()
	now = func() time.Time { return time.Unix(1_000_000, 0) }
	defer func() { now = time.Now }()

	cfg := &config.Config{CanvasID: "c-old", InternalDir: "/somewhere"}
	if err := Login(context.Background(), cfg, srv.URL+"/", " E1001 ", "pw-secret-1"); err != nil {
		t.Fatal(err)
	}
	if gotPath != "POST /api/v1/auth/login" || gotAuth != "" {
		t.Errorf("요청: %q, 인증 헤더 %q", gotPath, gotAuth)
	}
	if len(gotBody) != 2 || gotBody["employeeNo"] != "E1001" || gotBody["password"] != "pw-secret-1" {
		t.Errorf("본문: %v", gotBody)
	}
	if store["access_token"] != "tok-1" || len(store) != 1 {
		t.Errorf("키체인: %v", store)
	}
	if cfg.Server != srv.URL || cfg.EmployeeNo != "E1001" || cfg.UserName != "홍길동" || cfg.ExpiresAt != 1_003_600 ||
		cfg.CanvasID != "" || cfg.InternalDir != "/somewhere" {
		t.Errorf("설정: %+v", cfg)
	}
	raw, err := os.ReadFile(config.Path())
	if err != nil {
		t.Fatal(err)
	}
	if strings.Contains(string(raw), "pw-secret-1") || strings.Contains(string(raw), "tok-1") {
		t.Errorf("설정 파일에 비밀 값이 들어갔다: %s", raw)
	}

	tok, err := TokenSource(cfg)()
	if err != nil || tok != "tok-1" {
		t.Errorf("토큰: %q, %v", tok, err)
	}
	// 유지 토큰을 주지 않는 서버라면 만료 뒤에는 다시 로그인해야 한다.
	now = func() time.Time { return time.Unix(1_003_600, 0) }
	if _, err := TokenSource(cfg)(); !errors.Is(err, ErrExpired) {
		t.Errorf("만료 뒤: %v", err)
	}

	if err := Logout(cfg); err != nil {
		t.Fatal(err)
	}
	if len(store) != 0 || cfg.EmployeeNo != "" || cfg.ExpiresAt != 0 || cfg.Server != srv.URL {
		t.Errorf("로그아웃 뒤: %v %+v", store, cfg)
	}
	if _, err := TokenSource(cfg)(); !errors.Is(err, api.ErrNotLoggedIn) {
		t.Errorf("로그아웃 뒤 토큰: %v", err)
	}
	if err := Logout(cfg); err != nil {
		t.Errorf("두 번째 로그아웃: %v", err)
	}
}

func TestLoginFailures(t *testing.T) {
	store := fakeKeychain(t)
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var b struct{ EmployeeNo, Password string }
		_ = json.NewDecoder(r.Body).Decode(&b)
		if b.EmployeeNo == "LOCKED" {
			w.Header().Set("Retry-After", "200")
			w.WriteHeader(http.StatusTooManyRequests)
			_, _ = w.Write([]byte(`{"data":null,"error":{"code":"A006","message":"로그인을 여러 번 실패해 잠시 잠겼습니다. 잠시 후 다시 시도해 주세요."}}`))
			return
		}
		w.WriteHeader(http.StatusUnauthorized)
		_, _ = w.Write([]byte(`{"data":null,"error":{"code":"A001","message":"사번 또는 비밀번호가 올바르지 않습니다."}}`))
	}))
	defer srv.Close()
	cfg := &config.Config{}

	err := Login(context.Background(), cfg, srv.URL, "E1001", "wrong")
	if !api.IsCode(err, "A001") || !strings.Contains(Explain(err), "(A001)") {
		t.Errorf("틀린 비밀번호: %v / %s", err, Explain(err))
	}
	err = Login(context.Background(), cfg, srv.URL, "LOCKED", "x")
	if got := Explain(err); !strings.Contains(got, "3분 20초 뒤에") || !strings.Contains(got, "(A006)") {
		t.Errorf("잠김 안내: %s", got)
	}
	if len(store) != 0 || cfg.Server != "" {
		t.Errorf("실패했는데 저장됨: %v %+v", store, cfg)
	}
	if _, statErr := os.Stat(config.Path()); !os.IsNotExist(statErr) {
		t.Errorf("실패했는데 설정 파일이 생겼다")
	}
	if err := Login(context.Background(), cfg, "http://host.example.test", "E1001", "x"); err == nil {
		t.Error("http 주소를 받았다")
	}
	if err := Login(context.Background(), cfg, srv.URL, "", "x"); err == nil {
		t.Error("빈 사번을 받았다")
	}
}

func TestExplain(t *testing.T) {
	cases := []struct {
		err  error
		want []string
	}{
		{&api.Error{Status: 401, Code: "A002", Message: "인증이 필요합니다."}, []string{"stella login", "(A002)"}},
		{&api.Error{Status: 401, Code: "A003"}, []string{"만료", "(A003)"}},
		{&api.Error{Status: 429, Code: "A006"}, []string{"잠시 후 다시", "(A006)"}},
		{&api.Error{Status: 429, Code: "A006", RetryAfter: "45"}, []string{"45초 뒤에"}},
		{&api.Error{Status: 429, Code: "A006", RetryAfter: "600"}, []string{"10분 뒤에"}},
		{&api.Error{Status: 403, Code: "A007"}, []string{"승인", "(A007)"}},
		{&api.Error{Status: 403, Code: "A008"}, []string{"거절", "(A008)"}},
		{&api.Error{Status: 403, Code: "A009"}, []string{"중지", "(A009)"}},
		{&api.Error{Status: 403, Code: "K001", Message: "이 캔버스를 볼 권한이 없습니다."}, []string{"이 캔버스를 볼 권한이 없습니다 (K001)"}},
		{&api.Error{Status: 502}, []string{"HTTP 502"}},
		{api.ErrNotLoggedIn, []string{"stella login"}},
	}
	for _, c := range cases {
		got := Explain(c.err)
		if strings.Contains(got, "\n") {
			t.Errorf("한 줄이 아니다: %q", got)
		}
		for _, w := range c.want {
			if !strings.Contains(got, w) {
				t.Errorf("%v → %q 에 %q 가 없다", c.err, got, w)
			}
		}
	}
	if Explain(nil) != "" {
		t.Error("nil 은 빈 글이어야 한다")
	}
	// 연결 실패
	cfg := &config.Config{}
	fakeKeychain(t)
	srv := httptest.NewServer(http.NotFoundHandler())
	u := srv.URL
	srv.Close()
	if got := Explain(Login(context.Background(), cfg, u, "E1001", "x")); !strings.Contains(got, "연결하지 못했습니다") {
		t.Errorf("연결 실패 안내: %s", got)
	}
}

// 리다이렉트를 따라가 비밀번호를 다른 주소로 보내지 않는다.
func TestLoginDoesNotFollowRedirect(t *testing.T) {
	store := fakeKeychain(t)
	hits := 0
	other := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		hits++
		_, _ = w.Write([]byte(`{"data":{"accessToken":"tok-x","expiresIn":60,"user":{}}}`))
	}))
	defer other.Close()
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		http.Redirect(w, r, other.URL+r.URL.Path, http.StatusTemporaryRedirect)
	}))
	defer srv.Close()
	cfg := &config.Config{}
	err := Login(context.Background(), cfg, srv.URL, "E1001", "pw-secret-2")
	if err == nil || hits != 0 || len(store) != 0 || cfg.Server != "" {
		t.Errorf("리다이렉트를 따라갔다: err=%v hits=%d 키체인=%v 설정=%+v", err, hits, store, cfg)
	}
	if err != nil && strings.Contains(err.Error(), "pw-secret-2") {
		t.Errorf("오류 글에 비밀번호가 들어갔다: %v", err)
	}
}

// 설정을 저장하지 못하면 토큰을 남기지 않고 설정도 되돌린다.
func TestLoginRollsBackWhenSaveFails(t *testing.T) {
	store := fakeKeychain(t)
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_, _ = w.Write([]byte(`{"data":{"accessToken":"tok-2","expiresIn":60,"user":{"employeeNo":"E1001","name":"홍길동"}}}`))
	}))
	defer srv.Close()
	// 폴더가 들어설 자리에 파일을 두어 저장이 실패하게 한다.
	blocker := filepath.Join(t.TempDir(), "blocker")
	if err := os.WriteFile(blocker, []byte("x"), 0o600); err != nil {
		t.Fatal(err)
	}
	t.Setenv("STELLA_CONFIG", filepath.Join(blocker, "sub", "config.json"))
	cfg := &config.Config{CanvasID: "c-old", EmployeeNo: "E0001"}
	err := Login(context.Background(), cfg, srv.URL, "E1001", "pw")
	if err == nil {
		t.Fatal("저장 실패인데 성공으로 끝났다")
	}
	if len(store) != 0 || cfg.CanvasID != "c-old" || cfg.EmployeeNo != "E0001" || cfg.Server != "" {
		t.Errorf("되돌리지 않았다: 키체인=%v 설정=%+v", store, cfg)
	}
	if strings.Contains(err.Error(), "tok-2") || strings.Contains(err.Error(), blocker) {
		t.Errorf("오류 글에 토큰이나 경로가 들어갔다: %v", err)
	}
}

func TestExplainOneLineAndCancel(t *testing.T) {
	got := Explain(&api.Error{Status: 400, Code: "C001", Message: "employeeNo: 첫 줄\n둘째 줄."})
	if strings.Contains(got, "\n") || !strings.HasSuffix(got, "(C001)") {
		t.Errorf("한 줄이 아니다: %q", got)
	}
	if got := Explain(context.Canceled); !strings.Contains(got, "취소") {
		t.Errorf("취소 안내: %q", got)
	}
	if _, err := NormalizeServer("http://LOCALHOST:8080"); err != nil {
		t.Errorf("대문자 localhost: %v", err)
	}
}
