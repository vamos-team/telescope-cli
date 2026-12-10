package canvas

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"stella/internal/api"
)

// shareServer 는 사람 찾기와 공유 명단을 흉내 낸다. 이름은 지어낸 것이다.
type shareServer struct {
	members []map[string]any
	puts    []string
	owner   bool
}

func (f *shareServer) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	ok := func(v any) { _ = json.NewEncoder(w).Encode(map[string]any{"data": v}) }
	state := func() map[string]any {
		return map[string]any{"ownerId": 1, "owner": map[string]any{"id": 1, "name": "홍길동", "dept": "재무팀"}, "members": f.members}
	}
	switch {
	case r.URL.Path == "/api/v1/users":
		q := r.URL.Query().Get("q")
		all := []map[string]any{
			{"id": 1, "employeeNo": "E0001", "name": "홍길동", "dept": "재무팀", "job": "팀장"},
			{"id": 2, "employeeNo": "E0002", "name": "김하나", "dept": "재무팀", "job": "회계"},
			{"id": 3, "employeeNo": "E0003", "name": "김하나", "dept": "전략팀", "job": "기획"},
			{"id": 4, "employeeNo": "E0004", "name": "이두리", "dept": "전략팀", "job": "기획"},
		}
		out := []map[string]any{}
		for _, p := range all {
			if strings.Contains(p["name"].(string), q) || strings.Contains(p["dept"].(string), q) {
				out = append(out, p)
			}
		}
		ok(out)
	case r.URL.Path == "/api/v1/canvases/9/shares" && r.Method == http.MethodGet:
		ok(state())
	case r.URL.Path == "/api/v1/canvases/9/shares" && r.Method == http.MethodPut:
		b, _ := io.ReadAll(r.Body)
		f.puts = append(f.puts, strings.TrimSpace(string(b)))
		if !f.owner {
			w.WriteHeader(http.StatusForbidden)
			_ = json.NewEncoder(w).Encode(map[string]any{"data": nil, "error": map[string]any{"code": "K002", "message": "이 페이지를 수정할 권한이 없습니다."}})
			return
		}
		var body struct {
			Members []map[string]any `json:"members"`
		}
		_ = json.Unmarshal(b, &body)
		names := map[float64]string{2: "김하나", 3: "김하나", 4: "이두리"}
		f.members = nil
		for _, m := range body.Members {
			m["name"] = names[m["userId"].(float64)]
			f.members = append(f.members, m)
		}
		ok(state())
	default:
		w.WriteHeader(http.StatusNotFound)
	}
}

func shareEnv(t *testing.T) (*shareServer, *User, func(name, args string) (map[string]any, error)) {
	t.Helper()
	f := &shareServer{owner: true, members: []map[string]any{{"userId": 2, "role": "edit", "name": "김하나", "dept": "재무팀"}}}
	srv := httptest.NewServer(f)
	t.Cleanup(srv.Close)
	c := api.New(srv.URL, func() (string, error) { return "test-token", nil })
	tools := Tools(c, Local{}, func() string { return "9" }, func(string) error { return nil })
	call := func(name, args string) (map[string]any, error) {
		for _, tl := range tools {
			if tl.Name == name {
				v, err := tl.Run(context.Background(), json.RawMessage(args))
				if err != nil {
					return nil, err
				}
				b, _ := json.Marshal(v)
				var m map[string]any
				return m, json.Unmarshal(b, &m)
			}
		}
		t.Fatalf("도구 없음: %s", name)
		return nil, nil
	}
	return f, ForUser(c, Local{}), call
}

func TestFindPeopleHidesEmployeeNo(t *testing.T) {
	_, _, call := shareEnv(t)
	res, err := call("find_people", `{"q":"김하나"}`)
	if err != nil {
		t.Fatal(err)
	}
	b, _ := json.Marshal(res)
	if strings.Contains(string(b), "E000") || !strings.Contains(string(b), `"dept":"전략팀"`) || !strings.Contains(res["note"].(string), "2명이 맞습니다") {
		t.Errorf("결과 = %s", b)
	}
	if _, err := call("find_people", `{"q":"  "}`); err == nil {
		t.Error("빈 검색어를 받았다")
	}
}

// 한 사람을 초대해도 이미 있던 사람의 권한은 그대로 보내야 한다. 서버는 목록에 없는 사람을 내보낸다.
func TestInviteKeepsExistingMembers(t *testing.T) {
	f, _, call := shareEnv(t)
	res, err := call("share_canvas", `{"user_id":4,"role":"view"}`)
	if err != nil {
		t.Fatal(err)
	}
	if len(f.puts) != 1 || f.puts[0] != `{"members":[{"userId":2,"role":"edit"},{"userId":4,"role":"view"}]}` {
		t.Fatalf("보낸 명단 = %v", f.puts)
	}
	if res["result"] != "초대했습니다" || len(res["members"].([]any)) != 2 {
		t.Errorf("결과 = %v", res)
	}
	// 같은 권한이면 서버에 보내지 않는다.
	res, _ = call("share_canvas", `{"user_id":4,"role":"view"}`)
	if len(f.puts) != 1 || !strings.Contains(res["result"].(string), "이미 그 권한") {
		t.Errorf("같은 권한: %v %v", f.puts, res)
	}
	// 권한만 바꾼다.
	res, _ = call("share_canvas", `{"user_id":4,"role":"edit"}`)
	if f.puts[1] != `{"members":[{"userId":2,"role":"edit"},{"userId":4,"role":"edit"}]}` || res["result"] != "권한을 바꿨습니다" {
		t.Errorf("권한 변경: %v %v", f.puts, res)
	}
	// 한 사람만 뺀다.
	res, _ = call("share_canvas", `{"user_id":2,"role":"none"}`)
	if f.puts[2] != `{"members":[{"userId":4,"role":"edit"}]}` || res["result"] != "명단에서 뺐습니다" {
		t.Errorf("빼기: %v %v", f.puts, res)
	}
}

func TestShareRefusals(t *testing.T) {
	f, user, call := shareEnv(t)
	for args, want := range map[string]string{
		`{"user_id":1,"role":"edit"}`:  "소유자는",
		`{"user_id":4,"role":"none"}`:  "공유 명단에 없습니다",
		`{"user_id":4,"role":"owner"}`: "가운데 하나여야",
		`{"role":"edit"}`:              "user_id 를 넣어",
	} {
		if _, err := call("share_canvas", args); err == nil || !strings.Contains(err.Error(), want) {
			t.Errorf("%s: %v", args, err)
		}
	}
	if len(f.puts) != 0 {
		t.Errorf("거절해야 할 요청을 서버에 보냈다: %v", f.puts)
	}
	f.owner = false
	if _, _, err := user.Share(context.Background(), "9", 4, "edit"); err == nil || !strings.Contains(err.Error(), "소유자만") {
		t.Errorf("소유자가 아닐 때: %v", err)
	}
}

func TestListMembers(t *testing.T) {
	_, user, call := shareEnv(t)
	res, err := call("list_canvas_members", `{}`)
	if err != nil {
		t.Fatal(err)
	}
	owner := res["owner"].(map[string]any)
	m := res["members"].([]any)[0].(map[string]any)
	if owner["name"] != "홍길동" || m["name"] != "김하나" || m["role"] != "edit" || res["canvas_id"] != "9" {
		t.Errorf("명단 = %v", res)
	}
	sh, err := user.Shares(context.Background(), "9")
	if err != nil || sh.OwnerName() == "" || RoleName(sh.Members[0].Role) != "편집" {
		t.Errorf("%+v %v", sh, err)
	}
}
