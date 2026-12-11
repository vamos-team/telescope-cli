package calc

import "testing"

func TestPercentRoundsHalfUp(t *testing.T) {
	for v, want := range map[float64]string{6.25: "6.3%", -6.25: "-6.3%", 6.24: "6.2%", 0.05: "0.05%", 0.049: "0.05%", 0.097: "0.1%", 0.004: "0.00%", 12.34: "12.3%", 0: "0.0%", 100: "100.0%"} {
		if got := Percent(v); got != want {
			t.Errorf("Percent(%v) = %q, want %q", v, got, want)
		}
	}
	if got := Commas(2.675, 2, false); got != "2.68" {
		t.Errorf("Commas(2.675) = %q", got)
	}
}

func TestUnitsWithHeadAndMissingSteps(t *testing.T) {
	for u, want := range map[string]float64{"만원": 1e4, "천만원": 1e7, "(단위: 백만원)": 1e6, "단위 : 억원": 1e8, "[단위:천원]": 1e3, " 조원 ": 1e12} {
		if got := unitOf(u); got.kind != "money" || got.mult != want {
			t.Errorf("unitOf(%q) = %+v, want 금액 %v", u, got, want)
		}
	}
	for _, u := range []string{"천달러", "백만 USD", "억엔", "만위안"} {
		if !unknownMoney(u) {
			t.Errorf("%q 는 모르는 금액 단위로 알려야 합니다", u)
		}
	}
	for _, u := range []string{"", "명", "주", "건", "%", "배", "백만원", "(단위: 원)", "krw", "회선"} {
		if unknownMoney(u) {
			t.Errorf("%q 는 알릴 단위가 아닙니다", u)
		}
	}
}
