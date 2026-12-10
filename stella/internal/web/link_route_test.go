package web

import (
	"strings"
	"testing"
)

// sampleJS 는 routeLink 가 돌려준 경로(d)를 곡선마다 촘촘히 짚어, 짚은 점이 상자 안에 든 수를 센다.
const sampleJS = `
function insideCount(d, rects) {
	var n = d.replace(/[MC]/g, " ").trim().split(/\s+/).map(Number), cur = [n[0], n[1]], cnt = 0, total = 0;
	for (var i = 2; i + 5 < n.length; i += 6) {
		var c1 = [n[i], n[i+1]], c2 = [n[i+2], n[i+3]], e = [n[i+4], n[i+5]];
		for (var k = 0; k <= 200; k++) {
			var t = k / 200, u = 1 - t, A = u*u*u, B = 3*u*u*t, C = 3*u*t*t, D = t*t*t;
			var x = A*cur[0] + B*c1[0] + C*c2[0] + D*e[0], y = A*cur[1] + B*c1[1] + C*c2[1] + D*e[1];
			total++;
			rects.forEach(function (r) { if (x > r.x && x < r.x + r.w && y > r.y && y < r.y + r.h) cnt++; });
		}
		cur = e;
	}
	return {inside: cnt, total: total};
}
`

type routeOut struct {
	D      string     `json:"d"`
	Mid    [2]float64 `json:"mid"`
	Len    float64    `json:"len"`
	Hits   int        `json:"hits"`
	Segs   int        `json:"segs"`
	Inside int        `json:"inside"`
	Total  int        `json:"total"`
}

func runRoutes(t *testing.T, cases string) []routeOut {
	t.Helper()
	var got []routeOut
	runJS(t, []string{"routeLink"}, `(function () {`+sampleJS+`
		return `+cases+`.map(function (c) {
			var r = routeLink(c[0], c[1], c[2], c[3], c[4]), s = insideCount(r.d, c[2]);
			r.inside = s.inside; r.total = s.total; return r;
		});
	})()`, &got)
	return got
}

// 가리는 카드가 없으면 오른쪽 점에서 왼쪽 점으로 곡선 하나(S자)로 잇는다.
func TestRouteLinkUnobstructedIsOneCurve(t *testing.T) {
	got := runRoutes(t, `[
		[[0, 0], [600, 0], [], [1, 0], [-1, 0]],
		[[0, 0], [600, 180], [{x: 100, y: 400, w: 260, h: 80}], [1, 0], [-1, 0]],
		[[0, 0], [0, 500], [], [0, 1], [0, -1]]
	]`)
	for i, r := range got {
		if r.Segs != 1 || strings.Count(r.D, "C") != 1 || r.Hits != 0 {
			t.Errorf("%d: 곡선 하나여야 합니다: %+v", i, r)
		}
	}
	if !strings.HasPrefix(got[0].D, "M0 0C") || got[0].Len < 600 {
		t.Errorf("%+v", got[0])
	}
	// 가로로 이을 때는 가로로 뻗어 나간다(첫 조절점이 시작점과 같은 높이)
	if !strings.HasPrefix(got[1].D, "M0 0C") || !strings.Contains(got[1].D, " 0 ") {
		t.Errorf("가로로 뻗지 않습니다: %s", got[1].D)
	}
}

// 곧게 가면 다른 카드를 지나는 선은 그 카드를 비켜 가고, 짚어 본 어느 점도 카드 안에 들지 않는다.
func TestRouteLinkAvoidsBlockingCards(t *testing.T) {
	got := runRoutes(t, `[
		[[0, 0], [600, 0], [{x: 200, y: -40, w: 200, h: 80}], [1, 0], [-1, 0]],
		[[0, 0], [600, 0], [{x: 170, y: -200, w: 260, h: 230}], [1, 0], [-1, 0]],
		[[0, 0], [900, 0], [{x: 150, y: -30, w: 260, h: 70}, {x: 480, y: -50, w: 260, h: 90}], [1, 0], [-1, 0]],
		[[0, 0], [700, 40], [{x: 200, y: -60, w: 260, h: 70}, {x: 200, y: 30, w: 260, h: 70}], [1, 0], [-1, 0]],
		[[0, 0], [0, 500], [{x: -130, y: 200, w: 260, h: 90}, {x: 140, y: 150, w: 260, h: 200}], [0, 1], [0, -1]],
		[[600, 0], [0, 0], [{x: 200, y: -40, w: 200, h: 80}], [-1, 0], [1, 0]]
	]`)
	for i, r := range got {
		if r.Hits != 0 || r.Inside != 0 {
			t.Errorf("%d: 다른 카드를 지납니다(겹친 구간 %d, 안에 든 점 %d/%d): %s", i, r.Hits, r.Inside, r.Total, r.D)
		}
		if r.Segs < 2 {
			t.Errorf("%d: 돌아가는 길은 곡선 둘 이상을 이어야 합니다: %s", i, r.D)
		}
	}
	if m := got[0].Mid; m[1] > -40-16 && m[1] < 40+16 {
		t.Errorf("가운데 카드를 16px 띄워 비켜 가지 않았습니다: %v", m)
	}
	if m := got[1].Mid; m[1] < 30 {
		t.Errorf("위로 큰 카드가 있으면 아래로 돌아야 합니다: %v", m)
	}
}

// 끝점이 든 카드는 비켜 갈 수 없으니 셈에서 빼고, 같은 점은 그대로 돌려준다.
func TestRouteLinkEdgeCases(t *testing.T) {
	got := runRoutes(t, `[
		[[0, 0], [600, 0], [{x: -20, y: -20, w: 260, h: 80}]],
		[[5, 5], [5, 5], []]
	]`)
	if got[0].Hits != 0 || got[0].Segs != 1 {
		t.Errorf("%+v", got[0])
	}
	if got[1].Hits != 0 || got[1].D == "" {
		t.Errorf("같은 점: %+v", got[1])
	}
}

// 아주 긴 벽은 끝까지 돌아 가고, 사방이 막힌 곳에서도 멈추지 않고 가장 덜 겹치는 곡선을 돌려준다.
func TestRouteLinkWalledIn(t *testing.T) {
	got := runRoutes(t, `[
		[[0, 0], [400, 0], [{x: 150, y: -3000, w: 100, h: 6000}], [1, 0], [-1, 0]],
		[[0, 0], [600, 0], [{x: 450, y: -200, w: 300, h: 60}, {x: 450, y: 140, w: 300, h: 60}, {x: 450, y: -140, w: 60, h: 280}, {x: 690, y: -140, w: 60, h: 280}], [1, 0], [-1, 0]]
	]`)
	if got[0].Hits != 0 || got[0].Inside != 0 {
		t.Errorf("긴 벽: %+v", got[0])
	}
	if !strings.HasPrefix(got[1].D, "M0 0C") || got[1].Hits == 0 {
		t.Errorf("막힌 곳: %+v", got[1])
	}
}

// 끝점은 보통 오른쪽 변에서 왼쪽 변으로, 왼쪽에 있으면 반대로, 위아래면 아래·위 변으로 잡는다.
func TestLinkPorts(t *testing.T) {
	var got []struct {
		P  [2]float64 `json:"p"`
		Q  [2]float64 `json:"q"`
		Dp [2]float64 `json:"dp"`
		Dq [2]float64 `json:"dq"`
	}
	runJS(t, []string{"linkPorts"}, `[
		linkPorts({x: 0, y: 0, w: 260, h: 60}, {x: 400, y: 100, w: 260, h: 80}),
		linkPorts({x: 400, y: 0, w: 260, h: 60}, {x: 0, y: 0, w: 260, h: 60}),
		linkPorts({x: 0, y: 0, w: 260, h: 60}, {x: 100, y: 200, w: 260, h: 60}),
		linkPorts({x: 0, y: 200, w: 260, h: 60}, {x: 100, y: 0, w: 260, h: 60}),
		linkPorts({x: 0, y: 0, w: 560, h: 600}, {x: 700, y: 0, w: 260, h: 60}, 24, null)
	]`, &got)
	want := [][4][2]float64{
		{{260, 30}, {400, 140}, {1, 0}, {-1, 0}},
		{{400, 30}, {260, 30}, {-1, 0}, {1, 0}},
		{{130, 60}, {230, 200}, {0, 1}, {0, -1}},
		{{130, 200}, {230, 60}, {0, -1}, {0, 1}},
		{{560, 24}, {700, 30}, {1, 0}, {-1, 0}},
	}
	for i, w := range want {
		g := got[i]
		if g.P != w[0] || g.Q != w[1] || g.Dp != w[2] || g.Dq != w[3] {
			t.Errorf("%d: %+v, 바라는 값 %v", i, g, w)
		}
	}
}

// 카드 200장·선 300개를 한 번에 다시 놓아도 끄는 동안 쓸 만큼 빠르고, 대부분의 선이 다른 카드를 지나지 않는다.
func TestRouteLinkManyCards(t *testing.T) {
	var got struct {
		Ms      float64 `json:"ms"`
		Again   float64 `json:"again"`
		Blocked int     `json:"blocked"`
	}
	runJS(t, []string{"linkPorts", "routeLink", "cardRect", "linkGeom"}, `(function () {
		var CARD_W = 260, rects = {}, cards = [];
		function cardW() { return CARD_W; }
		var seed = 7; function rnd() { seed = (seed * 16807) % 2147483647; return seed / 2147483647; }
		for (var i = 0; i < 200; i++) {
			var c = {card_id: "c" + i, x: (i % 20) * 340 + Math.round(rnd() * 40), y: Math.floor(i / 20) * 160 + Math.round(rnd() * 30)};
			cards.push(c); rects[c.card_id] = {x: c.x, y: c.y, w: 260, h: 60 + Math.round(rnd() * 40), head: null};
		}
		var pairs = [];
		for (var j = 0; j < 300; j++) {
			var a = cards[Math.floor(rnd() * 200)], b = cards[Math.floor(rnd() * 200)];
			if (a === b) b = cards[(cards.indexOf(a) + 1) % 200];
			pairs.push([a, b]);
		}
		var cache = {map: {}, n: 0}, t0 = Date.now(), blocked = 0;
		pairs.forEach(function (x) { if (linkGeom(x[0], x[1], rects, cache).hits) blocked++; });
		var ms = Date.now() - t0;
		// 카드 하나를 조금 옮긴 뒤 다시 그리면 그 근처 선만 다시 찾는다
		rects.c45.x += 13; cards[45].x += 13;
		var t1 = Date.now();
		pairs.forEach(function (x) { linkGeom(x[0], x[1], rects, cache); });
		return {ms: ms, again: Date.now() - t1, blocked: blocked};
	})()`, &got)
	t.Logf("카드 200장·선 300개: 처음 %.0fms, 카드 하나 옮긴 뒤 %.0fms, 다른 카드를 피하지 못한 선 %d개", got.Ms, got.Again, got.Blocked)
	if got.Ms > 1500 || got.Again > 400 {
		t.Errorf("너무 느립니다: %.0fms, %.0fms", got.Ms, got.Again)
	}
	if got.Blocked > 15 {
		t.Errorf("다른 카드를 지나는 선이 너무 많습니다: %d/300", got.Blocked)
	}
}
