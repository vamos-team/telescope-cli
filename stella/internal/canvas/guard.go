package canvas

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"os"
	"strings"

	"stella/internal/api"
	"stella/internal/tool"
)

// Pages 는 작업 중인 페이지를 읽고 정하는 곳이다. 작업 중인 페이지는 사용자가 정한다(/page, /new, stella page, --page).
type Pages struct {
	// Current 는 작업 중인 페이지의 번호와 이름이다. 부를 때마다 새로 읽는다(대화 중에 사용자가 바꿀 수 있다). 없으면 빈 글이다.
	Current func() (id, name string)
	// Set 은 작업 중인 페이지를 정한다. id 가 비면 비운다.
	Set func(id, name string) error
	// Agent 가 참이면 에이전트에게 주는 묶음이다. 에이전트는 작업 중인 페이지를 바꾸지 못하고,
	// 페이지가 있으면 새로 만들지 못하며, 카드와 메모는 작업 중인 페이지에만 쓴다.
	Agent bool
	// Confirm 이 있으면 에이전트가 telescope 페이지에 글을 쓰기 전에 부른다. 오류를 돌려주면 쓰지 않는다.
	// 대화 화면이 이 대화에서 사내 자료를 읽었을 때만 사용자에게 글을 보여 주고 묻는다.
	Confirm func(ctx context.Context, what, page string, texts []string) error
}

// writeLabel 은 글이 서버에 저장되는 도구와, 사용자에게 보일 그 일의 이름이다.
var writeLabel = map[string]string{
	"create_canvas": "새 페이지 이름", "add_memo": "메모 추가", "add_question_memo": "질문 메모 추가",
	"add_summary_memo": "요약 메모 추가", "link_cards": "선에 다는 메모", "update_memo": "메모 고치기",
	"mark_card": "강조 표시", "send_canvas_events": "페이지 변경",
}

// textKeys 는 도구 입력에서 에이전트가 지어 쓰는 글이 들어가는 칸이다.
var textKeys = map[string]bool{
	"name": true, "text": true, "topic": true, "title": true, "group": true,
	"interpretation": true, "memo": true, "note": true, "content": true,
}

// freeTexts 는 도구 입력에서 서버에 저장될 글을 모은다. 입력에 적힌 순서를 따른다.
func freeTexts(raw json.RawMessage) []string {
	var out []string
	var walk func(dec *json.Decoder, key string)
	walk = func(dec *json.Decoder, key string) {
		tok, err := dec.Token()
		if err != nil {
			return
		}
		switch v := tok.(type) {
		case json.Delim:
			switch v {
			case '{':
				for dec.More() {
					k, err := dec.Token()
					if err != nil {
						return
					}
					name, _ := k.(string)
					walk(dec, name)
				}
			case '[':
				for dec.More() {
					walk(dec, key) // 글의 목록이면 항목마다 같은 칸으로 본다
				}
			}
			_, _ = dec.Token() // 닫는 괄호
		case string:
			if textKeys[key] && strings.TrimSpace(v) != "" {
				out = append(out, strings.TrimSpace(v))
			}
		}
	}
	walk(json.NewDecoder(strings.NewReader(string(raw))), "")
	return out
}

// confirm 은 telescope 페이지에 글을 쓰기 전에 사용자에게 묻는다. 글이 없는 호출은 묻지 않는다.
func (s *svc) confirm(ctx context.Context, tool, page string, raw json.RawMessage) error {
	what, ok := writeLabel[tool]
	if !ok || s.pages.Confirm == nil {
		return nil
	}
	texts := freeTexts(raw)
	if len(texts) == 0 {
		return nil
	}
	if err := s.pages.Confirm(ctx, what, page, texts); err != nil {
		return fmt.Errorf("%v. 이 글은 telescope 페이지에 올리지 않았습니다. 같은 글을 다시 올리려 하지 말고, 사용자에게 그렇게 알립니다(사내 자료가 섞인 정리는 내 컴퓨터 페이지에 둡니다)", err)
	}
	return nil
}

const noWorking = "작업 중인 페이지가 없습니다. 대화 중이면 어느 페이지에 올릴지 사용자에게 먼저 물어봅니다(list_canvases 로 후보를 보여 줄 수 있습니다). " +
	"정해진 페이지를 open_canvas 로 열면 그 페이지가 작업 중인 페이지가 되고, 사용자가 /page 나 /new 로 정해도 됩니다"

// readOnly 는 다른 페이지를 읽어도 되는 도구다. 나머지 페이지 도구는 작업 중인 페이지에만 쓴다.
// create_canvas 는 따로 막는다(작업 중인 페이지가 있으면 만들지 않는다).
var readOnly = map[string]bool{
	"list_canvases": true, "create_canvas": true, "open_canvas": true, "canvas_changes": true,
	"get_analyst_view": true, "find_people": true, "list_canvas_members": true,
}

// Label 은 페이지를 알리는 이름이다. 예: 321 「테스트」(telescope 페이지)
func Label(id, name string) string {
	if id == "" {
		return ""
	}
	out := id
	if strings.TrimSpace(name) != "" {
		out += " 「" + strings.TrimSpace(name) + "」"
	}
	if IsLocal(id) {
		return out + "(내 컴퓨터 페이지)"
	}
	return out + "(telescope 페이지)"
}

// cur 는 작업 중인 페이지의 번호와 이름이다. 이름을 모르면 마지막으로 읽은 상태에서 찾는다.
func (s *svc) cur() (string, string) {
	if s.pages.Current == nil {
		return "", ""
	}
	id, name := s.pages.Current()
	id = strings.TrimSpace(id)
	if id != "" && name == "" {
		if snap := s.recall(id); snap != nil {
			name = snap.Name
		}
	}
	return id, name
}

func (s *svc) setCur(id, name string) error {
	if s.pages.Set == nil {
		return nil
	}
	return s.pages.Set(id, name)
}

// guard 는 에이전트가 부르는 페이지 도구 하나를 감싼다.
//   - 쓰는 도구는 작업 중인 페이지에만 쓴다. canvas_id 가 비면 작업 중인 페이지이고, 다르면 거절한다.
//   - 쓴 결과에는 어느 페이지에 썼는지(page)를 붙인다.
//   - 작업 중인 페이지가 지워졌으면 비우고 그렇게 알린다.
func (s *svc) guard(t tool.Tool) tool.Tool {
	run, write := t.Run, !readOnly[t.Name]
	t.Run = func(ctx context.Context, raw json.RawMessage) (any, error) {
		args := map[string]json.RawMessage{}
		if len(strings.TrimSpace(string(raw))) > 0 {
			if err := json.Unmarshal(raw, &args); err != nil {
				return nil, fmt.Errorf("입력을 읽지 못했습니다: %v", err)
			}
		}
		// 도구는 입력을 구조체로 다시 읽는데, encoding/json 은 키의 대소문자와 닮은 글자(ſ, K)를 접어서 맞춘다.
		// "canvaſ_id" 같은 키가 그대로 넘어가면 아래에서 확인한 번호 대신 그 값이 쓰이므로, 정확한 이름이 아니면 받지 않는다.
		for k := range args {
			if k != "canvas_id" && strings.EqualFold(k, "canvas_id") {
				return nil, errors.New("canvas_id 는 정확히 그 이름으로만 넣을 수 있습니다")
			}
		}
		var given flexID
		if v, ok := args["canvas_id"]; ok {
			if err := json.Unmarshal(v, &given); err != nil {
				return nil, fmt.Errorf("canvas_id 를 읽지 못했습니다: %v", err)
			}
		}
		cur, name := s.cur()
		target := strings.TrimSpace(string(given))
		if target == "" {
			target = cur
		}
		if write {
			if cur == "" {
				return nil, errors.New(noWorking)
			}
			if target != cur {
				return nil, fmt.Errorf("페이지 %s 에는 쓰지 않았습니다. 카드와 메모는 작업 중인 페이지 %s에만 올리고 고칩니다. 그 페이지에 올려야 하면 사용자에게 /page 로 작업 중인 페이지를 바꿔 달라고 알려 주세요", target, Label(cur, name))
			}
			args["canvas_id"], _ = json.Marshal(cur)
			if !IsLocal(cur) { // 고쳐 쓴 입력이 아니라 에이전트가 넣은 입력에서 글을 읽는다(적힌 순서 그대로 보인다)
				if err := s.confirm(ctx, t.Name, Label(cur, name), raw); err != nil {
					return nil, err
				}
			}
			raw, _ = json.Marshal(args)
		}
		v, err := run(ctx, raw)
		if err != nil {
			if target != "" && target == cur {
				err = s.gone(ctx, cur, name, err)
			}
			return nil, err
		}
		if write {
			return withPage(v, Label(cur, name)), nil
		}
		return v, nil
	}
	return t
}

// withPage 는 결과에 어느 페이지에 썼는지를 붙인다. 결과가 객체가 아니면 그대로 둔다.
func withPage(v any, page string) any {
	m, ok := v.(map[string]any)
	if !ok {
		b, err := json.Marshal(v)
		if err != nil || json.Unmarshal(b, &m) != nil || m == nil {
			return v
		}
	}
	m["page"] = page
	return m
}

// gone 은 작업 중인 페이지를 다루다 실패했을 때 그 페이지가 지워졌는지 확인한다.
// 지워졌으면 작업 중인 페이지를 비우고 그렇게 알린다. 아니면 원래 오류를 그대로 돌려준다.
func (s *svc) gone(ctx context.Context, id, name string, err error) error {
	if IsLocal(id) {
		if s.local.Dir == "" {
			return err
		}
		if _, e := os.Stat(s.local.path(id)); !os.IsNotExist(e) {
			return err
		}
	} else {
		if !strings.HasSuffix(err.Error(), "(C002)") || s.c == nil {
			return err
		}
		// C002 는 카드나 문서를 찾지 못했을 때도 오니, 페이지를 한 번 더 읽어 확인한다
		var e *api.Error
		if !errors.As(s.c.Do(ctx, http.MethodGet, base+"/"+id, nil, nil, nil), &e) || e.Code != "C002" {
			return err
		}
	}
	msg := "작업 중이던 페이지가 지워졌습니다(" + Label(id, name) + "). "
	if cerr := s.setCur("", ""); cerr != nil {
		msg += "작업 중인 페이지를 비우지 못했습니다: " + cerr.Error() + ". "
	} else {
		msg += "작업 중인 페이지를 비웠습니다. "
	}
	return errors.New(msg + "사용자에게 /page 로 다른 페이지를 고르거나 /new 로 새로 만들어 달라고 알려 주세요")
}
