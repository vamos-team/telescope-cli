package canvas

import (
	"context"
	"errors"
	"reflect"
	"strings"
	"testing"
)

func TestFreeTexts(t *testing.T) {
	got := freeTexts([]byte(`{"title":"제목","items":[{"group":"묶음","text":"사실 하나"},{"text":"사실 둘"}],"interpretation":["해석"],"card_ids":["c1"],"x":3,"text":"  "}`))
	want := []string{"제목", "묶음", "사실 하나", "사실 둘", "해석"}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("got %q want %q", got, want)
	}
	if got := freeTexts([]byte(`{"card_id":"c1","x":1,"y":2}`)); len(got) != 0 {
		t.Fatalf("글이 없는 입력에서 글을 찾았습니다: %q", got)
	}
}

// 에이전트가 telescope 페이지에 글을 쓰려 하면 먼저 묻고, 거절하면 서버로 보내지 않는다.
func TestConfirmBeforeWritingText(t *testing.T) {
	e := agentEnv(t)
	type asked struct {
		what, page string
		texts      []string
	}
	var seen []asked
	var deny error
	e.confirm = func(_ context.Context, what, page string, texts []string) error {
		seen = append(seen, asked{what, page, texts})
		return deny
	}
	e.reload()
	e.current, e.name = "7", "검토 판"

	deny = errors.New("사용자가 올리지 않기로 했습니다")
	_, err := e.call("add_memo", `{"text":"올리면 안 되는 글"}`)
	if err == nil || !strings.Contains(err.Error(), "올리지 않았습니다") {
		t.Fatalf("거절했는데 막지 않았습니다: %v", err)
	}
	if len(e.f.posts) != 0 {
		t.Fatalf("거절한 글이 서버로 갔습니다: %v", e.f.posts)
	}
	if len(seen) != 1 || seen[0].what != "메모 추가" || seen[0].page != "7 「검토 판」(telescope 페이지)" || !reflect.DeepEqual(seen[0].texts, []string{"올리면 안 되는 글"}) {
		t.Fatalf("물은 내용이 다릅니다: %+v", seen)
	}

	deny = nil
	e.run(t, "add_memo", `{"text":"올려도 되는 글"}`)
	if len(e.f.posts) == 0 {
		t.Fatal("허락한 글이 서버로 가지 않았습니다")
	}

	// 새 telescope 페이지의 이름도 묻는다. 내 컴퓨터 페이지는 묻지 않는다.
	seen = nil
	e.current, e.name = "", ""
	deny = errors.New("사용자가 올리지 않기로 했습니다")
	if _, err := e.call("create_canvas", `{"name":"새 이름","quarter":"2026년 1분기","where":"telescope"}`); err == nil {
		t.Fatal("거절했는데 페이지를 만들었습니다")
	}
	if len(seen) != 1 || seen[0].what != "새 페이지 이름" {
		t.Fatalf("페이지 이름을 묻지 않았습니다: %+v", seen)
	}
	seen = nil
	id := e.run(t, "create_canvas", `{"name":"사내 검토","where":"local"}`)["canvas_id"].(string)
	e.current = id
	e.run(t, "add_memo", `{"text":"사내 자료의 내용"}`)
	if len(seen) != 0 {
		t.Fatalf("내 컴퓨터 페이지에 쓰는데 물었습니다: %+v", seen)
	}
}
