package canvas

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/url"
	"strings"

	"stella/internal/api"
	"stella/internal/tool"
)

// Person 은 찾은 사람 한 명이다(GET /api/v1/users 의 UserSearchResponse).
type Person struct {
	ID         int64  `json:"id"`
	EmployeeNo string `json:"employeeNo"`
	Name       string `json:"name"`
	Dept       string `json:"dept"`
	Job        string `json:"job"`
}

// Member 는 공유 명단의 한 사람이다(ShareMemberResponse). Role 은 edit 또는 view.
type Member struct {
	UserID int64  `json:"userId"`
	Role   string `json:"role"`
	Name   string `json:"name"`
	Dept   string `json:"dept"`
}

// Shares 는 페이지의 공유 명단이다(CanvasSharesResponse). 소유자는 Members 에 없다.
type Shares struct {
	OwnerID int64    `json:"ownerId"`
	Owner   userRef  `json:"owner"`
	Members []Member `json:"members"`
}

// OwnerName 은 소유자의 이름이다.
func (s *Shares) OwnerName() string { return person(&s.Owner) }

// RoleName 은 권한을 사람이 읽는 말로 바꾼다.
func RoleName(role string) string {
	switch role {
	case "edit":
		return "편집"
	case "view":
		return "보기"
	case "owner":
		return "소유자"
	}
	return role
}

func (s *svc) people(ctx context.Context, q string) ([]Person, error) {
	q = strings.TrimSpace(q)
	if q == "" {
		return nil, errors.New("찾을 사람의 이름, 부서, 사번 가운데 하나를 넣어 주세요")
	}
	var out []Person
	if err := s.c.Do(ctx, http.MethodGet, "/api/v1/users", url.Values{"q": {q}}, nil, &out); err != nil {
		return nil, explain(err)
	}
	return out, nil
}

func (s *svc) shares(ctx context.Context, id string) (*Shares, error) {
	out := &Shares{}
	if err := s.c.Do(ctx, http.MethodGet, base+"/"+id+"/shares", nil, nil, out); err != nil {
		return nil, explain(err)
	}
	return out, nil
}

// share 는 한 사람의 권한을 정한다. role 이 "none" 이면 명단에서 뺀다.
// 서버는 명단을 통째로 바꾸므로, 지금 명단을 읽어 그 사람만 고친 목록을 보낸다. 다른 사람의 권한은 그대로 둔다.
func (s *svc) share(ctx context.Context, id string, userID int64, role string) (after *Shares, what string, err error) {
	if role != "edit" && role != "view" && role != "none" {
		return nil, "", errors.New("권한은 edit(편집), view(보기), none(내보내기) 가운데 하나여야 합니다")
	}
	cur, err := s.shares(ctx, id)
	if err != nil {
		return nil, "", err
	}
	if userID == cur.OwnerID {
		return nil, "", errors.New("소유자는 공유 명단에 넣거나 뺄 수 없습니다")
	}
	type entry struct {
		UserID int64  `json:"userId"`
		Role   string `json:"role"`
	}
	next := []entry{}
	found := false
	for _, m := range cur.Members {
		if m.UserID != userID {
			next = append(next, entry{m.UserID, m.Role})
			continue
		}
		found = true
		switch {
		case role == "none":
			what = "removed"
		case m.Role == role:
			return cur, "same", nil
		default:
			what = "changed"
			next = append(next, entry{userID, role})
		}
	}
	if !found {
		if role == "none" {
			return nil, "", errors.New("그 사람은 이 페이지의 공유 명단에 없습니다")
		}
		what = "added"
		next = append(next, entry{userID, role})
	}
	after = &Shares{}
	err = s.c.Do(ctx, http.MethodPut, base+"/"+id+"/shares", nil, map[string]any{"members": next}, after)
	if api.IsCode(err, "K002") {
		return nil, "", errors.New("공유는 페이지의 소유자만 바꿀 수 있습니다 (K002)")
	}
	if err != nil {
		return nil, "", explain(err)
	}
	return after, what, nil
}

// ---- 화면과 명령에서 쓰는 것 ----

func (u *User) People(ctx context.Context, q string) ([]Person, error) { return u.s.people(ctx, q) }

func (u *User) Shares(ctx context.Context, id string) (*Shares, error) { return u.s.shares(ctx, id) }

// Share 는 한 사람을 초대하거나(edit, view) 내보낸다(none). what 은 added, changed, removed, same 가운데 하나다.
func (u *User) Share(ctx context.Context, id string, userID int64, role string) (*Shares, string, error) {
	return u.s.share(ctx, id, userID, role)
}

// ---- 에이전트 도구 ----

func sharesView(id string, sh *Shares) map[string]any {
	members := make([]map[string]any, 0, len(sh.Members))
	for _, m := range sh.Members {
		members = append(members, map[string]any{"user_id": m.UserID, "name": m.Name, "dept": m.Dept, "role": m.Role})
	}
	return map[string]any{"canvas_id": id, "owner": map[string]any{"user_id": sh.OwnerID, "name": sh.Owner.Name, "dept": sh.Owner.Dept}, "members": members}
}

func (s *svc) findPeople(ctx context.Context, raw json.RawMessage) (any, error) {
	var in struct {
		Q string `json:"q"`
	}
	if err := decode(raw, &in); err != nil {
		return nil, err
	}
	ps, err := s.people(ctx, in.Q)
	if err != nil {
		return nil, err
	}
	// 사번은 에이전트에게 주지 않는다. 고르는 데는 이름, 부서, 직무면 충분하다.
	out := make([]map[string]any, 0, len(ps))
	for _, p := range ps {
		out = append(out, map[string]any{"user_id": p.ID, "name": p.Name, "dept": p.Dept, "job": p.Job})
	}
	res := map[string]any{"people": out}
	switch len(out) {
	case 0:
		res["note"] = "맞는 사람이 없습니다. 이름의 일부나 부서로 다시 찾아 보세요."
	case 1:
	default:
		res["note"] = fmt.Sprintf("%d명이 맞습니다. 누구인지 사용자에게 부서와 직무를 보여 주고 확인해 주세요.", len(out))
	}
	return res, nil
}

func (s *svc) listMembers(ctx context.Context, raw json.RawMessage) (any, error) {
	var in struct {
		CanvasID flexID `json:"canvas_id"`
	}
	if err := decode(raw, &in); err != nil {
		return nil, err
	}
	id, err := s.canvasID(in.CanvasID)
	if err != nil {
		return nil, err
	}
	if err := serverOnly(id); err != nil {
		return nil, err
	}
	sh, err := s.shares(ctx, id)
	if err != nil {
		return nil, err
	}
	return sharesView(id, sh), nil
}

func (s *svc) shareTool(ctx context.Context, raw json.RawMessage) (any, error) {
	var in struct {
		CanvasID flexID `json:"canvas_id"`
		UserID   *int64 `json:"user_id"`
		Role     string `json:"role"`
	}
	if err := decode(raw, &in); err != nil {
		return nil, err
	}
	if in.UserID == nil || *in.UserID <= 0 {
		return nil, errors.New("user_id 를 넣어 주세요. find_people 결과의 user_id 입니다")
	}
	id, err := s.canvasID(in.CanvasID)
	if err != nil {
		return nil, err
	}
	if err := serverOnly(id); err != nil {
		return nil, err
	}
	sh, what, err := s.share(ctx, id, *in.UserID, strings.ToLower(strings.TrimSpace(in.Role)))
	if err != nil {
		return nil, err
	}
	out := sharesView(id, sh)
	out["result"] = map[string]string{"added": "초대했습니다", "changed": "권한을 바꿨습니다", "removed": "명단에서 뺐습니다", "same": "이미 그 권한입니다. 바꾼 것이 없습니다"}[what]
	return out, nil
}

func shareTools(s *svc) []tool.Tool {
	return []tool.Tool{
		{
			Name: "find_people",
			Description: "telescope 사용자 가운데 이름, 부서, 사번의 일부로 사람을 찾습니다. 페이지에 초대할 사람의 user_id 를 얻을 때 씁니다. " +
				"결과는 사람마다 user_id, 이름, 부서, 직무입니다. 같은 이름이 여럿일 수 있으니, 둘 이상이 나오면 부서와 직무를 사용자에게 보여 주고 누구인지 확인합니다.",
			Schema: tool.Object(map[string]any{
				"q": tool.Prop("string", "찾을 낱말입니다. 이름이나 부서의 일부를 넣습니다."),
			}, "q"),
			Run: s.findPeople,
		},
		{
			Name:        "list_canvas_members",
			Description: "페이지를 누구와 함께 쓰는지 봅니다. 소유자와, 초대된 사람마다 user_id, 이름, 부서, 권한(edit 편집, view 보기)을 돌려줍니다.",
			Schema:      tool.Object(withCanvas(map[string]any{})),
			Run:         s.listMembers,
		},
		{
			Name: "share_canvas",
			Description: "페이지에 사람을 초대하거나, 권한을 바꾸거나, 명단에서 뺍니다. 초대는 수락 없이 바로 반영되고 그 사람이 페이지의 카드와 메모를 모두 보게 됩니다. " +
				"사용자가 분명히 부탁했을 때만 부릅니다. user_id 는 find_people 이나 list_canvas_members 결과에서 받은 값만 넣고, 이름으로 짐작하지 않습니다. " +
				"role 은 edit(편집), view(보기), none(명단에서 빼기)입니다. 사용자가 권한을 말하지 않았으면 edit 로 초대합니다. " +
				"다른 사람의 권한은 그대로 둡니다. 페이지의 소유자만 할 수 있습니다. 바뀐 뒤의 명단을 돌려주니 답에 누구를 어떤 권한으로 넣었는지 알립니다.",
			Schema: tool.Object(withCanvas(map[string]any{
				"user_id": tool.Prop("integer", "대상 사람의 user_id 입니다."),
				"role":    map[string]any{"type": "string", "enum": []string{"edit", "view", "none"}, "description": "edit 는 편집, view 는 보기, none 은 명단에서 빼기입니다."},
			}), "user_id", "role"),
			Run: s.shareTool,
		},
	}
}
