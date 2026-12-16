// Package config 는 사용자 설정(~/.config/stella/config.json)을 읽고 쓴다. 비밀 값은 넣지 않는다.
package config

import (
	"encoding/json"
	"os"
	"path/filepath"
)

type Config struct {
	Server      string `json:"server"`           // telescope 주소. 예: https://host
	EmployeeNo  string `json:"employee_no"`      // 로그인한 사번
	UserName    string `json:"user_name"`        // 로그인한 사용자 이름(있으면)
	InternalDir string `json:"internal_dir"`     // 사내 자료 폴더. 비면 쓰지 않는다
	ReportDir   string `json:"report_dir"`       // 보고서를 저장하는 폴더. 비면 문서 폴더 아래 stella
	ExpiresAt   int64  `json:"expires_at"`       // 토큰 만료 시각(유닉스 초). 지나면 로그인 유지 토큰으로 새로 받는다
	KeepUntil   int64  `json:"keep_until"`       // 비밀번호 없이 로그인이 유지되는 기한(유닉스 초)
	CanvasID    string `json:"canvas_id"`        // 작업 중인 페이지(사용자가 /page, /new 로 정함)
	CanvasName  string `json:"canvas_name"`      // 그 페이지의 이름(화면 표시용)
	Model       string `json:"model"`            // 에이전트 모델(예: opus, sonnet, haiku). 비면 Claude Code 의 기본값
	Effort      string `json:"effort,omitempty"` // Claude Code 의 추론 강도(low, medium, high, xhigh, max). 비면 Claude Code 의 기본값

	// 에이전트를 OpenAI 호환 API 로 돌릴 때의 설정이다. 키는 여기 두지 않고 키체인에 둔다.
	Backend  string         `json:"backend,omitempty"`   // "api" 면 API 로, 비었거나 "claude" 면 Claude Code 로 돌린다
	APIBase  string         `json:"api_base,omitempty"`  // 주소. 예: https://host/v1
	APIModel string         `json:"api_model,omitempty"` // 모델 이름
	APIExtra map[string]any `json:"api_extra,omitempty"` // 요청에 그대로 더할 값(temperature, top_p, reasoning_effort 등)
}

// Internal 은 지금 읽을 수 있는 사내 자료 폴더다. 정하지 않았거나, 정한 폴더가 없어졌으면(지워졌거나 외장 디스크가 빠짐) 빈 글이다.
// 없어진 폴더 때문에 공개 자료 질문까지 막히지 않게, 그때는 사내 자료 없이 돌고 화면에서 InternalGone 으로 알린다.
func (c *Config) Internal() string {
	if c == nil || c.InternalDir == "" {
		return ""
	}
	if st, err := os.Stat(c.InternalDir); err != nil || !st.IsDir() {
		return ""
	}
	return c.InternalDir
}

// InternalGone 은 사내 자료 폴더를 정했는데 지금 그 폴더를 찾지 못하는지다.
func (c *Config) InternalGone() bool { return c != nil && c.InternalDir != "" && c.Internal() == "" }

// UseAPI 는 에이전트를 OpenAI 호환 API 로 돌리는지다.
func (c *Config) UseAPI() bool { return c != nil && c.Backend == "api" }

// Path 는 설정 파일의 위치다. STELLA_CONFIG 로 바꿀 수 있다.
func Path() string {
	if p := os.Getenv("STELLA_CONFIG"); p != "" {
		return p
	}
	base := os.Getenv("XDG_CONFIG_HOME")
	if base == "" {
		home, _ := os.UserHomeDir()
		base = filepath.Join(home, ".config")
	}
	return filepath.Join(base, "stella", "config.json")
}

// migrate 는 이 도구의 예전 이름(stela)으로 쓰던 설정 폴더를 새 이름의 폴더로 옮긴다.
// 새 폴더가 이미 있거나 STELLA_CONFIG 로 위치를 따로 정했으면 건드리지 않는다.
func migrate() {
	if os.Getenv("STELLA_CONFIG") != "" {
		return
	}
	dir := filepath.Dir(Path())
	old := filepath.Join(filepath.Dir(dir), "stela")
	if _, err := os.Stat(dir); err == nil {
		return
	}
	if _, err := os.Stat(old); err != nil {
		return
	}
	_ = os.Rename(old, dir)
}

// Load 는 설정을 읽는다. 파일이 없으면 빈 설정이다.
func Load() (*Config, error) {
	migrate()
	b, err := os.ReadFile(Path())
	if os.IsNotExist(err) {
		return &Config{}, nil
	}
	if err != nil {
		return nil, err
	}
	c := &Config{}
	if err := json.Unmarshal(b, c); err != nil {
		return nil, err
	}
	return c, nil
}

func (c *Config) Save() error {
	p := Path()
	if err := os.MkdirAll(filepath.Dir(p), 0o700); err != nil {
		return err
	}
	b, _ := json.MarshalIndent(c, "", "  ")
	// 다른 stella 가 반쯤 쓰인 파일을 읽지 않게, 옆에 다 쓴 뒤 바꿔 끼운다.
	tmp, err := os.CreateTemp(filepath.Dir(p), ".config-*.json")
	if err != nil {
		return err
	}
	defer os.Remove(tmp.Name())
	if _, err := tmp.Write(append(b, '\n')); err != nil {
		tmp.Close()
		return err
	}
	if err := tmp.Close(); err != nil {
		return err
	}
	return os.Rename(tmp.Name(), p)
}
