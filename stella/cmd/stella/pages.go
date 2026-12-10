package main

// 페이지 관리: stella page rename, quarter, delete 와 대화 화면의 /page 목록(r 이름 바꾸기, d 지우기).
// 에이전트에게는 이 일을 맡기지 않는다. 사용자가 부탁하면 에이전트는 이 명령을 알려 줄 뿐이다.

import (
	"bufio"
	"context"
	"errors"
	"fmt"
	"io"
	"os"
	"strings"
	"time"

	"stella/internal/api"
	"stella/internal/auth"
	"stella/internal/canvas"
	"stella/internal/chat"
	"stella/internal/config"
)

// configPages 는 설정 파일에 저장한 작업 중인 페이지를 읽고 정한다.
func configPages() canvas.Pages {
	return canvas.Pages{
		Current: func() (string, string) {
			c, err := config.Load()
			if err != nil {
				return "", ""
			}
			return c.CanvasID, c.CanvasName
		},
		Set: func(id, name string) error {
			c, err := config.Load()
			if err != nil {
				return err
			}
			c.CanvasID, c.CanvasName = id, name
			return c.Save()
		},
	}
}

// pageUser 는 설정의 서버와 토큰으로 사용자 조작을 만든다.
func pageUser(cfg *config.Config) *canvas.User {
	c := api.New(cfg.Server, auth.TokenSource(cfg))
	c.Renew = auth.Renewer(cfg)
	return canvas.ForUser(c, localPages(cfg))
}

// pageCmd 는 페이지 관리 명령 하나를 실행하는 데 쓰는 것들이다. 시험에서 가짜 서버와 입력을 끼운다.
type pageCmd struct {
	user  *canvas.User
	loc   canvas.Local
	pages canvas.Pages
	list  []map[string]any
	out   io.Writer
	in    *bufio.Reader
	tty   bool // 입력과 출력이 터미널인가(지우기 전에 이름을 입력받을 수 있는가)
}

func (pc *pageCmd) info(sel string) (*canvas.PageInfo, error) {
	m, err := pickPage(pc.list, sel)
	if err != nil {
		return nil, err
	}
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	return pc.user.Info(ctx, fmt.Sprint(m["canvas_id"]))
}

func pageWhere(p *canvas.PageInfo) string {
	if p.Local() {
		return "내 컴퓨터 페이지 " + p.ID
	}
	return "telescope 페이지 " + p.ID + "번"
}

// renameDeny 는 이름을 바꿀 수 없는 까닭이다. 바꿀 수 있으면 빈 글이다.
func renameDeny(p *canvas.PageInfo) string {
	if p.Role == "view" {
		return fmt.Sprintf("「%s」은(는) 보기 권한만 있어 이름을 바꿀 수 없습니다.", p.Name)
	}
	return ""
}

// ownerDeny 는 만든 사람만 할 수 있는 일(지우기, 분기 바꾸기)을 할 수 없는 까닭이다. 할 수 있으면 빈 글이다.
// can 은 "지울"처럼 "수 없습니다" 앞에 오는 말, what 은 "지우기"처럼 그 일의 이름이다.
func ownerDeny(p *canvas.PageInfo, can, what string) string {
	if p.IsOwner() {
		return ""
	}
	who := p.Owner
	if who == "" {
		who = "다른 사람"
	} else {
		who += " 님"
	}
	return fmt.Sprintf("「%s」은(는) %s이 만든 페이지라 %s 수 없습니다. %s는 만든 사람만 할 수 있습니다.", p.Name, who, can, what)
}

// deleteLines 는 지우기 전에 보일 설명이다: 이름과 곳, 카드 수, 함께 쓰는 사람, 되돌릴 수 있는지.
func deleteLines(p *canvas.PageInfo, loc canvas.Local) []string {
	head := fmt.Sprintf("「%s」 %s", p.Name, pageWhere(p))
	if p.Quarter != "" {
		head += " · " + p.Quarter
	}
	count := fmt.Sprintf("카드 %d장", p.Cards)
	switch {
	case p.Local():
	case p.Members < 0:
		count += " · 함께 쓰는 사람 수를 읽지 못했습니다"
	case p.Members == 0:
		count += " · 함께 쓰는 사람 없음"
	default:
		count += fmt.Sprintf(" · 함께 쓰는 사람 %d명", p.Members)
	}
	last := "telescope 페이지는 되돌릴 수 없습니다. 함께 쓰는 사람도 더는 이 페이지를 볼 수 없습니다."
	if p.Local() {
		last = fmt.Sprintf("내 컴퓨터 페이지는 휴지통 폴더로 옮깁니다(%s). 되살리려면 그 안의 파일을 pages 폴더로 다시 옮기면 됩니다.", loc.TrashDir())
	}
	return []string{head, count, last}
}

// confirmName 은 지우기 전에 그대로 입력해야 하는 글이다. 이름이 비었으면 번호다.
func confirmName(p *canvas.PageInfo) string {
	if strings.TrimSpace(p.Name) == "" {
		return p.ID
	}
	return strings.TrimSpace(p.Name)
}

func renameDone(old, name string) string {
	return fmt.Sprintf("✓ 페이지 이름을 바꿨습니다: 「%s」 → 「%s」", old, name)
}

func deleteDone(p *canvas.PageInfo, trash string, wasWorking bool) string {
	text := fmt.Sprintf("✓ 「%s」 페이지를 지웠습니다.", p.Name)
	if p.Local() {
		text = fmt.Sprintf("✓ 「%s」 페이지를 휴지통 폴더로 옮겼습니다: %s", p.Name, trash)
	}
	if wasWorking {
		text += "\n  작업 중이던 페이지라 비웠습니다. stella page 로 다른 페이지를 골라 주세요."
	}
	return text
}

func isWorking(p canvas.Pages, id string) bool {
	if p.Current == nil {
		return false
	}
	cur, _ := p.Current()
	return cur == id
}

// rename 은 stella page rename <번호|이름> <새 이름> 이다.
func (pc *pageCmd) rename(args []string) error {
	if len(args) < 2 {
		return errors.New("쓰는 법: stella page rename <번호나 이름> <새 이름>  (이름에 빈칸이 있으면 따옴표로 감싸 주세요)")
	}
	p, err := pc.info(args[0])
	if err != nil {
		return err
	}
	if d := renameDeny(p); d != "" {
		return errors.New(d)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	name, err := pc.user.Rename(ctx, p.ID, strings.Join(args[1:], " "), pc.pages)
	if err != nil {
		return err
	}
	fmt.Fprintln(pc.out, renameDone(p.Name, name))
	return nil
}

// quarter 는 stella page quarter <번호|이름> <YYYY년 N분기> 다.
func (pc *pageCmd) quarter(args []string) error {
	if len(args) < 2 {
		return errors.New("쓰는 법: stella page quarter <번호나 이름> 2026년 3분기")
	}
	q, err := canvas.CleanQuarter(strings.Join(args[1:], " "))
	if err != nil {
		return err
	}
	p, err := pc.info(args[0])
	if err != nil {
		return err
	}
	if d := ownerDeny(p, "분기를 바꿀", "분기 바꾸기"); d != "" {
		return errors.New(d)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	q, err = pc.user.SetQuarter(ctx, p.ID, q)
	if err != nil {
		return err
	}
	if p.Quarter == "" {
		fmt.Fprintf(pc.out, "✓ 「%s」 페이지의 기준 분기를 %s(으)로 정했습니다.\n", p.Name, q)
	} else {
		fmt.Fprintf(pc.out, "✓ 「%s」 페이지의 기준 분기를 바꿨습니다: %s → %s\n", p.Name, p.Quarter, q)
	}
	return nil
}

// remove 는 stella page delete <번호|이름> [--yes] 다. 지우기 전에 무엇을 지우는지 보이고, 페이지 이름을 그대로 입력받는다.
// 터미널이 아니면 입력받을 수 없으므로 --yes 가 있어야 한다.
func (pc *pageCmd) remove(args []string) error {
	yes := false
	var rest []string
	for _, a := range args {
		if a == "--yes" || a == "-y" {
			yes = true
		} else {
			rest = append(rest, a)
		}
	}
	if len(rest) == 0 {
		return errors.New("쓰는 법: stella page delete <번호나 이름>")
	}
	p, err := pc.info(strings.Join(rest, " "))
	if err != nil {
		return err
	}
	if d := ownerDeny(p, "지울", "지우기"); d != "" {
		return errors.New(d)
	}
	fmt.Fprintln(pc.out, "지울 페이지")
	for _, l := range deleteLines(p, pc.loc) {
		fmt.Fprintln(pc.out, "  "+l)
	}
	if !yes {
		if !pc.tty {
			return errors.New("터미널이 아니라 확인을 받을 수 없어 지우지 않았습니다. 맞다면 끝에 --yes 를 붙여 다시 실행해 주세요")
		}
		fmt.Fprintf(pc.out, "지우려면 페이지 이름 「%s」을(를) 그대로 입력해 주세요 (그만두려면 Enter): ", confirmName(p))
		line, _ := pc.in.ReadString('\n')
		if strings.TrimSpace(line) != confirmName(p) {
			if strings.TrimSpace(line) == "" {
				fmt.Fprintln(pc.out, "지우지 않았습니다.")
			} else {
				fmt.Fprintln(pc.out, "이름이 달라 지우지 않았습니다.")
			}
			return nil
		}
	}
	working := isWorking(pc.pages, p.ID)
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	trash, err := pc.user.Delete(ctx, p.ID, pc.pages)
	if err != nil {
		return err
	}
	fmt.Fprintln(pc.out, deleteDone(p, trash, working))
	return nil
}

// isManage 는 stella page 뒤의 낱말이 페이지 관리(이름, 분기, 지우기) 명령인지 본다.
func isManage(word string) bool {
	switch strings.ToLower(word) {
	case "rename", "quarter", "delete", "rm", "이름", "지우기":
		return true
	}
	return false
}

// managePage 는 stella page rename/quarter/delete 를 실행한다. 맞는 하위 명령이 아니면 handled 가 false 다.
func managePage(cfg *config.Config, list []map[string]any, args []string) (handled bool, err error) {
	if len(args) == 0 {
		return false, nil
	}
	pc := &pageCmd{user: pageUser(cfg), loc: localPages(cfg), pages: configPages(), list: list,
		out: os.Stdout, in: bufio.NewReader(os.Stdin), tty: isTTY(os.Stdin) && isTTY(os.Stdout)}
	switch args[0] {
	case "rename":
		return true, pc.rename(args[1:])
	case "quarter":
		return true, pc.quarter(args[1:])
	case "delete", "rm":
		return true, pc.remove(args[1:])
	}
	return false, nil
}

// chatPages 는 대화 화면의 /page 목록에서 이름을 바꾸고 지울 때 쓰는 것들이다. 확인은 대화 화면이 받는다.
func chatPages(s *chat.Session) {
	user := func() (*canvas.User, canvas.Local, error) {
		c, err := config.Load()
		if err != nil {
			return nil, canvas.Local{}, err
		}
		if c.Server == "" {
			return nil, canvas.Local{}, api.ErrNotLoggedIn
		}
		return pageUser(c), localPages(c), nil
	}
	info := func(id string) (*canvas.PageInfo, *canvas.User, error) {
		u, _, err := user()
		if err != nil {
			return nil, nil, err
		}
		ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
		defer cancel()
		p, err := u.Info(ctx, id)
		return p, u, err
	}
	s.PageFacts = func(id string) (chat.PageFacts, error) {
		p, _, err := info(id)
		if err != nil {
			return chat.PageFacts{}, err
		}
		_, loc, _ := user()
		return chat.PageFacts{Name: confirmName(p), Lines: deleteLines(p, loc),
			NoRename: renameDeny(p), NoDelete: ownerDeny(p, "지울", "지우기")}, nil
	}
	s.RenamePage = func(id, name string) (string, error) {
		p, u, err := info(id)
		if err != nil {
			return "", err
		}
		if d := renameDeny(p); d != "" {
			return "", errors.New(d)
		}
		ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
		defer cancel()
		got, err := u.Rename(ctx, id, name, configPages())
		if err != nil {
			return "", err
		}
		return renameDone(p.Name, got), nil
	}
	s.DeletePage = func(id string) (string, error) {
		p, u, err := info(id)
		if err != nil {
			return "", err
		}
		if d := ownerDeny(p, "지울", "지우기"); d != "" {
			return "", errors.New(d)
		}
		pages := configPages()
		working := isWorking(pages, id)
		ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
		defer cancel()
		trash, err := u.Delete(ctx, id, pages)
		if err != nil {
			return "", err
		}
		return chatWords(deleteDone(p, trash, working)), nil
	}
}
