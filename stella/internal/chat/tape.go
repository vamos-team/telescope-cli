package chat

import (
	"io"
	"sync"
)

// tape 는 대화 화면에 찍은 글을 그대로 적어 두는 기록이다.
//
// 창 크기가 바뀌면 터미널마다 이미 찍힌 줄을 다르게 다룬다(다시 접기도 하고, 접으면서 커서를 옮기기도 한다).
// 그 위에서 입력 칸만 골라 지우려 하면 터미널에 따라 자리를 놓쳐 선이 쌓인다. 그래서 창 크기가 바뀌면
// 화면을 비우고 여기 적어 둔 글을 새 폭으로 처음부터 다시 찍은 뒤 입력 칸을 새로 그린다.
// 기록은 이 실행의 메모리에만 있고, 입력 칸이나 고르기 목록처럼 잠깐 그렸다 지우는 것은 적지 않는다.
type tape struct {
	mu  sync.Mutex
	w   io.Writer
	buf []byte
}

// tapeMax 를 넘으면 오래된 앞부분부터 버린다(줄 경계에서 자른다).
const tapeMax = 2 << 20

func (t *tape) Write(p []byte) (int, error) {
	t.keep(p)
	return t.w.Write(p)
}

// keep 은 화면에는 이미 찍힌 글을 기록에만 더한다.
func (t *tape) keep(p []byte) {
	t.mu.Lock()
	defer t.mu.Unlock()
	t.buf = append(t.buf, p...)
	if len(t.buf) > tapeMax {
		cut := len(t.buf) - tapeMax
		for cut < len(t.buf) && t.buf[cut] != '\n' {
			cut++
		}
		t.buf = append([]byte(nil), t.buf[min(cut+1, len(t.buf)):]...)
	}
}

// replay 는 화면과 지난 화면 기록을 비우고 적어 둔 글을 처음부터 다시 찍는다.
func (t *tape) replay() {
	t.mu.Lock()
	defer t.mu.Unlock()
	_, _ = io.WriteString(t.w, "\033[H\033[2J\033[3J")
	_, _ = t.w.Write(t.buf)
}
