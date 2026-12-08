package agent

import (
	"context"
	"os/exec"
)

// commandContext 는 만들어 둔 명령을 ctx 가 끝나면 함께 끝나게 다시 만든다.
func commandContext(ctx context.Context, cmd *exec.Cmd) *exec.Cmd {
	c := exec.CommandContext(ctx, cmd.Path, cmd.Args[1:]...)
	c.Env, c.Dir = cmd.Env, cmd.Dir
	return c
}
