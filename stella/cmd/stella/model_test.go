package main

import (
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"stella/internal/chat"
	"stella/internal/config"
)

// modelServer 는 모델 목록만 주는 가짜 모델 서버다. list 가 nil 이면 목록을 주지 않는다.
func modelServer(t *testing.T, list []string) string {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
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
	return srv.URL + "/v1"
}

// 시험에서는 키체인의 실제 키를 읽지 않는다.
func noKey(t *testing.T) {
	old := apiKey
	apiKey = func() string { return "" }
	t.Cleanup(func() { apiKey = old })
}

func TestCheckModel(t *testing.T) {
	noKey(t)
	base := modelServer(t, []string{"gpt-5.2", "gpt-5.2-mini", "text-embedding-3-small"})
	if got, note, err := checkModel(base, "gpt-5.2"); got != "gpt-5.2" || note != "" || err != nil {
		t.Errorf("같은 이름 = %q, %q, %v", got, note, err)
	}
	if got, note, err := checkModel(base, "GPT-5.2"); got != "gpt-5.2" || !strings.Contains(note, "서버에 적힌 이름 gpt-5.2 로 맞췄습니다") || err != nil {
		t.Errorf("대소문자만 다른 이름 = %q, %q, %v", got, note, err)
	}
	_, _, err := checkModel(base, "gpt5")
	var unknown *chat.UnknownModel
	if !errors.As(err, &unknown) || strings.Join(unknown.Similar, ",") != "gpt-5.2,gpt-5.2-mini" || !strings.Contains(err.Error(), "비슷한 이름: gpt-5.2, gpt-5.2-mini") {
		t.Errorf("비슷한 이름만 있을 때 = %v", err)
	}
	_, _, err = checkModel(base, "claude")
	if !errors.As(err, &unknown) || len(unknown.Similar) != 0 || strings.Join(unknown.Known, ",") != "gpt-5.2,gpt-5.2-mini" {
		t.Errorf("비슷한 이름도 없을 때(임베딩 모델은 빼고 보여야 함) = %v", err)
	}
	// 목록을 주지 않는 서버에서는 넣은 이름을 그대로 쓰고, 확인하지 못했다고 알린다
	if got, note, err := checkModel(modelServer(t, nil), "my-model"); got != "my-model" || !strings.Contains(note, "확인하지 못했습니다") || err != nil {
		t.Errorf("목록이 없는 서버 = %q, %q, %v", got, note, err)
	}
}

// 서버에 없는 이름이면 설정을 바꾸지 않는다.
func TestUseAPIKeepsSettingOnUnknownModel(t *testing.T) {
	noKey(t)
	path := filepath.Join(t.TempDir(), "config.json")
	if err := os.WriteFile(path, []byte(`{"backend":"claude"}`), 0o600); err != nil {
		t.Fatal(err)
	}
	t.Setenv("STELLA_CONFIG", path)
	base := modelServer(t, []string{"gpt-5.2"})
	if _, err := useAPI(base, "gpt5"); err == nil {
		t.Fatal("서버에 없는 이름을 받았습니다")
	}
	if cfg, _ := config.Load(); cfg.Backend != "claude" || cfg.APIModel != "" {
		t.Errorf("설정이 바뀌었습니다: %+v", cfg)
	}
	text, err := useAPI(base, "GPT-5.2")
	if err != nil || !strings.Contains(text, "gpt-5.2 모델로 답합니다") {
		t.Fatalf("맞춘 이름 = %q, %v", text, err)
	}
	if cfg, _ := config.Load(); cfg.Backend != "api" || cfg.APIModel != "gpt-5.2" {
		t.Errorf("서버에 적힌 이름으로 저장해야 합니다: %+v", cfg)
	}
}
