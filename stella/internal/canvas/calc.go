package canvas

// 계산 카드(kind calc): 내 컴퓨터 페이지에만 둔다. 카드에는 계산 규격(spec)과 제목만 담고,
// 값은 볼 때마다 calc.Run 으로 출처에서 다시 읽어 계산한다. 사내 자료 값(internal)이 들어갈 수 있어
// telescope 페이지에는 올리지 않는다.

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"strings"

	"stella/internal/calc"
)

const errCalcServer = "계산 카드는 내 컴퓨터 페이지에만 올립니다. telescope 페이지에서는 비교 카드(create_compare_card)를 쓰거나, 내 컴퓨터 페이지로 복사해 올려 주세요."

// InternalLine 은 사내 자료 폴더 dir 안 파일 path 의 line 번째 줄(1부터)을 읽는 함수를 돌려준다.
// 줄 번호는 read_internal_file 이 보이는 줄 번호와 같다(같은 읽기 규칙을 쓴다). dir 이 비면 nil 이다.
func InternalLine(dir string) func(path string, line int) (string, error) {
	if strings.TrimSpace(dir) == "" {
		return nil
	}
	return func(path string, line int) (string, error) {
		text, err := readInternal(dir, path)
		if err != nil {
			return "", err
		}
		return LineOf(text, path, line)
	}
}

// LineOf 는 글 text 의 line 번째 줄(1부터)을 돌려준다. path 는 오류 글에만 쓴다.
func LineOf(text, path string, line int) (string, error) {
	lines := strings.Split(strings.TrimRight(text, "\n"), "\n")
	if line < 1 || line > len(lines) {
		return "", fmt.Errorf("%s 은(는) %d줄이라 %d번째 줄이 없습니다. 파일이 바뀌었을 수 있습니다", path, len(lines), line)
	}
	return strings.TrimRight(lines[line-1], "\r"), nil
}

// calcOptions 는 계산 카드를 시험 삼아 계산할 때 쓰는 바깥 기능이다.
func (s *svc) calcOptions() calc.Options {
	if s.local.CalcInternal != nil {
		return calc.Options{Internal: s.local.CalcInternal}
	}
	return calc.Options{Internal: InternalLine(s.local.InternalDir)}
}

// specMap 은 검사한 spec 을 페이지 파일에 담을 모양(map)으로 바꾼다.
func specMap(sp *calc.Spec) (map[string]any, error) {
	b, err := json.Marshal(sp)
	if err != nil {
		return nil, err
	}
	m := map[string]any{}
	if err := json.Unmarshal(b, &m); err != nil {
		return nil, err
	}
	return m, nil
}

// calcTitle 은 카드 제목이다. spec 에 제목이 없으면 "계산"이다.
func calcTitle(sp *calc.Spec) string {
	if t := strings.TrimSpace(sp.Title); t != "" {
		return t
	}
	return "계산"
}

// addCalc 는 계산 카드를 올린다. 올리기 전에 한 번 계산해 보고, 안 되면 올리지 않는다.
func (s *svc) addCalc(ctx context.Context, raw json.RawMessage) (any, error) {
	var in struct {
		posIn
		Spec     json.RawMessage `json:"spec"`
		LinkFrom string          `json:"link_from"`
	}
	if err := decode(raw, &in); err != nil {
		return nil, err
	}
	id, err := s.canvasID(in.CanvasID)
	if err != nil {
		return nil, err
	}
	if !IsLocal(id) {
		return nil, errors.New(errCalcServer)
	}
	if len(strings.TrimSpace(string(in.Spec))) == 0 || string(in.Spec) == "null" {
		return nil, errors.New("계산 규격(spec)을 넣어 주세요. 모양은 calculate 도구의 입력과 같습니다")
	}
	sp, err := calc.Parse(in.Spec)
	if err != nil {
		return nil, err
	}
	res, err := calc.Run(ctx, s.c, sp, s.calcOptions())
	if err != nil {
		return nil, fmt.Errorf("계산해 보니 오류가 있어 카드를 올리지 않았습니다: %v", err)
	}
	m, err := specMap(sp)
	if err != nil {
		return nil, err
	}
	from := strings.TrimSpace(in.LinkFrom)
	if from != "" {
		if err := needUUID("link_from", from); err != nil {
			return nil, err
		}
		d, err := s.get(ctx, id)
		if err != nil {
			return nil, err
		}
		if findCard(d, from) == nil {
			return nil, errors.New("link_from 의 카드가 이 페이지에 없습니다. open_canvas 로 card_id 를 다시 확인해 주세요")
		}
	}
	title := calcTitle(sp)
	e := event{"type": "add_calc", "title": title, "spec": m}
	var extra []event
	lid := ""
	if from != "" {
		if lid, err = newUUID(); err != nil {
			return nil, err
		}
		extra = append(extra, event{"type": "add_link", "linkId": lid, "source": from})
	}
	out, err := s.addCalcCard(ctx, id, in.posIn, e, extra)
	if err != nil {
		return nil, err
	}
	out["title"] = title
	if lid != "" {
		out["link_id"] = lid
	}
	out["result"] = res.Tool()
	out["note"] = "계산 카드에는 규격만 저장되고, 볼 때마다 다시 계산합니다. 브라우저 화면과 /view 에서 그림과 표로 보입니다."
	return out, nil
}

// addCalcCard 는 addCard 와 같지만, 잇는 이벤트의 target 에 새 카드 번호를 넣는다.
func (s *svc) addCalcCard(ctx context.Context, id string, pos posIn, e event, extra []event) (map[string]any, error) {
	cid, err := newUUID()
	if err != nil {
		return nil, err
	}
	e["cardId"] = cid
	if pos.X != nil && pos.Y != nil {
		e["x"], e["y"] = *pos.X, *pos.Y
	}
	events := []event{e}
	for _, x := range extra {
		x["target"] = cid
		events = append(events, x)
	}
	if err := s.place(ctx, id, events); err != nil {
		return nil, err
	}
	resp, retried, err := s.post(ctx, id, events)
	if err != nil {
		return nil, err
	}
	out := result(id, resp, retried)
	out["card_id"], out["x"], out["y"] = cid, e["x"], e["y"]
	return out, nil
}

// localCalc 는 add_calc 이벤트로 넣을 카드를 만든다. spec 을 다시 검사해 깨진 규격은 받지 않는다.
func localCalc(e event) (map[string]any, error) {
	b, err := json.Marshal(e["spec"])
	if err != nil || e["spec"] == nil {
		return nil, errors.New("add_calc 에 spec 이 없습니다")
	}
	sp, err := calc.Parse(b)
	if err != nil {
		return nil, err
	}
	m, err := specMap(sp)
	if err != nil {
		return nil, err
	}
	title := strings.TrimSpace(str(e, "title"))
	if title == "" {
		title = calcTitle(sp)
	}
	return map[string]any{"kind": "calc", "title": title, "spec": m}, nil
}

func calcTool() map[string]any {
	return map[string]any{"type": "object", "description": "계산 규격입니다. calculate 도구의 입력과 같은 모양(title, vars, rows, chart)입니다."}
}
