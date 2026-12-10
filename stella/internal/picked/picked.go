// Package picked 는 stella 가 실시간 검색에서 고른 뉴스 기사(POST /api/v1/news/live/pins)의 번호를 기억한다.
// 고른 기사는 telescope 판에 따라 곧바로 열리기도 하고(적재 전 표시 pending), 다음 적재 뒤에야 열리기도 한다.
// 뒤의 경우에 카드 올리기와 근거 확인이 "적재되지 않은 기사"라고만 말하지 않고, 고른 기사라 적재 뒤에 열린다고 알리려고 둔다.
// 도구 서버는 차례마다 새로 뜨므로 사용자 캐시 폴더의 파일 하나에 둔다. 기사 번호만 담는다.
package picked

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"time"
)

// keep 은 고른 기록을 두는 기간이다. 적재는 하루에 한 번이라 며칠이면 충분하다.
const keep = 7 * 24 * time.Hour

// Dir 는 기록을 둘 캐시 폴더를 돌려준다. 시험에서 바꾼다.
var Dir = os.UserCacheDir

var now = time.Now

var mu sync.Mutex

func file() (string, error) {
	d, err := Dir()
	if err != nil {
		return "", err
	}
	return filepath.Join(d, "stella", "picked-news.json"), nil
}

func load() map[string]time.Time {
	out := map[string]time.Time{}
	p, err := file()
	if err != nil {
		return out
	}
	b, err := os.ReadFile(p)
	if err != nil {
		return out
	}
	_ = json.Unmarshal(b, &out)
	for id, at := range out {
		if now().Sub(at) > keep {
			delete(out, id)
		}
	}
	return out
}

// Remember 는 고른 기사 번호(news:…)를 남긴다. 파일 쓰기 실패는 넘어간다(고르기 자체는 이미 됐다).
func Remember(ids ...string) {
	mu.Lock()
	defer mu.Unlock()
	m := load()
	for _, id := range ids {
		if id = strings.ToLower(strings.TrimSpace(id)); id != "" {
			m[id] = now()
		}
	}
	p, err := file()
	if err != nil {
		return
	}
	b, err := json.Marshal(m)
	if err != nil {
		return
	}
	if os.MkdirAll(filepath.Dir(p), 0o700) == nil {
		_ = os.WriteFile(p, b, 0o600)
	}
}

// Has 는 최근에 이 기사를 골랐는지 본다.
func Has(id string) bool {
	mu.Lock()
	defer mu.Unlock()
	_, ok := load()[strings.ToLower(strings.TrimSpace(id))]
	return ok
}
