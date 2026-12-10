package calc

import (
	"errors"
	"fmt"
	"math"
	"sort"
	"strconv"
	"strings"
	"unicode"
)

// 식의 나무.
type node interface{ isNode() }

type numNode struct{ v float64 }
type refNode struct{ name string }
type negNode struct{ x node }
type binNode struct {
	op   byte
	l, r node
}
type callNode struct {
	fn   string
	args []node
}

func (numNode) isNode()  {}
func (refNode) isNode()  {}
func (negNode) isNode()  {}
func (binNode) isNode()  {}
func (callNode) isNode() {}

// funcs 는 함수와 인자 수다.
var funcs = map[string]int{
	"growth": 1, "yoy": 1, "diff": 1, "lag": 2, "cagr": 1, "sum": 1, "avg": 1, "share": 2,
}

type token struct {
	kind byte // n(숫자) i(이름) o(기호) e(끝)
	text string
	num  float64
	pos  int
}

func lex(s string) ([]token, error) {
	var out []token
	rs := []rune(s)
	for i := 0; i < len(rs); {
		c := rs[i]
		switch {
		case unicode.IsSpace(c):
			i++
		case c >= '0' && c <= '9' || c == '.':
			j := i
			for j < len(rs) && (rs[j] >= '0' && rs[j] <= '9' || rs[j] == '.') {
				j++
			}
			// 지수 표기(1e12)
			if j < len(rs) && (rs[j] == 'e' || rs[j] == 'E') {
				k := j + 1
				if k < len(rs) && (rs[k] == '+' || rs[k] == '-') {
					k++
				}
				if k < len(rs) && rs[k] >= '0' && rs[k] <= '9' {
					for k < len(rs) && rs[k] >= '0' && rs[k] <= '9' {
						k++
					}
					j = k
				}
			}
			text := string(rs[i:j])
			v, err := strconv.ParseFloat(text, 64)
			if err != nil || math.IsInf(v, 0) {
				return nil, fmt.Errorf("%d번째 글자의 %q 는 숫자가 아닙니다", i+1, text)
			}
			if j < len(rs) && (unicode.IsLetter(rs[j]) || rs[j] == '_') {
				return nil, fmt.Errorf("%d번째 글자 부근의 %q 는 숫자와 이름이 붙어 있습니다. 사이에 * 같은 기호를 넣어 주세요", i+1, string(rs[i:j+1]))
			}
			out = append(out, token{kind: 'n', text: text, num: v, pos: i})
			i = j
		case c < 128 && (unicode.IsLetter(c) || c == '_'):
			j := i
			for j < len(rs) && rs[j] < 128 && (unicode.IsLetter(rs[j]) || unicode.IsDigit(rs[j]) || rs[j] == '_') {
				j++
			}
			out = append(out, token{kind: 'i', text: string(rs[i:j]), pos: i})
			i = j
		case strings.ContainsRune("+-*/(),", c):
			out = append(out, token{kind: 'o', text: string(c), pos: i})
			i++
		default:
			return nil, fmt.Errorf("%d번째 글자 %q 는 식에 쓸 수 없습니다. 숫자, 값 이름, + - * / 괄호, 함수만 씁니다", i+1, string(c))
		}
	}
	return append(out, token{kind: 'e', pos: len(rs)}), nil
}

type parser struct {
	ts []token
	i  int
}

func (p *parser) peek() token { return p.ts[p.i] }
func (p *parser) next() token { t := p.ts[p.i]; p.i++; return t }
func (p *parser) is(op string) bool {
	t := p.peek()
	return t.kind == 'o' && t.text == op
}

// parseExpr 는 식 글을 나무로 바꾼다.
func parseExpr(s string) (node, error) {
	ts, err := lex(s)
	if err != nil {
		return nil, err
	}
	p := &parser{ts: ts}
	n, err := p.expr(0)
	if err != nil {
		return nil, err
	}
	if t := p.peek(); t.kind != 'e' {
		return nil, fmt.Errorf("%d번째 글자의 %q 에서 식이 끝나야 합니다", t.pos+1, t.text)
	}
	return n, nil
}

const maxDepth = 40

func (p *parser) expr(d int) (node, error) {
	if d > maxDepth {
		return nil, errors.New("식이 너무 깊게 겹쳐 있습니다")
	}
	l, err := p.term(d)
	if err != nil {
		return nil, err
	}
	for p.is("+") || p.is("-") {
		op := p.next().text[0]
		r, err := p.term(d)
		if err != nil {
			return nil, err
		}
		l = binNode{op: op, l: l, r: r}
	}
	return l, nil
}

func (p *parser) term(d int) (node, error) {
	l, err := p.unary(d)
	if err != nil {
		return nil, err
	}
	for p.is("*") || p.is("/") {
		op := p.next().text[0]
		r, err := p.unary(d)
		if err != nil {
			return nil, err
		}
		l = binNode{op: op, l: l, r: r}
	}
	return l, nil
}

func (p *parser) unary(d int) (node, error) {
	if d > maxDepth {
		return nil, errors.New("식이 너무 깊게 겹쳐 있습니다")
	}
	if p.is("-") {
		p.next()
		x, err := p.unary(d + 1)
		if err != nil {
			return nil, err
		}
		return negNode{x: x}, nil
	}
	if p.is("+") {
		p.next()
		return p.unary(d + 1)
	}
	return p.primary(d)
}

func (p *parser) primary(d int) (node, error) {
	t := p.next()
	switch t.kind {
	case 'n':
		return numNode{v: t.num}, nil
	case 'i':
		if !p.is("(") {
			if _, fn := funcs[strings.ToLower(t.text)]; fn {
				return nil, fmt.Errorf("%s 는 함수입니다. %s(값) 처럼 괄호와 함께 씁니다", t.text, t.text)
			}
			return refNode{name: t.text}, nil
		}
		fn := strings.ToLower(t.text)
		want, ok := funcs[fn]
		if !ok {
			return nil, fmt.Errorf("%s 라는 함수는 없습니다. 쓸 수 있는 함수는 growth, yoy, diff, lag, cagr, sum, avg, share 입니다", t.text)
		}
		p.next() // (
		var args []node
		if !p.is(")") {
			for {
				a, err := p.expr(d + 1)
				if err != nil {
					return nil, err
				}
				args = append(args, a)
				if !p.is(",") {
					break
				}
				p.next()
			}
		}
		if !p.is(")") {
			return nil, fmt.Errorf("%s( 의 괄호가 닫히지 않았습니다", fn)
		}
		p.next()
		if len(args) != want {
			return nil, fmt.Errorf("%s 는 값을 %d개 받습니다(지금 %d개)", fn, want, len(args))
		}
		if fn == "lag" {
			n, ok := args[1].(numNode)
			if !ok || n.v != math.Trunc(n.v) || n.v < 1 || n.v > 8 {
				return nil, errors.New("lag(x, n) 의 n 은 1부터 8까지의 정수로 적어 주세요")
			}
		}
		return callNode{fn: fn, args: args}, nil
	case 'o':
		if t.text == "(" {
			n, err := p.expr(d + 1)
			if err != nil {
				return nil, err
			}
			if !p.is(")") {
				return nil, errors.New("여는 괄호 ( 가 닫히지 않았습니다")
			}
			p.next()
			return n, nil
		}
		return nil, fmt.Errorf("%d번째 글자의 %q 앞에 값이 있어야 합니다", t.pos+1, t.text)
	}
	return nil, errors.New("식이 중간에 끝났습니다")
}

// refs 는 식에 쓰인 값 이름을 중복 없이 정렬해 돌려준다.
func refs(n node) []string {
	seen := map[string]bool{}
	var walk func(node)
	walk = func(n node) {
		switch t := n.(type) {
		case refNode:
			seen[t.name] = true
		case negNode:
			walk(t.x)
		case binNode:
			walk(t.l)
			walk(t.r)
		case callNode:
			for _, a := range t.args {
				walk(a)
			}
		}
	}
	walk(n)
	out := make([]string, 0, len(seen))
	for k := range seen {
		out = append(out, k)
	}
	sort.Strings(out)
	return out
}
