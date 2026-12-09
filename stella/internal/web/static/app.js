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
  var CARD_W = 240;
  var GONE = "stella 가 꺼져 이 화면을 더 쓸 수 없습니다. stella 에서 페이지 화면을 다시 열어 주세요.";

  var $ = function (id) { return document.getElementById(id); };
  var board = $("board"), world = $("world"), svg = $("links"), panel = $("panel");

  var state = {
    page: null, stamp: "", cards: [], links: [], byId: {},
    sel: null,          // {type:"card"|"link"|"new", id}
    linkFrom: null,     // 잇기 중인 카드 번호
    view: { x: 40, y: 40, z: 1 },
    content: {},        // 카드 번호 → 읽은 내용
    titles: {},         // 카드 번호 → 제목(표와 문서)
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
      if (!state.editing) showPanel();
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
      case "dash": return "지표 " + str(c.panel);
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
      if ((c.kind === "table" || c.kind === "doc") && !state.titles[c.card_id] && titleQueue.indexOf(c.card_id) < 0) titleQueue.push(c.card_id);
    });
    pump();
  }
  function pump() {
    while (titleRunning < 3 && titleQueue.length) {
      var id = titleQueue.shift();
      titleRunning++;
      content(id).then(function (id) {
        return function (j) {
          var t = j.table ? tableTitle(j.table) : j.doc ? docTitle(j.doc) : "";
          if (t) { state.titles[id] = t; var el = document.querySelector('[data-id="' + id + '"] .t'); if (el) el.textContent = t; }
        };
      }(id)).catch(function () {}).then(function () { titleRunning--; pump(); drawLinks(); });
    }
  }
  function content(id) {
    var c = state.byId[id];
    var k = c ? [c.kind, c.table_id, c.doc_id, c.path, c.from, c.to].join("|") : id;
    var have = state.content[id];
    if (have && have.k === k) return have.p;
    var p = api("GET", "/api/card?id=" + encodeURIComponent(id));
    state.content[id] = { k: k, p: p };
    p.catch(function () { if (state.content[id] && state.content[id].p === p) delete state.content[id]; });
    return p;
  }

  // ---- 판 그리기 ----
  function draw() {
    Array.prototype.slice.call(world.querySelectorAll(".card")).forEach(function (el) { el.remove(); });
    state.cards.forEach(function (c) {
      var k = KIND[c.kind] || [c.kind, "other"];
      var el = h("div", { class: "card", "data-id": c.card_id, role: "button", tabindex: "-1" },
        h("span", { class: "k " + k[1], text: k[0] }),
        h("div", { class: "t", text: title(c) }),
        c.kind !== "memo" && c.memo ? h("div", { class: "m", text: c.memo }) : null);
      place(el, c);
      if (state.sel && state.sel.type === "card" && state.sel.id === c.card_id) el.classList.add("sel");
      if (state.linkFrom === c.card_id) el.classList.add("linking");
      dragCard(el, c);
      world.appendChild(el);
    });
    drawLinks();
    apply();
  }
  function place(el, c) { el.style.left = (+c.x || 0) + "px"; el.style.top = (+c.y || 0) + "px"; }
  function center(c) {
    var el = world.querySelector('[data-id="' + c.card_id + '"]');
    var hgt = el ? el.offsetHeight : 60;
    return [(+c.x || 0) + CARD_W / 2, (+c.y || 0) + hgt / 2];
  }
  function drawLinks() {
    while (svg.firstChild) svg.removeChild(svg.firstChild);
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
  function apply() { world.style.transform = "translate(" + state.view.x + "px," + state.view.y + "px) scale(" + state.view.z + ")"; }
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
    var z = Math.max(0.35, Math.min(1.2, Math.min(W / (x1 - x0), H / (y1 - y0))));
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

  board.addEventListener("wheel", function (e) {
    e.preventDefault();
    var r = board.getBoundingClientRect();
    if (e.ctrlKey || e.metaKey) zoom(Math.exp(-e.deltaY * 0.0025), e.clientX - r.left, e.clientY - r.top);
    else { state.view.x -= e.deltaX; state.view.y -= e.deltaY; apply(); }
  }, { passive: false });

  // 빈 곳을 끌면 판이 움직이고, 누르면 고른 것을 푼다.
  board.addEventListener("pointerdown", function (e) {
    if (e.target.closest(".card") || e.target.classList.contains("hit")) return;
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
      var sx = e.clientX, sy = e.clientY, ox = +c.x || 0, oy = +c.y || 0, moved = false;
      el.setPointerCapture(e.pointerId);
      state.busy = true;
      function mv(ev) {
        var dx = (ev.clientX - sx) / state.view.z, dy = (ev.clientY - sy) / state.view.z;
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
        select({ type: "card", id: c.card_id });
      }
      el.addEventListener("pointermove", mv); el.addEventListener("pointerup", up);
      el.addEventListener("pointercancel", cancel); el.addEventListener("lostpointercapture", cancel);
    });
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

  function showPanel() {
    panel.textContent = "";
    var sel = state.sel;
    if (!sel) {
      panel.appendChild(h("div", null,
        h("h2", { text: "카드를 눌러 내용을 봅니다" }),
        h("p", { class: "hint", text: "표 카드는 고른 행을 칠해 보이고, 사내 자료 카드는 정한 줄을 줄 번호와 함께 보입니다. 여기서 고친 것은 이 컴퓨터의 페이지 파일에만 저장되고, 대화 화면의 에이전트가 페이지 바뀐 것을 읽을 때 함께 봅니다." }),
        h("p", { class: "hint", text: "선을 누르면 선 메모를 쓰거나 연결을 끊을 수 있습니다." })));
      return;
    }
    if (sel.type === "new") return newMemoPanel();
    if (sel.type === "link") return linkPanel(sel.id);
    var c = state.byId[sel.id];
    if (!c) return;
    var k = KIND[c.kind] || [c.kind, "other"];
    panel.appendChild(h("span", { class: "card-k k " + k[1], text: k[0] }));
    panel.appendChild(h("h2", { text: title(c) }));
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
  }

  function editor(box, value, label, save, allowEmpty) {
    var ta = h("textarea", { "aria-label": label });
    ta.value = str(value);
    var btn = h("button", { type: "button", class: "primary", text: "저장" });
    var cancel = h("button", { type: "button", text: "되돌리기" });
    var row = h("div", { class: "row" }, btn, cancel);
    row.hidden = true;
    ta.addEventListener("input", function () { state.editing = ta.value !== str(value); row.hidden = !state.editing; });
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
    panel.appendChild(h("h2", { text: "연결" }));
    panel.appendChild(h("ul", null,
      a ? h("li", null, h("a", { text: title(a), onclick: function () { select({ type: "card", id: a.card_id }); } })) : null,
      b ? h("li", null, h("a", { text: title(b), onclick: function () { select({ type: "card", id: b.card_id }); } })) : null));
    panel.appendChild(h("h3", { text: "선 메모" }));
    var box = h("div");
    panel.appendChild(box);
    var touchesSummary = (a && a.kind === "summary") || (b && b.kind === "summary");
    editor(box, l.memo, "선 메모", function (t) { return act({ op: "text", target: l.link_id, text: t }, t ? "선 메모를 저장했습니다." : "선 메모를 지웠습니다."); }, true);
    if (touchesSummary) panel.appendChild(h("p", { class: "hint", text: "웹 AI 정리 카드에 닿은 선입니다." }));
    panel.appendChild(h("div", { class: "row" }, h("button", { type: "button", class: "danger", text: "연결 끊기", onclick: function () {
      if (!confirm("이 연결을 끊을까요?")) return;
      act({ op: "unlink", link: l.link_id }, "연결을 끊었습니다.").then(function () { select(null); }).catch(function () {});
    } })));
  }

  function newMemoPanel() {
    panel.appendChild(h("h2", { text: "새 메모" }));
    var ta = h("textarea", { "aria-label": "새 메모 글", placeholder: "생각, 확인할 것, 결론을 적습니다" });
    panel.appendChild(ta);
    panel.appendChild(h("div", { class: "row" },
      h("button", { type: "button", class: "primary", text: "판에 올리기", onclick: function () {
        if (!ta.value.trim()) { notice("메모에 쓸 글을 넣어 주세요.", true); return; }
        var p = toWorld(board.clientWidth / 2 - CARD_W / 2 * state.view.z, board.clientHeight / 2 - 40);
        act({ op: "memo", text: ta.value, x: Math.round(p[0]), y: Math.round(p[1]) }, "메모를 올렸습니다.").then(function (j) {
          state.editing = false;
          select(j.card ? { type: "card", id: j.card } : null);
        }).catch(function () {});
      } }),
      h("button", { type: "button", text: "그만두기", onclick: function () { state.editing = false; select(null); } })));
    ta.addEventListener("input", function () { state.editing = !!ta.value.trim(); });
    ta.focus();
  }

  // ---- 카드 내용 ----
  function renderContent(body, c, j) {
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

  function renderTable(body, c, t) {
    var names = t.cols || [];
    var cols = (c.cols && c.cols.length ? c.cols : names.map(function (_, i) { return i; })).map(Number);
    var pick = {};
    (c.rows || []).forEach(function (r) { pick[Number(r)] = true; });
    var only = Object.keys(pick).length > 0; // 고른 행이 없으면 표 전체를 보입니다
    var meta = [t.basis, t.unit ? "단위 " + t.unit : ""].filter(Boolean).join(" · ");
    if (meta) body.appendChild(h("p", { class: "hint", text: meta }));
    var wrap = h("div");
    var toggle = h("button", { type: "button", text: "표 전체 보기" });
    function render() {
      wrap.textContent = "";
      var head = h("tr", null, h("th", { text: "계정" }), cols.map(function (i) { return h("th", { text: str(names[i]) }); }));
      var rows = (t.rows || []).map(function (r, i) {
        var no = r.r === undefined || r.r === null ? i : Number(r.r);
        if (only && !pick[no]) return null;
        var vals = r.values || [];
        return h("tr", { class: pick[no] && !only ? "pick" : null }, h("td", { text: str(r.label) }), cols.map(function (ci) { return h("td", { text: fmt(vals[ci]) }); }));
      });
      wrap.appendChild(h("table", { class: "t" }, h("thead", null, head), h("tbody", null, rows)));
      if (!only) wrap.appendChild(h("p", { class: "hint", text: "칠한 줄이 이 카드에 고른 행입니다." }));
      if (t.truncated) wrap.appendChild(h("p", { class: "hint", text: "표가 길어 앞부분만 읽었습니다." }));
      toggle.textContent = only ? "표 전체 보기" : "고른 행만 보기";
    }
    toggle.addEventListener("click", function () { only = !only; render(); });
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

  // ---- 위쪽 단추 ----
  $("btnMemo").addEventListener("click", function () { select({ type: "new" }); });
  $("btnFit").addEventListener("click", fit);
  $("btnIn").addEventListener("click", function () { zoom(1.2); });
  $("btnOut").addEventListener("click", function () { zoom(1 / 1.2); });
  $("btnReload").addEventListener("click", function () {
    state.content = {}; state.titles = {};
    load(false).then(function () { notice("페이지를 다시 읽었습니다."); }).catch(function (e) { notice(e.message, true); });
  });
  document.addEventListener("keydown", function (e) {
    if (e.target.tagName === "TEXTAREA") return;
    if (e.key === "Escape") { state.linkFrom = null; select(null); }
  });
  window.addEventListener("beforeunload", function (e) { if (state.editing) { e.preventDefault(); e.returnValue = ""; } });

  // ---- 다른 곳(대화 화면, /view)에서 고친 것을 따라 읽는다 ----
  function poll() {
    if (document.hidden || state.busy || state.gone || state.inflight) return;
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
    panel.appendChild(h("p", { text: "stella 에서 페이지 화면을 다시 열어 주세요(대화 화면의 /view 에서 o, 또는 stella page open)." }));
    return;
  }
  load(true).catch(function (e) {
    $("name").textContent = "페이지를 읽지 못했습니다";
    notice(e.message, true);
  });
  pollTimer = setInterval(poll, 2000);
})();
