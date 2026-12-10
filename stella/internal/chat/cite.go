package chat

import (
	"fmt"
	"regexp"
	"strconv"
	"strings"
)

// Cite 는 답에 붙은 근거 하나다. 공시 표의 칸이거나 문서의 대목이다.
// 표기는 telescope 의 근거 형식을 따른다: 표의 칸은 [표번호#r행c열], 문서는 [doc:문서번호#단위번호], 뉴스 기사는 [news:기사번호].
type Cite struct {
	Table    string // 공시 표 번호
	Row, Col int
	Doc      string // 문서 번호. 뉴스는 "news:기사번호"
	Unit     string // 문서의 단위 번호. 없으면 문서 전체
}

// Evidence 는 근거 하나를 사용자가 읽는 한 줄로 푼 것이다. OK 가 false 면 그 번호의 자료를 확인하지 못한 것이다.
type Evidence struct {
	Text string
	OK   bool
}

var (
	citeRe = regexp.MustCompile(`\s*\[(?:([0-9]{8,}:[A-Za-z0-9_\-]+)#r([0-9]+)c([0-9]+)|doc:([0-9]+)(?:#([A-Za-z0-9_\-]+))?|(news:[0-9a-f]{16}))\]`)
	markRe = regexp.MustCompile(`==([^=\n]+)==`)
	refRe  = regexp.MustCompile(`\[([0-9]{1,2})\]`)
)

// number 는 답에 섞인 근거 표기를 [1], [2] 같은 번호로 바꾸고, 번호 순서대로 근거를 돌려준다.
// 같은 근거는 같은 번호를 쓴다.
func number(md string) (string, []Cite) {
	var list []Cite
	seen := map[Cite]int{}
	out := citeRe.ReplaceAllStringFunc(md, func(m string) string {
		p := citeRe.FindStringSubmatch(m)
		var c Cite
		if p[1] != "" {
			c.Table = p[1]
			c.Row, _ = strconv.Atoi(p[2])
			c.Col, _ = strconv.Atoi(p[3])
		} else if p[6] != "" {
			c.Doc = p[6]
		} else {
			c.Doc, c.Unit = p[4], p[5]
		}
		n, ok := seen[c]
		if !ok {
			list = append(list, c)
			n = len(list)
			seen[c] = n
		}
		return fmt.Sprintf("[%d]", n)
	})
	return out, list
}

// raw 는 근거를 풀지 못했을 때 보이는 글이다.
func (c Cite) raw() string {
	if c.Table != "" {
		return fmt.Sprintf("공시 표 %s · %d번째 행 %d번째 열", c.Table, c.Row, c.Col)
	}
	if strings.HasPrefix(c.Doc, "news:") {
		return "뉴스 " + c.Doc
	}
	if c.Unit != "" {
		return fmt.Sprintf("문서 %s · %s", c.Doc, c.Unit)
	}
	return "문서 " + c.Doc
}

// evidenceLines 는 답 아래에 붙는 근거 목록이다. 답과 같은 2칸 세로선에 맞추고, 번호는 그 안으로 2칸 더 들인다.
func evidenceLines(st style, cites []Cite, found []Evidence) []string {
	out := []string{"  " + st.dim + "근거" + st.reset}
	for i, c := range cites {
		text, ok := c.raw(), true
		if i < len(found) && found[i].Text != "" {
			text, ok = found[i].Text, found[i].OK
		}
		no := fmt.Sprintf("[%d]", i+1)
		if !ok {
			out = append(out, "    "+st.warn+no+" "+text+st.reset)
			continue
		}
		// 계정 이름과 값은 " · " 뒤에 온다. 그 부분을 또렷하게 보인다.
		head, tail, cut := strings.Cut(text, " · ")
		if cut {
			out = append(out, "    "+st.accent+no+st.reset+" "+st.dim+head+" · "+st.reset+tail)
		} else {
			out = append(out, "    "+st.accent+no+st.reset+" "+text)
		}
	}
	return out
}
