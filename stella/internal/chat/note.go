package chat

import (
	"fmt"
	"os"
	"strings"
)

// noteKind 는 결과 알림의 모양이다. 성공은 ✓, 알림과 그만둠은 ·, 오류는 ! 로 보인다.
type noteKind int

const (
	noteOK noteKind = iota
	noteInfo
	noteErr
)

// note 는 결과 알림 한 줄을 그린다. 글이 여러 줄이면 둘째 줄부터는 첫 줄의 글 머리에 맞춘다.
func (s *Session) note(st style, kind noteKind, text string) {
	mark := map[noteKind]string{noteOK: "✓ ", noteInfo: "· ", noteErr: "! "}[kind]
	s.show(st, mark+strings.TrimSpace(text))
}

// show 는 바깥에서 받은 글(명령의 결과 등)을 2칸 들여 그린다.
// 줄이 "✓ " 로 시작하면 성공 알림, "! " 로 시작하면 오류 알림, "· " 로 시작하면 흐린 알림으로 보인다.
func (s *Session) show(st style, text string) {
	text = strings.TrimRight(text, "\n")
	if text == "" {
		return
	}
	fmt.Fprintln(s.Out, showText(st, text))
}

func showText(st style, text string) string {
	lines := strings.Split(text, "\n")
	out := make([]string, 0, len(lines))
	inNote := false // 바로 앞 줄이 알림이었으면, 들여 쓴 다음 줄은 알림 글 머리에 맞춘다
	for _, l := range lines {
		switch {
		case strings.HasPrefix(l, "✓ "):
			out = append(out, "  "+st.ok+"✓"+st.reset+" "+strings.TrimPrefix(l, "✓ "))
			inNote = true
		case strings.HasPrefix(l, "! "):
			out = append(out, "  "+st.warn+"!"+" "+strings.TrimPrefix(l, "! ")+st.reset)
			inNote = true
		case strings.HasPrefix(l, "· "):
			out = append(out, "  "+st.dim+l+st.reset)
			inNote = true
		case inNote && strings.HasPrefix(l, "  "):
			out = append(out, "    "+strings.TrimLeft(l, " "))
		case l == "":
			out = append(out, "")
			inNote = false
		default:
			out = append(out, "  "+l)
			inNote = false
		}
	}
	return strings.Join(out, "\n")
}

// animate 는 제자리에서 도는 표시를 써도 되는가다. STELLA_NO_ANIM, TERM=dumb, NO_COLOR(색 꺼짐)이면 끈다.
func (s *Session) animate(live bool) bool {
	return live && s.Color && os.Getenv("STELLA_NO_ANIM") == "" && os.Getenv("TERM") != "dumb"
}

// spin 은 기다리는 일 하나를 알리는 표시를 시작한다. stoppable 이면 오래 걸릴 때 Ctrl-C 로 멈추는 법을 함께 보인다.
func (s *Session) spin(st style, live bool, text string, stoppable bool) *progress {
	anim := s.animate(live)
	p := &progress{out: s.Out, st: st, live: anim, still: live && !anim, stoppable: stoppable}
	if anim {
		p.w = cols()
	}
	p.start(text)
	return p
}
