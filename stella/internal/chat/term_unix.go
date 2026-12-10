//go:build darwin || linux || freebsd || netbsd || openbsd

package chat

import (
	"os"
	"os/signal"
	"syscall"
	"unsafe"
)

// winsize 는 터미널 크기 ioctl 의 결과 모양이다.
type winsize struct{ rows, cols, x, y uint16 }

// ioctlSize 는 터미널의 줄 수와 칸 수를 프로그램을 띄우지 않고 바로 읽는다. 터미널이 아니면 ok 가 false 다.
// 그림을 다시 그릴 때마다 부르므로 가벼워야 한다(stty 를 띄우면 0.1초 가까이 걸린다).
func ioctlSize() (rows, cols int, ok bool) {
	for _, fd := range []uintptr{1, 0, 2} {
		var ws winsize
		if _, _, err := syscall.Syscall(syscall.SYS_IOCTL, fd, uintptr(syscall.TIOCGWINSZ), uintptr(unsafe.Pointer(&ws))); err == 0 && ws.cols > 0 {
			return int(ws.rows), int(ws.cols), true
		}
	}
	return 0, 0, false
}

// onResize 는 창 크기가 바뀔 때마다 f 를 부른다. 돌려준 함수를 부르면 그만둔다.
func onResize(f func()) (stop func()) {
	ch := make(chan os.Signal, 1)
	signal.Notify(ch, syscall.SIGWINCH)
	quit := make(chan struct{})
	go func() {
		for {
			select {
			case <-ch:
				f()
			case <-quit:
				return
			}
		}
	}()
	return func() {
		signal.Stop(ch)
		close(quit)
	}
}
