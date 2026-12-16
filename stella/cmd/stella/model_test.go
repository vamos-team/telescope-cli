package main

import (
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"

	"stella/internal/chat"
	"stella/internal/config"
)

// modelServer 는 모델 목록만 주는 가짜 모델 서버다. list 가 nil 이면 목록을 주지 않는다.
// needKey 면 키 없이 온 목록 요청을 401 로 거절한다. 받은 Authorization 머리글을 적어 둔다.
func modelServer(t *testing.T, list []string, needKey bool) (string, *[]string) {
	var mu sync.Mutex
	var auth []string
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		auth = append(auth, r.Header.Get("Authorization"))
		mu.Unlock()
		if needKey && r.Header.Get("Authorization") == "" {
			w.WriteHeader(http.StatusUnauthorized)
			return
		}
		if r.URL.Path != "/v1/models" || list == nil {
			w.WriteHeader(http.StatusNotFound)
			return
		}
		var data []map[string]string
		for _, id := range list {
			data = append(data, map[string]string{"id": id})
		}
		_ = json.NewEncoder(w).Encode(map[string]any{"data": data})
	}))
	t.Cleanup(srv.Close)
	return srv.URL + "/v1", &auth
}

// 시험에서는 키체인의 실제 키를 읽지 않는다. key 를 키체인에 든 키로 삼는다.
func fakeKey(t *testing.T, key string) {
	old := apiKey
	apiKey = func() string { return key }
	t.Cleanup(func() { apiKey = old })
}

// 시험용 설정 파일을 쓰고, 그 파일을 쓰게 한다.
func tempConfig(t *testing.T, cfg string) {
	path := filepath.Join(t.TempDir(), "config.json")
	if err := os.WriteFile(path, []byte(cfg), 0o600); err != nil {
		t.Fatal(err)
	}
	t.Setenv("STELLA_CONFIG", path)
}

func TestCheckModel(t *testing.T) {
	fakeKey(t, "")
	base, _ := modelServer(t, []string{"gpt-5.2", "gpt-5.2-mini", "text-embedding-3-small"}, false)
	if got, note, err := checkModel(base, "gpt-5.2", ""); got != "gpt-5.2" || note != "" || err != nil {
		t.Errorf("같은 이름 = %q, %q, %v", got, note, err)
	}
	if got, note, err := checkModel(base, "GPT-5.2", ""); got != "gpt-5.2" || !strings.Contains(note, "서버에 적힌 이름 gpt-5.2 로 맞췄습니다") || err != nil {
		t.Errorf("대소문자만 다른 이름 = %q, %q, %v", got, note, err)
	}
	_, _, err := checkModel(base, "gpt5", "")
	var unknown *chat.UnknownModel
	if !errors.As(err, &unknown) || strings.Join(unknown.Similar, ",") != "gpt-5.2,gpt-5.2-mini" || !strings.Contains(err.Error(), "비슷한 이름: gpt-5.2, gpt-5.2-mini") {
		t.Errorf("비슷한 이름만 있을 때 = %v", err)
	}
	_, _, err = checkModel(base, "claude", "")
	if !errors.As(err, &unknown) || len(unknown.Similar) != 0 || strings.Join(unknown.Known, ",") != "gpt-5.2,gpt-5.2-mini" {
		t.Errorf("비슷한 이름도 없을 때(임베딩 모델은 빼고 보여야 함) = %v", err)
	}
	// 목록을 주지 않는 서버, 키를 요구하는 서버에서는 넣은 이름을 그대로 쓰고, 확인하지 못한 까닭을 알린다
	nolist, _ := modelServer(t, nil, false)
	if got, note, err := checkModel(nolist, "my-model", ""); got != "my-model" || !strings.HasPrefix(note, "· 이 서버는 모델 목록을 주지 않아") || err != nil {
		t.Errorf("목록이 없는 서버 = %q, %q, %v", got, note, err)
	}
	locked, _ := modelServer(t, []string{"a"}, true)
	if got, note, err := checkModel(locked, "b", ""); got != "b" || !strings.HasPrefix(note, "! 이 서버의 API 키를 아직 넣지 않아") || err != nil {
		t.Errorf("키 없이 = %q, %q, %v", got, note, err)
	}
	// 키체인에 키가 있어도 주소가 바뀌어 보내지 않았으면 "키가 없다"고 하지 않는다
	fakeKey(t, "앞서-쓰던-키")
	if _, note, _ := checkModel(locked, "b", ""); !strings.Contains(note, "앞서 쓰던 서버의 것이라 이 서버로 보내지 않아") {
		t.Errorf("앞서 쓰던 키 = %q", note)
	}
	fakeKey(t, "")
	if got, note, err := checkModel(strings.Replace(locked, "/v1", "/v2", 1), "b", "틀린-키"); got != "b" || err != nil || note == "" {
		t.Errorf("목록을 받지 못한 서버 = %q, %q, %v", got, note, err)
	}
}

// 서버에 없는 이름이면 설정을 바꾸지 않고, --force 면 그대로 정한다.
func TestUseAPIKeepsSettingOnUnknownModel(t *testing.T) {
	fakeKey(t, "")
	tempConfig(t, `{"backend":"claude"}`)
	base, _ := modelServer(t, []string{"gpt-5.2"}, false)
	_, err := useAPI(base, "gpt5", "", false)
	var unknown *chat.UnknownModel
	if !errors.As(err, &unknown) || unknown.Keep == nil {
		t.Fatalf("서버에 없는 이름을 받았거나 그대로 쓰는 길이 없습니다: %v", err)
	}
	if cfg, _ := config.Load(); cfg.Backend != "claude" || cfg.APIModel != "" {
		t.Errorf("설정이 바뀌었습니다: %+v", cfg)
	}
	// 고르는 목록의 "넣은 이름 그대로 쓰기"
	if text, err := unknown.Keep(); err != nil || !strings.Contains(text, "gpt5 모델로 답합니다") || !strings.Contains(text, "넣은 이름 그대로") {
		t.Fatalf("그대로 쓰기 = %q, %v", text, err)
	}
	if cfg, _ := config.Load(); cfg.Backend != "api" || cfg.APIModel != "gpt5" {
		t.Errorf("넣은 이름 그대로 저장해야 합니다: %+v", cfg)
	}
	text, err := useAPI(base, "GPT-5.2", "", false)
	if err != nil || !strings.Contains(text, "gpt-5.2 모델로 답합니다") {
		t.Fatalf("맞춘 이름 = %q, %v", text, err)
	}
	if cfg, _ := config.Load(); cfg.APIModel != "gpt-5.2" {
		t.Errorf("서버에 적힌 이름으로 저장해야 합니다: %+v", cfg)
	}
}

// stella api <주소> <모델>: 주소가 바뀌었으면 앞서 쓰던 키를 새 주소로 보내지 않는다. 같은 주소면 그 키로 목록을 받는다.
func TestAPICommandSendsKeyOnlyToSameServer(t *testing.T) {
	fakeKey(t, "sk-앞서-쓰던-키")
	base, auth := modelServer(t, []string{"gpt-5.2"}, false)
	tempConfig(t, `{"backend":"api","api_base":"https://다른-서버.example/v1","api_model":"m"}`)
	if err := runAPI([]string{base, "gpt-5.2"}); err != nil {
		t.Fatal(err)
	}
	if len(*auth) != 1 || (*auth)[0] != "" {
		t.Errorf("새 주소로 키를 보냈습니다: %q", *auth)
	}
	*auth = nil
	if err := runAPI([]string{base + "/", "gpt-5.2-mini", "--force"}); err != nil {
		t.Fatal(err)
	}
	if len(*auth) != 0 {
		t.Errorf("--force 인데 목록을 받았습니다: %q", *auth)
	}
	if cfg, _ := config.Load(); cfg.APIModel != "gpt-5.2-mini" {
		t.Errorf("--force 로 정한 이름 = %+v", cfg)
	}
	other, auth2 := modelServer(t, []string{"gpt-5.2"}, false)
	tempConfig(t, `{"backend":"api","api_base":"`+other+`","api_model":"m"}`)
	err := runAPI([]string{other, "gpt5"})
	if err == nil || !strings.Contains(err.Error(), "--force") {
		t.Errorf("없는 이름의 안내 = %v", err)
	}
	if len(*auth2) != 1 || (*auth2)[0] != "Bearer sk-앞서-쓰던-키" {
		t.Errorf("같은 주소에서는 그 키로 목록을 받아야 합니다: %q", *auth2)
	}
}

// 키를 넣은 뒤에는 정해 둔 모델 이름을 다시 맞춰 본다.
func TestRecheckModel(t *testing.T) {
	fakeKey(t, "")
	base, _ := modelServer(t, []string{"gpt-5.2", "gpt-5.2-mini"}, true)
	tempConfig(t, `{}`)
	for _, c := range []struct{ model, want, saved string }{
		{"gpt-5.2", "✓ 모델 이름 gpt-5.2 도 서버 목록에서 확인했습니다.", "gpt-5.2"},
		{"GPT-5.2", "✓ 모델 이름을 서버에 적힌 이름 gpt-5.2 로 맞췄습니다(전에 넣은 이름: GPT-5.2).", "gpt-5.2"},
		{"gpt5", "에는 정해 둔 gpt5 모델이 없습니다. 비슷한 이름: gpt-5.2, gpt-5.2-mini", "gpt5"},
	} {
		cfg := &config.Config{Backend: "api", APIBase: base, APIModel: c.model}
		if err := cfg.Save(); err != nil {
			t.Fatal(err)
		}
		got := recheckModel(cfg, "새-키")
		saved, _ := config.Load()
		if !strings.Contains(got, c.want) || saved.APIModel != c.saved {
			t.Errorf("%s: %q, 저장된 이름 %q", c.model, got, saved.APIModel)
		}
	}
}

// 정해 둔 사내 자료 폴더가 없어졌으면 에이전트에게 사내 자료 도구를 주지 않는다(질문이 막히지 않게).
func TestToolsWithoutGoneFolder(t *testing.T) {
	for _, dir := range []string{filepath.Join(t.TempDir(), "없어진 폴더"), t.TempDir()} {
		cfg := &config.Config{Server: "http://127.0.0.1:9", InternalDir: dir}
		has := false
		for _, x := range tools(cfg, true) {
			if x.Name == "list_internal_files" {
				has = true
			}
		}
		if has != (cfg.Internal() != "") {
			t.Errorf("%s: 사내 자료 도구 %v", dir, has)
		}
	}
}

func TestModelNameTakesAPINames(t *testing.T) {
	for _, s := range []string{"gpt-6.2-sol", "openai/gpt-4o", "qwen2.5:7b", "EXAONE_4.0", "claude-sonnet-5-5[1m]"} {
		if got, err := modelName(s); err != nil || got != s {
			t.Errorf("modelName(%q) = %q, %v", s, got, err)
		}
	}
	if _, err := modelName("gpt 6"); err == nil {
		t.Error("띄어쓰기가 든 이름을 받았습니다")
	}
}

func TestResetAPI(t *testing.T) {
	t.Setenv("STELLA_CONFIG", filepath.Join(t.TempDir(), "config.json"))
	kc := fakeKeychain(t, map[string][]string{"stella": {"access_token"}})
	cfg, _ := config.Load()
	cfg.Backend, cfg.APIBase, cfg.APIModel, cfg.APIExtra = "api", "https://a.example/v1", "m", map[string]any{"temperature": 1.0}
	if err := cfg.Save(); err != nil {
		t.Fatal(err)
	}
	kc["stella"] = append(kc["stella"], apiKeyName)
	text, err := resetAPI()
	if err != nil || !strings.Contains(text, "모두 지웠습니다") {
		t.Fatalf("%q %v", text, err)
	}
	cfg, _ = config.Load()
	if cfg.Backend != "claude" || cfg.APIBase != "" || cfg.APIModel != "" || len(cfg.APIExtra) != 0 {
		t.Errorf("남은 설정: %+v", cfg)
	}
	if strings.Join(kc["stella"], ",") != "access_token" {
		t.Errorf("API 키만 지워야 합니다: %v", kc["stella"])
	}
	if text, _ := deleteAPIKey(); !strings.Contains(text, "지울 API 키가 없습니다") {
		t.Errorf("%q", text)
	}
}

func TestSetEffort(t *testing.T) {
	t.Setenv("STELLA_CONFIG", filepath.Join(t.TempDir(), "config.json"))
	cfg, _ := config.Load()
	if err := cfg.Save(); err != nil {
		t.Fatal(err)
	}
	// Claude Code 는 정해진 값만 받는다
	if _, err := setEffort("extreme"); err == nil {
		t.Error("Claude Code 가 받지 않는 값을 받았습니다")
	}
	if text, err := setEffort("XHigh"); err != nil || !strings.Contains(text, "xhigh") {
		t.Fatalf("%q %v", text, err)
	}
	if cfg, _ = config.Load(); cfg.Effort != "xhigh" {
		t.Errorf("저장된 값 %q", cfg.Effort)
	}
	if _, err := setEffort("default"); err != nil {
		t.Fatal(err)
	}
	if cfg, _ = config.Load(); cfg.Effort != "" {
		t.Errorf("기본값으로 돌리지 않았습니다: %q", cfg.Effort)
	}
	// API 면 요청의 reasoning_effort 로 넣고, EXAONE 은 그 서버가 받는 값을 보인다
	cfg.Backend, cfg.APIBase, cfg.APIModel = "api", "https://api.exaone.ai/v1", "k-exaone"
	cfg.APIExtra = map[string]any{"temperature": 1.0}
	if err := cfg.Save(); err != nil {
		t.Fatal(err)
	}
	if levels, _, where := effortLevels(cfg); strings.Join(levels, ",") != "low,high,max" || !strings.Contains(where, "k-exaone") {
		t.Errorf("EXAONE 값 %v %q", levels, where)
	}
	if text, err := setEffort("low"); err != nil || strings.Contains(text, "확인하지 못했습니다") {
		t.Fatalf("%q %v", text, err)
	}
	if cfg, _ = config.Load(); cfg.APIExtra["reasoning_effort"] != "low" || cfg.APIExtra["temperature"] != 1.0 || cfg.Effort != "" {
		t.Errorf("저장된 값 %+v %q", cfg.APIExtra, cfg.Effort)
	}
	if text, _ := setEffort("medium"); !strings.Contains(text, "이 서버가 받는 값인지 확인하지 못했습니다") {
		t.Errorf("목록에 없는 값에 주의가 없습니다: %q", text)
	}
	if _, err := setEffort("기본"); err != nil {
		t.Fatal(err)
	}
	if cfg, _ = config.Load(); cfg.APIExtra["reasoning_effort"] != nil {
		t.Errorf("지우지 않았습니다: %+v", cfg.APIExtra)
	}
}
