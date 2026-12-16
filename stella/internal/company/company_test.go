package company

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"

	"stella/internal/api"
)

func server(t *testing.T, calls *atomic.Int32) *api.Client {
	t.Helper()
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/api/v1/companies" {
			t.Errorf("다른 경로: %s", r.URL.Path)
		}
		calls.Add(1)
		_ = json.NewEncoder(w).Encode(map[string]any{"data": []map[string]any{
			{"shortName": "SKT", "name": "SK텔레콤", "stockCode": "017670", "listed": true},
			{"shortName": "KT", "name": "케이티", "listed": true},
			{"shortName": "LGU+", "name": "LG유플러스", "listed": true},
			{"shortName": "SKB", "name": "SK브로드밴드", "listed": false},
		}})
	}))
	t.Cleanup(srv.Close)
	Forget()
	t.Cleanup(Forget)
	return api.New(srv.URL, func() (string, error) { return "tok", nil })
}

func TestResolve(t *testing.T) {
	var calls atomic.Int32
	c := server(t, &calls)
	ctx := context.Background()
	for in, want := range map[string]string{"sk 텔레콤": "SKT", "LG유플러스": "LGU+", "lgu+": "LGU+", "kt": "KT", "017670": "SKT", "(주)케이티": "KT"} {
		if got, err := Resolve(ctx, c, in, true); err != nil || got != want {
			t.Errorf("Resolve(%q) = %q, %v", in, got, err)
		}
	}
	if got, err := Resolve(ctx, c, "skb", false); err != nil || got != "SKB" {
		t.Errorf("비상장도 받아야 합니다: %q %v", got, err)
	}
	if _, err := Resolve(ctx, c, "SKB", true); err == nil || !strings.Contains(err.Error(), "상장사가 아니") {
		t.Errorf("상장사만 받는 곳: %v", err)
	}
	if _, err := Resolve(ctx, c, "삼성", false); err == nil || !strings.Contains(err.Error(), "SKB(SK브로드밴드)") {
		t.Errorf("없는 회사는 고를 수 있는 회사를 알려야 합니다: %v", err)
	}
	if calls.Load() != 1 {
		t.Errorf("목록은 한 번만 받아야 합니다: %d", calls.Load())
	}
}

func TestResolvePassesThroughWhenOffline(t *testing.T) {
	Forget()
	c := api.New("http://127.0.0.1:1", func() (string, error) { return "tok", nil })
	if got, err := Resolve(context.Background(), c, "SKT", true); err != nil || got != "SKT" {
		t.Errorf("목록을 못 받으면 그대로 넘겨 telescope 가 가리게 합니다: %q %v", got, err)
	}
}

func TestOrderAndNames(t *testing.T) {
	var calls atomic.Int32
	l, err := Load(context.Background(), server(t, &calls))
	if err != nil {
		t.Fatal(err)
	}
	if l.Order("KT") != 2 || l.Order("없음") != 0 {
		t.Error("순서")
	}
	if got := strings.Join(l.Shorts(true), ","); got != "SKT,KT,LGU+" {
		t.Errorf("상장사 = %s", got)
	}
}
