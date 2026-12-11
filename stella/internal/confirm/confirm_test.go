package confirm

import (
	"context"
	"strings"
	"testing"
)

func TestAsk(t *testing.T) {
	t.Setenv(Env, "")
	if err := Ask(context.Background(), Request{What: "메모 추가"}); err != nil {
		t.Fatalf("물을 곳이 없으면 허락한다: %v", err)
	}
	var got Request
	allow := true
	path, stop, err := Listen(func(r Request) (bool, string) { got = r; return allow, "올리지 않기로 했습니다" })
	if err != nil {
		t.Fatal(err)
	}
	t.Setenv(Env, path)
	if err := Ask(context.Background(), Request{What: "메모 추가", Page: "1", Texts: []string{"가", "나"}}); err != nil {
		t.Fatalf("허락: %v", err)
	}
	if got.What != "메모 추가" || len(got.Texts) != 2 || got.Texts[1] != "나" {
		t.Fatalf("요청이 그대로 가지 않았다: %+v", got)
	}
	allow = false
	if err := Ask(context.Background(), Request{}); err == nil || !strings.Contains(err.Error(), "올리지 않기로") {
		t.Fatalf("거절의 까닭이 전해져야 한다: %v", err)
	}
	stop()
	if err := Ask(context.Background(), Request{}); err == nil {
		t.Fatal("물을 곳에 닿지 못하면 허락하지 않는다")
	}
}
