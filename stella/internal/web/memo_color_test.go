package web

import (
	"encoding/json"
	"fmt"
	"math/rand"
	"os/exec"
	"strings"
	"testing"

	"stella/internal/view"
)

// memoColorJS 는 app.js 의 memo-color 블록을 잘라 낸다.
func memoColorJS(t *testing.T) string {
	t.Helper()
	js, err := static.ReadFile("static/app.js")
	if err != nil {
		t.Fatal(err)
	}
	src := string(js)
	i := strings.Index(src, "// memo-color:start")
	j := strings.Index(src, "// memo-color:end")
	if i < 0 || j < i {
		t.Fatal("app.js 에 memo-color:start/end 표시가 없습니다")
	}
	return src[i:j]
}

type memoCase struct {
	Cards []struct {
		ID   string `json:"card_id"`
		Kind string `json:"kind"`
	} `json:"cards"`
	Links []struct {
		S string `json:"source_card_id"`
		T string `json:"target_card_id"`
	} `json:"links"`
}

// runMemoJS 는 node 로 블록을 돌려, 경우마다 메모 칸 번호(겹침 전)와 카드별 색 번호를 받는다.
func runMemoJS(t *testing.T, node string, cases []memoCase) []struct {
	Index map[string]int `json:"index"`
	Color map[string]int `json:"color"`
} {
	t.Helper()
	in, err := json.Marshal(cases)
	if err != nil {
		t.Fatal(err)
	}
	script := memoColorJS(t) + `
var cases = ` + string(in) + `;
console.log(JSON.stringify(cases.map(function (c) {
  var index = {}, color = {};
  var memos = c.cards.filter(function (x) { return x.kind === "memo"; }).map(function (x) { return x.card_id; });
  memos.forEach(function (id) { index[id] = memoHash(id) % MEMO_COLORS.length; });
  var slots = memoSlots(memos), owner = memoOwners(c.cards, c.links);
  Object.keys(owner).forEach(function (id) { color[id] = slots[owner[id]]; });
  return { index: index, color: color };
})));
`
	out, err := exec.Command(node, "-e", script).CombinedOutput()
	if err != nil {
		t.Fatalf("node 실행 실패: %v\n%s", err, out)
	}
	var res []struct {
		Index map[string]int `json:"index"`
		Color map[string]int `json:"color"`
	}
	if err := json.Unmarshal(out, &res); err != nil {
		t.Fatalf("node 출력을 읽지 못했습니다: %v\n%s", err, out)
	}
	return res
}

func mkCase(kinds map[string]string, links [][2]string) memoCase {
	var c memoCase
	c.Links = make([]struct {
		S string `json:"source_card_id"`
		T string `json:"target_card_id"`
	}, 0) // JSON 에서 null 이 아니라 [] 가 되게
	for id, k := range kinds {
		c.Cards = append(c.Cards, struct {
			ID   string `json:"card_id"`
			Kind string `json:"kind"`
		}{id, k})
	}
	for _, l := range links {
		c.Links = append(c.Links, struct {
			S string `json:"source_card_id"`
			T string `json:"target_card_id"`
		}{l[0], l[1]})
	}
	return c
}

func TestMemoColorsMatchJS(t *testing.T) {
	node, err := exec.LookPath("node")
	if err != nil {
		t.Skip("node 가 없어 브라우저 쪽 메모 색 확인을 건너뜁니다")
	}
	const a, b, c = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222", "33333333-3333-4333-8333-333333333333"

	type tc struct {
		kinds map[string]string
		links [][2]string
	}
	tcs := []tc{
		// 0: 골든 값(겹침 넘기기 전 3,1,3 / 뒤 3,1,4)
		{map[string]string{a: "memo", b: "memo", c: "memo"}, nil},
		// 1: 대소문자가 섞인 번호의 차례(Go 는 소문자로 비교). "B-…" 와 "a-…" 는 그대로 비교하면 B 가 앞선다
		{map[string]string{"B-memo": "memo", "a-memo": "memo", "C-memo": "memo", "t1": "table"}, [][2]string{{"t1", "B-memo"}, {"t1", "a-memo"}}},
		// 2: 같은 거리의 두 메모와 웹 AI 카드에서 멈추기
		{map[string]string{"m2": "memo", "M1": "memo", "x": "table", "s": "summary", "y": "document", "z": "table"},
			[][2]string{{"m2", "x"}, {"M1", "x"}, {"x", "s"}, {"s", "y"}, {"m2", "z"}}},
	}

	// 무작위 그래프: 대소문자를 섞은 번호, 메모 수가 8 이하·초과 모두
	rng := rand.New(rand.NewSource(56))
	kindsPool := []string{"memo", "memo", "table", "document", "summary", "analyst_view", "dashboard"}
	letters := "abcdefABCDEF0123456789"
	for n := 0; n < 60; n++ {
		size := 3 + rng.Intn(16)
		kinds := map[string]string{}
		seenLower := map[string]bool{}
		var ids []string
		for len(ids) < size {
			var sb strings.Builder
			for k := 0; k < 6; k++ {
				sb.WriteByte(letters[rng.Intn(len(letters))])
			}
			id := sb.String()
			if seenLower[strings.ToLower(id)] { // 소문자로 같은 번호는 두지 않는다(차례가 정해지지 않음)
				continue
			}
			seenLower[strings.ToLower(id)] = true
			ids = append(ids, id)
			kinds[id] = kindsPool[rng.Intn(len(kindsPool))]
		}
		var links [][2]string
		for k := rng.Intn(size * 2); k > 0; k-- {
			links = append(links, [2]string{ids[rng.Intn(size)], ids[rng.Intn(size)]})
		}
		tcs = append(tcs, tc{kinds, links})
	}

	var cases []memoCase
	for _, x := range tcs {
		cases = append(cases, mkCase(x.kinds, x.links))
	}
	res := runMemoJS(t, node, cases)
	if len(res) != len(tcs) {
		t.Fatalf("node 결과 %d개, 기대 %d개", len(res), len(tcs))
	}

	// 골든 값
	for id, want := range map[string]int{a: 3, b: 1, c: 3} {
		if got := res[0].Index[id]; got != want {
			t.Errorf("JS 겹침 전 %s = %d, 기대 %d", id, got, want)
		}
		if got := view.MemoIndex(id); got != want {
			t.Errorf("Go 겹침 전 %s = %d, 기대 %d", id, got, want)
		}
	}
	for id, want := range map[string]int{a: 3, b: 1, c: 4} {
		if got := res[0].Color[id]; got != want {
			t.Errorf("JS 겹침 뒤 %s = %d, 기대 %d", id, got, want)
		}
	}

	for i, x := range tcs {
		goIdx := map[string]int{}
		for id, k := range x.kinds {
			if k == "memo" {
				goIdx[id] = view.MemoIndex(id)
			}
		}
		goCol := view.MemoColors(x.kinds, x.links)
		if fmt.Sprint(goIdx) != fmt.Sprint(res[i].Index) {
			t.Errorf("경우 %d: 겹침 전 번호가 다릅니다\nGo %v\nJS %v", i, goIdx, res[i].Index)
		}
		if fmt.Sprint(goCol) != fmt.Sprint(res[i].Color) {
			t.Errorf("경우 %d: 카드 색이 다릅니다\nkinds %v links %v\nGo %v\nJS %v", i, x.kinds, x.links, goCol, res[i].Color)
		}
	}
}
