package config

import (
	"os"
	"path/filepath"
	"testing"
)

func TestInternal(t *testing.T) {
	dir := t.TempDir()
	file := filepath.Join(dir, "파일.txt")
	if err := os.WriteFile(file, []byte("x"), 0o600); err != nil {
		t.Fatal(err)
	}
	for _, c := range []struct {
		dir, want string
		gone      bool
	}{
		{"", "", false},
		{dir, dir, false},
		{filepath.Join(dir, "없음"), "", true}, // 지워진 폴더
		{file, "", true},                     // 폴더가 아니라 파일
	} {
		cfg := &Config{InternalDir: c.dir}
		if got := cfg.Internal(); got != c.want || cfg.InternalGone() != c.gone {
			t.Errorf("%q: Internal = %q, InternalGone = %v", c.dir, got, cfg.InternalGone())
		}
	}
	var none *Config
	if none.Internal() != "" || none.InternalGone() {
		t.Error("빈 설정")
	}
}
