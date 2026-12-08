package keychain

import "testing"

func TestQuote(t *testing.T) {
	line, err := quote([]string{"add-generic-password", "-U", "-s", "stella", "-a", "name", "-w", "aB3._-~+/="})
	if err != nil || line != `"add-generic-password" "-U" "-s" "stella" "-a" "name" "-w" "aB3._-~+/="` {
		t.Errorf("%q %v", line, err)
	}
	for _, bad := range []string{"a\nb", `a"b`, `a\b`, "a\x00b"} {
		if _, err := quote([]string{"add-generic-password", "-w", bad}); err == nil {
			t.Errorf("받으면 안 되는 값: %q", bad)
		}
	}
}
