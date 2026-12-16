package llm

import (
	"reflect"
	"strings"
	"testing"
)

func TestMatch(t *testing.T) {
	ids := []string{"gpt-5.2", "gpt-5.2-mini", "Qwen/Qwen3-32B", "llama3:latest", "text-embedding-3-small", "a/dup-1", "b/dup-1",
		"openai/gpt-4o", "qwen2.5:7b", "llama3.1:8b"}
	for _, c := range []struct {
		name, want string
		near       []string
	}{
		{"gpt-5.2", "gpt-5.2", nil},                       // 같은 이름
		{" gpt-5.2 ", "gpt-5.2", nil},                     // 앞뒤 빈칸
		{"GPT-5.2", "gpt-5.2", nil},                       // 대소문자만 다름
		{"gpt 5.2 mini", "gpt-5.2-mini", nil},             // 이음 기호만 다름
		{"gpt_5.2__mini", "gpt-5.2-mini", nil},            // 이음 기호의 종류와 수만 다름
		{"qwen3-32b", "Qwen/Qwen3-32B", nil},              // 조직 이름 없이
		{"qwen/qwen3-32b", "Qwen/Qwen3-32B", nil},         // 조직 이름까지 대소문자만 다름
		{"llama3", "llama3:latest", nil},                  // :latest 없이
		{"dup-1", "", []string{"a/dup-1", "b/dup-1"}},     // 둘로 맞으면 고르게 한다
		{"gpt5", "", []string{"gpt-5.2", "gpt-5.2-mini"}}, // 비슷한 이름은 고르게만 한다
		{"gtp-5.2", "", []string{"gpt-5.2"}},              // 글자가 뒤바뀐 이름
		{"gpt5.2", "", []string{"gpt-5.2", "gpt-5.2-mini"}},
		{"azure/gpt-4o", "", []string{"openai/gpt-4o"}}, // 조직 이름을 적었는데 다르면 저절로 쓰지 않는다
		{"qwen2:57b", "", []string{"qwen2.5:7b"}},       // 기호를 없애야 같아지는 다른 모델
		{"llama3:18b", "", []string{"llama3.1:8b", "llama3:latest"}},
		{"claude-opus", "", nil}, // 비슷한 것도 없음
		{"", "", nil},
	} {
		got, near := Match(ids, c.name)
		if got != c.want || !reflect.DeepEqual(near, c.near) {
			t.Errorf("Match(%q) = %q, %v; 바란 것 %q, %v", c.name, got, near, c.want, c.near)
		}
	}
}

func TestDistance(t *testing.T) {
	for _, c := range []struct {
		a, b string
		want int
	}{{"", "", 0}, {"abc", "abc", 0}, {"gtp52", "gpt52", 1}, {"kitten", "sitting", 3}, {"가나", "가다", 1}, {"", "abc", 3}} {
		if got := distance(c.a, c.b); got != c.want {
			t.Errorf("distance(%q, %q) = %d, 바란 것 %d", c.a, c.b, got, c.want)
		}
	}
}

func TestCheckBase(t *testing.T) {
	for base, ok := range map[string]bool{
		"https://api.openai.com/v1": true, " http://10.0.0.5:8000/v1/ ": true,
		"gpt5": false, "api.openai.com/v1": false, "ftp://host/v1": false, "": false,
	} {
		if _, err := CheckBase(base); (err == nil) != ok {
			t.Errorf("CheckBase(%q) = %v", base, err)
		}
	}
}

func TestCheckBaseRejectsSpaces(t *testing.T) {
	for _, b := range []string{"https://api.exaone.ai/v1 k-exaone", "https://a.example/v1\tm"} {
		if _, err := CheckBase(b); err == nil || !strings.Contains(err.Error(), "빈칸") {
			t.Errorf("%q: %v", b, err)
		}
	}
	if _, err := CheckBase("  https://api.exaone.ai/v1/  "); err != nil {
		t.Errorf("앞뒤 빈칸만 있는 주소를 막았습니다: %v", err)
	}
}
