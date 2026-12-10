package chat

import (
	"fmt"
	"strings"
)

// PageFacts 는 이름을 바꾸거나 지우기 전에 보일 페이지 정보다.
type PageFacts struct {
	Name     string   // 지울 때 그대로 입력해야 하는 이름
	Lines    []string // 지우기 전에 보일 설명(이름과 곳, 카드 수, 함께 쓰는 사람, 되돌릴 수 있는지)
	NoRename string   // 비어 있지 않으면 이름을 바꿀 수 없는 까닭
	NoDelete string   // 비어 있지 않으면 지울 수 없는 까닭
}

// managed 는 대화 화면에서 페이지 이름을 바꾸고 지울 수 있는지다.
func (s *Session) managed() bool {
	return s.PageFacts != nil && s.RenamePage != nil && s.DeletePage != nil && s.Pages != nil
}

// pageAction 은 /page 뒤의 낱말이 이름 바꾸기나 지우기인지 본다. 아니면 빈 글이다.
func pageAction(word string) string {
	switch strings.ToLower(word) {
	case "rename", "이름":
		return "rename"
	case "delete", "rm", "지우기":
		return "delete"
	}
	return ""
}

// pageCommand 는 /page rename [번호나 이름] [새 이름], /page delete [번호나 이름] 을 한다.
// 페이지를 붙이지 않았거나 여럿이 맞으면 목록에서 고른다. 작업 중인 페이지가 바뀌었으면 true 다.
func (s *Session) pageCommand(ed *lineEditor, st style, live bool, act string, args []string) bool {
	var words []string
	for _, a := range args {
		if a != "--yes" && a != "-y" { // 대화 화면에서는 늘 이름을 입력받아 확인한다
			words = append(words, a)
		}
	}
	pages, cur, err := s.Pages()
	if err != nil {
		s.note(st, noteErr, s.Explain(err))
		return false
	}
	if len(pages) == 0 {
		s.note(st, noteInfo, "아직 페이지가 없습니다.")
		return false
	}
	name := ""
	found := pages
	if len(words) > 0 {
		// "/page rename 7 새 이름": 번호가 꼭 맞으면 뒤의 글을 새 이름으로 쓴다
		if act == "rename" && len(words) > 1 {
			for _, p := range pages {
				if p.ID == words[0] {
					found, name = []Page{p}, strings.Join(words[1:], " ")
				}
			}
		}
		if name == "" {
			found = matchPages(pages, strings.Join(words, " "))
		}
		if len(found) == 0 {
			s.note(st, noteErr, fmt.Sprintf("\"%s\"에 맞는 페이지를 찾지 못했습니다. /page 로 목록을 확인해 주세요.", strings.Join(words, " ")))
			return false
		}
	}
	i := 0
	if len(found) > 1 || len(words) == 0 {
		if !live {
			s.note(st, noteInfo, "어느 페이지인지 정할 수 없습니다. 번호를 붙여 주세요. 예: /page "+act+" 7")
			return false
		}
		title := "이름을 바꿀 페이지를 고릅니다"
		if act == "delete" {
			title = "지울 페이지를 고릅니다"
		}
		ed.hint = "↑↓ 고르기 · Enter 정하기 · q 그만두기 (* 는 지금 페이지)"
		i = ed.pick(title, found, cur)
		ed.hint = ""
		if i < 0 {
			s.note(st, noteInfo, "그만두었습니다.")
			return false
		}
	}
	return s.managePage(ed, st, live, act, found[i].ID, name)
}

// matchPages 는 번호가 꼭 맞는 페이지, 아니면 이름에 그 글이 든 페이지들을 돌려준다.
func matchPages(pages []Page, text string) []Page {
	text = strings.TrimSpace(text)
	var out []Page
	for _, p := range pages {
		if p.ID == text {
			return []Page{p}
		}
		if text != "" && strings.Contains(strings.ToLower(p.Name), strings.ToLower(text)) {
			out = append(out, p)
		}
	}
	return out
}

// managePage 는 고른 페이지의 이름을 바꾸거나 지운다. name 이 있으면 묻지 않고 그 이름으로 바꾼다.
// 작업 중인 페이지가 바뀌었으면(이름이 바뀌었거나 지워졌으면) true 다.
func (s *Session) managePage(ed *lineEditor, st style, live bool, act, id, name string) bool {
	p := s.spin(st, live, "페이지 정보를 읽고 있습니다", false)
	facts, err := s.PageFacts(id)
	p.quit()
	if err != nil {
		s.note(st, noteErr, s.Explain(err))
		return false
	}
	working := false
	if s.Canvas != nil {
		cur, _ := s.Canvas()
		working = cur == id
	}
	if act == "rename" {
		if facts.NoRename != "" {
			s.note(st, noteErr, facts.NoRename)
			return false
		}
		if name == "" {
			var ok bool
			if name, ok = s.ask(ed, live, "새 이름 (그만두려면 Enter)", ""); !ok || strings.TrimSpace(name) == "" {
				s.note(st, noteInfo, "바꾸지 않았습니다.")
				return false
			}
		}
		if strings.TrimSpace(name) == facts.Name {
			s.note(st, noteInfo, "지금 이름과 같아 바꾸지 않았습니다.")
			return false
		}
		text, err := s.RenamePage(id, name)
		if err != nil {
			s.note(st, noteErr, s.Explain(err))
			return false
		}
		s.show(st, text)
		return working
	}
	if facts.NoDelete != "" {
		s.note(st, noteErr, facts.NoDelete)
		return false
	}
	s.show(st, "· 지울 페이지\n"+indent(strings.Join(facts.Lines, "\n"), "  "))
	typed, ok := s.ask(ed, live, fmt.Sprintf("지우려면 페이지 이름 「%s」을(를) 그대로 입력해 주세요 (그만두려면 Enter)", facts.Name), "")
	switch {
	case !ok || typed == "":
		s.note(st, noteInfo, "지우지 않았습니다.")
		return false
	case typed != facts.Name:
		s.note(st, noteInfo, "이름이 달라 지우지 않았습니다.")
		return false
	}
	sp := s.spin(st, live, "페이지를 지우고 있습니다", false)
	text, err := s.DeletePage(id)
	sp.quit()
	if err != nil {
		s.note(st, noteErr, s.Explain(err))
		return false
	}
	s.show(st, text)
	return working
}
