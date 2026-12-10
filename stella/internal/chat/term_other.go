//go:build !(darwin || linux || freebsd || netbsd || openbsd)

package chat

func ioctlSize() (rows, cols int, ok bool) { return 0, 0, false }

func onResize(f func()) (stop func()) { return func() {} }
