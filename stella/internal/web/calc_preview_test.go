package web

import (
	"context"
	"strings"
	"testing"

	"stella/internal/calc"
)

func calcServer(t *testing.T) (*Server, *fakePage, *int) {
	t.Helper()
	c, _ := fakeMetrics(t)
	f := &fakePage{stamp: "s1"}
	runs := 0
	s, err := Start(Options{ID: "L12345678", Page: f,
		Tool:     func(ctx context.Context, name string, args map[string]any) (map[string]any, error) { return nil, nil },
		Dir:      func() string { return "/사내" },
		ReadFile: func(dir, rel string) (string, error) { return "항목\n계획 13,000\n", nil },
		Calc: func(ctx context.Context, sp *calc.Spec, o calc.Options) (*calc.Result, error) {
			runs++
			return calc.Run(ctx, c, sp, o)
		},
	})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { s.Close() })
	return s, f, &runs
}

const compareSpec = `{"title":"영업이익률 비교","vars":{"rev":{"metric":"rev","companies":["SKT","KT"],"from":"2024","to":"2025"},` +
	`"op":{"metric":"op","companies":["SKT","KT"],"from":"2024","to":"2025"}},` +
	`"rows":[{"name":"영업이익률","expr":"op / rev * 100","format":"percent"}],"chart":{"type":"bars"}}`

const internalSpec = `{"title":"계획 대비","vars":{"plan":{"internal":{"path":"계획.txt","line":2,"text":"13,000"},"unit":"억원"},` +
	`"goal":{"number":15000,"unit":"억원","note":"내년 목표"}},"rows":[{"name":"차이","expr":"goal - plan","format":"amount"}]}`

func TestCalcPreview(t *testing.T) {
	s, f, runs := calcServer(t)
	key := map[string]string{"X-Stella-Key": s.key, "Content-Type": "application/json"}
	code, m := call(t, s, "POST", "/api/calc-preview", `{"spec":`+compareSpec+`}`, key)
	if code != 200 {
		t.Fatalf("%d %v", code, m)
	}
	k, _ := m["calc"].(map[string]any)
	if k == nil || k["title"] != "영업이익률 비교" || !strings.HasPrefix(k["svg"].(string), "<svg") || len(k["rows"].([]any)) != 2 || k["remote"] != true {
		t.Fatalf("미리 보기: %v", m)
	}
	if v := k["rows"].([]any)[0].(map[string]any)["cells"].([]any)[1].(map[string]any)["v"]; v != "12.0%" {
		t.Errorf("값: %v", v)
	}
	// 사내 자료가 없는 계산은 잠시 기억해 두고, 있는 계산은 매번 다시 읽는다.
	call(t, s, "POST", "/api/calc-preview", `{"spec":`+compareSpec+`}`, key)
	if *runs != 1 {
		t.Errorf("같은 계산을 다시 했습니다: %d", *runs)
	}
	for i := 0; i < 2; i++ {
		code, m = call(t, s, "POST", "/api/calc-preview", `{"spec":`+internalSpec+`}`, key)
		if code != 200 || m["calc"].(map[string]any)["internal"] != true {
			t.Fatalf("사내 자료: %d %v", code, m)
		}
	}
	if *runs != 3 {
		t.Errorf("사내 자료가 든 계산을 기억해 두었습니다: %d", *runs)
	}
	// 틀린 규격과 빈 규격은 400 과 한국어 오류다.
	for _, body := range []string{`{"spec":{"vars":{"a":{"number":1}},"rows":[{"name":"x","expr":"a +"}]}}`, `{}`, `{"spec":{"vars":{"a":{"metric":"rev"}},"rows":[{"name":"x","expr":"zz * 2"}]}}`} {
		code, m = call(t, s, "POST", "/api/calc-preview", body, key)
		if e, _ := m["error"].(string); code != 400 || e == "" {
			t.Errorf("%s: %d %v", body, code, m)
		}
	}
	// JSON 이 아니면 받지 않는다.
	if code, _ := call(t, s, "POST", "/api/calc-preview", `{"spec":`+compareSpec+`}`, map[string]string{"X-Stella-Key": s.key, "Content-Type": "text/plain"}); code != 403 {
		t.Errorf("JSON 아닌 요청: %d", code)
	}
	if len(f.did) != 0 {
		t.Errorf("미리 보기가 페이지를 고쳤습니다: %v", f.did)
	}
}

func TestDoAddCalc(t *testing.T) {
	s, f, _ := calcServer(t)
	key := map[string]string{"X-Stella-Key": s.key, "Content-Type": "application/json"}
	code, m := call(t, s, "POST", "/api/do", `{"op":"add_calc","spec":`+compareSpec+`,"x":40,"y":60,"from":["a","b"]}`, key)
	if code != 200 || m["card_id"] != "c-calc-new" || m["card"] != "c-calc-new" || len(m["links"].([]any)) != 2 || m["stamp"] != "s1" || m["calc"] == nil {
		t.Fatalf("%d %v", code, m)
	}
	if len(f.did) != 1 || f.did[0] != "calc true [a b]" {
		t.Errorf("페이지에 한 것: %v", f.did)
	}
	// 계산이 안 되는 규격은 올리지 않는다.
	code, m = call(t, s, "POST", "/api/do", `{"op":"add_calc","spec":{"vars":{"a":{"number":1}},"rows":[{"name":"x","expr":"b * 2"}]}}`, key)
	if e, _ := m["error"].(string); code != 400 || e == "" || len(f.did) != 1 {
		t.Errorf("틀린 규격: %d %v %v", code, m, f.did)
	}
	code, m = call(t, s, "POST", "/api/do", `{"op":"add_calc"}`, key)
	if code != 400 || len(f.did) != 1 {
		t.Errorf("빈 규격: %d %v", code, m)
	}
}
