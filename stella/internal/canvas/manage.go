package canvas

// 페이지 관리: 이름 바꾸기, 분기 바꾸기, 지우기. 사용자가 stella page, /page 로만 하고 에이전트 도구로는 내주지 않는다.
// telescope 페이지는 공개 API(PATCH /api/v1/canvases/{id}, PUT .../quarter, DELETE .../{id})를 부르고,
// 내 컴퓨터 페이지는 파일을 고친다. 내 컴퓨터 페이지를 지울 때는 바로 지우지 않고 휴지통 폴더(pages/.trash)로 옮긴다.

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"time"

	"stella/internal/api"
)

// maxName 은 페이지 이름의 최대 글자 수다(서버의 CanvasRenameRequest 와 같다).
const maxName = 200

// trashDir 는 지운 내 컴퓨터 페이지를 옮겨 두는 폴더의 이름이다(pages 폴더 안).
const trashDir = ".trash"

// PageInfo 는 페이지를 고치거나 지우기 전에 보일 정보다.
type PageInfo struct {
	ID      string
	Name    string
	Quarter string
	Role    string // owner, edit, view
	Owner   string // 만든 사람 이름(telescope 페이지)
	Cards   int
	Members int // 함께 쓰는 사람 수(소유자 뺌). 모르면 -1, 내 컴퓨터 페이지는 0
}

// Local 은 내 컴퓨터 페이지인지다.
func (p *PageInfo) Local() bool { return IsLocal(p.ID) }

// IsOwner 는 이 페이지를 만든 사람인지다. 내 컴퓨터 페이지는 언제나 내 것이다.
func (p *PageInfo) IsOwner() bool { return p.Role == "owner" }

// Info 는 페이지 하나의 이름, 분기, 내 권한, 카드 수, 함께 쓰는 사람 수를 읽는다.
func (u *User) Info(ctx context.Context, id string) (*PageInfo, error) {
	if !digits.MatchString(id) && !IsLocal(id) {
		return nil, fmt.Errorf("페이지 번호가 올바르지 않습니다: %q", id)
	}
	d, err := u.s.get(ctx, id)
	if err != nil {
		return nil, err
	}
	p := &PageInfo{ID: id, Name: d.Meta.Name, Quarter: d.Meta.Quarter, Role: d.Meta.MyRole, Owner: person(d.Meta.Owner), Cards: len(d.Cards)}
	if IsLocal(id) {
		return p, nil
	}
	p.Members = -1
	if sh, err := u.s.shares(ctx, id); err == nil {
		p.Members = len(sh.Members)
	}
	return p, nil
}

// Check 는 페이지가 아직 있는지 보고 이름을 돌려준다. 지워졌거나 더는 볼 수 없으면 gone 이 참이다.
// 목록(최근 200개까지만 받음)이 아니라 페이지 하나를 직접 읽어 판단한다. 내 컴퓨터 페이지는 파일이 있는지로 본다.
// 서버에 닿지 않는 것처럼 알 수 없을 때는 err 를 돌려주고 gone 은 거짓이다.
func (u *User) Check(ctx context.Context, id string) (name string, gone bool, err error) {
	if IsLocal(id) {
		if u.s.local.Dir == "" {
			return "", false, errors.New(errNoLocal)
		}
		if _, e := os.Stat(u.s.local.path(id)); os.IsNotExist(e) {
			return "", true, nil
		}
		d, e := u.s.local.load(id)
		if e != nil {
			return "", false, e
		}
		return d.Meta.Name, false, nil
	}
	if !digits.MatchString(id) {
		return "", true, nil
	}
	var d detail
	e := u.s.c.Do(ctx, http.MethodGet, base+"/"+id, nil, nil, &d)
	if api.IsCode(e, "C002") || api.IsCode(e, "K001") {
		return "", true, nil
	}
	if e != nil {
		return "", false, explain(e)
	}
	return d.Meta.Name, false, nil
}

// cleanName 은 새 이름을 다듬고 확인한다.
func cleanName(name string) (string, error) {
	name = strings.Join(strings.Fields(name), " ")
	if name == "" {
		return "", errors.New("새 이름을 넣어 주세요")
	}
	if n := len([]rune(name)); n > maxName {
		return "", fmt.Errorf("이름이 너무 깁니다(%d자). %d자까지 쓸 수 있습니다", n, maxName)
	}
	return name, nil
}

// looseQuarter 는 사용자가 치는 분기 모양이다: "2026 3", "2026년 3분기", "2026년3분기", "2026 3분기".
var looseQuarter = regexp.MustCompile(`^(\d{4})\s*년?\s*([1-4])\s*(분기)?$`)

// CleanQuarter 는 "2026년 3분기" 모양으로 다듬고 확인한다. "2026 3", "2026년3분기" 같은 모양도 받는다.
func CleanQuarter(q string) (string, error) {
	if m := looseQuarter.FindStringSubmatch(strings.TrimSpace(q)); m != nil {
		q = m[1] + "년 " + m[2] + "분기"
	}
	if !quarterRe.MatchString(q) {
		return "", errors.New("분기는 \"2026년 3분기\"처럼 넣어 주세요")
	}
	return q, nil
}

// Rename 은 페이지의 이름을 바꾸고 바뀐 이름을 돌려준다. telescope 페이지는 소유자와 편집 권한이 있는 사람이 바꿀 수 있다.
// 작업 중인 페이지면 기억해 둔 이름도 바꾼다.
func (u *User) Rename(ctx context.Context, id, name string, p Pages) (string, error) {
	name, err := cleanName(name)
	if err != nil {
		return "", err
	}
	if IsLocal(id) {
		err = u.s.local.change(id, func(d *detail) { d.Meta.Name = name })
	} else {
		var out summary
		err = u.s.c.Do(ctx, http.MethodPatch, base+"/"+id, nil, map[string]any{"name": name}, &out)
		if api.IsCode(err, "K002") {
			return "", errors.New("이 페이지는 보기 권한만 있어 이름을 바꿀 수 없습니다")
		}
		if err != nil {
			return "", explain(err)
		}
		if out.Name != "" {
			name = out.Name
		}
	}
	if err != nil {
		return "", err
	}
	if p.Current != nil && p.Set != nil {
		if cur, _ := p.Current(); cur == id {
			_ = p.Set(id, name)
		}
	}
	return name, nil
}

// SetQuarter 는 페이지의 기준 분기를 바꾸고 바뀐 분기를 돌려준다. telescope 페이지는 소유자만 바꿀 수 있다.
func (u *User) SetQuarter(ctx context.Context, id, quarter string) (string, error) {
	quarter, err := CleanQuarter(quarter)
	if err != nil {
		return "", err
	}
	if IsLocal(id) {
		return quarter, u.s.local.change(id, func(d *detail) { d.Meta.Quarter = quarter })
	}
	var out summary
	err = u.s.c.Do(ctx, http.MethodPut, base+"/"+id+"/quarter", nil, map[string]any{"quarter": quarter}, &out)
	if api.IsCode(err, "K002") {
		return "", errors.New("분기는 이 페이지를 만든 사람만 바꿀 수 있습니다")
	}
	if err != nil {
		return "", explain(err)
	}
	if out.Quarter != "" {
		quarter = out.Quarter
	}
	return quarter, nil
}

// Delete 는 페이지를 지운다. telescope 페이지는 소유자만 지울 수 있고 되돌릴 수 없다.
// 내 컴퓨터 페이지는 휴지통 폴더로 옮기고 그 폴더를 trash 로 돌려준다.
// 작업 중인 페이지였으면 비우고, 이 컴퓨터에 남은 그 페이지의 캐시도 지운다.
func (u *User) Delete(ctx context.Context, id string, p Pages) (trash string, err error) {
	if IsLocal(id) {
		if trash, err = u.s.local.trash(id); err != nil {
			return "", err
		}
	} else {
		if !digits.MatchString(id) {
			return "", fmt.Errorf("페이지 번호가 올바르지 않습니다: %q", id)
		}
		err = u.s.c.Do(ctx, http.MethodDelete, base+"/"+id, nil, nil, nil)
		if api.IsCode(err, "K002") {
			return "", errors.New("페이지는 만든 사람만 지울 수 있습니다")
		}
		if err != nil {
			return "", explain(err)
		}
		if c, err := cachePath(id); err == nil {
			_ = os.Remove(c)
		}
	}
	if p.Current != nil && p.Set != nil {
		if cur, _ := p.Current(); cur == id {
			_ = p.Set("", "")
		}
	}
	return trash, nil
}

// change 는 잠금을 잡고 내 컴퓨터 페이지를 읽어 고친 뒤 저장한다.
func (l Local) change(id string, fn func(*detail)) error {
	if l.Dir == "" {
		return errors.New(errNoLocal)
	}
	unlock, err := l.lock(id)
	if err != nil {
		return err
	}
	defer unlock()
	d, err := l.load(id)
	if err != nil {
		return err
	}
	fn(d)
	return l.save(d)
}

// TrashDir 는 지운 내 컴퓨터 페이지를 옮겨 두는 폴더다.
func (l Local) TrashDir() string { return filepath.Join(l.Dir, trashDir) }

// trash 는 내 컴퓨터 페이지의 파일(페이지와 마지막으로 읽은 상태)을 휴지통 폴더 아래 새 폴더로 옮긴다.
// 잠금을 잡은 채 옮겨, 페이지 화면이나 에이전트가 고치는 중에 옮기지 않는다.
func (l Local) trash(id string) (string, error) {
	if l.Dir == "" {
		return "", errors.New(errNoLocal)
	}
	if _, err := os.Stat(l.path(id)); err != nil {
		return "", fmt.Errorf("내 컴퓨터 페이지 %s 을(를) 찾지 못했습니다", id)
	}
	unlock, err := l.lock(id)
	if err != nil {
		return "", err
	}
	defer unlock()
	dst := filepath.Join(l.TrashDir(), id+"-"+time.Now().Format("20060102-150405"))
	for i := 2; ; i++ {
		if _, err := os.Stat(dst); os.IsNotExist(err) {
			break
		}
		dst = filepath.Join(l.TrashDir(), fmt.Sprintf("%s-%s-%d", id, time.Now().Format("20060102-150405"), i))
	}
	if err := os.MkdirAll(dst, 0o700); err != nil {
		return "", fmt.Errorf("휴지통 폴더를 만들지 못했습니다: %v", err)
	}
	if err := os.Rename(l.path(id), filepath.Join(dst, id+".json")); err != nil {
		return "", fmt.Errorf("페이지 파일을 옮기지 못했습니다: %v", err)
	}
	seen := filepath.Join(l.Dir, id+".seen.json")
	if _, err := os.Stat(seen); err == nil {
		_ = os.Rename(seen, filepath.Join(dst, id+".seen.json"))
	}
	return dst, nil
}
