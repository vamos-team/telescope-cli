package prose

import (
	"strings"
	"testing"
)

func TestTidy(t *testing.T) {
	cases := map[string]string{
		"매출이  늘었습니다 .":             "매출이 늘었습니다.",
		"영업이익률은 6.3 % 입니다":         "영업이익률은 6.3%입니다",
		"합계는 1,150 억 원입니다.":        "합계는 1,150억원입니다.",
		"2025 년 3 분기에 7 건이 있었습니다.": "2025년 3분기에 7건이 있었습니다.",
		"1조 732억 원":                "1조 732억원",
		"( SKT ) 기준":               "(SKT) 기준",
		"차이는 △ 5,000입니다":           "차이는 △5,000입니다",
		"검토하였습니다. 보여집니다":           "검토했습니다. 보입니다",
		"매출이 증가 증가했습니다":            "매출이 증가 증가했습니다", // 붙은 낱말은 다르게 본다
		"매출 매출 비중":                 "매출 비중",
		"2 회사가 참여":                 "2 회사가 참여", // 단위 뒤에 조사가 아닌 글자가 오면 그대로
		"| 매출  | 1 억 원 |":          "| 매출  | 1 억 원 |",
		"`a  b` 와  ==원문  그대로== 는":  "`a  b` 와 ==원문  그대로== 는",
		"  - 들여쓰기는  그대로":           "  - 들여쓰기는 그대로",
		"근거는 [[t1]] 입니다 .":         "근거는 [[t1]] 입니다.",
		"3.5% 성장":                  "3.5% 성장",
	}
	for in, want := range cases {
		if got := Tidy(in); got != want {
			t.Errorf("Tidy(%q) = %q, want %q", in, got, want)
		}
	}
}

func TestBind(t *testing.T) {
	got := Bind("영업이익은 1조 732억원으로 2025년 4분기 전년 대비 늘었습니다 [1]")
	for _, want := range []string{"1조" + NBSP + "732억원", "2025년" + NBSP + "4분기", "전년" + NBSP + "대비", "늘었습니다" + NBSP + "[1]"} {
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
	text := "이 건에 대해서 살펴보았습니다. 회사는 투자를 통해 성장할 필요가 있습니다.\n" +
		"매출은 늘었다. 비용은 줄었습니다.\n" +
		"- The model thinks this is a good result overall\n" +
		"매출이 있습니다. 비용도 있습니다. 이익도 있습니다."
	issues := Lint(text, 20)
	want := []string{"~에 대해", "~를 통해", "~해야 합니다", "\"~습니다\"체", "영어 문장", "세 번 이어집니다"}
	all := ""
	for _, is := range issues {
		all += is.Hint + "\n"
	}
	for _, w := range want {
		if !strings.Contains(all, w) {
			t.Errorf("%q 를 찾지 못했습니다:\n%s", w, all)
		}
	}
	if got := Lint("영업이익률은 3.5%로 올랐습니다. 매출은 2조원입니다.", 5); len(got) != 0 {
		t.Errorf("자연스러운 글에 지적이 나왔습니다: %+v", got)
	}
}
