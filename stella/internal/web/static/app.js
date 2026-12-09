"use strict";
// stella 내 컴퓨터 페이지 화면. 밖에서 받아 오는 것 없이 이 파일 하나로 돈다.
// 글은 모두 textContent 로 넣는다(메모에 무엇이 적혀 있든 화면의 코드가 되지 않게).

(function () {
  // ---- 열쇠: 주소의 # 뒤에 실려 온다. 읽은 뒤 주소에서 지운다 ----
  var KEY_NAME = "stella-key";
  var m = /(?:^#|&)k=([0-9a-f]{64})/.exec(location.hash);
  if (m) {
    sessionStorage.setItem(KEY_NAME, m[1]);
    history.replaceState(null, "", location.pathname);
  }
  var key = sessionStorage.getItem(KEY_NAME) || "";

  var KIND = {
    memo: ["메모", "memo"], table: ["공시 표", "table"], doc: ["문서", "doc"], file: ["사내 자료", "file"],
    summary: ["웹 AI 정리", "summary"], dash: ["지표", "other"], compare: ["비교", "other"], chart: ["시각화", "other"]
  };
  var CARD_W = 260;
  var GONE = "stella 가 꺼져 이 화면을 더 쓸 수 없습니다. stella 에서 페이지 화면을 다시 열어 주세요.";

  var $ = function (id) { return document.getElementById(id); };
  var board = $("board"), world = $("world"), svg = $("links"), panel = null; // 펼친 카드나 작은 창의 내용 칸(그때그때 바뀝니다)

  var state = {
    page: null, stamp: "", cards: [], links: [], byId: {}, raw: {}, snipKey: {},
    sel: null,          // {type:"card"|"link"|"new", id}
    linkFrom: null,     // 잇기 중인 카드 번호
    view: { x: 40, y: 40, z: 1 },
    content: {},        // 카드 번호 → 읽은 내용
    titles: {},         // 카드 번호 → 제목(표와 문서)
    snips: {},          // 카드 번호 → 접힌 카드에 보일 내용 맛보기
    company: {},        // 카드 번호 → 회사(표와 문서, 제목과 함께 읽음)
    preview: null,      // 정리 미리보기 {mode, orig}. 저장 전에는 파일을 바꾸지 않는다
    frames: false,      // 묶음 테두리를 보인다
    frameMode: "",      // 테두리를 그리는 기준(마지막으로 정리해 저장한 기준)
    arranging: false,   // 정리하려고 제목을 기다리는 중
    busy: false, editing: false, fitted: false,
    acting: 0, inflight: 0,          // 이 화면이 보낸 조작 횟수(내가 고친 것을 다른 곳에서 고친 것으로 알리지 않게)
    gone: false
  };
  var pollTimer = 0;
  function gone() {
    if (state.gone) return;
    state.gone = true;
    clearInterval(pollTimer);
    notice(GONE, true, true);
    status(GONE);
  }

  // ---- 화면 요소 만들기 ----
  function h(tag, attrs) {
    var el = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (k) {
        var v = attrs[k];
        if (v === undefined || v === null) return;
        if (k === "class") el.className = v;
        else if (k === "text") el.textContent = v;
        else if (k.slice(0, 2) === "on") el.addEventListener(k.slice(2), v);
        else el.setAttribute(k, v);
      });
    }
    for (var i = 2; i < arguments.length; i++) {
      var c = arguments[i];
      if (c === null || c === undefined || c === false) continue;
      if (Array.isArray(c)) c.forEach(function (x) { if (x) el.appendChild(typeof x === "string" ? document.createTextNode(x) : x); });
      else el.appendChild(typeof c === "string" ? document.createTextNode(c) : c);
    }
    return el;
  }
  function svgEl(tag, attrs) {
    var el = document.createElementNS("http://www.w3.org/2000/svg", tag);
    Object.keys(attrs || {}).forEach(function (k) { el.setAttribute(k, attrs[k]); });
    return el;
  }
  function str(v) { return v === undefined || v === null ? "" : String(v); }

  // ---- 서버와 주고받기 ----
  function api(method, path, body) {
    var opt = { method: method, headers: { "X-Stella-Key": key }, credentials: "same-origin", cache: "no-store" };
    if (body !== undefined) {
      opt.headers["Content-Type"] = "application/json";
      opt.body = JSON.stringify(body);
    }
    if (state.gone) return Promise.reject(new Error(GONE));
    return fetch(path, opt).catch(function () {
      gone();
      throw new Error(GONE);
    }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (j) {
        if (!r.ok) throw new Error(j.error || ("요청을 처리하지 못했습니다(" + r.status + ")"));
        return j;
      });
    });
  }
  function act(body, done) {
    if (state.preview) { // 미리보기 위에 고친 것을 얹지 않는다
      notice("정리한 모습을 미리 보는 중입니다. 이대로 저장하거나 되돌린 뒤에 고쳐 주세요.", true);
      return Promise.reject(new Error("미리보기 중"));
    }
    state.acting++;
    state.inflight++;
    status("반영하는 중입니다…");
    return api("POST", "/api/do", body).finally(function () { state.inflight--; }).then(function (j) {
      if (j.stamp) state.stamp = j.stamp;
      return load(false).then(function () {
        status(done || "반영했습니다. 대화 화면의 에이전트는 페이지 바뀐 것을 읽을 때 이 변화를 봅니다.");
        return j;
      });
    }).catch(function (e) { notice(e.message, true); status(""); load(false); throw e; });
  }

  var noticeTimer = 0;
  function notice(text, isError, stay) {
    var n = $("notice");
    n.textContent = text;
    n.className = isError ? "error" : "";
    n.hidden = false;
    clearTimeout(noticeTimer);
    if (!stay) noticeTimer = setTimeout(function () { n.hidden = true; }, isError ? 8000 : 4000);
  }
  function status(text) { if (text) $("status").textContent = text; }

  // ---- 페이지 읽기 ----
  function load(first) {
    return api("GET", "/api/page").then(function (j) {
      if (state.preview) { // 미리보기 중에 다시 읽으면(다시 읽기 단추) 미리보기는 그만둔다. 저장하지 않은 자리는 버린다
        endPreview();
        notice("페이지를 다시 읽어 정리 미리보기를 그만뒀습니다. 저장하지 않은 자리는 버렸습니다.");
      }
      state.page = j.page || {};
      state.stamp = j.stamp || "";
      state.cards = (state.page.cards || []).slice();
      state.links = (state.page.links || []).slice();
      state.byId = {};
      state.cards.forEach(function (c) { state.byId[c.card_id] = c; });
      var lost = (state.sel && state.sel.type === "card" && !state.byId[state.sel.id]) ||
        (state.sel && state.sel.type === "link" && !state.links.some(function (l) { return l.link_id === state.sel.id; }));
      if (lost) {
        if (state.editing) notice("고치던 카드나 연결이 다른 곳에서 지워졌습니다. 고치던 글은 저장되지 않았습니다.", true);
        state.sel = null;
        state.editing = false;
      }
      header();
      draw();
      if (first || !state.fitted) { fit(); state.fitted = true; }
      fetchTitles();
    });
  }

  function header() {
    var c = state.page.canvas || {};
    $("name").textContent = str(c.name) + " (내 컴퓨터)";
    document.title = str(c.name) + " · stella";
    var parts = [];
    if (c.quarter) parts.push(c.quarter);
    parts.push("카드 " + state.cards.length + "장 · 연결 " + state.links.length + "개");
    $("meta").textContent = parts.join(" · ");
    $("empty").hidden = state.cards.length > 0;
  }

  // ---- 카드 제목 ----
  function title(c) {
    switch (c.kind) {
      case "memo": case "summary": return firstLine(c.text) || "(빈 메모)";
      case "table": return state.titles[c.card_id] || ("공시 표 " + str(c.table_id));
      case "doc": return state.titles[c.card_id] || ("문서 " + str(c.doc_id));
      case "file": return str(c.path) + range(c);
      case "dash": return state.titles[c.card_id] || ("지표 " + str(c.panel));
      case "compare": case "chart": return "표 " + ((c.sources || []).length) + "장을 묶은 카드";
    }
    return c.kind;
  }
  function firstLine(t) {
    var ls = str(t).split("\n");
    for (var i = 0; i < ls.length; i++) if (ls[i].trim()) return ls[i].trim();
    return "";
  }
  function range(c) {
    if (!c.from) return "";
    return " (" + c.from + (c.to && c.to !== c.from ? "~" + c.to : "") + "줄)";
  }
  function tableTitle(t) {
    if (!t) return "";
    var s = [t.company, t.title].filter(Boolean).join(" ");
    if (t.basis) s += " (" + t.basis + ")";
    return s;
  }
  function docTitle(d) {
    if (!d) return "";
    if (d.kind === "ir") return str(d.title);
    if (d.kind === "news") return ("뉴스 · " + str(d.publisher) + " " + str(d.title)).trim();
    return [d.company, d.title].filter(Boolean).join(" ");
  }

  var titleQueue = [], titleRunning = 0;
  function fetchTitles() {
    state.cards.forEach(function (c) {
      var need = CHARTY[c.kind] ? state.snipKey[c.card_id] !== keyOf(c) : c.kind === "file" ? !state.snips[c.card_id] : (c.kind === "table" || c.kind === "doc") && (!state.snips[c.card_id] || !state.titles[c.card_id]);
      if (need && titleQueue.indexOf(c.card_id) < 0) titleQueue.push(c.card_id);
    });
    pump();
  }
  function pump() {
    while (titleRunning < 3 && titleQueue.length) {
      var id = titleQueue.shift();
      titleRunning++;
      var p = content(id);
      p.then(function (id, p) {
        return function (j) {
          if (state.content[id] && state.content[id].p !== p) return; // 그사이 다시 받기 시작한 낡은 응답은 버린다
          if (state.byId[id]) state.snipKey[id] = keyOf(state.byId[id]);
          var t = j.table ? tableTitle(j.table) : j.doc ? docTitle(j.doc) : j.chart && state.byId[id] && state.byId[id].kind === "dash" ? str(j.chart.title) : "";
          var co = j.table ? j.table.company : j.doc ? j.doc.company : "";
          if (co) state.company[id] = co;
          if (t) { state.titles[id] = t; var el = document.querySelector('[data-id="' + id + '"] > .t'); if (el) el.textContent = t; }
          var c = state.byId[id];
          state.raw[id] = j;
          if (c) {
            state.snips[id] = makeSnip(c, j);
            var card = world.querySelector('[data-id="' + id + '"]');
            var old = card && card.querySelector(".s");
            if (card && old) card.replaceChild(snipEl(c), old);
          }
        };
      }(id, p)).catch(function (id) {
        return function (e) {
          if (state.byId[id]) state.snipKey[id] = keyOf(state.byId[id]); // 실패해도 같은 내용이면 다시 받지 않는다(다시 읽기로 새로 받는다)
          state.snips[id] = [{ hint: "내용을 읽지 못했습니다: " + e.message }];
          var card = world.querySelector('[data-id="' + id + '"]'), old = card && card.querySelector(".s");
          if (card && old && state.byId[id]) card.replaceChild(snipEl(state.byId[id]), old);
        };
      }(id)).then(function () { titleRunning--; pump(); drawLinks(); drawFrames(); });
    }
  }
  // keyOf 는 카드 내용을 다시 받아야 하는지 가르는 열쇠다. 비교 카드는 묶인 표 카드의 고른 행·열과 고른 단위도 담는다.
  function keyOf(c) {
    var srcs = (c.sources || []).map(function (s) {
      var x = state.byId[s];
      return x ? [s, x.table_id, (x.rows || []).join(","), (x.cols || []).join(","), str(x.period_col)].join("/") : s + "/없음";
    }).join(";");
    var unit = c.kind === "compare" || c.kind === "chart" ? $("unit").value : "";
    return [c.kind, c.table_id, c.doc_id, c.path, c.from, c.to, c.panel, srcs, unit].join("|");
  }
  function content(id) {
    var c = state.byId[id];
    var unit = c && (c.kind === "compare" || c.kind === "chart") ? $("unit").value : ""; // 비교 그림은 고른 단위로 서버가 그린다
    var k = c ? keyOf(c) : id;
    var have = state.content[id];
    if (have && have.k === k) return have.p;
    var p = api("GET", "/api/card?id=" + encodeURIComponent(id) + (unit ? "&unit=" + encodeURIComponent(unit) : ""));
    state.content[id] = { k: k, p: p };
    p.catch(function () { if (state.content[id] && state.content[id].p === p) delete state.content[id]; });
    return p;
  }

  // ---- 판 그리기 ----
  function draw() {
    // 글을 쓰는 중이면 펼친 내용을 떼어 두었다가 새 카드에 다시 붙인다(쓰던 글을 잃지 않게)
    var keep = state.editing ? world.querySelector(".card.open > .detail") : null;
    if (keep) keep.remove();
    Array.prototype.slice.call(world.querySelectorAll(".card")).forEach(function (el) { el.remove(); });
    state.cards.forEach(function (c) {
      var k = KIND[c.kind] || [c.kind, "other"];
      var memoLike = c.kind === "memo" || c.kind === "summary";
      var el = h("div", { class: "card", "data-id": c.card_id, role: "button", tabindex: "-1" },
        h("span", { class: "k " + k[1], text: k[0] }),
        h("div", { class: "t" + (memoLike ? " memo" : ""), text: memoLike ? (str(c.text).trim() || "(빈 메모)") : title(c) }),
        snipEl(c),
        !memoLike && c.memo ? h("div", { class: "m", text: "메모: " + c.memo }) : null,
        h("span", { class: "handle", title: "끌어서 다른 카드에 놓으면 잇습니다", "aria-hidden": "true" }));
      place(el, c);
      if (state.sel && state.sel.type === "card" && state.sel.id === c.card_id) el.classList.add("sel");
      if (state.linkFrom === c.card_id) el.classList.add("linking");
      dragCard(el, c);
      world.appendChild(el);
    });
    var openEl = keep && state.sel && state.sel.type === "card" && world.querySelector('[data-id="' + state.sel.id + '"]');
    if (openEl) {
      openEl.classList.add("open");
      openEl.insertBefore(closeBtn(), openEl.firstChild);
      openEl.appendChild(keep);
      panel = keep;
    } else if (state.sel && !(state.editing && state.sel.type !== "card")) {
      showPanel(); // 다시 그리면 펼쳐 둔 카드도 다시 펼친다(선·새 메모 창은 판 위에 그대로 남는다)
    }
    drawLinks();
    drawFrames();
    apply();
  }

  // ---- 접힌 카드에 보일 맛보기 ----
  function makeSnip(c, j) {
    var out = [];
    if (j.table) {
      var t = j.table, names = t.cols || [];
      var col = (c.cols && c.cols.length ? Number(c.cols[0]) : 0);
      var pick = {};
      (c.rows || []).forEach(function (r) { pick[Number(r)] = true; });
      var any = Object.keys(pick).length > 0;
      var sc = scaler(t, [col], any ? pick : null);
      (t.rows || []).forEach(function (r, i) {
        var no = r.r === undefined || r.r === null ? i : Number(r.r);
        if ((any && !pick[no]) || out.length >= 4) return;
        out.push({ v: [str(r.label), sc.fmt((r.values || [])[col], r.label)] });
      });
      var cap = [names[col] ? str(names[col]) : "", sc.label ? "단위 " + sc.label : "", sc.changed && sc.rawUsed() ? "주당 금액·주식 수·비율은 그대로" : ""].filter(Boolean).join(" · ");
      if (cap) out.unshift({ hint: cap });
    } else if (j.doc) {
      var d = j.doc, kinds = { dart: "공시 원문", ir: "IR 자료", prelim: "잠정실적", news: "뉴스" };
      out.push({ hint: [kinds[d.kind] || d.kind, d.date].filter(Boolean).join(" · ") });
      if (d.summary) out.push({ sum: d.summary });
    } else if (j.chart) {
      out.push({ chart: j.chart });
    } else if (j.lines) {
      out.push({ pre: j.lines.slice(0, 4).map(function (l) { return String(l.n).padStart(3) + " " + str(l.text).replace(/\t/g, "  "); }).join("\n") });
      if (!j.lines.length && j.note) out.push({ hint: j.note });
    }
    return out;
  }
  function snipEl(c) {
    var xs = state.snips[c.card_id];
    if (!xs) {
      if (c.kind === "table" || c.kind === "doc" || c.kind === "file" || CHARTY[c.kind]) return h("div", { class: "s", text: "불러오는 중입니다…" });
      return h("div", { class: "s" });
    }
    return h("div", { class: "s" }, xs.map(function (x) {
      if (x.v) return h("div", { class: "v" }, h("span", { text: x.v[0] }), h("span", { text: x.v[1] }));
      if (x.sum) return h("div", { class: "sum", text: x.sum });
      if (x.pre) return h("pre", { text: x.pre });
      if (x.chart) return chartEl(x.chart, true);
      return h("div", { text: x.hint });
    }));
  }

  function place(el, c) { el.style.left = (+c.x || 0) + "px"; el.style.top = (+c.y || 0) + "px"; }
  function center(c) {
    var el = world.querySelector('[data-id="' + c.card_id + '"]');
    if (el && el.classList.contains("open")) return [(+c.x || 0) + CARD_W / 2, (+c.y || 0) + 24]; // 펼친 카드는 머리에 잇는다
    var hgt = el ? el.offsetHeight : 60;
    return [(+c.x || 0) + CARD_W / 2, (+c.y || 0) + hgt / 2];
  }
  function drawLinks() {
    var temp = svg.querySelector("line.temp"); // 끌어서 잇는 중인 점선은 남긴다
    while (svg.firstChild) svg.removeChild(svg.firstChild);
    if (temp) svg.appendChild(temp);
    state.links.forEach(function (l) {
      var a = state.byId[l.source_card_id], b = state.byId[l.target_card_id];
      if (!a || !b) return;
      var p = center(a), q = center(b);
      var sel = state.sel && state.sel.type === "link" && state.sel.id === l.link_id;
      svg.appendChild(svgEl("line", { x1: p[0], y1: p[1], x2: q[0], y2: q[1], class: "vis" + (sel ? " sel" : "") }));
      var hit = svgEl("line", { x1: p[0], y1: p[1], x2: q[0], y2: q[1], class: "hit" });
      hit.addEventListener("click", function (e) { e.stopPropagation(); select({ type: "link", id: l.link_id }); });
      svg.appendChild(hit);
      if (l.memo) {
        var t = svgEl("text", { x: (p[0] + q[0]) / 2 + 4, y: (p[1] + q[1]) / 2 - 4 });
        t.textContent = l.memo.length > 24 ? l.memo.slice(0, 24) + "…" : l.memo;
        svg.appendChild(t);
      }
    });
  }

  // ---- 보기 위치와 크기 ----
  function apply() {
    world.style.transform = "translate(" + state.view.x + "px," + state.view.y + "px) scale(" + state.view.z + ")";
    // 펼친 카드와 작은 창은 판을 얼마나 줄였든 늘 제 크기로 보입니다
    Array.prototype.forEach.call(world.querySelectorAll(".card.open, .pop"), function (el) { el.style.transform = "scale(" + (1 / state.view.z) + ")"; });
  }
  function ensureVisible(el) {
    var r = el.getBoundingClientRect(), b = board.getBoundingClientRect(), m = 20, dx = 0, dy = 0;
    if (r.right > b.right - m) dx = b.right - m - r.right;
    if (r.left + dx < b.left + m) dx = b.left + m - r.left;
    if (r.bottom > b.bottom - m) dy = b.bottom - m - r.bottom;
    if (r.top + dy < b.top + m) dy = b.top + m - r.top;
    if (dx || dy) { state.view.x += dx; state.view.y += dy; apply(); }
  }
  function fit() {
    if (!state.cards.length) { state.view = { x: 40, y: 40, z: 1 }; apply(); return; }
    var x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    state.cards.forEach(function (c) {
      var el = world.querySelector('[data-id="' + c.card_id + '"]');
      var hgt = el ? el.offsetHeight : 80;
      x0 = Math.min(x0, +c.x || 0); y0 = Math.min(y0, +c.y || 0);
      x1 = Math.max(x1, (+c.x || 0) + CARD_W); y1 = Math.max(y1, (+c.y || 0) + hgt);
    });
    var W = board.clientWidth - 60, H = board.clientHeight - 60;
    // 카드가 넓게 흩어져 있으면 글이 읽히는 크기까지만 줄이고 왼쪽 위부터 보입니다.
    var z = Math.max(0.5, Math.min(1.2, Math.min(W / (x1 - x0), H / (y1 - y0))));
    state.view = { z: z, x: 30 - x0 * z + Math.max(0, (W - (x1 - x0) * z) / 2), y: 30 - y0 * z + Math.max(0, (H - (y1 - y0) * z) / 2) };
    apply();
  }
  function zoom(f, cx, cy) {
    var v = state.view, z = Math.max(0.2, Math.min(2.5, v.z * f));
    if (cx === undefined) { cx = board.clientWidth / 2; cy = board.clientHeight / 2; }
    v.x = cx - (cx - v.x) * (z / v.z); v.y = cy - (cy - v.y) * (z / v.z); v.z = z;
    apply();
  }
  function toWorld(px, py) { return [(px - state.view.x) / state.view.z, (py - state.view.y) / state.view.z]; }

  // 판은 스크롤하지 않고 보기 위치로만 움직입니다(포커스 이동 등으로 스크롤되면 되돌립니다).
  board.addEventListener("scroll", function () { board.scrollTop = 0; board.scrollLeft = 0; });

  function scrollable(el, dx, dy) {
    for (; el && el !== board && el.nodeType === 1; el = el.parentElement) {
      var cs = getComputedStyle(el);
      if (dy && /auto|scroll/.test(cs.overflowY) && el.scrollHeight > el.clientHeight + 1) {
        if ((dy > 0 && el.scrollTop + el.clientHeight < el.scrollHeight - 1) || (dy < 0 && el.scrollTop > 0)) return true;
      }
      if (dx && /auto|scroll/.test(cs.overflowX) && el.scrollWidth > el.clientWidth + 1) {
        if ((dx > 0 && el.scrollLeft + el.clientWidth < el.scrollWidth - 1) || (dx < 0 && el.scrollLeft > 0)) return true;
      }
    }
    return false;
  }
  board.addEventListener("wheel", function (e) {
    // 마우스 아래에 아직 더 스크롤할 수 있는 칸(메모 글, 글 쓰는 칸, 펼친 내용, 넓은 표)이 있으면 그 칸을 스크롤합니다
    if (!e.ctrlKey && !e.metaKey && scrollable(e.target, e.deltaX, e.deltaY)) return;
    e.preventDefault();
    var r = board.getBoundingClientRect();
    if (e.ctrlKey || e.metaKey) zoom(Math.exp(-e.deltaY * 0.0025), e.clientX - r.left, e.clientY - r.top);
    else { state.view.x -= e.deltaX; state.view.y -= e.deltaY; apply(); }
  }, { passive: false });

  // 빈 곳을 끌면 판이 움직이고, 누르면 고른 것을 푼다.
  board.addEventListener("pointerdown", function (e) {
    if (e.target.closest(".card, .pop, .group span") || e.target.classList.contains("hit")) return;
    var sx = e.clientX, sy = e.clientY, ox = state.view.x, oy = state.view.y, moved = false;
    board.setPointerCapture(e.pointerId);
    board.classList.add("panning");
    function mv(ev) {
      if (Math.abs(ev.clientX - sx) + Math.abs(ev.clientY - sy) > 3) moved = true;
      state.view.x = ox + ev.clientX - sx; state.view.y = oy + ev.clientY - sy; apply();
    }
    function up() {
      board.removeEventListener("pointermove", mv); board.removeEventListener("pointerup", up);
      board.classList.remove("panning");
      if (!moved) { state.linkFrom = null; select(null); }
    }
    board.addEventListener("pointermove", mv); board.addEventListener("pointerup", up);
  });

  // 카드를 끌면 옮기고, 그냥 누르면 고른다. 잇기 중이면 두 번째 카드로 잇는다.
  function dragCard(el, c) {
    el.addEventListener("pointerdown", function (e) {
      if (e.button !== 0) return;
      e.stopPropagation();
      if (e.target.closest(".detail, .x")) return; // 펼친 내용 안에서는 끌거나 고르지 않는다(글 고르기, 단추)
      if (e.target.closest(".handle")) { linkDrag(e, el, c); return; }
      var sx = e.clientX, sy = e.clientY, ox = +c.x || 0, oy = +c.y || 0, moved = false;
      el.setPointerCapture(e.pointerId);
      state.busy = true;
      function mv(ev) {
        var dx = (ev.clientX - sx) / state.view.z, dy = (ev.clientY - sy) / state.view.z;
        if (state.preview) return; // 미리보기 중에는 옮기지 않는다(저장이나 되돌리기를 먼저)
        if (Math.abs(dx) + Math.abs(dy) > 3) moved = true;
        if (!moved) return;
        c.x = Math.round(ox + dx); c.y = Math.round(oy + dy);
        place(el, c); drawLinks();
      }
      function cancel() {
        el.removeEventListener("pointermove", mv); el.removeEventListener("pointerup", up);
        el.removeEventListener("pointercancel", cancel); el.removeEventListener("lostpointercapture", cancel);
        state.busy = false;
      }
      function up() {
        cancel();
        if (moved) {
          act({ op: "move", card: c.card_id, x: c.x, y: c.y }, "옮긴 자리를 저장했습니다.").catch(function () {});
          return;
        }
        if (state.linkFrom && state.linkFrom !== c.card_id) {
          var from = state.linkFrom;
          state.linkFrom = null;
          act({ op: "link", source: from, target: c.card_id }, "두 카드를 이었습니다.").then(function () { select({ type: "card", id: c.card_id }); }).catch(function () {});
          return;
        }
        var open = state.sel && state.sel.type === "card" && state.sel.id === c.card_id;
        select(open ? null : { type: "card", id: c.card_id }); // 펼친 카드를 다시 누르면 접는다
      }
      el.addEventListener("pointermove", mv); el.addEventListener("pointerup", up);
      el.addEventListener("pointercancel", cancel); el.addEventListener("lostpointercapture", cancel);
    });
  }

  // ---- 끌어서 잇기: 카드 오른쪽 점을 끌어 다른 카드에 놓는다 ----
  function linkDrag(e, el, c) {
    var from = center(c), line = svgEl("line", { x1: from[0], y1: from[1], x2: from[0], y2: from[1], class: "temp" });
    svg.appendChild(line);
    document.body.classList.add("linkdrag");
    state.busy = true; state.dragging = "link";
    var target = null;
    function under(ev) {
      var t = document.elementFromPoint(ev.clientX, ev.clientY);
      var card = t && t.closest && t.closest(".card");
      return card && card.getAttribute("data-id") !== c.card_id ? card : null;
    }
    function mv(ev) {
      var r = board.getBoundingClientRect(), p = toWorld(ev.clientX - r.left, ev.clientY - r.top);
      line.setAttribute("x2", p[0]); line.setAttribute("y2", p[1]);
      var t = under(ev);
      if (t !== target) {
        if (target) target.classList.remove("drop");
        target = t;
        if (target) target.classList.add("drop");
      }
    }
    function end(ev, ok) {
      window.removeEventListener("pointermove", mv); window.removeEventListener("pointerup", up);
      window.removeEventListener("pointercancel", cancel); window.removeEventListener("blur", cancel);
      document.body.classList.remove("linkdrag");
      line.remove();
      if (target) target.classList.remove("drop");
      state.busy = false; state.dragging = null;
      if (!ok || !target) { if (ok) status("빈 곳에 놓아 잇지 않았습니다."); return; }
      var to = target.getAttribute("data-id");
      var dup = state.links.some(function (l) {
        return (l.source_card_id === c.card_id && l.target_card_id === to) || (l.source_card_id === to && l.target_card_id === c.card_id);
      });
      if (dup) { notice("두 카드는 이미 이어져 있습니다."); return; }
      act({ op: "link", source: c.card_id, target: to }, "두 카드를 이었습니다. 선을 누르면 선 메모를 쓸 수 있습니다.").catch(function () {});
    }
    function up(ev) { end(ev, true); }
    function cancel(ev) { end(ev, false); }
    e.preventDefault();
    window.addEventListener("pointermove", mv); window.addEventListener("pointerup", up);
    window.addEventListener("pointercancel", cancel); window.addEventListener("blur", cancel);
  }

  // ---- 오른쪽 칸 ----
  function select(sel) {
    if (state.editing && !confirm("고치던 글이 저장되지 않았습니다. 그대로 넘어갈까요?")) return;
    state.editing = false;
    state.sel = sel;
    Array.prototype.forEach.call(world.querySelectorAll(".card"), function (el) {
      el.classList.toggle("sel", !!(sel && sel.type === "card" && el.getAttribute("data-id") === sel.id));
      el.classList.toggle("linking", el.getAttribute("data-id") === state.linkFrom);
    });
    drawLinks();
    showPanel();
  }

  // 펼친 것을 모두 접는다.
  function closeAll() {
    Array.prototype.slice.call(world.querySelectorAll(".detail, .pop, .card > .x")).forEach(function (el) { el.remove(); });
    Array.prototype.forEach.call(world.querySelectorAll(".card.open"), function (el) { el.classList.remove("open"); el.style.transform = ""; });
    panel = null;
  }
  function closeBtn() {
    return h("button", { type: "button", class: "x", title: "접기", "aria-label": "접기", text: "✕", onclick: function (e) { e.stopPropagation(); select(null); } });
  }
  // pop 은 판 위의 작은 창을 (x, y) 판 좌표에 띄운다.
  function pop(x, y) {
    var el = h("div", { class: "pop box" });
    el.style.left = x + "px"; el.style.top = y + "px";
    el.addEventListener("pointerdown", function (e) { e.stopPropagation(); });
    world.appendChild(el);
    return el;
  }
  function finishOpen(el) {
    apply();
    drawLinks();
    requestAnimationFrame(function () { ensureVisible(el); });
  }

  function showPanel() {
    closeAll();
    var sel = state.sel;
    if (!sel) return;
    if (sel.type === "new") return newMemoPanel();
    if (sel.type === "link") return linkPanel(sel.id);
    var c = state.byId[sel.id];
    var cardEl = c && world.querySelector('[data-id="' + c.card_id + '"]');
    if (!cardEl) return;
    cardEl.classList.add("open");
    cardEl.insertBefore(closeBtn(), cardEl.firstChild);
    panel = h("div", { class: "detail box" });
    cardEl.appendChild(panel);
    var body = h("div");
    panel.appendChild(body);
    if (c.kind === "memo") {
      editor(body, c.text, "메모 글", function (t) { return act({ op: "text", target: c.card_id, text: t }, "메모를 고쳤습니다."); }, false);
    } else {
      if (c.kind === "summary") {
        body.appendChild(h("div", { class: "text", text: str(c.text) }));
        body.appendChild(h("p", { class: "hint", text: "telescope 웹 화면의 stella 가 만든 AI 정리입니다. 주장과 근거는 웹 화면에서 볼 수 있고, 여기서는 근거로 쓰지 않습니다." }));
      } else {
        body.appendChild(h("p", { class: "hint", text: "불러오는 중입니다…" }));
        content(c.card_id).then(function (j) {
          if (!state.sel || state.sel.id !== c.card_id) return;
          body.textContent = "";
          renderContent(body, c, j);
        }).catch(function (e) {
          if (!state.sel || state.sel.id !== c.card_id) return;
          body.textContent = "";
          body.appendChild(h("p", { class: "hint", text: e.message }));
        });
      }
      var memoBox = h("div");
      panel.appendChild(h("h3", { text: "카드 메모" }));
      panel.appendChild(memoBox);
      editor(memoBox, c.memo, "이 카드에 붙일 메모", function (t) { return act({ op: "text", target: c.card_id, text: t }, t ? "카드 메모를 저장했습니다." : "카드 메모를 지웠습니다."); }, true);
    }
    linkedList(c);
    panel.appendChild(h("div", { class: "row" },
      h("button", { type: "button", text: state.linkFrom === c.card_id ? "잇기 그만두기" : "다른 카드와 잇기", onclick: function () {
        state.linkFrom = state.linkFrom === c.card_id ? null : c.card_id;
        status(state.linkFrom ? "이을 카드를 판에서 눌러 주세요. 빈 곳을 누르면 그만둡니다." : "잇기를 그만뒀습니다.");
        select(state.sel);
      } }),
      h("button", { type: "button", class: "danger", text: "카드 지우기", onclick: function () {
        if (!confirm("「" + title(c) + "」 카드를 지울까요? 이 카드에 이어진 선도 함께 지워집니다.")) return;
        act({ op: "remove", card: c.card_id }, "카드를 지웠습니다.").then(function () { select(null); }).catch(function () {});
      } })));
    finishOpen(cardEl);
  }

  function editor(box, value, label, save, allowEmpty) {
    var ta = h("textarea", { "aria-label": label });
    ta.value = str(value);
    var btn = h("button", { type: "button", class: "primary", text: "저장" });
    var cancel = h("button", { type: "button", text: "되돌리기" });
    var row = h("div", { class: "row" }, btn, cancel);
    row.hidden = true;
    function grow() { ta.style.height = "auto"; ta.style.height = Math.max(110, ta.scrollHeight + 2) + "px"; } // 글 길이만큼 늘리고, 화면 절반을 넘으면 안에서 스크롤
    ta.addEventListener("input", function () { state.editing = ta.value !== str(value); row.hidden = !state.editing; grow(); });
    requestAnimationFrame(grow);
    cancel.addEventListener("click", function () { ta.value = str(value); state.editing = false; row.hidden = true; });
    btn.addEventListener("click", function () {
      if (!allowEmpty && !ta.value.trim()) { notice("메모 카드의 글은 비울 수 없습니다. 지우려면 카드 지우기를 눌러 주세요.", true); return; }
      btn.disabled = true;
      save(ta.value).then(function () { state.editing = false; showPanel(); }, function () { btn.disabled = false; });
    });
    box.appendChild(ta);
    box.appendChild(row);
  }

  function linkedList(c) {
    var ls = state.links.filter(function (l) { return l.source_card_id === c.card_id || l.target_card_id === c.card_id; });
    panel.appendChild(h("h3", { text: "이어진 카드 " + ls.length + "장" }));
    if (!ls.length) { panel.appendChild(h("p", { class: "hint", text: "아직 이어진 카드가 없습니다." })); return; }
    panel.appendChild(h("ul", null, ls.map(function (l) {
      var other = state.byId[l.source_card_id === c.card_id ? l.target_card_id : l.source_card_id];
      if (!other) return null;
      var k = KIND[other.kind] || [other.kind];
      return h("li", null, h("a", { text: k[0] + " · " + title(other), onclick: function () { select({ type: "card", id: other.card_id }); } }),
        l.memo ? h("div", { class: "hint", text: "선 메모: " + l.memo }) : null);
    })));
  }

  function linkPanel(id) {
    var l = state.links.filter(function (x) { return x.link_id === id; })[0];
    if (!l) return;
    var a = state.byId[l.source_card_id], b = state.byId[l.target_card_id];
    var pa = a ? center(a) : [0, 0], pb = b ? center(b) : pa;
    var box = pop((pa[0] + pb[0]) / 2, (pa[1] + pb[1]) / 2);
    panel = box;
    panel.appendChild(h("button", { type: "button", class: "x", title: "닫기", "aria-label": "닫기", text: "✕", onclick: function () { select(null); } }));
    panel.appendChild(h("h2", { text: "연결" }));
    panel.appendChild(h("ul", null,
      a ? h("li", null, h("a", { text: title(a), onclick: function () { select({ type: "card", id: a.card_id }); } })) : null,
      b ? h("li", null, h("a", { text: title(b), onclick: function () { select({ type: "card", id: b.card_id }); } })) : null));
    panel.appendChild(h("h3", { text: "선 메모" }));
    var memoBox = h("div");
    panel.appendChild(memoBox);
    var touchesSummary = (a && a.kind === "summary") || (b && b.kind === "summary");
    editor(memoBox, l.memo, "선 메모", function (t) { return act({ op: "text", target: l.link_id, text: t }, t ? "선 메모를 저장했습니다." : "선 메모를 지웠습니다."); }, true);
    if (touchesSummary) panel.appendChild(h("p", { class: "hint", text: "웹 AI 정리 카드에 닿은 선입니다." }));
    panel.appendChild(h("div", { class: "row" }, h("button", { type: "button", class: "danger", text: "연결 끊기", onclick: function () {
      if (!confirm("이 연결을 끊을까요?")) return;
      act({ op: "unlink", link: l.link_id }, "연결을 끊었습니다.").then(function () { select(null); }).catch(function () {});
    } })));
    finishOpen(box);
  }

  function newMemoPanel() {
    var at = toWorld(board.clientWidth / 2 - 210, board.clientHeight / 3);
    var box = pop(at[0], at[1]);
    panel = box;
    panel.appendChild(h("h2", { text: "새 메모" }));
    var ta = h("textarea", { "aria-label": "새 메모 글", placeholder: "생각, 확인할 것, 결론을 적습니다" });
    panel.appendChild(ta);
    panel.appendChild(h("div", { class: "row" },
      h("button", { type: "button", class: "primary", text: "판에 올리기", onclick: function () {
        if (!ta.value.trim()) { notice("메모에 쓸 글을 넣어 주세요.", true); return; }
        var p = at;
        act({ op: "memo", text: ta.value, x: Math.round(p[0]), y: Math.round(p[1]) }, "메모를 올렸습니다.").then(function (j) {
          state.editing = false;
          select(j.card ? { type: "card", id: j.card } : null);
        }).catch(function () {});
      } }),
      h("button", { type: "button", text: "그만두기", onclick: function () { state.editing = false; select(null); } })));
    ta.addEventListener("input", function () { state.editing = !!ta.value.trim(); });
    finishOpen(box);
    ta.focus();
  }

  // ---- 카드 내용 ----
  // ---- 그림(대시보드·비교 카드) ----
  var CHARTY = { dash: 1, compare: 1, chart: 1 };
  // chartEl 은 서버가 보고서와 같은 방식으로 그린 그림(SVG)과 범례, 요약 지표를 붙인다. small 이면 카드 맛보기용이다.
  function chartEl(ch, small) {
    var box = h("div", { class: "chartbox" + (small ? " small" : "") });
    if (ch.sub) box.appendChild(h("div", { class: "hint", text: ch.sub }));
    if (ch.svg) {
      var doc = new DOMParser().parseFromString(ch.svg, "image/svg+xml");
      if (!doc.getElementsByTagName("parsererror").length) box.appendChild(document.importNode(doc.documentElement, true));
      else box.appendChild(h("div", { class: "hint", text: "그림을 그리지 못했습니다." }));
    }
    if (ch.legend && ch.legend.length) {
      box.appendChild(h("div", { class: "legend" }, ch.legend.map(function (l) {
        var dot = h("i"); dot.style.background = l.color; // 색은 서버가 정한 계열 색
        return h("span", null, dot, str(l.name));
      })));
    }
    if (ch.cards && ch.cards.length) {
      box.appendChild(h("div", { class: "kpis" }, (small ? ch.cards.slice(0, 4) : ch.cards).map(function (k) {
        return h("div", { class: "kpi" }, h("div", { class: "hint", text: str(k.name) + (k.period ? " · " + k.period : "") }),
          h("b", { text: str(k.value) + (k.unit ? " " + k.unit : "") }),
          k.change ? h("div", { class: k.up ? "up" : "down", text: k.change }) : null);
      })));
    }
    if (ch.note) box.appendChild(h("div", { class: "hint", text: ch.note }));
    if (ch.missing && !small) box.appendChild(h("p", { class: "hint", text: ch.missing }));
    return box;
  }

  function renderContent(body, c, j) {
    if (j.chart) {
      var cbox = chartEl(j.chart, false);
      body.appendChild(cbox);
      if (c.kind !== "dash") body._rerender = function () { // 단위를 바꾸면 그림만 새 단위로 다시 받는다
        content(c.card_id).then(function (j2) {
          if (!j2.chart || !cbox.parentNode) return;
          var nb = chartEl(j2.chart, false);
          cbox.parentNode.replaceChild(nb, cbox); cbox = nb;
        }).catch(function () {});
      };
      if (c.kind !== "dash") body.appendChild(h("p", { class: "hint", text: "묶인 표의 숫자는 판의 공시 표 카드에서 봅니다." }));
      return;
    }
    if (j.table) return renderTable(body, c, j.table);
    if (j.doc) return renderDoc(body, j.doc);
    if (j.lines) return renderFile(body, j);
    if (c.kind === "dash") body.appendChild(h("p", { class: "hint", text: "지표 카드입니다(" + str(c.panel) + "). 그림은 telescope 웹 화면이나 보고서에서 봅니다." }));
    else if (c.kind === "compare" || c.kind === "chart") body.appendChild(h("p", { class: "hint", text: "공시 표 " + (c.sources || []).length + "장을 묶은 카드입니다. 묶인 표는 판의 공시 표 카드에서 봅니다." }));
  }

  function fmt(v) {
    if (v === null || v === undefined || v === "") return "";
    var n = Number(v);
    if (!isFinite(n)) return str(v);
    return n.toLocaleString("ko-KR", { maximumFractionDigits: 2 });
  }

  // ---- 금액 단위 ----
  // 공시 표의 단위가 원·천원·백만원이면 고른 단위(자동이면 표의 큰 값에 맞춰)로 바꿔 보인다.
  // 주당 금액 행(주당이익 등)과 단위가 금액이 아닌 표(%, 주 등)는 그대로 둔다. 바꾼 것은 보기에만 쓰고 페이지에는 저장하지 않는다.
  var UNIT_KEY = "stella-unit";
  var WON = { "원": 1, "천원": 1e3, "백만원": 1e6, "억원": 1e8, "조원": 1e12 };
  // keepUnit 은 금액 표 안에서도 단위를 바꾸면 안 되는 행(주당 금액, 주식 수, 비율)인지 본다.
  // 행마다 단위가 오지 않아(표 하나에 단위 하나) 계정 이름으로 가린다. "보통주 당기순이익"처럼 "주"와 "당기"가 붙은 것은 주당이 아니다.
  function keepUnit(label) {
    var l = str(label).replace(/주\s*당기/g, "");
    return /주당|\b(EPS|BPS|DPS)\b|주식\s*수|주식의\s*수|발행주식|\(주\)|%|(율|비율|배수)\s*(\([^)]*\))?\s*$/i.test(l);
  }
  function scaler(t, cols, pick) {
    var base = str(t.unit).replace(/\s/g, ""), mult = WON[base], choice = $("unit").value;
    var plain = { label: str(t.unit), fmt: function (v) { return fmt(v); }, changed: false };
    if (!mult || choice === "raw") return plain;
    var target = choice;
    if (choice === "auto") {
      var big = 0;
      (t.rows || []).forEach(function (r, i) {
        var no = r.r === undefined || r.r === null ? i : Number(r.r);
        if ((pick && !pick[no]) || keepUnit(r.label)) return;
        cols.forEach(function (ci) { var n = Number((r.values || [])[ci]); if (isFinite(n)) big = Math.max(big, Math.abs(n * mult)); });
      });
      target = big >= 1e10 ? "억원" : big >= 1e7 ? "백만원" : base;
      if (WON[target] < mult) target = base; // 공시보다 작은 단위로는 내리지 않는다
    }
    if (target === base) return plain;
    var f = mult / WON[target], someRaw = false;
    return {
      label: target + " (공시 " + base + "에서 바꿈, 반올림)",
      changed: true,
      fmt: function (v, label) {
        if (v === null || v === undefined || v === "") return "";
        var n = Number(v);
        if (!isFinite(n)) return str(v);
        if (keepUnit(label)) { someRaw = true; return fmt(v); }
        var x = n * f, a = Math.abs(x);
        return x.toLocaleString("ko-KR", { maximumFractionDigits: a === 0 || a >= 100 ? 0 : a >= 1 ? 1 : 2 });
      },
      rawUsed: function () { return someRaw; }
    };
  }
  function restyle() {
    sessionStorage.setItem(UNIT_KEY, $("unit").value);
    Object.keys(state.raw).forEach(function (id) {
      var c = state.byId[id];
      if (!c) return;
      if (c.kind === "compare" || c.kind === "chart") return; // 비교 그림은 새 단위로 다시 받는다(fetchTitles 가 열쇠로 가린다)
      state.snips[id] = makeSnip(c, state.raw[id]);
    });
    var keep = state.editing;
    if (keep) { // 쓰던 글이 있으면 펼친 카드는 그대로 두고 맛보기만 바꾼다
      Array.prototype.forEach.call(world.querySelectorAll(".card"), function (el) {
        var c = state.byId[el.getAttribute("data-id")], old = el.querySelector(":scope > .s");
        if (c && old) el.replaceChild(snipEl(c), old);
      });
      Array.prototype.forEach.call(world.querySelectorAll(".detail, .pop"), function (box) {
        Array.prototype.forEach.call(box.querySelectorAll("*"), function (n) { if (n._rerender) n._rerender(); });
      });
    } else draw();
    fetchTitles();
    status("표 금액을 " + $("unit").selectedOptions[0].textContent + "(으)로 보입니다. 보기만 바뀌고 페이지에는 저장하지 않습니다.");
  }

  function renderTable(body, c, t) {
    var names = t.cols || [];
    var cols = (c.cols && c.cols.length ? c.cols : names.map(function (_, i) { return i; })).map(Number);
    var pick = {};
    (c.rows || []).forEach(function (r) { pick[Number(r)] = true; });
    var only = Object.keys(pick).length > 0; // 고른 행이 없으면 표 전체를 보입니다
    var meta = h("p", { class: "hint" });
    body.appendChild(meta);
    var wrap = h("div", { class: "tw" });
    var toggle = h("button", { type: "button", text: "표 전체 보기" });
    function render() {
      wrap.textContent = "";
      var sc = scaler(t, cols, only ? pick : null);
      var head = h("tr", null, h("th", { text: "계정" }), cols.map(function (i) { return h("th", { text: str(names[i]) }); }));
      var rows = (t.rows || []).map(function (r, i) {
        var no = r.r === undefined || r.r === null ? i : Number(r.r);
        if (only && !pick[no]) return null;
        var vals = r.values || [];
        return h("tr", { class: pick[no] && !only ? "pick" : null }, h("td", { text: str(r.label) }), cols.map(function (ci) { return h("td", { text: sc.fmt(vals[ci], r.label) }); }));
      });
      wrap.appendChild(h("table", { class: "t" }, h("thead", null, head), h("tbody", null, rows)));
      meta.textContent = [t.basis, sc.label ? "단위 " + sc.label : "", sc.changed && sc.rawUsed() ? "주당 금액·주식 수·비율 행은 그대로" : ""].filter(Boolean).join(" · ");
      meta.hidden = !meta.textContent;
      if (!only) wrap.appendChild(h("p", { class: "hint", text: "칠한 줄이 이 카드에 고른 행입니다." }));
      if (t.truncated) wrap.appendChild(h("p", { class: "hint", text: "표가 길어 앞부분만 읽었습니다." }));
      toggle.textContent = only ? "표 전체 보기" : "고른 행만 보기";
    }
    body._rerender = render; // 단위를 바꾸면 펼친 표만 다시 그린다(쓰던 메모는 두고)
    toggle.addEventListener("click", function () {
      only = !only; render();
      var open = body.closest(".card.open, .pop");
      if (open) requestAnimationFrame(function () { ensureVisible(open); }); // 길어진 표가 화면 밖으로 나가지 않게
    });
    render();
    body.appendChild(wrap);
    body.appendChild(h("div", { class: "row" }, toggle));
    if (c.edited_cells) body.appendChild(h("p", { class: "hint", text: "telescope 페이지에서 고친 칸 값은 여기에 반영되지 않았습니다." }));
  }

  function renderDoc(body, d) {
    var kinds = { dart: "공시 원문", ir: "IR 자료", prelim: "잠정실적", news: "뉴스" };
    var dl = [["종류", kinds[d.kind] || d.kind], ["회사", d.company], ["발행일", d.date], ["출처", d.publisher]];
    dl.forEach(function (x) { if (x[1]) body.appendChild(h("div", null, h("span", { class: "hint", text: x[0] + "  " }), str(x[1]))); });
    if (d.url && /^https?:\/\//.test(d.url)) body.appendChild(h("div", null, h("span", { class: "hint", text: "원문  " }), h("a", { class: "ext", href: d.url, target: "_blank", rel: "noopener noreferrer", text: d.url })));
    if (d.summary) body.appendChild(h("p", { class: "text", text: d.summary }));
    if (d.note) body.appendChild(h("p", { class: "hint", text: d.note }));
  }

  function renderFile(body, f) {
    var where = (f.lines || []).length ? " 전체 " + f.total + "줄 가운데 " + f.from + "~" + f.to + "줄입니다." : "";
    body.appendChild(h("p", { class: "hint", text: "파일은 볼 때마다 이 컴퓨터의 사내 자료 폴더에서 읽습니다." + where }));
    var pre = h("pre", { class: "lines" });
    (f.lines || []).forEach(function (l) {
      pre.appendChild(h("span", { class: "n", text: ("    " + l.n).slice(-4) + "  " }));
      pre.appendChild(document.createTextNode(str(l.text).replace(/\t/g, "  ") + "\n"));
    });
    body.appendChild(pre);
    if (f.note) body.appendChild(h("p", { class: "hint", text: f.note }));
  }


  // ---- 정리: 기준에 따라 카드를 묶어 다시 놓는다 ----
  var GROUP_KEY = "stella-group", PAD = 18, LABEL = 30, GAP = 14, GROUP_GAP = 40, PER_ROW = 5;
  var KIND_ORDER = ["memo", "table", "doc", "file", "compare", "chart", "dash", "summary"];

  // 통신 3사의 여러 이름만 하나로 합칩니다. SK브로드밴드, KT스카이라이프 같은 다른 회사는 그대로 둡니다.
  var ALIAS = {
    "SKT": "SKT", "SK텔레콤": "SKT", "에스케이텔레콤": "SKT", "SKTELECOM": "SKT", "SK텔레콤(주)": "SKT", "(주)SK텔레콤": "SKT",
    "KT": "KT", "케이티": "KT", "(주)케이티": "KT", "주식회사케이티": "KT",
    "LGU+": "LGU+", "LG유플러스": "LGU+", "엘지유플러스": "LGU+", "(주)LG유플러스": "LGU+", "LGUPLUS": "LGU+"
  };
  function normCompany(raw) {
    var s = str(raw).replace(/\s/g, "");
    if (!s) return "";
    return ALIAS[s.toUpperCase()] || ALIAS[s] || str(raw).trim();
  }
  function companyOf(c) {
    if (c.kind === "file") return "사내 자료";
    return normCompany(state.company[c.card_id]);
  }
  function neighbours(id) {
    var out = [];
    state.links.forEach(function (l) {
      if (l.source_card_id === id && state.byId[l.target_card_id]) out.push(l.target_card_id);
      else if (l.target_card_id === id && state.byId[l.source_card_id]) out.push(l.source_card_id);
    });
    return out;
  }
  function byPlace(a, b) { return ((+a.y || 0) - (+b.y || 0)) || ((+a.x || 0) - (+b.x || 0)); }
  function short(t, n) { t = str(t); return t.length > n ? t.slice(0, n) + "…" : t; }

  // groups 는 [{name, ids}] 를 돌려준다. 순서는 늘 같게 정한다(같은 페이지면 같은 결과).
  function groups(mode) {
    var cards = state.cards.slice().sort(byPlace);
    var out = [], idx = {};
    function put(key, name, id) {
      if (!(key in idx)) { idx[key] = out.length; out.push({ name: name, ids: [] }); }
      out[idx[key]].ids.push(id);
    }
    if (mode === "kind") {
      cards.sort(function (a, b) {
        var ka = KIND_ORDER.indexOf(a.kind), kb = KIND_ORDER.indexOf(b.kind);
        return ((ka < 0 ? 99 : ka) - (kb < 0 ? 99 : kb)) || byPlace(a, b);
      });
      cards.forEach(function (c) { put(c.kind, (KIND[c.kind] || [c.kind])[0], c.card_id); });
      return out;
    }
    if (mode === "company") {
      var co = {};
      var MANY = "여러 회사";
      cards.forEach(function (c) { if (c.kind !== "memo") co[c.card_id] = companyOf(c); });
      cards.forEach(function (c) { // 비교 카드는 묶은 표의 회사가 하나면 그 회사, 여럿이면 여러 회사
        if (c.kind !== "compare" && c.kind !== "chart") return;
        var set = {};
        (c.sources || []).forEach(function (id) { var k = co[id]; if (k) set[k] = 1; });
        var ks = Object.keys(set);
        co[c.card_id] = ks.length === 1 ? ks[0] : ks.length > 1 ? MANY : "";
      });
      function evidence(id) { // 메모끼리 이어진 것은 빼고 본다(앞에서 정한 메모 묶음이 다른 메모로 번지지 않게)
        return neighbours(id).filter(function (o) { return state.byId[o].kind !== "memo"; });
      }
      cards.forEach(function (c) { // 사내 자료와 이어진 메모는 사내 자료 묶음으로, 아니면 이어진 카드에 가장 많이 나온 회사로(여럿이 같으면 여러 회사)
        if (c.kind !== "memo") return;
        if (evidence(c.card_id).some(function (o) { return co[o] === "사내 자료"; })) { co[c.card_id] = "사내 자료"; return; }
        var count = {}, n = 0;
        evidence(c.card_id).forEach(function (o) { var k = co[o]; if (k && k !== "사내 자료") { count[k] = (count[k] || 0) + 1; n = Math.max(n, count[k]); } });
        var top = Object.keys(count).filter(function (k) { return count[k] === n; });
        co[c.card_id] = top.length === 1 ? top[0] : top.length > 1 ? MANY : "메모";
      });
      var fixed = ["SKT", "KT", "LGU+"];
      function rank(k) {
        var i = fixed.indexOf(k);
        if (i >= 0) return "0" + i;
        if (k === MANY) return "1\uffff"; // 다른 회사들 뒤
        if (k === "사내 자료") return "2";
        if (k === "메모") return "3";
        if (!k) return "4";
        return "1" + k;
      }
      cards.sort(function (a, b) {
        var ra = rank(co[a.card_id]), rb = rank(co[b.card_id]);
        return ra < rb ? -1 : ra > rb ? 1 : (a.kind === "memo" ? -1 : 0) - (b.kind === "memo" ? -1 : 0) || byPlace(a, b);
      });
      cards.forEach(function (c) { var k = co[c.card_id]; put("c:" + k, k || "회사를 알 수 없음", c.card_id); });
      return out;
    }
    // 연결 기준: 메모를 머리로, 이어진 근거 카드를 그 아래에 모은다.
    var memos = cards.filter(function (c) { return c.kind === "memo"; });
    var owner = {};
    cards.forEach(function (c) {
      if (c.kind === "memo") return;
      var best = null, n = 0;
      memos.forEach(function (m) {
        var k = 0;
        state.links.forEach(function (l) {
          if ((l.source_card_id === m.card_id && l.target_card_id === c.card_id) || (l.target_card_id === m.card_id && l.source_card_id === c.card_id)) k++;
        });
        if (k > n) { n = k; best = m.card_id; } // 같으면 먼저 놓인(위쪽) 메모
      });
      if (best) owner[c.card_id] = best;
    });
    var lonely = [];
    memos.forEach(function (m) {
      var ev = cards.filter(function (c) { return owner[c.card_id] === m.card_id; }).map(function (c) { return c.card_id; });
      if (!ev.length) { lonely.push(m.card_id); return; }
      out.push({ name: "메모 · " + short(firstLine(m.text), 30), ids: [m.card_id].concat(ev) });
    });
    if (lonely.length) out.push({ name: "이어진 근거가 없는 메모", ids: lonely });
    var rest = cards.filter(function (c) { return c.kind !== "memo" && !owner[c.card_id]; });
    rest.sort(function (a, b) { return (KIND_ORDER.indexOf(a.kind) - KIND_ORDER.indexOf(b.kind)) || byPlace(a, b); });
    rest.forEach(function (c) { put("k:" + c.kind, "이어지지 않은 " + (KIND[c.kind] || [c.kind])[0], c.card_id); });
    return out;
  }

  function heightOf(id) {
    var el = world.querySelector('[data-id="' + id + '"]');
    return el ? el.offsetHeight : 70;
  }

  var SPACING = { tight: 20, normal: 50, wide: 100 };
  function spacing() { return SPACING[$("arrGap").value] || 50; }

  // gridLayout(줄 맞추기)은 묶음마다 세로줄(카드가 많으면 두 줄)을 만들고, 한 줄에 PER_ROW 묶음씩 왼쪽부터 놓는다.
  function gridLayout(gs, sp) {
    var GAP = Math.max(12, Math.round(sp * 0.4)), GROUP_GAP = Math.round(sp * 1.2) + 20;
    var pos = {}, x = 0, y = 0, rowH = 0, inRow = 0;
    gs.forEach(function (g) {
      var cols = g.ids.length > 6 ? 2 : 1;
      var colY = [], i;
      for (i = 0; i < cols; i++) colY.push(0);
      g.ids.forEach(function (id, k) {
        var col = 0;
        if (cols > 1 && k > 0) col = colY[0] <= colY[1] ? 0 : 1; // 첫 카드(묶음의 머리)는 늘 왼쪽 위
        pos[id] = { x: x + PAD + col * (CARD_W + GAP), y: y + LABEL + PAD + colY[col] };
        colY[col] += heightOf(id) + GAP;
        if (k === 0 && cols > 1) colY[1] = colY[0]; // 머리 카드 옆은 비워 둔다
      });
      var w = cols * CARD_W + (cols - 1) * GAP + 2 * PAD;
      var hgt = LABEL + PAD + Math.max.apply(null, colY) - GAP + PAD;
      rowH = Math.max(rowH, hgt);
      x += w + GROUP_GAP;
      if (++inRow >= PER_ROW) { x = 0; y += rowH + GROUP_GAP; rowH = 0; inRow = 0; }
    });
    return pos;
  }

  // naturalLayout(자연스럽게)은 지금 자리에서 출발해, 모든 카드는 서로 밀고 이어진 카드와 같은 묶음은 당기게 해서
  // 무리를 짓게 한다. 마지막에 카드끼리, 묶음끼리 겹치지 않게 떼어 놓는다. 같은 페이지면 늘 같은 결과가 나온다.
  function naturalLayout(gs, sp, orig) {
    var nodes = [], idx = {};
    gs.forEach(function (g, gi) {
      g.ids.forEach(function (id) {
        var o = orig[id] || { x: 0, y: 0 }, hh = heightOf(id);
        idx[id] = nodes.length;
        nodes.push({ id: id, g: gi, w: CARD_W, h: hh, x: (+o.x || 0) + CARD_W / 2, y: (+o.y || 0) + hh / 2 });
      });
    });
    var N = nodes.length;
    if (!N) return {};
    var seen = {};
    nodes.forEach(function (n, i) { // 같은 자리에 겹친 카드는 나선으로 살짝 벌린다
      var k = Math.round(n.x / 20) + "," + Math.round(n.y / 20);
      if (seen[k]) { var a = i * 2.399, r = 60 + i * 4; n.x += Math.cos(a) * r; n.y += Math.sin(a) * r; }
      seen[k] = 1;
    });
    var edges = [];
    state.links.forEach(function (l) {
      var a = idx[l.source_card_id], b = idx[l.target_card_id];
      if (a !== undefined && b !== undefined && a !== b) edges.push([a, b]);
    });
    var K = CARD_W * 0.55 + sp * 1.4; // 이어진 카드 사이의 알맞은 거리
    var T = K * 1.5, ITER = N > 120 ? 160 : 300;
    var fx = new Float64Array(N), fy = new Float64Array(N);
    for (var it = 0; it < ITER; it++) {
      fx.fill(0); fy.fill(0);
      var gc = gs.map(function () { return { x: 0, y: 0, n: 0 }; });
      nodes.forEach(function (n) { gc[n.g].x += n.x; gc[n.g].y += n.y; gc[n.g].n++; });
      gc.forEach(function (c) { if (c.n) { c.x /= c.n; c.y /= c.n; } });
      for (var i = 0; i < N; i++) {
        var a = nodes[i];
        for (var j = i + 1; j < N; j++) {
          var b = nodes[j], dx = b.x - a.x, dy = b.y - a.y, d = Math.sqrt(dx * dx + dy * dy) || 0.01;
          var rep = (K * K) / d * (a.g === b.g ? 0.3 : 1.0); // 같은 묶음끼리는 약하게 민다
          fx[i] -= dx / d * rep; fy[i] -= dy / d * rep; fx[j] += dx / d * rep; fy[j] += dy / d * rep;
        }
      }
      edges.forEach(function (e) {
        var a = nodes[e[0]], b = nodes[e[1]], dx = b.x - a.x, dy = b.y - a.y, d = Math.sqrt(dx * dx + dy * dy) || 0.01;
        var att = (d * d) / K * 0.6;
        fx[e[0]] += dx / d * att; fy[e[0]] += dy / d * att; fx[e[1]] -= dx / d * att; fy[e[1]] -= dy / d * att;
      });
      var all = { x: 0, y: 0 };
      nodes.forEach(function (n) { all.x += n.x / N; all.y += n.y / N; });
      nodes.forEach(function (n, i) { // 같은 묶음의 한가운데로 당기고, 판 전체의 한가운데로도 조금 당긴다(묶음끼리 너무 멀어지지 않게)
        var c = gc[n.g], dx = c.x - n.x, dy = c.y - n.y, d = Math.sqrt(dx * dx + dy * dy);
        if (d > 1) { var att = (d * d) / K * 0.9; fx[i] += dx / d * att; fy[i] += dy / d * att; }
        dx = all.x - n.x; dy = all.y - n.y; d = Math.sqrt(dx * dx + dy * dy);
        if (d > 1) { var grav = (d * d) / K * 0.2; fx[i] += dx / d * grav; fy[i] += dy / d * grav; }
      });
      for (i = 0; i < N; i++) {
        var f = Math.sqrt(fx[i] * fx[i] + fy[i] * fy[i]);
        if (f > 0) { var m = Math.min(f, T); nodes[i].x += fx[i] / f * m; nodes[i].y += fy[i] / f * m; }
      }
      T = Math.max(2, T * 0.975);
      if (it % 3 === 0) separate(nodes, sp, 1);
    }
    separate(nodes, sp, 400);
    separateGroups(nodes, gs.length, sp);
    separate(nodes, sp, 400); // 묶음째 옮긴 뒤 남은 겹침을 한 번 더 푼다
    var x0 = Infinity, y0 = Infinity;
    nodes.forEach(function (n) { x0 = Math.min(x0, n.x - n.w / 2); y0 = Math.min(y0, n.y - n.h / 2); });
    var pos = {};
    nodes.forEach(function (n) { pos[n.id] = { x: Math.round(n.x - n.w / 2 - x0 + PAD), y: Math.round(n.y - n.h / 2 - y0 + LABEL + PAD) }; });
    return pos;
  }
  // separate 는 겹친 카드를 덜 겹친 쪽으로 반씩 떼어 놓는다(사이에 sp 만큼 띄운다).
  function separate(nodes, sp, passes) {
    var gap = Math.max(16, sp * 0.6);
    for (var p = 0; p < passes; p++) {
      var moved = false;
      for (var i = 0; i < nodes.length; i++) {
        for (var j = i + 1; j < nodes.length; j++) {
          var a = nodes[i], b = nodes[j], dx = b.x - a.x, dy = b.y - a.y;
          var ox = (a.w + b.w) / 2 + gap - Math.abs(dx), oy = (a.h + b.h) / 2 + gap - Math.abs(dy);
          if (ox <= 0 || oy <= 0) continue;
          moved = true;
          if (ox < oy) { var sx = (dx >= 0 ? 1 : -1) * ox / 2; a.x -= sx; b.x += sx; }
          else { var sy = (dy >= 0 ? 1 : -1) * oy / 2; a.y -= sy; b.y += sy; }
        }
      }
      if (!moved) return;
    }
  }
  // separateGroups 는 묶음 테두리끼리 겹치지 않게 묶음째 떼어 놓는다.
  function separateGroups(nodes, G, sp) {
    var gap = Math.max(24, sp);
    for (var p = 0; p < 120; p++) {
      var box = [];
      for (var g = 0; g < G; g++) box.push(null);
      nodes.forEach(function (n) {
        var b = box[n.g] || (box[n.g] = { x0: Infinity, y0: Infinity, x1: -Infinity, y1: -Infinity });
        b.x0 = Math.min(b.x0, n.x - n.w / 2 - PAD); b.y0 = Math.min(b.y0, n.y - n.h / 2 - LABEL - PAD);
        b.x1 = Math.max(b.x1, n.x + n.w / 2 + PAD); b.y1 = Math.max(b.y1, n.y + n.h / 2 + PAD);
      });
      var shift = box.map(function () { return { x: 0, y: 0 }; }), moved = false;
      for (var i = 0; i < G; i++) {
        for (var j = i + 1; j < G; j++) {
          var A = box[i], B = box[j];
          if (!A || !B) continue;
          var ox = Math.min(A.x1, B.x1) - Math.max(A.x0, B.x0) + gap, oy = Math.min(A.y1, B.y1) - Math.max(A.y0, B.y0) + gap;
          if (ox <= 0 || oy <= 0) continue;
          moved = true;
          var dx = (B.x0 + B.x1) - (A.x0 + A.x1), dy = (B.y0 + B.y1) - (A.y0 + A.y1);
          if (ox < oy) { var sx = (dx >= 0 ? 1 : -1) * ox / 2; shift[i].x -= sx; shift[j].x += sx; }
          else { var sy = (dy >= 0 ? 1 : -1) * oy / 2; shift[i].y -= sy; shift[j].y += sy; }
        }
      }
      if (!moved) return;
      nodes.forEach(function (n) { n.x += shift[n.g].x; n.y += shift[n.g].y; });
    }
  }

  // computeLayout 은 미리보기를 시작할 때 원래 자리로 정한 묶음(gs)으로 놓는다. 그래야 같은 설정이면 늘 같은 모습이 나온다.
  function computeLayout(mode, orig, gs) {
    var sp = spacing();
    var pos = $("arrStyle").value === "grid" ? gridLayout(gs, sp) : naturalLayout(gs, sp, orig);
    return { groups: gs, pos: pos };
  }

  function drawFrames() {
    if (state.dragging === "group") return; // 끄는 중인 묶음 이름을 지우지 않게, 끝난 뒤 다시 그린다
    Array.prototype.slice.call(world.querySelectorAll(".group")).forEach(function (el) { el.remove(); });
    var gs = null;
    if (state.preview) gs = state.preview.groups; // 미리보기 중에는 놓을 때 쓴 묶음 그대로 그린다
    else if (state.frames && state.frameMode) gs = groups(state.frameMode);
    if (!gs || !state.cards.length) return;
    gs.forEach(function (g) {
      var x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity, n = 0;
      g.ids.forEach(function (id) {
        var c = state.byId[id];
        if (!c) return;
        n++;
        x0 = Math.min(x0, +c.x || 0); y0 = Math.min(y0, +c.y || 0);
        x1 = Math.max(x1, (+c.x || 0) + CARD_W); y1 = Math.max(y1, (+c.y || 0) + heightOf(id));
      });
      if (!n) return;
      var label = h("span", { text: g.name + " · " + n + "장", title: "끌면 이 묶음의 카드가 함께 움직입니다" });
      var el = h("div", { class: "group" }, label);
      groupDrag(label, el, g);
      el.style.left = (x0 - PAD) + "px"; el.style.top = (y0 - LABEL - PAD + 4) + "px";
      el.style.width = (x1 - x0 + 2 * PAD) + "px"; el.style.height = (y1 - y0 + LABEL + 2 * PAD - 4) + "px";
      world.insertBefore(el, world.firstChild);
    });
  }

  // groupDrag 는 묶음 이름을 끌어 그 묶음의 카드를 함께 옮긴다. 미리보기 중이면 미리보기 안에서만 옮긴다.
  function groupDrag(label, frame, g) {
    label.addEventListener("pointerdown", function (e) {
      if (e.button !== 0) return;
      e.stopPropagation();
      var ids = g.ids.filter(function (id) { return state.byId[id]; });
      var start = ids.map(function (id) { var c = state.byId[id]; return [+c.x || 0, +c.y || 0]; });
      var fx = parseFloat(frame.style.left), fy = parseFloat(frame.style.top);
      var sx = e.clientX, sy = e.clientY, moved = false;
      e.preventDefault();
      state.busy = true; state.dragging = "group";
      function mv(ev) {
        var dx = (ev.clientX - sx) / state.view.z, dy = (ev.clientY - sy) / state.view.z;
        if (!moved && Math.abs(dx) + Math.abs(dy) < 4) return;
        moved = true;
        ids.forEach(function (id, i) {
          var c = state.byId[id];
          c.x = Math.round(start[i][0] + dx); c.y = Math.round(start[i][1] + dy);
          var el = world.querySelector('[data-id="' + id + '"]');
          if (el) place(el, c);
        });
        frame.style.left = (fx + dx) + "px"; frame.style.top = (fy + dy) + "px";
        drawLinks();
      }
      function end() {
        window.removeEventListener("pointermove", mv); window.removeEventListener("pointerup", end);
        window.removeEventListener("pointercancel", end); window.removeEventListener("blur", end);
        state.busy = false; state.dragging = null;
        drawFrames();
        if (!moved) return;
        if (state.preview) { state.preview.moved = true; status("묶음을 옮겼습니다. 이대로 저장하면 함께 저장됩니다."); return; }
        var places = ids.map(function (id) { var c = state.byId[id]; return { card: id, x: c.x, y: c.y }; });
        act({ op: "arrange", places: places }, "묶음 「" + g.name + "」의 카드 " + places.length + "장을 함께 옮겼습니다.").catch(function () {});
      }
      window.addEventListener("pointermove", mv); window.addEventListener("pointerup", end);
      window.addEventListener("pointercancel", end); window.addEventListener("blur", end);
    });
  }

  function waitTitles(ms) {
    return new Promise(function (resolve) {
      var t0 = 0;
      (function tick() {
        if ((!titleQueue.length && !titleRunning) || t0 >= ms) return resolve();
        t0 += 150; setTimeout(tick, 150);
      })();
    });
  }

  var MODE_NAME = { link: "연결 기준으로", company: "회사별로", kind: "종류별로" };
  function lockArrange(on) { $("btnArrange").disabled = on; $("arrangeBy").disabled = on; }

  function startArrange() {
    if (state.preview || state.arranging || !state.cards.length) return;
    if (state.editing && !confirm("고치던 글이 저장되지 않았습니다. 그대로 정리할까요?")) return;
    state.editing = false;
    select(null); // 펼친 카드의 높이로 재지 않게 접고 시작한다
    var mode = $("arrangeBy").value;
    state.arranging = true;
    lockArrange(true);
    status("카드 제목을 다 불러온 뒤 정리합니다…");
    // 제목이 들어오면 카드 높이가 바뀌므로, 어느 기준이든 제목을 기다린 뒤 높이를 잰다
    waitTitles(10000).then(function () {
      state.arranging = false;
      if (state.preview || state.gone) { lockArrange(!!state.preview); return; }
      var orig = {};
      state.cards.forEach(function (c) { orig[c.card_id] = { x: c.x, y: c.y }; });
      state.preview = { mode: mode, orig: orig, base: groups(mode), groups: [], stamp: state.stamp };
      relayout();
      $("arrangeText").textContent = MODE_NAME[mode] + " 정리한 모습을 미리 보고 있습니다. 모양과 간격을 바꾸면 바로 다시 놓고, 묶음 이름을 끌어 옮길 수도 있습니다. 아직 저장하지 않았습니다.";
      $("arrangeBar").hidden = false;
      $("btnArrSave").disabled = false;
      status("마음에 들면 이대로 저장을, 아니면 되돌리기를 눌러 주세요. 미리 보는 동안에는 카드를 고칠 수 없습니다.");
    });
  }
  // relayout 은 미리보기 중에 원래 자리에서 다시 놓는다(모양이나 간격을 바꿨을 때).
  function relayout() {
    var pv = state.preview;
    if (!pv) return;
    if (pv.moved && !confirm("미리보기에서 옮긴 묶음 자리는 사라지고 새로 놓습니다. 계속할까요?")) return;
    if (state.editing && !confirm("고치던 글이 저장되지 않았습니다. 그대로 다시 놓을까요?")) return;
    state.editing = false;
    select(null); // 펼친 카드의 높이로 재지 않게 접는다
    pv.moved = false;
    var r = computeLayout(pv.mode, pv.orig, pv.base);
    state.cards.forEach(function (c) { if (r.pos[c.card_id]) { c.x = r.pos[c.card_id].x; c.y = r.pos[c.card_id].y; } });
    pv.groups = r.groups;
    draw();
    fit();
  }
  function endPreview() {
    state.preview = null;
    $("arrangeBar").hidden = true;
    lockArrange(false);
  }
  function undoArrange(msg) {
    if (!state.preview) return;
    var orig = state.preview.orig;
    state.cards.forEach(function (c) { if (orig[c.card_id]) { c.x = orig[c.card_id].x; c.y = orig[c.card_id].y; } });
    endPreview();
    draw(); fit();
    status(msg || "정리하기 전 자리로 되돌렸습니다.");
  }
  var CHUNK = 250; // 서버가 한 번에 받는 수(300)보다 적게 나눠 보낸다
  function saveArrange() {
    if (!state.preview) return;
    var pv = state.preview, places = [];
    state.cards.forEach(function (c) {
      var o = pv.orig[c.card_id];
      if (o && (o.x !== c.x || o.y !== c.y)) places.push({ card: c.card_id, x: Math.round(c.x), y: Math.round(c.y) });
    });
    if (!places.length) { endPreview(); drawFrames(); status("이미 정리된 자리라 바꿀 것이 없습니다."); return; }
    $("btnArrSave").disabled = true;
    // 미리 보는 사이에 다른 곳(대화 화면의 에이전트 등)에서 페이지를 고쳤으면 덮어쓰지 않는다
    api("GET", "/api/stamp").then(function (j) {
      if (j.stamp && j.stamp !== pv.stamp) {
        endPreview();
        notice("미리 보는 사이에 다른 곳에서 페이지를 고쳐 저장하지 않았습니다. 바뀐 페이지를 다시 읽었으니 한 번 더 정리해 주세요.", true);
        return load(false);
      }
      var chunks = [];
      for (var i = 0; i < places.length; i += CHUNK) chunks.push(places.slice(i, i + CHUNK));
      state.acting++; state.inflight++;
      status("자리를 저장하는 중입니다…");
      var chain = Promise.resolve();
      chunks.forEach(function (ch) { chain = chain.then(function () { return api("POST", "/api/do", { op: "arrange", places: ch }); }); });
      return chain.finally(function () { state.inflight--; }).then(function () {
        endPreview();
        state.frameMode = pv.mode;
        setFrames(true);
        return load(false).then(function () {
          status("카드 " + places.length + "장의 자리를 저장했습니다. 에이전트는 페이지 바뀐 것을 읽을 때 새 자리를 봅니다.");
        });
      }, function (e) {
        endPreview();
        notice(e.message + " 저장하지 못한 자리가 있을 수 있어 페이지를 다시 읽었습니다.", true);
        return load(false);
      });
    }).catch(function (e) { notice(e.message, true); $("btnArrSave").disabled = false; });
  }
  function setFrames(on) {
    if (on && !state.frameMode) state.frameMode = $("arrangeBy").value; // 아직 정리하지 않았으면 지금 고른 기준으로 묶어 보인다
    state.frames = on;
    $("btnFrames").setAttribute("aria-pressed", on ? "true" : "false");
    sessionStorage.setItem(GROUP_KEY, on ? state.frameMode : "");
    drawFrames();
  }

  // ---- 위쪽 단추 ----
  (function () {
    var saved = sessionStorage.getItem(GROUP_KEY);
    if (saved && MODE_NAME[saved]) { $("arrangeBy").value = saved; state.frameMode = saved; state.frames = true; $("btnFrames").setAttribute("aria-pressed", "true"); }
  })();
  $("btnArrange").addEventListener("click", startArrange);
  (function () { var u = sessionStorage.getItem(UNIT_KEY); if (u && Array.prototype.some.call($("unit").options, function (o) { return o.value === u; })) $("unit").value = u; })();
  $("unit").addEventListener("change", restyle);
  $("arrStyle").addEventListener("change", relayout);
  $("arrGap").addEventListener("change", relayout);
  $("btnArrSave").addEventListener("click", saveArrange);
  $("btnArrUndo").addEventListener("click", function () { undoArrange(); });
  $("btnFrames").addEventListener("click", function () {
    if (!state.frames) state.frameMode = state.frameMode || $("arrangeBy").value;
    setFrames(!state.frames);
  });
  $("btnMemo").addEventListener("click", function () { select({ type: "new" }); });
  $("btnFit").addEventListener("click", fit);
  $("btnIn").addEventListener("click", function () { zoom(1.2); });
  $("btnOut").addEventListener("click", function () { zoom(1 / 1.2); });
  $("btnReload").addEventListener("click", function () {
    state.content = {}; state.titles = {}; state.snips = {}; state.raw = {}; state.snipKey = {};
    load(false).then(function () { notice("페이지를 다시 읽었습니다."); }).catch(function (e) { notice(e.message, true); });
  });
  document.addEventListener("keydown", function (e) {
    if (e.target.tagName === "TEXTAREA") return;
    if (e.key === "Escape") { state.linkFrom = null; select(null); }
  });
  window.addEventListener("beforeunload", function (e) { if (state.editing) { e.preventDefault(); e.returnValue = ""; } });

  // ---- 다른 곳(대화 화면, /view)에서 고친 것을 따라 읽는다 ----
  function poll() {
    if (document.hidden || state.busy || state.gone || state.inflight || state.preview || state.editing) return; // 쓰던 글이 있으면 다 쓴 뒤에 다시 읽는다
    var acted = state.acting;
    api("GET", "/api/stamp").then(function (j) {
      if (acted !== state.acting) return; // 확인하는 사이에 이 화면이 고쳤다. 그 결과는 이미 다시 읽었다
      if (j.stamp && j.stamp !== state.stamp && !state.busy) {
        state.stamp = j.stamp;
        load(false).then(function () { notice("다른 곳에서 페이지를 고쳐 다시 읽었습니다."); });
      }
    }).catch(function () {});
  }

  if (!key) {
    $("name").textContent = "이 화면을 열 수 없습니다";
    $("empty").textContent = "stella 에서 페이지 화면을 다시 열어 주세요(대화 화면의 /view 에서 o, 또는 stella page open).";
    $("empty").hidden = false;
    return;
  }
  load(true).catch(function (e) {
    $("name").textContent = "페이지를 읽지 못했습니다";
    notice(e.message, true);
  });
  pollTimer = setInterval(poll, 2000);
})();
