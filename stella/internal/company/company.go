// Package company 는 telescope 가 다루는 회사 목록이다. 목록은 코드에 적어 두지 않고
// telescope 의 공개 경로(GET /api/v1/companies)에서 받는다. 관리자가 회사를 더하거나 끄면 그대로 따라간다.
package company

import (
	"context"
	"errors"
	"net/http"
	"strings"
	"sync"
	"time"

	"stella/internal/api"
)

// Company 는 회사 한 곳이다(telescope 의 CompanyResponse).
type Company struct {
	Short        string `json:"shortName"` // 회사 키(예: SKT). 문서·지표·의견의 company 값과 같다
	Name         string `json:"name"`      // 정식 이름
	StockCode    string `json:"stockCode"` // 종목코드. 비상장이면 비어 있다
	Listed       bool   `json:"listed"`    // 상장사인지. 지표·예측모델은 상장사만 받는다
	Industry     string `json:"industry"`
	IndustryName string `json:"industryName"`
}

// List 는 켜진 회사들이다. telescope 가 정한 순서 그대로다.
type List []Company

// ttl 동안은 받은 목록을 다시 쓴다. 회사는 자주 바뀌지 않는다.
const ttl = 10 * time.Minute

var cache = struct {
	sync.Mutex
	m map[string]cached
}{m: map[string]cached{}}

type cached struct {
	at   time.Time
	list List
}

// Load 는 telescope 의 회사 목록을 받는다. 같은 서버면 10분 동안 받은 목록을 다시 쓴다.
func Load(ctx context.Context, c *api.Client) (List, error) {
	if c == nil {
		return nil, errors.New("telescope 에 연결되어 있지 않습니다")
	}
	cache.Lock()
	if e, ok := cache.m[c.BaseURL]; ok && time.Since(e.at) < ttl {
		cache.Unlock()
		return e.list, nil
	}
	cache.Unlock()
	var list List
	if err := c.Do(ctx, http.MethodGet, "/api/v1/companies", nil, nil, &list); err != nil {
		return nil, err
	}
	cache.Lock()
	cache.m[c.BaseURL] = cached{at: time.Now(), list: list}
	cache.Unlock()
	return list, nil
}

// Forget 는 받아 둔 목록을 버린다(시험용).
func Forget() {
	cache.Lock()
	cache.m = map[string]cached{}
	cache.Unlock()
}

// key 는 이름을 견줄 때 쓰는 모양이다. 대소문자, 빈칸, "(주)"·"주식회사" 같은 붙임말을 뺀다.
func key(s string) string {
	s = strings.ToLower(strings.Join(strings.Fields(s), ""))
	for _, w := range []string{"(주)", "㈜", "주식회사"} {
		s = strings.ReplaceAll(s, w, "")
	}
	return s
}

// Find 는 짧은 이름, 정식 이름, 종목코드 가운데 하나로 회사를 찾는다.
func (l List) Find(s string) (Company, bool) {
	k := key(s)
	if k == "" {
		return Company{}, false
	}
	for _, c := range l {
		if key(c.Short) == k || key(c.Name) == k || (c.StockCode != "" && c.StockCode == k) {
			return c, true
		}
	}
	return Company{}, false
}

// Shorts 는 회사 키들이다. listed 면 상장사만 돌려준다.
func (l List) Shorts(listed bool) []string {
	out := make([]string, 0, len(l))
	for _, c := range l {
		if !listed || c.Listed {
			out = append(out, c.Short)
		}
	}
	return out
}

// Names 는 "키(정식 이름)"를 쉼표로 이은 한 줄이다. 고를 수 있는 회사를 알릴 때 쓴다.
func (l List) Names(listed bool) string {
	parts := make([]string, 0, len(l))
	for _, c := range l {
		if listed && !c.Listed {
			continue
		}
		if c.Name != "" && key(c.Name) != key(c.Short) {
			parts = append(parts, c.Short+"("+c.Name+")")
		} else {
			parts = append(parts, c.Short)
		}
	}
	return strings.Join(parts, ", ")
}

// Order 는 목록에서의 자리다(1부터). 없으면 0 이다.
func (l List) Order(short string) int {
	for i, c := range l {
		if c.Short == short {
			return i + 1
		}
	}
	return 0
}

// Resolve 는 사용자가 적은 회사를 telescope 의 회사 키로 맞춘다. listed 면 상장사만 받는다.
// 목록을 받지 못하면(연결 실패 등) 적은 값을 그대로 돌려주고, 맞는지는 telescope 가 가리게 둔다.
func Resolve(ctx context.Context, c *api.Client, s string, listed bool) (string, error) {
	s = strings.TrimSpace(s)
	if s == "" {
		return "", errors.New("회사를 넣어 주세요")
	}
	l, err := Load(ctx, c)
	if err != nil || len(l) == 0 {
		return s, nil
	}
	co, ok := l.Find(s)
	switch {
	case !ok:
		return "", errors.New("telescope 에 없는 회사입니다: " + s + ". 고를 수 있는 회사: " + l.Names(listed))
	case listed && !co.Listed:
		return "", errors.New(co.Short + " 는 상장사가 아니라 이 기능에서 쓸 수 없습니다. 고를 수 있는 회사: " + l.Names(true))
	}
	return co.Short, nil
}
