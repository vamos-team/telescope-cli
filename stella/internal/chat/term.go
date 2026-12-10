package chat

import (
	"strconv"
	"strings"
)

// size 는 터미널의 줄 수와 칸 수다. 바로 읽지 못하면 stty 로, 그래도 안 되면 24줄 80칸으로 본다.
func size() (rows, cols int) {
	if r, c, ok := ioctlSize(); ok && c > 10 {
		if r <= 0 {
			r = 24
		}
		return r, c
	}
	if out, err := stty("size"); err == nil {
		if f := strings.Fields(out); len(f) == 2 {
			r, _ := strconv.Atoi(f[0])
			c, err := strconv.Atoi(f[1])
			if err == nil && c > 10 {
				if r <= 0 {
					r = 24
				}
				return r, c
			}
		}
	}
	return 24, 80
}

// cols 는 터미널의 가로 칸 수다. 창 크기는 언제든 바뀌므로 그릴 때마다 새로 읽는다.
func cols() int {
	_, c := size()
	return c
}

// rowsAt 은 한 줄이 w 칸 터미널에서 차지하는 줄 수다. 창이 좁아지면 터미널은 이미 그린 긴 줄을 여러 줄로 다시 접는다.
func rowsAt(visibleWidth, w int) int {
	if w <= 0 || visibleWidth <= w {
		return 1
	}
	return (visibleWidth + w - 1) / w
}
