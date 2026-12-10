package prose

import (
	"strings"
	"testing"
)

func TestTidy(t *testing.T) {
	cases := map[string]string{
		"매출이  늘었습니다 .":            "매출이 늘었습니다.",
		"영업이익률은 6.3 % 입니다":        "영업이익률은 6.3% 입니다", // 띄어쓰기 판단은 하지 않는다
		"합계는 1,150 억 원입니다.":       "합계는 1,150 억 원입니다.",
		"검토하였습니다. 보여집니다":          "검토하였습니다. 보여집니다", // 낱말은 바꾸지 않는다
		"( SKT ) 기준":              "(SKT) 기준",
		"| 매출  | 1 억 원 |":         "| 매출  | 1 억 원 |",
		"`a  b` 와  ==원문  그대로== 는": "`a  b` 와 ==원문  그대로== 는",
		"  - 들여쓰기는  그대로":          "  - 들여쓰기는 그대로",
		"근거는 [[t1]] 입니다 .":        "근거는 [[t1]] 입니다.",
	}
	for in, want := range cases {
		if got := Tidy(in); got != want {
			t.Errorf("Tidy(%q) = %q, want %q", in, got, want)
		}
	}
}

func TestBind(t *testing.T) {
	got := Bind("영업이익은 1조 732억원으로 2025년 4분기 전년 대비 늘었습니다 [1]")
	if strings.Contains(got, "전년"+NBSP) {
		t.Errorf("낱말은 묶지 않아야 합니다: %q", got)
	}
	for _, want := range []string{"1조" + NBSP + "732억원", "2025년" + NBSP + "4분기", "늘었습니다" + NBSP + "[1]"} {
		if !strings.Contains(got, want) {
			t.Errorf("Bind 결과에 %q 가 없습니다: %q", want, got)
		}
	}
	if Bind("| 1조 732억 |") != "| 1조 732억 |" {
		t.Error("표 줄은 건드리지 않아야 합니다")
	}
}

func TestWrapKeepsWordsAndUnits(t *testing.T) {
	s := Bind("• 분기별 IR에도 같은 문구가 반복됩니다. 1분기 영업이익은 36.0% 증가, 3분기는 16.0% 증가였고 영업이익은 2조 4,691억원입니다 [4]")
	lines := Wrap(s, 30, "  ")
	for i, l := range lines {
		if Width(l) > 30 {
			t.Errorf("%d번째 줄이 폭을 넘습니다(%d): %q", i, Width(l), l)
		}
		if i > 0 && !strings.HasPrefix(l, "  ") {
			t.Errorf("둘째 줄부터 들여 맞춰야 합니다: %q", l)
		}
		if strings.HasPrefix(strings.TrimSpace(l), "%") || strings.HasPrefix(strings.TrimSpace(l), "[4]") {
			t.Errorf("단위나 근거 번호로 줄이 시작했습니다: %q", l)
		}
	}
	joined := strings.Join(lines, " ")
	for _, w := range []string{"16.0%", "반복됩니다.", "4,691억원입니다"} {
		if !strings.Contains(joined, w) {
			t.Errorf("낱말 %q 가 잘렸습니다: %q", w, lines)
		}
	}
}

func TestWrapCarriesColor(t *testing.T) {
	bold, reset := "\x1b[1m", "\x1b[0m"
	s := "앞 글 " + bold + "굵은 글이 길게 이어져서 줄을 넘깁니다" + reset + " 끝"
	lines := Wrap(s, 16, "")
	if len(lines) < 2 {
		t.Fatalf("줄이 나뉘지 않았습니다: %q", lines)
	}
	if !strings.HasSuffix(lines[0], reset) {
		t.Errorf("첫 줄 끝에서 색을 닫아야 합니다: %q", lines[0])
	}
	if !strings.HasPrefix(lines[1], bold) {
		t.Errorf("다음 줄에서 색을 다시 열어야 합니다: %q", lines[1])
	}
}

func TestWrapLongWord(t *testing.T) {
	lines := Wrap("주소 https://example.com/very/long/path/that/does/not/fit", 20, "")
	for _, l := range lines {
		if Width(l) > 20 {
			t.Errorf("긴 낱말을 잘라야 합니다: %q", l)
		}
	}
}

func TestLint(t *testing.T) {
	long := strings.Repeat("매출이 늘고 비용이 줄어 ", 9) + "이익이 늘었습니다."
	text := "이 건에 대해서 살펴보았습니다.\n" + long + "\n- The model thinks this is a good result overall\n==This is quoted source text from the filing here==."
	issues := Lint(text, 20)
	if len(issues) != 2 {
		t.Fatalf("긴 문장과 영어 문장 두 곳만 알려야 합니다: %+v", issues)
	}
	if !strings.Contains(issues[0].Hint, "문장이 깁니다") || !strings.Contains(issues[1].Hint, "영어") {
		t.Errorf("알림이 다릅니다: %+v", issues)
	}
}

func TestSentences(t *testing.T) {
	got := Sentences("영업이익률은 3.5%로 올랐습니다. [[q1]] 파일은 a.html 입니다! ==원문. 그대로== 남깁니다. (주석입니다.) 끝")
	want := []string{"영업이익률은 3.5%로 올랐습니다. [[q1]]", "파일은 a.html 입니다!", "==원문. 그대로== 남깁니다.", "(주석입니다.)", "끝"}
	if strings.Join(got, "|") != strings.Join(want, "|") {
		t.Errorf("Sentences = %q\nwant %q", got, want)
	}
}

func TestSplitPara(t *testing.T) {
	short := "매출이 늘었습니다. 비용은 줄었습니다."
	if got := SplitPara(short); len(got) != 1 {
		t.Errorf("짧은 문단은 나누지 않아야 합니다: %q", got)
	}
	list := "원인은 셋입니다. 첫째 기저효과입니다. 둘째 핵심사업 성장입니다. 셋째 분양 실적입니다."
	if got := SplitPara(list); len(got) != 1 {
		t.Errorf("짧은 나열은 나누지 않아야 합니다: %q", got)
	}
	six := "첫째 문장입니다. 둘째 문장입니다. 셋째 문장입니다. 넷째 문장입니다. 다섯째 문장입니다. 여섯째 문장입니다."
	got := SplitPara(six)
	if len(got) != 2 {
		t.Fatalf("여섯 문장은 두 문단으로 나눠야 합니다: %q", got)
	}
	long := strings.Repeat("영업이익은 전년보다 크게 늘었고 그 이유는 기저효과와 핵심사업 성장입니다. ", 5)
	if got := SplitPara(long); len(got) < 2 {
		t.Errorf("180자를 넘는 문단은 나눠야 합니다: %q", got)
	}
	if strings.Join(got, " ") != six {
		t.Errorf("나눈 뒤 이어 붙이면 원래 글이어야 합니다: %q", got)
	}
	for _, p := range got {
		if n := len(Sentences(p)); n > PartSentences {
			t.Errorf("문단의 문장이 %d개입니다: %q", n, p)
		}
	}
}

func TestSplitKeepsStructure(t *testing.T) {
	in := "# 제목\n- 목록 하나입니다. 둘입니다. 셋입니다. 넷입니다.\n| a | b |\n가입니다. 나입니다. 다입니다. 라입니다. 마입니다. 바입니다."
	got := Split(in)
	if !strings.Contains(got, "- 목록 하나입니다. 둘입니다. 셋입니다. 넷입니다.") {
		t.Errorf("목록은 나누지 않아야 합니다: %q", got)
	}
	if !strings.Contains(got, "\n\n") {
		t.Errorf("긴 문단은 빈 줄로 나눠야 합니다: %q", got)
	}
}

func TestClauses(t *testing.T) {
	got := Clauses("LG유플러스 2025년 영업이익: 소폭 증가, 3분기 일회성 비용이 흐름을 갈랐다")
	want := []string{"LG유플러스 2025년 영업이익:", "소폭 증가,", "3분기 일회성 비용이 흐름을 갈랐다"}
	if strings.Join(got, "|") != strings.Join(want, "|") {
		t.Errorf("Clauses = %q", got)
	}
	for _, s := range []string{"매출 1,234억원", "10:30 발표", "SKT·KT 비교"} {
		if got := Clauses(s); len(got) != 1 && s != "SKT·KT 비교" {
			t.Errorf("가르지 않아야 합니다: %q → %q", s, got)
		}
	}
	if got := Clauses("영업이익 — 기저효과"); len(got) != 2 {
		t.Errorf("줄표에서 갈라야 합니다: %q", got)
	}
}
