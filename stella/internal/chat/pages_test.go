package chat

import (
	"bytes"
	"strings"
	"testing"
)

type pageFake struct {
	cur      string
	renamed  []string
	deleted  []string
	noDelete string
}

func (f *pageFake) session(in string, out *bytes.Buffer) *Session {
	s := &Session{
		Version: "t", User: "가나", In: strings.NewReader(in), Out: out,
		Canvas:  func() (string, string) { return f.cur, "검토 판" },
		Explain: func(err error) string { return err.Error() },
		Command: func(string, []string) (string, bool) { return "", false },
		Pages: func() ([]Page, string, error) {
			return []Page{{ID: "9", Name: "검토 판"}, {ID: "12", Name: "검토 메모"}, {ID: "Labcdef01", Name: "사내 검토 (내 컴퓨터)"}}, f.cur, nil
		},
		SetPage: func(id string) (string, error) { return "✓ " + id, nil },
		PageFacts: func(id string) (PageFacts, error) {
			return PageFacts{Name: map[string]string{"9": "검토 판", "12": "검토 메모", "Labcdef01": "사내 검토"}[id],
				Lines:    []string{"「검토 판」 telescope 페이지 9번", "카드 2장 · 함께 쓰는 사람 2명", "telescope 페이지는 되돌릴 수 없습니다."},
				NoDelete: f.noDelete}, nil
		},
		RenamePage: func(id, name string) (string, error) {
			f.renamed = append(f.renamed, id+"="+name)
			return "✓ 페이지 이름을 바꿨습니다", nil
		},
		DeletePage: func(id string) (string, error) {
			f.deleted = append(f.deleted, id)
			if id == f.cur {
				f.cur = ""
			}
			return "✓ 지웠습니다", nil
		},
	}
	return s
}

// 지울 때는 무엇을 지우는지 보이고, 이름을 그대로 입력해야만 지운다.
func TestChatDeleteNeedsExactName(t *testing.T) {
	f := &pageFake{cur: "9"}
	var out bytes.Buffer
	in := "/page delete 9\n검토\n/page delete 9\n\n/page delete 9 --yes\n검토 판\nexit\n"
	if err := f.session(in, &out).Run(false); err != nil {
		t.Fatal(err)
	}
	text := out.String()
	for _, want := range []string{"지울 페이지", "카드 2장 · 함께 쓰는 사람 2명", "되돌릴 수 없습니다", "「검토 판」을(를) 그대로 입력해 주세요",
		"이름이 달라 지우지 않았습니다", "지우지 않았습니다", "✓ 지웠습니다"} {
		if !strings.Contains(text, want) {
			t.Fatalf("%q 가 화면에 없습니다:\n%s", want, text)
		}
	}
	if len(f.deleted) != 1 || f.deleted[0] != "9" || f.cur != "" {
		t.Fatalf("지운 페이지: %v (작업 중 %q)", f.deleted, f.cur)
	}
}

func TestChatDeleteNotOwner(t *testing.T) {
	f := &pageFake{cur: "9", noDelete: "「검토 판」은(는) 가나다 님이 만든 페이지라 지울 수 없습니다."}
	var out bytes.Buffer
	if err := f.session("/page delete 9\nexit\n", &out).Run(false); err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(out.String(), "만든 페이지라 지울 수 없습니다") || strings.Contains(out.String(), "그대로 입력해") || len(f.deleted) != 0 {
		t.Fatalf("소유자가 아닌데 확인을 받았습니다:\n%s", out.String())
	}
}

func TestChatRename(t *testing.T) {
	f := &pageFake{cur: "9"}
	var out bytes.Buffer
	// 번호가 꼭 맞으면 뒤의 글이 새 이름이다. 이름의 일부로 고르면 새 이름을 묻는다. 여럿이 맞으면 목록 없이는 정하지 않는다.
	in := "/page rename 9 3분기 실적\n/page rename 사내\n사내 검토 2\n/page rename 검토\n/page rename 12\n검토 메모\nexit\n"
	if err := f.session(in, &out).Run(false); err != nil {
		t.Fatal(err)
	}
	if strings.Join(f.renamed, ",") != "9=3분기 실적,Labcdef01=사내 검토 2" {
		t.Fatalf("바꾼 이름: %v\n%s", f.renamed, out.String())
	}
	for _, want := range []string{"어느 페이지인지 정할 수 없습니다", "지금 이름과 같아 바꾸지 않았습니다"} {
		if !strings.Contains(out.String(), want) {
			t.Fatalf("%q 가 화면에 없습니다:\n%s", want, out.String())
		}
	}
}

func TestPageAction(t *testing.T) {
	for in, want := range map[string]string{"rename": "rename", "이름": "rename", "delete": "delete", "RM": "delete", "지우기": "delete", "quarter": "", "통신": ""} {
		if got := pageAction(in); got != want {
			t.Errorf("%q: %q", in, got)
		}
	}
	got := matchPages([]Page{{ID: "9", Name: "검토 판"}, {ID: "19", Name: "9월 판"}}, "9")
	if len(got) != 1 || got[0].ID != "9" {
		t.Fatalf("번호가 꼭 맞으면 그 페이지만: %v", got)
	}
}

func TestPageHintShowsKeys(t *testing.T) {
	e := &lineEditor{hint: manageHint}
	lines := e.pickLines("작업할 페이지를 고릅니다", []Page{{ID: "9", Name: "검토 판"}}, "9", 0, 120)
	if last := lines[len(lines)-1]; !strings.Contains(last, "r 이름 바꾸기") || !strings.Contains(last, "d 지우기") {
		t.Fatalf("안내 줄: %q", last)
	}
}
