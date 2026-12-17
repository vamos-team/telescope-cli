package telescope

import "testing"

func TestCellAmountKeepsRateUnitless(t *testing.T) {
	cases := []struct {
		v           float64
		unit, label string
		want        string
	}{
		{0.02, "원", "차입금, 이자율", "0.02"},
		{4.15, "%", "이자율(%)", "4.15"},
		{1500, "원", "주당배당금", "1,500원"},
		{12_000_000_000, "원", "주당배당금", "12,000,000,000원"},
		{80_000_000, "원", "발행주식의 수", "80,000,000"},
		{0.02, "원", "차입금", "0.02원"},
		{1_500_000_000_000, "원", "차입금", "15,000억원"},
		{120000, "백만원", "사채", "1,200억원"},
	}
	for _, c := range cases {
		if got := cellAmount(c.v, c.unit, c.label); got != c.want {
			t.Errorf("cellAmount(%v, %q, %q) = %q, 원하는 값 %q", c.v, c.unit, c.label, got, c.want)
		}
	}
}
