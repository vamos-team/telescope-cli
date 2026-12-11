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

  // 카드 종류 이름은 대화 화면과 /view 와 같은 낱말을 쓴다. 웹 AI 카드(AI 정리, 애널리스트 의견)는 보라 배지로 가른다.
  var KIND = {
    memo: ["메모", "memo"], table: ["공시 표", "table"], doc: ["문서", "doc"], file: ["사내 자료", "file"],
    compare: ["비교", "other"], chart: ["시각화", "other"], dash: ["지표", "other"], calc: ["계산", "calc"],
    summary: ["웹 AI 정리", "ai"], analyst_view: ["애널리스트 의견", "ai"], stamp: ["도장", "other"]
  };
  // isDocTable 은 원문 표 카드(공시 원문·IR 자료 안의 표, 번호에 # 이 있음)인지 봅니다. 내 컴퓨터 페이지에만 있습니다.
  function isDocTable(c) { return !!c && c.kind === "table" && str(c.table_id).indexOf("#") >= 0; }
  // kindOf 는 카드 종류의 이름과 색 이름입니다. 원문 표 카드는 공시 표와 같은 색에 이름만 "원문 표"입니다.
  function kindOf(c) { return isDocTable(c) ? ["원문 표", "table"] : KIND[c.kind] || [c.kind, "other"]; }

  // ---- 메모 색 ----
  // 사용자 메모마다 낮은 채도의 파스텔 색 하나를 정하고, 그 메모에 이어진 카드에 같은 색을 붙인다(장식일 뿐 뜻은 없다).
  // 저장하지 않고 메모 카드 번호로 정하므로 다시 읽어도, /view 에서도 같은 색이 나온다. 규칙은 /view(internal/view)와 같다.
  // memo-color:start
  var MEMO_COLORS = ["#e3a7a7", "#e6c39a", "#cfd2a0", "#a9cfae", "#9fcfcc", "#a7bfe0", "#c3aee0", "#dfaecb"];
  // memoHash 는 소문자로 바꾼 번호의 UTF-8 바이트로 FNV-1a 32비트 값을 낸다.
  function memoHash(id) {
    var b = unescape(encodeURIComponent(String(id).toLowerCase())), h = 2166136261;
    for (var i = 0; i < b.length; i++) { h ^= b.charCodeAt(i); h = Math.imul(h, 16777619) >>> 0; }
    return h >>> 0;
  }
  // memoIdOrder 는 메모 번호를 소문자로 바꿔 차례를 정한다(/view 와 같은 차례).
  function memoIdOrder(a, b) {
    var x = String(a).toLowerCase(), y = String(b).toLowerCase();
    return x < y ? -1 : x > y ? 1 : 0;
  }
  // memoSlots 는 메모 번호마다 팔레트 칸을 정한다. 메모가 8개 이하이면 번호 순서대로 보며 겹치지 않게 다음 칸으로 넘긴다.
  function memoSlots(ids) {
    var sorted = ids.slice().sort(memoIdOrder), used = {}, out = {};
    var n = MEMO_COLORS.length;
    sorted.forEach(function (id) {
      var k = memoHash(id) % n;
      if (sorted.length <= n) while (used[k]) k = (k + 1) % n;
      used[k] = true;
      out[id] = k;
    });
    return out;
  }
  // memoOwners 는 카드마다 색을 줄 메모를 정한다. 메모에서 선(방향 무시)을 따라 넓이 우선으로 닿는 카드이고,
  // 다른 메모와 웹 AI 카드에서는 더 따라가지 않는다. 여러 메모에 닿으면 가장 가까운 메모, 같으면 번호가 앞선 메모를 쓴다.
  // 메모 카드는 자기 자신이 주인이다. cards 는 [{card_id, kind}], links 는 [{source_card_id, target_card_id}].
  function memoOwners(cards, links) {
    var kind = {}, adj = {}, owner = {}, dist = {};
    cards.forEach(function (c) { kind[c.card_id] = c.kind; adj[c.card_id] = []; });
    links.forEach(function (l) {
      var a = l.source_card_id, b = l.target_card_id;
      if (!adj[a] || !adj[b] || a === b) return;
      adj[a].push(b); adj[b].push(a);
    });
    var memos = cards.filter(function (c) { return c.kind === "memo"; }).map(function (c) { return c.card_id; })
      .sort(memoIdOrder);
    memos.forEach(function (m) { owner[m] = m; });
    memos.forEach(function (m) {
      var seen = {}, queue = [[m, 0]];
      seen[m] = true;
      while (queue.length) {
        var cur = queue.shift();
        adj[cur[0]].forEach(function (n) {
          if (seen[n]) return;
          seen[n] = true;
          var k = kind[n], d = cur[1] + 1;
          if (k === "memo") return; // 다른 메모는 자기 색을 가진다
          if (!(n in dist) || d < dist[n]) { dist[n] = d; owner[n] = m; } // 같은 거리면 번호가 앞선(먼저 본) 메모
          if (k !== "summary" && k !== "analyst_view") queue.push([n, d]);
        });
      }
    });
    return owner;
  }
  // memo-color:end
  var tint = { owner: {}, color: {} }; // 카드 번호 → 색을 준 메모, 메모 번호 → 색
  function computeTint() {
    var owner = memoOwners(state.cards, state.links);
    var slots = memoSlots(state.cards.filter(function (c) { return c.kind === "memo"; }).map(function (c) { return c.card_id; }));
    var color = {};
    Object.keys(slots).forEach(function (id) { color[id] = MEMO_COLORS[slots[id]]; });
    tint = { owner: owner, color: color };
  }
  function tintOf(id) { var m = tint.owner[id]; return m ? tint.color[m] : ""; }
  var CARD_W = 260, SUM_W = 200; // 자세한 카드와 요약 카드의 너비(app.css 의 .card 와 #world.lv-sum .card 와 같다)
  // cardW 는 지금 보이는 모양(자세히·요약)의 접힌 카드 너비다. 자리 잡기와 선 긋기는 이 너비로 잰다.
  function cardW() { return state.level === "sum" ? SUM_W : CARD_W; }
  // webAI 는 telescope 웹 화면의 AI 가 만든 카드(AI 정리, 애널리스트 의견)인지 본다. 글만 보이고 근거로 쓰지 않는다.
  function webAI(kind) { return kind === "summary" || kind === "analyst_view"; }
  var GONE = "stella 가 꺼져 이 화면을 더 쓸 수 없습니다. stella 에서 페이지 화면을 다시 열어 주세요.";

  var $ = function (id) { return document.getElementById(id); };
  var board = $("board"), world = $("world"), svg = $("links"), panel = null; // 펼친 카드나 작은 창의 내용 칸(그때그때 바뀝니다)

  var state = {
    page: null, stamp: "", cards: [], links: [], byId: {}, raw: {}, snipKey: {},
    sel: null,          // {type:"card"|"link"|"new", id}. 펼친 카드나 작은 창
    picked: [],         // 여러 장 고른 카드 번호(고른 차례대로). 펼치기와 따로 간다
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
    pen: null,          // 강조 펜: mark(형광펜) · bold(굵게) · erase(지우개). 펼친 카드에서 고른다
    acting: 0, inflight: 0,          // 이 화면이 보낸 조작 횟수(내가 고친 것을 다른 곳에서 고친 것으로 알리지 않게)
    fresh: {},          // 새로 생긴 카드·선 번호 → 생긴 때(잠깐 짚어 보인다)
    justOpened: false,  // 사용자가 방금 펼친 카드(다시 그릴 때는 움직이지 않게)
    level: "full",      // 접힌 카드의 지금 모양: full(자세히, 맛보기까지) · sum(요약, 제목과 핵심 몇 줄)
    levelPref: "auto",  // 사용자가 고른 카드 모양: auto · full · sum. 이 브라우저에만 기억하고 페이지에는 저장하지 않는다
    levelForced: false, // 자동일 때 정리해서 요약으로 둔 것(사용자가 85% 이상으로 키우면 풀린다)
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
  // act 는 페이지를 고치는 조작 하나를 보내고 다시 읽는다. 보내는 동안 머리줄에 "저장 중…"을, 끝나면 "저장됨"을 보인다.
  // 이 화면이 새로 이은 선과 올린 카드는 다시 그릴 때 잠깐 짚어 보인다.
  function act(body, done) {
    if (state.preview) { // 미리보기 위에 고친 것을 얹지 않는다
      notice("정리한 모습을 미리 보는 중입니다. 이대로 저장하거나 되돌린 뒤에 고쳐 주세요.", true);
      return Promise.reject(new Error("미리보기 중"));
    }
    state.acting++;
    state.inflight++;
    saving(true);
    var before = snapshot();
    return api("POST", "/api/do", body).finally(function () { state.inflight--; }).then(function (j) {
      if (j.stamp) state.stamp = j.stamp;
      return load(false, function () { markFresh(diffSince(before), false); }).then(function () {
        saving(false);
        if (done !== false) status(done || "저장했습니다."); // false 면 부른 쪽이 따로 알린다
        return j;
      });
    }).catch(function (e) { saving(false, true); notice(e.message, true); load(false); throw e; });
  }

  // saving 은 머리줄 끝의 작은 저장 상태 글을 바꾼다.
  var saveTimer = 0;
  function saving(on, failed) {
    var el = $("saveState");
    clearTimeout(saveTimer);
    el.classList.remove("fade", "err");
    if (on) { el.textContent = "저장 중…"; return; }
    if (state.inflight > 0) return; // 아직 보내는 중인 조작이 있다
    if (failed) { el.textContent = "저장하지 못했습니다"; el.classList.add("err"); return; }
    el.textContent = "저장됨";
    saveTimer = setTimeout(function () { el.classList.add("fade"); }, 3000);
  }

  // notice 는 바닥줄 위에 뜨는 알림을 보인다. 성공·안내는 4초 뒤 사라지고, 오류는 닫거나 다음 조작까지 남는다.
  // action 을 주면 알림 안에 단추 하나({label, fn})를 붙인다.
  var noticeTimer = 0, noticeHide = 0;
  // noticeLift 는 고른 카드 띠가 떠 있으면 알림을 그 위로 올린다(알림이 띠의 단추를 덮지 않게). 띠의 자리는 창 폭마다 달라 실제 자리를 잰다.
  function noticeLift() {
    var b = $("selBar"), lift = 0;
    if (b && !b.hidden) lift = Math.max(0, Math.round(window.innerHeight - b.getBoundingClientRect().top + 10));
    document.body.style.setProperty("--notice-lift", lift + "px");
  }
  function notice(text, isError, stay, action) {
    var n = $("notice");
    noticeLift();
    $("noticeText").textContent = text;
    var slot = $("noticeAct");
    slot.textContent = "";
    if (action) slot.appendChild(h("button", { type: "button", text: action.label, onclick: function () { action.fn(); hideNotice(); } }));
    n.classList.toggle("error", !!isError);
    n.setAttribute("role", isError ? "alert" : "status");
    n.setAttribute("aria-live", isError ? "assertive" : "polite");
    $("noticeClose").hidden = !isError && !stay && !action;
    clearTimeout(noticeTimer); clearTimeout(noticeHide);
    n.hidden = false;
    void n.offsetWidth; // 숨겨 있던 알림도 아래에서 떠오르게 한 번 그린 뒤 보인다
    n.classList.add("show");
    if (!stay && !isError) noticeTimer = setTimeout(hideNotice, action ? 6000 : 4000);
  }
  function hideNotice() {
    var n = $("notice");
    clearTimeout(noticeTimer);
    n.classList.remove("show");
    noticeHide = setTimeout(function () { n.hidden = true; }, 240);
  }
  // 오류 알림은 다음 조작(누르기, 글쇠)에서 닫는다. 알림 안을 누른 것은 빼고, 이 화면이 꺼진 알림은 남긴다.
  function dismissError(e) {
    var n = $("notice");
    if (n.hidden || !n.classList.contains("error") || state.gone || (e && e.target && n.contains(e.target))) return;
    hideNotice();
  }
  // status 는 판 왼쪽 아래에 짧은 안내 한 줄을 잠깐 보인다(이 화면이 꺼졌다는 안내는 남긴다).
  var statusTimer = 0;
  function status(text) {
    if (!text) return;
    var line = $("statusLine");
    $("statusText").textContent = text;
    line.classList.add("show");
    clearTimeout(statusTimer);
    if (!state.gone) statusTimer = setTimeout(function () { line.classList.remove("show"); }, 6000);
  }

  // ---- 새로 생긴 것 짚기 ----
  function markKey(m) { return (m.by || "user") + "|" + JSON.stringify(plainMark(m)); }
  // snapshot 은 지금 페이지의 카드·선·강조 열쇠를 적어 둔다. 다시 읽은 뒤 diffSince 로 늘어난 것을 센다.
  function snapshot() {
    var s = { cards: {}, links: {}, marks: {} };
    state.cards.forEach(function (c) {
      s.cards[c.card_id] = true;
      s.marks[c.card_id] = {};
      (c.marks || []).forEach(function (m) { s.marks[c.card_id][markKey(m)] = true; });
    });
    state.links.forEach(function (l) { s.links[l.link_id] = true; });
    return s;
  }
  function diffSince(s) {
    var d = { cards: [], links: [], marked: [] };
    if (!s) return d;
    state.cards.forEach(function (c) {
      if (!s.cards[c.card_id]) { d.cards.push(c.card_id); return; }
      var old = s.marks[c.card_id] || {};
      if ((c.marks || []).some(function (m) { return !old[markKey(m)]; })) d.marked.push(c.card_id);
    });
    state.links.forEach(function (l) { if (!s.links[l.link_id]) d.links.push(l.link_id); });
    return d;
  }
  var FRESH_MS = 1600;
  // markFresh 는 새 카드와 강조가 붙은 카드(cards 가 참일 때), 새 선을 잠깐 짚어 보인다.
  function markFresh(d, cards) {
    var now = Date.now(), ids = cards ? d.cards.concat(d.marked) : [];
    ids.forEach(function (id) { state.fresh[id] = now; });
    d.links.forEach(function (id) { state.fresh[id] = now; });
    if (!ids.length && !d.links.length) return;
    setTimeout(function () {
      Object.keys(state.fresh).forEach(function (id) { if (Date.now() - state.fresh[id] >= FRESH_MS) delete state.fresh[id]; });
      Array.prototype.forEach.call(world.querySelectorAll(".card.fresh"), function (el) { if (!state.fresh[el.getAttribute("data-id")]) el.classList.remove("fresh"); });
    }, FRESH_MS + 20);
  }
  // freshAge 는 새로 생긴 지 얼마나 됐는지(ms) 돌려준다. 짚어 보일 때가 지났으면 -1 이다.
  function freshAge(id) {
    var t = state.fresh[id];
    if (!t) return -1;
    var a = Date.now() - t;
    return a < FRESH_MS ? a : -1;
  }
  // changeText 는 다른 곳에서 바뀐 것을 한 문장으로 센다. 늘어난 것이 없으면 빈 글을 돌려준다.
  function changeText(d) {
    var parts = [];
    if (d.cards.length) parts.push(["카드 " + d.cards.length + "장을 올리", "카드 " + d.cards.length + "장을 올렸습니다"]);
    if (d.links.length) parts.push(["선 " + d.links.length + "개를 잇", "선 " + d.links.length + "개를 이었습니다"]);
    if (d.marked.length) parts.push([(d.cards.length ? "" : "카드 ") + d.marked.length + "장에 강조를 달", (d.cards.length ? "" : "카드 ") + d.marked.length + "장에 강조를 달았습니다"]);
    if (!parts.length) return "";
    return "다른 곳에서 " + parts.map(function (p, i) { return i === parts.length - 1 ? p[1] : p[0] + "고 "; }).join("") + ".";
  }

  // ---- 페이지 읽기 ----
  // load 는 페이지를 다시 읽어 그린다. beforeDraw 는 새 페이지를 받은 뒤 그리기 전에 부른다(새로 생긴 것을 짚을 때).
  function load(first, beforeDraw) {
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
      state.picked = state.picked.filter(function (id) { return state.byId[id]; }); // 지워진 카드는 고른 것에서 뺀다
      header();
      if (beforeDraw) beforeDraw();
      draw();
      pickBar();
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
    computeTint();
  }

  // ---- 카드 제목 ----
  function title(c) {
    switch (c.kind) {
      case "memo": case "summary": case "analyst_view": return firstLine(c.text) || "(빈 메모)";
      case "table": return state.titles[c.card_id] || ((isDocTable(c) ? "원문 표 " : "공시 표 ") + str(c.table_id));
      case "doc": return state.titles[c.card_id] || ("문서 " + str(c.doc_id));
      case "file": return str(c.path) + range(c);
      case "dash": return state.titles[c.card_id] || ("지표 " + str(c.panel));
      case "compare": case "chart": return "표 " + ((c.sources || []).length) + "장을 묶은 카드";
      case "calc": return str(c.title) || "계산";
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
    if (t.doc) return str(t.title).replace(/^원문 표 · /, "") || "원문 표"; // 종류 이름("원문 표")은 옆의 표시가 보이므로 제목만 씁니다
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
          if (t) { state.titles[id] = t; var el = document.querySelector('[data-id="' + id + '"] > .t'); if (el) { el.textContent = t; if (state.byId[id]) paint(el, state.byId[id]); } }
          var c = state.byId[id];
          state.raw[id] = j;
          if (c) {
            state.snips[id] = makeSnip(c, j);
            var card = world.querySelector('[data-id="' + id + '"]');
            var old = card && card.querySelector(".s");
            if (card && old) card.replaceChild(snipEl(c), old);
            refreshSum(id);
          }
        };
      }(id, p)).catch(function (id) {
        return function (e) {
          if (state.byId[id]) state.snipKey[id] = keyOf(state.byId[id]); // 실패해도 같은 내용이면 다시 받지 않는다(다시 읽기로 새로 받는다)
          state.snips[id] = [{ hint: "내용을 읽지 못했습니다: " + e.message, retry: true }];
          var card = world.querySelector('[data-id="' + id + '"]'), old = card && card.querySelector(".s");
          if (card && old && state.byId[id]) card.replaceChild(snipEl(state.byId[id]), old);
          refreshSum(id);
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
    var spec = c.kind === "calc" ? JSON.stringify(c.spec || null) : ""; // 계산 카드는 규격이 바뀌면 다시 계산한다
    return [c.kind, c.table_id, c.doc_id, c.path, c.from, c.to, c.panel, srcs, unit, spec].join("|");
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
      var k = kindOf(c);
      var memoLike = c.kind === "memo" || webAI(c.kind);
      var nm = (c.marks || []).length;
      var el = h("div", { class: "card", "data-id": c.card_id, role: "button", tabindex: "-1" },
        h("span", { class: "k " + k[1], text: k[0] }),
        c.kind === "analyst_view" ? h("span", { class: "aib", title: "telescope 웹 화면의 AI 가 만든 카드입니다. 모델 기반 참고 의견이고 근거로 쓰지 않습니다.", text: "웹 AI" }) : null,
        nm ? h("span", { class: "mkcount", title: markSummary(c), text: "강조 " + nm }) : null,
        h("div", { class: "t" + (memoLike ? " memo" : ""), text: memoLike ? (str(c.text).trim() || "(빈 메모)") : title(c) }),
        snipEl(c),
        sumEl(c),
        !memoLike && c.memo ? h("div", { class: "m", text: "메모: " + c.memo }) : null,
        c.kind === "memo" && c.created_by ? h("div", { class: "by", text: "만든 사람: " + c.created_by }) : null,
        h("span", { class: "handle", title: "끌어서 다른 카드에 놓으면 잇습니다", "aria-hidden": "true" }));
      place(el, c);
      paint(el, c);
      tintCard(el, c);
      var age = freshAge(c.card_id);
      if (age >= 0) { el.classList.add("fresh"); el.style.animationDelay = -age + "ms"; } // 다시 그려도 처음부터 다시 번쩍이지 않게
      if (state.sel && state.sel.type === "card" && state.sel.id === c.card_id) el.classList.add("sel");
      if (state.linkFrom === c.card_id) el.classList.add("linking");
      if (isPicked(c.card_id)) el.classList.add("picked");
      dragCard(el, c);
      world.appendChild(el);
    });
    var openEl = keep && state.sel && state.sel.type === "card" && world.querySelector('[data-id="' + state.sel.id + '"]');
    if (openEl) {
      openEl.classList.add("open");
      openEl.insertBefore(openHead(state.byId[state.sel.id]), openEl.firstChild);
      keep.classList.remove("animate");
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
    if (j.table && j.table.doc) {
      // 원문 표: 고른 행마다 이름과 칸 글을 원문 그대로 이어 보입니다.
      var dt = j.table, dpick = {};
      (c.rows || []).forEach(function (r) { dpick[Number(r)] = true; });
      var dany = Object.keys(dpick).length > 0;
      out.push({ hint: ["원문 표", dt.unit ? "단위 " + dt.unit : "", dt.origin === "vlm" ? "그림을 모델이 읽은 표" : "글자 그대로"].filter(Boolean).join(" · "), col: "", unit: dt.unit ? str(dt.unit) : "" });
      // 칸이 많아 맛보기에는 칸마다 "열 이름 값"으로 적고, 강조로 짚은 글이 든 칸을 앞에 둡니다.
      var words = (c.marks || []).filter(function (m) { return m.text; }).map(function (m) { return str(m.text); });
      (dt.rows || []).forEach(function (r) {
        var no = Number(r.r);
        if ((dany && !dpick[no]) || out.length >= 5) return;
        var pairs = (r.values || []).map(function (x, i) { return { t: (str((dt.cols || [])[i]) + " " + str(x)).trim(), v: str(x) }; }).filter(function (p) { return p.v.trim(); });
        var hit = pairs.filter(function (p) { return words.some(function (w) { return p.v.indexOf(w) >= 0; }); });
        out.push({ v: [str(r.label), (hit.length ? hit : pairs).map(function (p) { return p.t; }).join(" · ")], r: no });
      });
    } else if (j.table) {
      var t = j.table, names = t.cols || [];
      var col = (c.cols && c.cols.length ? Number(c.cols[0]) : 0);
      var pick = {};
      (c.rows || []).forEach(function (r) { pick[Number(r)] = true; });
      var any = Object.keys(pick).length > 0;
      var sc = scaler(t, [col], any ? pick : null);
      (t.rows || []).forEach(function (r, i) {
        var no = r.r === undefined || r.r === null ? i : Number(r.r);
        if ((any && !pick[no]) || out.length >= 4) return;
        out.push({ v: [str(r.label), sc.fmt((r.values || [])[col], r.label)], r: no });
      });
      var cap = [names[col] ? str(names[col]) : "", sc.label ? "단위 " + sc.label : "", sc.changed && sc.rawUsed() ? "주당 금액·주식 수·비율은 그대로" : ""].filter(Boolean).join(" · ");
      if (cap) out.unshift({ hint: cap, col: names[col] ? str(names[col]) : "", unit: sc.label ? str(sc.label).split(" ")[0] : "" });
    } else if (j.doc) {
      var d = j.doc, kinds = { dart: "공시 원문", ir: "IR 자료", prelim: "잠정실적", news: "뉴스" };
      out.push({ hint: [kinds[d.kind] || d.kind, d.date].filter(Boolean).join(" · ") });
      var fq = (c.quotes || [])[0];
      if (c.unit) out.push({ sum: "근거 · " + str(c.where || c.unit) + (fq ? " · “" + str(fq) + "”" : "") }); // 근거 대목을 담은 카드는 자동 요약 대신 그 대목을 보입니다
      else if (d.summary) out.push({ sum: (d.summaryNote ? "자동 요약 · " : "") + d.summary });
    } else if (j.chart) {
      out.push({ chart: j.chart });
    } else if (j.calc) {
      // 계산 카드: 줄마다 한 줄씩 "이름 · 기간: SKT 값 · KT 값". 세 줄까지 보이고 나머지는 "외 n줄"로 줄인다.
      var pv = j.calc.preview || [];
      pv.slice(0, 3).forEach(function (p) { out.push({ calc: calcSnipLine(p) }); });
      if (pv.length > 3) out.push({ hint: "외 " + (pv.length - 3) + "줄" });
      if ((j.calc.warnings || []).length) out.push({ hint: "주의할 점 " + j.calc.warnings.length + "개" });
    } else if (j.lines) {
      out.push({ lines: j.lines.slice(0, 4) });
      if (!j.lines.length && j.note) out.push({ hint: j.note });
    }
    return out;
  }
  // calcSnipLine 은 계산 카드 맛보기의 한 줄이다. 값마다 기간이 같으면 기간을 앞에 한 번만 적고,
  // 다르면(회사마다 마지막 기간이 다르거나 연평균 성장률처럼 구간인 값) 값마다 제 기간을 붙인다.
  function calcSnipLine(p) {
    var last = p.last || [], labs = {};
    last.forEach(function (x) { labs[str(x.label)] = true; });
    var keys = Object.keys(labs), common = keys.length === 1 ? keys[0] : "";
    var vals = last.map(function (x) {
      return (x.company ? str(x.company) + "\u00a0" : "") + str(x.v) + (!common && x.label ? "\u00a0(" + str(x.label) + ")" : "");
    }).join(" · ");
    return { name: str(p.name) || "계산", rest: last.length ? (common ? common + ": " : "") + vals : "값 없음" };
  }
  function snipEl(c) {
    var xs = state.snips[c.card_id];
    if (!xs) {
      if (c.kind === "table" || c.kind === "doc" || c.kind === "file" || CHARTY[c.kind]) {
        return h("div", { class: "s skel", role: "status", "aria-label": "불러오는 중입니다" }, h("i"), h("i"), h("i"));
      }
      return h("div", { class: "s" });
    }
    var el = h("div", { class: "s" }, xs.map(function (x) {
      if (x.v) return h("div", { class: "v", "data-r": x.r }, h("span", { text: x.v[0] }), h("span", { text: x.v[1] }));
      if (x.sum) return h("div", { class: "sum", text: x.sum });
      if (x.calc) return h("div", { class: "cl", title: x.calc.name + " · " + x.calc.rest }, h("b", { text: x.calc.name }), h("span", { text: " · " + x.calc.rest }));
      if (x.lines) return h("pre", null, x.lines.map(function (l) {
        return h("span", { class: "ln", "data-n": l.n }, String(l.n).padStart(3) + " " + str(l.text).replace(/\t/g, "  ") + "\n");
      }));
      if (x.chart) return chartEl(x.chart, true);
      if (x.retry) return h("div", { class: "hint" }, h("div", { text: x.hint }),
        h("button", { type: "button", class: "retry", text: "다시 받기", onclick: function (e) { e.stopPropagation(); retryCard(c.card_id); } }));
      return h("div", { class: "hint", text: x.hint });
    }));
    paint(el, c);
    return el;
  }
  // retryCard 는 읽지 못한 카드 하나만 내용을 다시 받는다.
  function retryCard(id) {
    delete state.content[id]; delete state.snipKey[id]; delete state.snips[id];
    var c = state.byId[id], card = world.querySelector('[data-id="' + id + '"]'), old = card && card.querySelector(":scope > .s");
    if (c && old) card.replaceChild(snipEl(c), old);
    refreshSum(id);
    fetchTitles();
  }

  // ---- 요약 카드 ----
  // 판을 작게 볼 때(또는 정리했을 때) 접힌 카드는 요약 모양으로 보인다: 종류, 제목(두 줄까지), 핵심 한두 줄.
  // 숫자는 맛보기(makeSnip)에서 고른 단위로 이미 바꾼 글을 그대로 쓴다. 누르면 지금처럼 자세히 펼친다.
  // sumLines 는 카드 c 와 읽은 것 x({title, snip, raw, company, srcSnips})로 요약 카드의 제목과 줄을 정한다.
  // 줄은 {t, v, r}: t 는 글, v 는 오른쪽에 굵게 붙일 값, r 은 표의 행 번호(강조를 칠할 때 쓴다)다.
  function sumLines(c, x) {
    x = x || {};
    var snip = x.snip || [], raw = x.raw || {}, out = { title: str(x.title), lines: [], badge: "" };
    function lines(t) { return str(t).split("\n").map(function (l) { return l.trim(); }).filter(Boolean); }
    function join(a) { return a.filter(Boolean).join(" · "); }
    var hint = snip.filter(function (e) { return e.hint && !e.retry; });
    var failed = snip.filter(function (e) { return e.retry; })[0];
    switch (c.kind) {
      case "memo": {
        var ls = lines(c.text);
        out.title = ls[0] || "(빈 메모)";
        ls.slice(1, 3).forEach(function (l) { out.lines.push({ t: l }); });
        break;
      }
      case "summary": {
        var ss = lines(c.text);
        out.badge = "웹 AI";
        out.title = ss[0] || "(빈 글)";
        if (ss[1]) out.lines.push({ t: ss[1] });
        break;
      }
      case "analyst_view": {
        var al = lines(c.text), all = al.join(" ");
        out.title = al[0] || "애널리스트 의견";
        var op = /(매수|중립|매도)/.exec(all), pr = /(\d{1,3}(?:\.\d+)?)\s*%/.exec(all);
        if (op || pr) out.lines.push({ t: "의견", v: join([op && op[1], pr && pr[1] + "%"]) });
        else if (al[1]) out.lines.push({ t: al[1] });
        break;
      }
      case "table": {
        var cap = hint[0] || {};
        var head = join([x.company, cap.col, cap.unit]);
        if (head) out.lines.push({ t: head });
        snip.filter(function (e) { return e.v; }).slice(0, 2).forEach(function (e) { out.lines.push({ t: str(e.v[0]), v: str(e.v[1]), r: e.r }); });
        break;
      }
      case "doc": {
        if (hint[0]) out.lines.push({ t: hint[0].hint });
        if (c.unit) out.lines.push({ t: "근거 · " + str(c.where || c.unit) + ((c.quotes || [])[0] ? " · " + str(c.quotes[0]) : "") });
        var at = (c.marks || []).filter(function (m) { return m.unit && (m.where || m.unit); })[0];
        if (at) out.lines.push({ t: "짚은 곳 · " + str(at.where || at.unit) });
        break;
      }
      case "file": {
        var path = str(c.path), cut = path.lastIndexOf("/");
        out.title = cut >= 0 ? path.slice(cut + 1) : path;
        out.lines.push({ t: join([cut > 0 ? path.slice(0, cut) : "", c.from ? c.from + (c.to && c.to !== c.from ? "~" + c.to : "") + "줄" : "파일 전체"]) });
        var fl = snip.filter(function (e) { return e.lines; })[0];
        var first = fl && fl.lines.filter(function (l) { return str(l.text).trim(); })[0];
        if (first) out.lines.push({ t: str(first.text).trim(), n: first.n });
        break;
      }
      case "calc": {
        snip.filter(function (e) { return e.calc; }).slice(0, 2).forEach(function (e) { out.lines.push({ t: e.calc.name + " · " + e.calc.rest }); });
        break;
      }
      case "dash": {
        var ch = raw.chart || {}, k = (ch.cards || [])[0];
        if (k) out.lines.push({ t: join([str(k.name), str(k.period)]), v: str(k.value) + (k.unit ? " " + k.unit : "") });
        else if (ch.sub) out.lines.push({ t: str(ch.sub) });
        else if (c.panel) out.lines.push({ t: "지표 칸 · " + str(c.panel) });
        break;
      }
      case "compare": case "chart": {
        var seen = {}, names = [];
        (x.srcSnips || []).forEach(function (sn) {
          (sn || []).forEach(function (e) { if (e.v && !seen[e.v[0]]) { seen[e.v[0]] = 1; names.push(str(e.v[0])); } });
        });
        if (names.length) out.lines.push({ t: "계정 · " + names.slice(0, 3).join(" · ") + (names.length > 3 ? " 외 " + (names.length - 3) + "개" : "") });
        var lg = ((raw.chart || {}).legend || []).map(function (l) { return str(l.name); }).filter(Boolean);
        if (lg.length) out.lines.push({ t: lg.slice(0, 4).join(" · ") });
        break;
      }
    }
    if (!out.title) out.title = str(c.title) || (c.kind === "calc" ? "계산" : "(제목 없음)");
    if (failed && !out.lines.length) out.lines.push({ t: "내용을 읽지 못했습니다" });
    return out;
  }
  function sumEl(c) {
    var id = c.card_id, xs = state.snips[id];
    var s = sumLines(c, {
      title: c.kind === "memo" || webAI(c.kind) ? "" : title(c), snip: xs, raw: state.raw[id], company: state.company[id],
      srcSnips: (c.sources || []).map(function (sid) { return state.snips[sid]; })
    });
    var waiting = !xs && (c.kind === "table" || c.kind === "doc" || c.kind === "file" || CHARTY[c.kind]);
    var el = h("div", { class: "sm" },
      s.badge ? h("span", { class: "aib", text: s.badge }) : null,
      h("div", { class: "st", text: s.title }),
      waiting ? h("div", { class: "s skel", role: "status", "aria-label": "불러오는 중입니다" }, h("i"), h("i")) : null,
      s.lines.map(function (l) {
        return h("div", { class: "sl", "data-r": l.r, "data-n": l.n, title: l.t + (l.v ? "  " + l.v : "") }, h("span", { text: l.t }), l.v ? h("b", { text: l.v }) : null);
      }));
    paint(el, c);
    return el;
  }
  // refreshSum 은 카드 하나의 요약을 다시 그린다. 그 카드를 묶은 비교 카드의 요약(계정 이름)도 같이 바꾼다.
  function refreshSum(id) {
    state.cards.forEach(function (c) {
      if (c.card_id !== id && (c.sources || []).indexOf(id) < 0) return;
      var card = world.querySelector('[data-id="' + c.card_id + '"]'), old = card && card.querySelector(":scope > .sm");
      if (old) card.replaceChild(sumEl(c), old);
    });
    if (state.level === "sum") scheduleLinks(); // 요약이 길어지거나 줄면 선 끝도 옮긴다
  }

  function place(el, c) {
    el.style.left = (+c.x || 0) + "px"; el.style.top = (+c.y || 0) + "px";
    if (el.classList.contains("open")) pin(el); // 끌어 옮긴 펼친 카드도 화소 경계에 둔다
  }
  // tintCard 는 메모와 그 메모에 이어진 카드에 메모 색 띠를 붙인다. 메모 카드는 바탕에도 색을 조금 섞는다.
  function tintCard(el, c) {
    var col = tintOf(c.card_id);
    el.classList.toggle("tinted", !!col);
    el.classList.toggle("mhead", !!col && c.kind === "memo");
    if (col) el.style.setProperty("--mc", col); else el.style.removeProperty("--mc");
  }
  function center(c) {
    var el = world.querySelector('[data-id="' + c.card_id + '"]');
    if (el && el.classList.contains("open")) return [(+c.x || 0) + cardW() / 2, (+c.y || 0) + 24]; // 펼친 카드는 머리에 잇는다
    var hgt = el ? el.offsetHeight : 60, wd = el && el.offsetWidth ? el.offsetWidth : cardW();
    return [(+c.x || 0) + wd / 2, (+c.y || 0) + hgt / 2];
  }
  // cardRects 는 판 위 카드마다 차지한 자리(판 좌표)를 한 번에 잰다. 펼친 카드는 1/z 로 줄여 보이므로 그만큼 나누고,
  // 선은 펼친 카드의 머리 높이(head)에 잇는다.
  function cardRects() {
    var out = {}, z = state.view.z || 1;
    Array.prototype.forEach.call(world.querySelectorAll(".card[data-id]"), function (el) {
      var c = state.byId[el.getAttribute("data-id")];
      if (!c) return;
      var open = el.classList.contains("open"), k = open ? 1 / z : 1;
      out[c.card_id] = { x: +c.x || 0, y: +c.y || 0, w: (el.offsetWidth || cardW()) * k, h: (el.offsetHeight || 60) * k, head: open ? (+c.y || 0) + 24 * k : null };
    });
    return out;
  }
  function cardRect(c) { return { x: +c.x || 0, y: +c.y || 0, w: cardW(), h: 60, head: null }; }
  // tempLinkPath 는 끌어서 잇는 중에 카드 오른쪽 점에서 손끝까지 그리는 간단한 곡선이다.
  function tempLinkPath(p, q) {
    var k = Math.max(30, Math.min(200, Math.abs(q[0] - p[0]) * 0.5));
    return "M" + p[0] + " " + p[1] + "C" + (p[0] + k) + " " + p[1] + " " + (q[0] - k) + " " + q[1] + " " + q[0] + " " + q[1];
  }
  // linkPorts 는 두 카드(a 에서 b 로, {x, y, w, h})를 이을 끝점과 나가는 방향을 정한다. 보통은 a 의 오른쪽에서 b 의 왼쪽으로 잇고,
  // b 가 왼쪽에 있으면 반대쪽, 위아래로 겹쳐 있으면 아래·위 변, 서로 겹치면 두 카드의 오른쪽에서 돌아 잇는다.
  // ya, yb 를 주면 왼쪽·오른쪽 끝점의 높이로 쓴다(펼친 카드는 머리에 잇는다). dp, dq 는 각 끝에서 선이 뻗어 나가는 방향이다.
  function linkPorts(a, b, ya, yb) {
    var G = 8;
    var ay = ya === undefined || ya === null ? a.y + a.h / 2 : ya, by = yb === undefined || yb === null ? b.y + b.h / 2 : yb;
    if (b.x >= a.x + a.w + G) return { p: [a.x + a.w, ay], q: [b.x, by], dp: [1, 0], dq: [-1, 0] };
    if (b.x + b.w <= a.x - G) return { p: [a.x, ay], q: [b.x + b.w, by], dp: [-1, 0], dq: [1, 0] };
    var acx = a.x + a.w / 2, bcx = b.x + b.w / 2;
    if (b.y >= a.y + a.h + G) return { p: [acx, a.y + a.h], q: [bcx, b.y], dp: [0, 1], dq: [0, -1] };
    if (b.y + b.h <= a.y - G) return { p: [acx, a.y], q: [bcx, b.y + b.h], dp: [0, -1], dq: [0, 1] };
    return { p: [a.x + a.w, ay], q: [b.x + b.w, by], dp: [1, 0], dq: [1, 0] };
  }
  // routeLink 는 p 에서 q 로 가는 3차 베지어 곡선을 고른다. dp, dq 는 두 끝에서 선이 뻗는 방향(없으면 가로로 잇는다)이고,
  // obs 는 비켜 갈 다른 카드들({x, y, w, h})이다. 곧은 S자 곡선이 아무 카드도 지나지 않으면 그대로 쓰고,
  // 지나면 걸린 카드의 위아래(세로로 이을 때는 왼쪽·오른쪽)를 16px 띄워 지나는 점을 두고 두 곡선을 매끄럽게 이은 길을 여럿 만들어
  // (겹친 횟수 × 큰 값 + 길이)가 가장 작은 것을 쓴다. 돌려주는 값: d(경로), mid(길이의 가운데 점), len(길이), hits(겹친 구간 수), segs(곡선 수).
  function routeLink(p, q, obs, dp, dq) {
    var PAD = 16, N = 24, BIG = 100000;
    var dx = q[0] - p[0], dy = q[1] - p[1], dist = Math.hypot(dx, dy);
    if (!dp || !dq) {
      if (Math.abs(dx) >= Math.abs(dy)) { dp = [dx < 0 ? -1 : 1, 0]; dq = [-dp[0], 0]; }
      else { dp = [0, dy < 0 ? -1 : 1]; dq = [0, -dp[1]]; }
    }
    var horiz = dp[0] !== 0;
    var inside = function (b, x, y) { return x > b.x0 && x < b.x1 && y > b.y0 && y < b.y1; };
    var boxes = [];
    (obs || []).forEach(function (r) {
      var b = { x0: r.x - PAD, y0: r.y - PAD, x1: r.x + r.w + PAD, y1: r.y + r.h + PAD };
      if (!inside(b, p[0], p[1]) && !inside(b, q[0], q[1])) boxes.push(b); // 끝점이 든 카드는 비켜 갈 수 없으니 뺀다
    });
    function clampK(v) { return Math.max(30, Math.min(260, v)); }
    // 선분이 상자 안을 지나는지(리앙-바스키 자르기)
    function segHits(b, x0, y0, x1, y1) {
      if (inside(b, x0, y0) || inside(b, x1, y1)) return true;
      var t0 = 0, t1 = 1, ddx = x1 - x0, ddy = y1 - y0;
      var ps = [-ddx, ddx, -ddy, ddy], qs = [x0 - b.x0, b.x1 - x0, y0 - b.y0, b.y1 - y0];
      for (var i = 0; i < 4; i++) {
        if (ps[i] === 0) { if (qs[i] <= 0) return false; continue; }
        var t = qs[i] / ps[i];
        if (ps[i] < 0) { if (t > t1) return false; if (t > t0) t0 = t; }
        else { if (t < t0) return false; if (t < t1) t1 = t; }
      }
      return t1 - t0 > 1e-9;
    }
    function cubicPts(s) {
      var out = [];
      for (var i = 0; i <= N; i++) {
        var t = i / N, u = 1 - t, a = u * u * u, b = 3 * u * u * t, e = 3 * u * t * t, f = t * t * t;
        out.push([a * s[0][0] + b * s[1][0] + e * s[2][0] + f * s[3][0], a * s[0][1] + b * s[1][1] + e * s[2][1] + f * s[3][1]]);
      }
      return out;
    }
    // 길 하나(곡선 여러 개)를 재어 겹친 구간 수, 겹친 상자, 길이, 표본 점을 돌려준다
    function measure(segs) {
      var pts = [], x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
      segs.forEach(function (s, i) {
        cubicPts(s).forEach(function (pt, j) { if (i === 0 || j > 0) pts.push(pt); });
        s.forEach(function (c) { x0 = Math.min(x0, c[0]); y0 = Math.min(y0, c[1]); x1 = Math.max(x1, c[0]); y1 = Math.max(y1, c[1]); });
      });
      var near = boxes.filter(function (b) { return b.x1 > x0 && b.x0 < x1 && b.y1 > y0 && b.y0 < y1; }); // 곡선은 조절점의 테두리 안에 있다
      var hits = 0, hit = [], L = 0;
      for (var i = 1; i < pts.length; i++) {
        var a = pts[i - 1], c = pts[i];
        L += Math.hypot(c[0] - a[0], c[1] - a[1]);
        var any = false;
        for (var j = 0; j < near.length; j++) {
          if (segHits(near[j], a[0], a[1], c[0], c[1])) { any = true; if (hit.indexOf(near[j]) < 0) hit.push(near[j]); }
        }
        if (any) hits++;
      }
      // 진행 방향을 거슬러 시작점 뒤로 돌아가는 만큼 벌점을 준다(같은 겹침이면 돌아가지 않는 길을 고른다)
      var back = 0, ax = horiz ? 0 : 1, sg = horiz ? (q[0] >= p[0] ? 1 : -1) : (q[1] >= p[1] ? 1 : -1);
      if (Math.abs(q[ax] - p[ax]) > 40) for (var bi = 0; bi < pts.length; bi++) back += Math.max(0, (p[ax] - pts[bi][ax]) * sg, (pts[bi][ax] - q[ax]) * sg);
      return { segs: segs, hits: hits, hit: hit, len: L, pts: pts, score: hits * BIG + L + back * 0.5 };
    }
    function direct() {
      var k = clampK(dist * 0.45);
      return [[p, [p[0] + dp[0] * k, p[1] + dp[1] * k], [q[0] + dq[0] * k, q[1] + dq[1] * k], q]];
    }
    // via 는 점 m 을 지나 두 곡선으로 잇는다. m 에서는 p 에서 q 쪽으로 향하는 가로(또는 세로) 방향으로 매끄럽게 지난다.
    function via(m) {
      var tx = horiz ? (q[0] - p[0] < 0 ? -1 : 1) : 0, ty = horiz ? 0 : (q[1] - p[1] < 0 ? -1 : 1);
      if (horiz && Math.abs(q[0] - p[0]) < 1) tx = dp[0];
      if (!horiz && Math.abs(q[1] - p[1]) < 1) ty = dp[1];
      var d1 = Math.hypot(m[0] - p[0], m[1] - p[1]), d2 = Math.hypot(q[0] - m[0], q[1] - m[1]);
      var k1 = clampK(d1 * 0.45), k2 = clampK(d2 * 0.45), m1 = Math.max(20, d1 * 0.3), m2 = Math.max(20, d2 * 0.3);
      // 지나는 점이 시작점 바로 아래(옆)처럼 진행 방향으로 가까우면, 손잡이를 그 거리 안으로 줄여 뒤로 감았다 오는 고리를 막는다
      var room1 = Math.abs(horiz ? m[0] - p[0] : m[1] - p[1]), room2 = Math.abs(horiz ? q[0] - m[0] : q[1] - m[1]);
      m1 = Math.min(m1, Math.max(8, room1 * 0.6)); k1 = Math.min(k1, Math.max(24, room1 * 0.6 + 12));
      m2 = Math.min(m2, Math.max(8, room2 * 0.6)); k2 = Math.min(k2, Math.max(24, room2 * 0.6 + 12));
      return [
        [p, [p[0] + dp[0] * k1, p[1] + dp[1] * k1], [m[0] - tx * m1, m[1] - ty * m1], m],
        [m, [m[0] + tx * m2, m[1] + ty * m2], [q[0] + dq[0] * k2, q[1] + dq[1] * k2], q]
      ];
    }
    function union(list) {
      var u = { x0: Infinity, y0: Infinity, x1: -Infinity, y1: -Infinity };
      list.forEach(function (b) { u.x0 = Math.min(u.x0, b.x0); u.y0 = Math.min(u.y0, b.y0); u.x1 = Math.max(u.x1, b.x1); u.y1 = Math.max(u.y1, b.y1); });
      return u;
    }
    // 상자 b 의 양옆(가로로 이을 때는 위아래)에 지나는 점을 둔다. 점의 진행 방향 자리는 상자 가운데이고, 끝점 사이로 맞춘다.
    function around(b, extra) {
      var e = 8 + (extra || 0);
      if (horiz) {
        var cx = (b.x0 + b.x1) / 2;
        return [[cx, b.y0 - e], [cx, b.y1 + e]];
      }
      var cy = (b.y0 + b.y1) / 2;
      return [[b.x0 - e, cy], [b.x1 + e, cy]];
    }
    // gridPath 는 칸 판 위에서 꺾임이 적은 가장 짧은 길(A*)을 찾아 꺾이는 점들을 돌려준다. 못 찾으면 null.
    function gridPath() {
      var S = 20, STUB = 24, MG = 240;
      var s0 = [p[0] + dp[0] * STUB, p[1] + dp[1] * STUB], g0 = [q[0] + dq[0] * STUB, q[1] + dq[1] * STUB];
      var X0 = Math.min(s0[0], g0[0]) - MG, Y0 = Math.min(s0[1], g0[1]) - MG;
      var W = Math.ceil((Math.max(s0[0], g0[0]) + MG - X0) / S) + 1, H = Math.ceil((Math.max(s0[1], g0[1]) + MG - Y0) / S) + 1;
      if (W * H > 90000) return null; // 너무 먼 두 카드는 칸으로 찾지 않는다
      var wall = new Uint8Array(W * H);
      boxes.forEach(function (b) {
        var i0 = Math.max(0, Math.ceil((b.x0 - X0) / S - 0.5)), i1 = Math.min(W - 1, Math.floor((b.x1 - X0) / S - 0.5));
        var j0 = Math.max(0, Math.ceil((b.y0 - Y0) / S - 0.5)), j1 = Math.min(H - 1, Math.floor((b.y1 - Y0) / S - 0.5));
        for (var j = j0; j <= j1; j++) for (var i = i0; i <= i1; i++) wall[j * W + i] = 1;
      });
      var cell = function (pt) { return [Math.max(0, Math.min(W - 1, Math.round((pt[0] - X0) / S - 0.5))), Math.max(0, Math.min(H - 1, Math.round((pt[1] - Y0) / S - 0.5)))]; };
      var sc = cell(s0), gc = cell(g0), start = sc[1] * W + sc[0], goal = gc[1] * W + gc[0];
      wall[start] = 0; wall[goal] = 0;
      var DX = [1, 0, -1, 0], DY = [0, 1, 0, -1], TURN = 4;
      var cost = new Float64Array(W * H * 4).fill(Infinity), from = new Int32Array(W * H * 4).fill(-1);
      var heap = [], hv = [];
      var push = function (st, f) {
        heap.push(st); hv.push(f);
        for (var i = heap.length - 1; i > 0;) {
          var up = (i - 1) >> 1;
          if (hv[up] <= hv[i]) break;
          var t = heap[up]; heap[up] = heap[i]; heap[i] = t; t = hv[up]; hv[up] = hv[i]; hv[i] = t; i = up;
        }
      };
      var pop = function () {
        var top = heap[0], lh = heap.pop(), lv = hv.pop();
        if (heap.length) {
          heap[0] = lh; hv[0] = lv;
          for (var i = 0; ;) {
            var l = 2 * i + 1, r = l + 1, m = i;
            if (l < heap.length && hv[l] < hv[m]) m = l;
            if (r < heap.length && hv[r] < hv[m]) m = r;
            if (m === i) break;
            var t = heap[m]; heap[m] = heap[i]; heap[i] = t; t = hv[m]; hv[m] = hv[i]; hv[i] = t; i = m;
          }
        }
        return top;
      };
      var hz = function (c) { return Math.abs(c % W - gc[0]) + Math.abs(Math.floor(c / W) - gc[1]); };
      var d0 = dp[0] > 0 ? 0 : dp[1] > 0 ? 1 : dp[0] < 0 ? 2 : 3;
      cost[start * 4 + d0] = 0; push(start * 4 + d0, hz(start));
      var end = -1, steps = 0;
      while (heap.length && steps++ < 200000) {
        var st = pop(), c = st >> 2, dir = st & 3;
        if (c === goal) { end = st; break; }
        var cx = c % W, cy = (c - cx) / W;
        for (var k = 0; k < 4; k++) {
          if (k === ((dir + 2) & 3)) continue;
          var nx = cx + DX[k], ny = cy + DY[k];
          if (nx < 0 || ny < 0 || nx >= W || ny >= H) continue;
          var nc = ny * W + nx;
          if (wall[nc]) continue;
          var ns = nc * 4 + k, nv = cost[st] + 1 + (k === dir ? 0 : TURN);
          if (nv < cost[ns]) { cost[ns] = nv; from[ns] = st; push(ns, nv + hz(nc)); }
        }
      }
      if (end < 0) return null;
      var cells = [];
      for (var s = end; s >= 0; s = from[s]) cells.push(s >> 2);
      cells.reverse();
      var pts = [p];
      cells.forEach(function (c) { pts.push([X0 + (c % W + 0.5) * S, Y0 + (Math.floor(c / W) + 0.5) * S]); });
      pts.push(q);
      // 같은 방향으로 이어지는 점은 빼고 꺾이는 점만 남긴다
      var out = [pts[0]];
      for (var i = 1; i < pts.length - 1; i++) {
        var a = out[out.length - 1], b = pts[i], c2 = pts[i + 1];
        if (Math.abs((b[0] - a[0]) * (c2[1] - b[1]) - (b[1] - a[1]) * (c2[0] - b[0])) > 1e-6) out.push(b);
      }
      out.push(pts[pts.length - 1]);
      return out;
    }
    // smooth 는 꺾인 선의 모서리를 반지름 rad 까지 둥글게 깎아 곡선 여러 개로 바꾼다
    function smooth(pts, rad) {
      var segs = [], cur = pts[0];
      var line = function (a, b) { return [a, [a[0] + (b[0] - a[0]) / 3, a[1] + (b[1] - a[1]) / 3], [a[0] + (b[0] - a[0]) * 2 / 3, a[1] + (b[1] - a[1]) * 2 / 3], b]; };
      for (var i = 1; i < pts.length - 1; i++) {
        var a = pts[i - 1], v = pts[i], b = pts[i + 1];
        var la = Math.hypot(v[0] - a[0], v[1] - a[1]), lb = Math.hypot(b[0] - v[0], b[1] - v[1]);
        var r = Math.min(rad, la / 2, lb / 2);
        var s = [v[0] + (a[0] - v[0]) * r / la, v[1] + (a[1] - v[1]) * r / la], e = [v[0] + (b[0] - v[0]) * r / lb, v[1] + (b[1] - v[1]) * r / lb];
        if (Math.hypot(s[0] - cur[0], s[1] - cur[1]) > 0.5) segs.push(line(cur, s));
        segs.push([s, [s[0] + (v[0] - s[0]) * 0.55, s[1] + (v[1] - s[1]) * 0.55], [e[0] + (v[0] - e[0]) * 0.55, e[1] + (v[1] - e[1]) * 0.55], e]);
        cur = e;
      }
      segs.push(line(cur, pts[pts.length - 1]));
      return segs;
    }
    var best = measure(direct());
    if (best.hits && boxes.length) {
      var seen = {}, cands = [];
      var tryM = function (m) {
        var key = Math.round(m[0]) + "," + Math.round(m[1]);
        if (seen[key]) return null;
        seen[key] = true;
        var r = measure(via(m));
        cands.push(r);
        if (r.score < best.score) best = r;
        return r;
      };
      var blocked = best.hit.slice();
      blocked.forEach(function (b) { around(b).forEach(tryM); });
      // 여러 카드가 함께 막으면 그 묶음 전체의 바깥으로 돌고, 그래도 걸리면 새로 걸린 카드까지 묶어 몇 번 더 넓힌다
      for (var round = 0; round < 4 && best.hits; round++) {
        var add = [];
        cands.forEach(function (r) { r.hit.forEach(function (b) { if (blocked.indexOf(b) < 0 && add.indexOf(b) < 0) add.push(b); }); });
        blocked = blocked.concat(add);
        var u = union(blocked);
        around(u, round * 24).forEach(tryM);
        if (!add.length && round > 0) break;
      }
      // 한 점으로는 안 되면 묶음의 두 모서리를 차례로 지나 바깥을 따라 돈다
      if (best.hits) {
        var u2 = union(blocked), sides = horiz ? [u2.y0 - 8, u2.y1 + 8] : [u2.x0 - 8, u2.x1 + 8];
        sides.forEach(function (s) {
          var a = horiz ? [u2.x0, s] : [s, u2.y0], b = horiz ? [u2.x1, s] : [s, u2.y1];
          if (horiz ? q[0] < p[0] : q[1] < p[1]) { var t = a; a = b; b = t; }
          // 모서리가 시작점보다 뒤에 있거나 끝점보다 앞에 있으면 끝점 사이로 당긴다(시작점 뒤로 감았다 오는 고리를 막는다)
          var ax = horiz ? 0 : 1, sg = (horiz ? q[0] - p[0] : q[1] - p[1]) < 0 ? -1 : 1;
          if ((a[ax] - (p[ax] + sg * 24)) * sg < 0) a[ax] = p[ax] + sg * 24;
          if ((b[ax] - (q[ax] - sg * 24)) * sg > 0) b[ax] = q[ax] - sg * 24;
          if ((b[ax] - a[ax]) * sg < 8) return;
          var tx = horiz ? (b[0] - a[0] < 0 ? -1 : 1) : 0, ty = horiz ? 0 : (b[1] - a[1] < 0 ? -1 : 1);
          var run = Math.hypot(b[0] - a[0], b[1] - a[1]) / 3;
          var d3 = Math.hypot(q[0] - b[0], q[1] - b[1]), k3 = clampK(d3 * 0.45), m3 = Math.max(20, d3 * 0.3);
          var r = measure([
            via(a)[0],
            [a, [a[0] + tx * run, a[1] + ty * run], [b[0] - tx * run, b[1] - ty * run], b],
            [b, [b[0] + tx * m3, b[1] + ty * m3], [q[0] + dq[0] * k3, q[1] + dq[1] * k3], q]
          ]);
          if (r.score < best.score) best = r;
        });
      }
    }
    // 그래도 걸리면(카드가 빽빽한 곳) 20px 칸으로 나눈 판에서 카드를 비켜 가는 길을 찾고, 꺾이는 곳을 둥글게 이어 곡선으로 만든다
    if (best.hits && boxes.length) {
      var g = gridPath();
      if (g) [40, 14].some(function (rad) { var r = measure(smooth(g, rad)); if (r.score < best.score) best = r; return !r.hits; });
    }
    var rd = function (v) { return Math.round(v * 10) / 10; };
    var pt = function (c) { return rd(c[0]) + " " + rd(c[1]); };
    var d = "M" + pt(p);
    best.segs.forEach(function (s) { d += "C" + pt(s[1]) + " " + pt(s[2]) + " " + pt(s[3]); });
    // 길이의 가운데 점(선 메모와 선 창을 둘 자리)
    var half = best.len / 2, acc = 0, mid = best.pts[0];
    for (var i = 1; i < best.pts.length; i++) {
      var a0 = best.pts[i - 1], a1 = best.pts[i], l = Math.hypot(a1[0] - a0[0], a1[1] - a0[1]);
      if (acc + l >= half && l > 0) { var f = (half - acc) / l; mid = [a0[0] + (a1[0] - a0[0]) * f, a0[1] + (a1[1] - a0[1]) * f]; break; }
      acc += l; mid = a1;
    }
    return { d: d, mid: [rd(mid[0]), rd(mid[1])], len: Math.ceil(best.len), hits: best.hits, segs: best.segs.length };
  }
  // linkGeom 은 선 하나의 경로를 판에 놓인 카드 자리(rects)로 정한다. 이은 두 카드 말고 선 근처의 카드만 비켜 갈 대상으로 넘긴다.
  // cache 를 주면 끝점과 근처 카드 자리가 그대로인 선은 다시 찾지 않는다(카드 하나를 끄는 동안 나머지 선은 그대로 쓴다).
  function linkGeom(a, b, rects, cache) {
    var ra = rects[a.card_id] || cardRect(a), rb = rects[b.card_id] || cardRect(b);
    var po = linkPorts(ra, rb, ra.head, rb.head);
    var M = 420, x0 = Math.min(po.p[0], po.q[0]) - M, x1 = Math.max(po.p[0], po.q[0]) + M;
    var y0 = Math.min(po.p[1], po.q[1]) - M, y1 = Math.max(po.p[1], po.q[1]) + M;
    var obs = [];
    for (var id in rects) {
      if (id === a.card_id || id === b.card_id) continue;
      var r = rects[id];
      if (r.x < x1 && r.x + r.w > x0 && r.y < y1 && r.y + r.h > y0) obs.push(r);
    }
    if (!cache) return routeLink(po.p, po.q, obs, po.dp, po.dq);
    var key = [po.p, po.q, po.dp, po.dq].join(";") + "|" + obs.map(function (r) { return r.x + "," + r.y + "," + r.w + "," + r.h; }).join(";");
    var hitc = cache.map[key];
    if (!hitc) {
      hitc = cache.map[key] = routeLink(po.p, po.q, obs, po.dp, po.dq);
      if (++cache.n > 3000) { cache.map = {}; cache.n = 0; } // 오래 쓰면 비운다
    }
    return hitc;
  }
  // scheduleLinks 는 끄는 동안 선을 한 화면에 한 번만 다시 그린다.
  var linkFrame = 0, routeCache = { map: {}, n: 0 };
  function scheduleLinks() {
    if (linkFrame) return;
    linkFrame = requestAnimationFrame(function () { linkFrame = 0; drawLinks(); });
  }
  function drawLinks() {
    if (linkFrame) { cancelAnimationFrame(linkFrame); linkFrame = 0; }
    var temp = svg.querySelector(".temp"); // 끌어서 잇는 중인 점선은 남긴다
    while (svg.firstChild) svg.removeChild(svg.firstChild);
    if (temp) svg.appendChild(temp);
    var rects = cardRects();
    state.linkMid = {};
    state.links.forEach(function (l) {
      var a = state.byId[l.source_card_id], b = state.byId[l.target_card_id];
      if (!a || !b) return;
      // 이은 두 카드를 뺀 나머지 카드를 비켜 가는 곡선으로 잇는다
      var route = linkGeom(a, b, rects, routeCache);
      state.linkMid[l.link_id] = route.mid;
      var sel = state.sel && state.sel.type === "link" && state.sel.id === l.link_id;
      // 같은 메모 묶음 안의 선은 그 메모 색으로 칠한다
      var mo = tint.owner[l.source_card_id], col = mo && mo === tint.owner[l.target_card_id] ? tint.color[mo] : "";
      var vis = svgEl("path", { d: route.d, class: "vis" + (sel ? " sel" : "") + (col ? " tinted" : "") });
      if (col) vis.style.setProperty("--mc", col);
      var age = freshAge(l.link_id);
      if (age >= 0 && age < 300) { // 새 선은 한쪽 끝에서 다른 끝으로 그려 보인다
        vis.classList.add("fresh");
        vis.style.setProperty("--len", route.len + 1);
        vis.style.animationDelay = -age + "ms";
      }
      svg.appendChild(vis);
      var hit = svgEl("path", { d: route.d, class: "hit" });
      hit.addEventListener("click", function (e) { e.stopPropagation(); select({ type: "link", id: l.link_id }); });
      svg.appendChild(hit);
      if (l.memo) {
        var t = svgEl("text", { x: route.mid[0] + 4, y: route.mid[1] - 4 });
        t.textContent = l.memo.length > 24 ? l.memo.slice(0, 24) + "…" : l.memo;
        svg.appendChild(t);
      }
    });
  }

  // ---- 카드 모양(자세히·요약) ----
  // chooseLevel 은 접힌 카드를 어떤 모양으로 보일지 정한다. pref 는 사용자가 고른 것(auto·full·sum), cur 는 지금 모양,
  // z 는 배율, forced 는 정리해서 요약으로 둔 것, user 는 이번 배율을 사용자가 바꿨는지다.
  // 자동이면 80% 아래에서 요약, 85% 이상에서 자세히로 바꾸고 그 사이에서는 지금 모양을 둔다(경계에서 깜박이지 않게).
  // 정리해서 요약으로 둔 것은 사용자가 85% 이상으로 키워야 풀린다(전체 보기처럼 화면이 맞춘 배율로는 풀리지 않는다).
  function chooseLevel(pref, cur, z, forced, user) {
    if (pref === "full" || pref === "sum") return { level: pref, forced: false };
    if (forced && user && z >= 0.85) forced = false;
    if (forced) return { level: "sum", forced: true };
    if (z < 0.8) return { level: "sum", forced: false };
    if (z >= 0.85) return { level: "full", forced: false };
    return { level: cur === "sum" ? "sum" : "full", forced: false };
  }
  var LEVEL_KEY = "stella-card-level"; // 이 브라우저에만 기억한다(페이지에는 저장하지 않는다)
  var LEVEL_NAME = { auto: "자동", full: "자세히", sum: "요약" };
  function loadLevelPref() {
    var v = "";
    try { v = localStorage.getItem(LEVEL_KEY) || ""; } catch (e) { v = ""; }
    state.levelPref = LEVEL_NAME[v] ? v : "auto";
    syncLevelBtns();
  }
  function syncLevelBtns() {
    Array.prototype.forEach.call(document.querySelectorAll("#lvSeg [data-lv]"), function (b) {
      b.setAttribute("aria-pressed", b.getAttribute("data-lv") === state.levelPref ? "true" : "false");
    });
    var seg = $("lvSeg");
    if (seg) seg.setAttribute("data-now", state.level);
  }
  // setLevel 은 접힌 카드의 모양을 바꾼다. 잠깐 겹쳐 흐려졌다 나타나게 하고, 크기가 바뀌므로 선과 묶음 테두리를 다시 놓는다.
  var levelTimer = 0;
  function setLevel(lv) {
    if (state.level === lv) return false;
    state.level = lv;
    world.classList.toggle("lv-sum", lv === "sum");
    world.classList.remove("lvswap");
    void world.offsetWidth; // 같은 움직임을 처음부터 다시 하게
    world.classList.add("lvswap");
    clearTimeout(levelTimer);
    levelTimer = setTimeout(function () { world.classList.remove("lvswap"); }, 220);
    syncLevelBtns();
    scheduleLinks();
    drawFrames();
    return true;
  }
  function updateLevel(user) {
    var r = chooseLevel(state.levelPref, state.level, state.view.z, state.levelForced, user);
    state.levelForced = r.forced;
    return setLevel(r.level);
  }
  function pickLevel(pref) {
    state.levelPref = LEVEL_NAME[pref] ? pref : "auto";
    state.levelForced = false;
    try { localStorage.setItem(LEVEL_KEY, state.levelPref); } catch (e) { /* 기억하지 못해도 이번 화면에는 쓴다 */ }
    updateLevel(false);
    syncLevelBtns();
    status(state.levelPref === "auto" ? "카드 모양을 배율에 맞춥니다. 80% 아래에서는 요약으로, 85% 이상에서는 자세히 보입니다." :
      "카드를 늘 " + LEVEL_NAME[state.levelPref] + " 모양으로 보입니다. 보기만 바뀌고 페이지에는 저장하지 않습니다.");
  }

  // ---- 보기 위치와 크기 ----
  // snapPx 는 화면 좌표를 기기 화소 경계에 맞춘다(글자가 화소 사이에 걸려 흐려 보이지 않게).
  function snapPx(v, dpr) { dpr = dpr || 1; return Math.round(v * dpr) / dpr; }
  // pinOffset 은 판(배율 z, 화면 위치 wx·wy) 안의 (left, top) 에 1/z 로 되돌려 그리는 펼친 카드·작은 창이
  // 기기 화소 경계에서 시작하도록 판 좌표로 얼마나 밀어야 하는지 돌려준다.
  function pinOffset(wx, wy, left, top, z, dpr) {
    var sx = wx + left * z, sy = wy + top * z;
    return [(snapPx(sx, dpr) - sx) / z, (snapPx(sy, dpr) - sy) / z];
  }
  // worldAt 은 판의 화면 위치를 기기 화소에 맞춘 값이다. 판 자체가 창에서 화소 사이에 놓일 수 있어(머리줄 높이가 소수) 그만큼 더해 맞춘다.
  var worldAt = { x: 0, y: 0, ox: 0, oy: 0, d: 1 };
  function pin(el) {
    var z = state.view.z, w = worldAt;
    var o = pinOffset(w.x + w.ox, w.y + w.oy, parseFloat(el.style.left) || 0, parseFloat(el.style.top) || 0, z, w.d);
    el.style.transform = "translate(" + o[0] + "px," + o[1] + "px) scale(" + (1 / z) + ")";
  }
  function apply() {
    var d = window.devicePixelRatio || 1, br = board.getBoundingClientRect();
    worldAt = { ox: br.left, oy: br.top, d: d, x: snapPx(state.view.x + br.left, d) - br.left, y: snapPx(state.view.y + br.top, d) - br.top };
    world.style.transform = "translate(" + worldAt.x + "px," + worldAt.y + "px) scale(" + state.view.z + ")";
    // 펼친 카드와 작은 창은 판을 얼마나 줄였든 늘 제 크기로, 화소 경계에 맞춰 보입니다
    Array.prototype.forEach.call(world.querySelectorAll(".card.open, .pop"), pin);
    $("btnZoom").textContent = Math.round(state.view.z * 100) + "%";
    var user = apply.user; apply.user = false;
    updateLevel(!!user);
    // 확대가 바뀌면 펼친 카드가 판 위에서 차지하는 크기도 바뀌므로, 펼친 카드가 있을 때만 선을 다시 놓는다
    if (apply.z !== state.view.z) { apply.z = state.view.z; if (world.querySelector(".card.open")) scheduleLinks(); }
  }
  // glide 는 단추로 확대하거나 전체 보기를 할 때만 판을 부드럽게 옮긴다(휠과 끌기에는 쓰지 않는다).
  var glideTimer = 0;
  function glide() {
    clearTimeout(glideTimer);
    world.classList.add("glide");
    glideTimer = setTimeout(function () { world.classList.remove("glide"); }, 260);
  }
  function stopGlide() { clearTimeout(glideTimer); world.classList.remove("glide"); }
  function ensureVisible(el, smooth) {
    var r = el.getBoundingClientRect(), b = board.getBoundingClientRect(), m = 20, dx = 0, dy = 0;
    if (r.right > b.right - m) dx = b.right - m - r.right;
    if (r.left + dx < b.left + m) dx = b.left + m - r.left;
    if (r.bottom > b.bottom - m) dy = b.bottom - m - r.bottom;
    if (r.top + dy < b.top + m) dy = b.top + m - r.top;
    if (dx || dy) { if (smooth) glide(); state.view.x += dx; state.view.y += dy; apply(); }
  }
  var fitWait = 0;
  function fit(smooth) {
    // 도구 창이 닫히는 중이면 판 너비가 아직 바뀌는 중이라, 다 닫힌 뒤에 맞춘다
    if (Date.now() - panelClosedAt < 260) { clearTimeout(fitWait); fitWait = setTimeout(function () { fit(smooth); }, 260 - (Date.now() - panelClosedAt)); return; }
    if (smooth === true) glide();
    if (!state.cards.length) { state.view = { x: 40, y: 40, z: 1 }; apply(); return; }
    var x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    state.cards.forEach(function (c) {
      var el = world.querySelector('[data-id="' + c.card_id + '"]');
      var hgt = el ? el.offsetHeight : 80;
      x0 = Math.min(x0, +c.x || 0); y0 = Math.min(y0, +c.y || 0);
      x1 = Math.max(x1, (+c.x || 0) + cardW()); y1 = Math.max(y1, (+c.y || 0) + hgt);
    });
    var W = board.clientWidth - 60, H = board.clientHeight - 60;
    // 카드가 넓게 흩어져 있으면 글이 읽히는 크기까지만 줄이고 왼쪽 위부터 보입니다.
    var z = Math.max(0.5, Math.min(1.2, Math.min(W / (x1 - x0), H / (y1 - y0))));
    // 자동 모양에서 요약 카드로 맞출 때는 자세히로 넘어가는 배율(85%) 아래에 둔다(맞춘 뒤 카드가 커져 화면을 넘지 않게)
    if (state.levelPref === "auto" && state.level === "sum") z = Math.min(z, 0.84);
    state.view = { z: z, x: 30 - x0 * z + Math.max(0, (W - (x1 - x0) * z) / 2), y: 30 - y0 * z + Math.max(0, (H - (y1 - y0) * z) / 2) };
    var was = state.level;
    apply();
    // 맞춘 배율로 카드 모양이 바뀌었으면(자세히 → 요약) 바뀐 크기로 한 번 더 맞춘다
    if (state.level !== was && !fit.again) { fit.again = true; try { fit(smooth); } finally { fit.again = false; } }
  }
  // zoom 은 (cx, cy) 를 가운데 두고 f 배 키운다. 자리를 주지 않으면(단추, 글쇠) 판 가운데를 기준으로 부드럽게 옮긴다.
  function zoom(f, cx, cy) {
    var v = state.view, z = Math.max(0.2, Math.min(2.5, v.z * f));
    if (cx === undefined) { cx = board.clientWidth / 2; cy = board.clientHeight / 2; glide(); }
    v.x = cx - (cx - v.x) * (z / v.z); v.y = cy - (cy - v.y) * (z / v.z); v.z = z;
    apply.user = true; // 사용자가 바꾼 배율이다(정리해서 둔 요약 모양은 이때만 풀린다)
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
    stopGlide();
    var r = board.getBoundingClientRect();
    if (e.ctrlKey || e.metaKey) zoom(Math.exp(-e.deltaY * 0.0025), e.clientX - r.left, e.clientY - r.top);
    else { state.view.x -= e.deltaX; state.view.y -= e.deltaY; apply(); }
  }, { passive: false });

  // 빈 곳을 끌면 판이 움직이고, 누르면 고른 것을 푼다. Shift 를 누른 채 끌면 상자에 걸친 카드를 고른다.
  board.addEventListener("pointerdown", function (e) {
    if (e.target.closest(".card, .pop, .group span, #empty") || e.target.classList.contains("hit")) return;
    if (e.button !== 0 && e.pointerType === "mouse") return;
    stopGlide();
    if (e.shiftKey && !state.preview) { marquee(e); return; }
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
      if (!moved) { setLinkFrom(null); select(null); setPicked([]); }
    }
    board.addEventListener("pointermove", mv); board.addEventListener("pointerup", up);
  });
  // marquee 는 Shift 를 누른 채 빈 곳을 끌 때 점선 상자를 그리고, 상자에 걸친 카드를 지금 고른 것에 더한다.
  function marquee(e) {
    var r = board.getBoundingClientRect(), sx = e.clientX - r.left, sy = e.clientY - r.top, box = $("marquee"), base = state.picked.slice(), hits = [], moved = false;
    board.setPointerCapture(e.pointerId);
    board.classList.add("marqueeing");
    function mv(ev) {
      var x = ev.clientX - r.left, y = ev.clientY - r.top;
      if (!moved && Math.abs(x - sx) + Math.abs(y - sy) < 4) return;
      moved = true;
      var x0 = Math.min(sx, x), y0 = Math.min(sy, y), x1 = Math.max(sx, x), y1 = Math.max(sy, y);
      box.hidden = false;
      box.style.left = x0 + "px"; box.style.top = y0 + "px"; box.style.width = (x1 - x0) + "px"; box.style.height = (y1 - y0) + "px";
      hits = cardsInBox(toWorld(x0, y0), toWorld(x1, y1));
      paintPicked(base.concat(hits.filter(function (id) { return base.indexOf(id) < 0; })));
    }
    function up() {
      board.removeEventListener("pointermove", mv); board.removeEventListener("pointerup", up); board.removeEventListener("pointercancel", up);
      board.classList.remove("marqueeing");
      box.hidden = true;
      if (!moved) return; // Shift 를 누른 채 빈 곳을 누르기만 하면 고른 것을 그대로 둔다
      setPicked(base.concat(hits.filter(function (id) { return base.indexOf(id) < 0; })));
      status(hits.length ? "상자에 걸친 카드 " + hits.length + "장을 골랐습니다." : "상자에 걸친 카드가 없습니다.");
    }
    board.addEventListener("pointermove", mv); board.addEventListener("pointerup", up); board.addEventListener("pointercancel", up);
  }
  // cardsInBox 는 판 좌표의 두 꼭짓점 a, b 로 만든 상자에 조금이라도 걸친 카드 번호를 판에 놓인 차례대로 돌려준다.
  function cardsInBox(a, b) {
    var rs = cardRects();
    return state.cards.map(function (c) { return c.card_id; }).filter(function (id) {
      var q = rs[id];
      return q && q.x < b[0] && q.x + q.w > a[0] && q.y < b[1] && q.y + q.h > a[1];
    });
  }

  // 카드를 끌면 옮기고, 그냥 누르면 고른다. 잇기 중이면 두 번째 카드로 잇는다.
  function dragCard(el, c) {
    el.addEventListener("pointerdown", function (e) {
      if (e.button !== 0) return;
      e.stopPropagation();
      if (e.target.closest(".detail, .x, button, select, textarea, input")) return; // 펼친 내용과 단추에서는 끌거나 고르지 않는다(글 고르기, 단추)
      if (e.target.closest(".handle")) { linkDrag(e, el, c); return; }
      var sx = e.clientX, sy = e.clientY, ox = +c.x || 0, oy = +c.y || 0, moved = false;
      var toggle = e.shiftKey || e.metaKey || e.ctrlKey; // 누르기만 하면 고른 것에 넣거나 뺀다
      // 여러 장 고른 카드 가운데 하나를 끌면 고른 카드가 모두 함께 움직인다
      var crew = isPicked(c.card_id) && state.picked.length > 1 ? state.picked.filter(function (id) { return id !== c.card_id && state.byId[id]; }).map(function (id) {
        var o = state.byId[id];
        return { c: o, x: +o.x || 0, y: +o.y || 0, el: world.querySelector('[data-id="' + id + '"]') };
      }) : [];
      el.setPointerCapture(e.pointerId);
      state.busy = true;
      function mv(ev) {
        var dx = (ev.clientX - sx) / state.view.z, dy = (ev.clientY - sy) / state.view.z;
        if (state.preview) return; // 미리보기 중에는 옮기지 않는다(저장이나 되돌리기를 먼저)
        if (Math.abs(dx) + Math.abs(dy) > 3) moved = true;
        if (!moved) return;
        el.classList.add("dragging");
        c.x = Math.round(ox + dx); c.y = Math.round(oy + dy);
        place(el, c);
        crew.forEach(function (m) {
          m.c.x = Math.round(m.x + dx); m.c.y = Math.round(m.y + dy);
          if (m.el) { m.el.classList.add("dragging"); place(m.el, m.c); }
        });
        scheduleLinks();
      }
      function cancel() {
        el.removeEventListener("pointermove", mv); el.removeEventListener("pointerup", up);
        el.removeEventListener("pointercancel", cancel); el.removeEventListener("lostpointercapture", cancel);
        el.classList.remove("dragging");
        crew.forEach(function (m) { if (m.el) m.el.classList.remove("dragging"); });
        state.busy = false;
      }
      function up() {
        cancel();
        if (moved) {
          el.appendChild(h("span", { class: "saving", title: "자리를 저장하는 중입니다", "aria-hidden": "true" })); // 다시 그리면 사라진다
          if (crew.length) {
            var places = [{ card: c.card_id, x: c.x, y: c.y }].concat(crew.map(function (m) { return { card: m.c.card_id, x: m.c.x, y: m.c.y }; }));
            act({ op: "arrange", places: places }, "고른 카드 " + places.length + "장을 함께 옮겼습니다.").catch(function () {});
            return;
          }
          act({ op: "move", card: c.card_id, x: c.x, y: c.y }, "자리를 저장했습니다.").catch(function () {});
          return;
        }
        if (state.linkFrom && state.linkFrom !== c.card_id) {
          var from = state.linkFrom;
          setLinkFrom(null);
          if (linkedTo(from, c.card_id)) { notice("두 카드는 이미 이어져 있습니다."); return; }
          act({ op: "link", source: from, target: c.card_id }, "두 카드를 이었습니다.").then(function () { select({ type: "card", id: c.card_id }); }).catch(function () {});
          return;
        }
        if (toggle) { togglePick(c.card_id); return; }
        var open = state.sel && state.sel.type === "card" && state.sel.id === c.card_id;
        if (!open) setPicked([c.card_id]); // 그냥 누르면 이 카드 한 장만 고르고 펼친다
        select(open ? null : { type: "card", id: c.card_id }); // 펼친 카드를 다시 누르면 접는다(고른 것은 남긴다)
      }
      el.addEventListener("pointermove", mv); el.addEventListener("pointerup", up);
      el.addEventListener("pointercancel", cancel); el.addEventListener("lostpointercapture", cancel);
    });
  }

  // ---- 끌어서 잇기: 카드 오른쪽 점을 끌어 다른 카드에 놓는다 ----
  function linkDrag(e, el, c) {
    var rc = cardRects()[c.card_id] || cardRect(c);
    var from = [rc.x + rc.w, rc.head === null ? rc.y + rc.h / 2 : rc.head]; // 오른쪽 점에서 뻗는다
    var line = svgEl("path", { d: tempLinkPath(from, from), class: "temp" });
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
      line.setAttribute("d", tempLinkPath(from, p));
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
      if (linkedTo(c.card_id, to)) { notice("두 카드는 이미 이어져 있습니다."); return; }
      act({ op: "link", source: c.card_id, target: to }, "두 카드를 이었습니다. 선을 누르면 선 메모를 씁니다.").catch(function () {});
    }
    function up(ev) { end(ev, true); }
    function cancel(ev) { end(ev, false); }
    e.preventDefault();
    window.addEventListener("pointermove", mv); window.addEventListener("pointerup", up);
    window.addEventListener("pointercancel", cancel); window.addEventListener("blur", cancel);
  }

  function linkedTo(a, b) {
    return state.links.some(function (l) {
      return (l.source_card_id === a && l.target_card_id === b) || (l.source_card_id === b && l.target_card_id === a);
    });
  }
  // setLinkFrom 은 "다른 카드와 잇기" 모드를 켜고 끈다. 켜져 있으면 판 위에 안내 띠가 뜨고, 올린 카드에 잇는 표시가 보인다.
  function setLinkFrom(id) {
    if (id && (state.preview || state.arranging)) {
      notice("정리한 모습을 미리 보는 중입니다. 이대로 저장하거나 되돌린 뒤에 이어 주세요.", true);
      return;
    }
    state.linkFrom = id || null;
    $("linkBar").hidden = !state.linkFrom;
    Array.prototype.forEach.call(world.querySelectorAll(".card"), function (el) {
      el.classList.toggle("linking", el.getAttribute("data-id") === state.linkFrom);
      if (!state.linkFrom) el.classList.remove("drop");
    });
  }
  // 잇기 모드에서 카드 위에 올리면 놓을 곳 표시를 보인다.
  world.addEventListener("pointerover", function (e) {
    if (!state.linkFrom || state.dragging) return;
    var card = e.target.closest && e.target.closest(".card");
    Array.prototype.forEach.call(world.querySelectorAll(".card.drop"), function (el) { if (el !== card) el.classList.remove("drop"); });
    if (card && card.getAttribute("data-id") !== state.linkFrom) card.classList.add("drop");
  });
  world.addEventListener("pointerleave", function () {
    if (state.linkFrom && !state.dragging) Array.prototype.forEach.call(world.querySelectorAll(".card.drop"), function (el) { el.classList.remove("drop"); });
  });

  // ---- 고르기와 펼치기 ----
  function select(sel) {
    if (state.editing && !confirm("고치던 글이 저장되지 않았습니다. 그대로 넘어갈까요?")) return;
    state.editing = false;
    if (!sel || !state.sel || sel.id !== state.sel.id) state.pen = null;
    state.justOpened = !!sel && (!state.sel || sel.id !== state.sel.id || sel.type !== state.sel.type); // 새로 펼칠 때만 움직임을 준다
    state.sel = sel;
    Array.prototype.forEach.call(world.querySelectorAll(".card"), function (el) {
      el.classList.toggle("sel", !!(sel && sel.type === "card" && el.getAttribute("data-id") === sel.id));
      el.classList.toggle("linking", el.getAttribute("data-id") === state.linkFrom);
    });
    showPanel();
    drawLinks(); // 펼치거나 접은 뒤의 카드 크기로 선을 다시 놓는다
  }

  // ---- 여러 장 고르기 ----
  // 누르면 한 장, Shift·⌘/Ctrl 을 누른 채 누르면 넣거나 빼고, Shift 를 누른 채 빈 곳을 끌면 상자로 고른다.
  // 고른 카드는 강조 색 테두리와 체크 표시를 달고, 판 아래 가운데에 고른 카드로 할 일을 모은 띠가 뜬다.
  function isPicked(id) { return state.picked.indexOf(id) >= 0; }
  function paintPicked(ids) {
    Array.prototype.forEach.call(world.querySelectorAll(".card[data-id]"), function (el) {
      el.classList.toggle("picked", ids.indexOf(el.getAttribute("data-id")) >= 0);
    });
  }
  function setPicked(ids) {
    var seen = {};
    state.picked = (ids || []).filter(function (id) { if (seen[id] || !state.byId[id]) return false; seen[id] = true; return true; });
    paintPicked(state.picked);
    pickBar();
  }
  function togglePick(id) {
    setPicked(isPicked(id) ? state.picked.filter(function (x) { return x !== id; }) : state.picked.concat([id]));
    status(state.picked.length ? "카드 " + state.picked.length + "장을 골랐습니다. Shift를 누른 채 누르거나 끌면 더 고릅니다." : "고른 카드가 없습니다.");
  }
  // pickBar 는 고른 카드 띠를 고른 수에 맞춘다. 잇기는 꼭 두 장일 때만 됩니다.
  function pickBar() {
    var n = state.picked.length;
    $("selBar").hidden = !n;
    document.querySelector("main").classList.toggle("selecting", !!n);
    noticeLift();
    if (!n) return;
    $("selCount").textContent = n + "장 고름";
    var two = n === 2;
    $("btnSelLink").disabled = !two;
    $("btnSelLink").title = two ? "먼저 고른 카드에서 나중에 고른 카드로 잇습니다" : "꼭 두 장을 고르면 잇습니다";
  }
  function linkPicked() {
    if (state.picked.length !== 2) { notice("이으려면 카드를 꼭 두 장 골라 주세요."); return; }
    var a = state.picked[0], b = state.picked[1];
    if (linkedTo(a, b)) { notice("두 카드는 이미 이어져 있습니다."); return; }
    act({ op: "link", source: a, target: b }, "「" + title(state.byId[a]) + "」에서 「" + title(state.byId[b]) + "」로 이었습니다.").catch(function () {});
  }
  // removePicked 는 고른 카드를 모두 지운다(확인을 받은 뒤). 한 장씩 차례로 지우고 끝나면 한 번 다시 읽는다.
  function removePicked() {
    var ids = state.picked.filter(function (id) { return state.byId[id]; });
    if (!ids.length) return;
    if (ids.length === 1) { removeCard(state.byId[ids[0]]); return; }
    if (!confirm("고른 카드 " + ids.length + "장을 지울까요? 이 카드들에 이어진 선도 함께 지워집니다.")) return;
    actMany(ids.map(function (id) { return { op: "remove", card: id }; }), "카드 " + ids.length + "장을 지웠습니다.").then(function () {
      if (state.sel && state.sel.type === "card" && !state.byId[state.sel.id]) select(null);
      setPicked([]);
    }).catch(function () {});
  }
  // actMany 는 조작 여러 개를 차례로 보내고 끝나면 한 번만 다시 읽는다(act 와 같은 저장 표시).
  function actMany(bodies, done) {
    if (state.preview) {
      notice("정리한 모습을 미리 보는 중입니다. 이대로 저장하거나 되돌린 뒤에 고쳐 주세요.", true);
      return Promise.reject(new Error("미리보기 중"));
    }
    state.acting++;
    state.inflight++;
    saving(true);
    var before = snapshot(), chain = Promise.resolve();
    bodies.forEach(function (b) { chain = chain.then(function () { return api("POST", "/api/do", b); }); });
    return chain.finally(function () { state.inflight--; }).then(function () {
      return load(false, function () { markFresh(diffSince(before), false); }).then(function () { saving(false); status(done); });
    }).catch(function (e) { saving(false, true); notice(e.message, true); load(false); throw e; });
  }

  // 펼친 것을 모두 접는다(접기는 움직임 없이 바로 한다).
  function closeAll() {
    Array.prototype.slice.call(world.querySelectorAll(".detail, .pop, .card > .x, .card > .ohead")).forEach(function (el) { el.remove(); });
    Array.prototype.forEach.call(world.querySelectorAll(".card.open, .card.animate"), function (el) { el.classList.remove("open", "animate"); el.style.transform = ""; });
    panel = null;
  }
  function closeBtn() {
    return h("button", { type: "button", class: "x", title: "접기 (Esc)", "aria-label": "접기", text: "✕", onclick: function (e) { e.stopPropagation(); select(null); } });
  }
  // pop 은 판 위의 작은 창을 (x, y) 판 좌표에 띄운다.
  function pop(x, y) {
    var el = h("div", { class: "pop box" + (state.justOpened ? " animate" : "") });
    el.style.left = x + "px"; el.style.top = y + "px";
    el.addEventListener("pointerdown", function (e) { e.stopPropagation(); });
    world.appendChild(el);
    return el;
  }
  function finishOpen(el) {
    state.justOpened = false; // 저장 뒤 다시 그릴 때는 움직이지 않는다
    apply();
    drawLinks();
    // 카드가 넓어지는 움직임이 끝난 뒤에 재야 펼친 너비가 잡힌다. 그 전에 재면 오른쪽 끝의 카드가 화면 밖으로 나간다.
    if (el.classList.contains("card") && el.classList.contains("animate")) afterGrow(el, function () { ensureVisible(el, true); });
    else requestAnimationFrame(function () { ensureVisible(el); });
  }
  // afterGrow 는 펼친 카드의 너비 움직임이 끝나면 fn 을 한 번 부른다. 움직임을 줄인 설정이라 끝 알림이 없어도 잠시 뒤 부른다.
  function afterGrow(el, fn) {
    var done = false, timer = 0;
    el._growing = true;
    function go() {
      if (done) return;
      done = true; el._growing = false; clearTimeout(timer); el.removeEventListener("transitionend", on);
      if (el.isConnected && el.classList.contains("open")) { scheduleLinks(); fn(); } // 다 넓어진 크기로 선을 다시 놓는다
    }
    function on(e) { if (e.target === el && e.propertyName === "width") go(); }
    el.addEventListener("transitionend", on);
    timer = setTimeout(go, 320);
  }
  // setPen 은 강조 펜을 들거나 내려놓는다. 펜을 든 동안 펼친 내용 왼쪽에 띠가 보인다.
  function setPen(p) {
    state.pen = p || null;
    Array.prototype.forEach.call(world.querySelectorAll(".ohead .pen"), function (b) { b.setAttribute("aria-pressed", b.classList.contains(state.pen) ? "true" : "false"); });
    if (panel) panel.classList.toggle("pen-on", !!state.pen);
  }
  // removeCard 는 카드를 지운다(확인을 받은 뒤).
  function removeCard(c) {
    if (!confirm("「" + title(c) + "」 카드를 지울까요? 이 카드에 이어진 선도 함께 지워집니다.")) return;
    act({ op: "remove", card: c.card_id }, "카드를 지웠습니다.").then(function () { select(null); }).catch(function () {});
  }
  // openHead 는 펼친 카드의 머리 띠다. [종류][제목] … [형광펜·굵게·지우개][잇기][⋯][✕] 를 한 줄에 모은다.
  // 내용은 그 아래 칸에서 따로 스크롤되므로 머리 띠는 늘 보인다. 빈 곳을 끌면 카드가 움직인다.
  function openHead(c) {
    var k = kindOf(c), col = tintOf(c.card_id);
    var dot = col ? h("span", { class: "mdot", title: c.kind === "memo" ? "이 메모의 색입니다. 이어진 카드에 같은 색이 붙습니다." : "이 색의 메모에 이어진 카드입니다." }) : null;
    if (dot) dot.style.setProperty("--mc", col);
    var memoLike = c.kind === "memo" || webAI(c.kind);
    var ot = h("div", { class: "ot" }, dot, h("span", { class: "k " + k[1], text: k[0] }),
      c.kind === "analyst_view" ? h("span", { class: "aib", text: "웹 AI" }) : null,
      h("b", { text: memoLike ? (firstLine(c.text) || "(빈 메모)") : title(c) }));
    var menu = h("div", { class: "omenu", hidden: "" },
      h("button", { type: "button", class: "danger", text: "카드 지우기 (Delete)", onclick: function () { menu.hidden = true; removeCard(c); } }));
    var more = h("button", { type: "button", title: "더 보기", "aria-label": "더 보기", "aria-haspopup": "true", "aria-expanded": "false", text: "⋯", onclick: function () {
      menu.hidden = !menu.hidden;
      more.setAttribute("aria-expanded", menu.hidden ? "false" : "true");
    } });
    var tools = h("div", { class: "tools2" },
      Object.keys(PEN).map(function (p) {
        return h("button", { type: "button", class: "pen " + p, "aria-pressed": state.pen === p ? "true" : "false", title: "강조 펜: " + PEN[p], text: PEN[p], onclick: function () {
          setPen(state.pen === p ? null : p);
          status(state.pen ? (state.pen === "erase" ? "지울 강조를 누르거나 끌어 고릅니다." : "칠할 글자를 끌어 고르거나, 표의 행·사내 자료의 줄을 누릅니다.") : "강조 펜을 내려놓았습니다.");
        } });
      }),
      h("button", { type: "button", "aria-pressed": state.linkFrom === c.card_id ? "true" : "false", title: "이 카드와 이을 카드를 판에서 고릅니다", text: "잇기", onclick: function () {
        setLinkFrom(state.linkFrom === c.card_id ? null : c.card_id);
        this.setAttribute("aria-pressed", state.linkFrom ? "true" : "false");
        status(state.linkFrom ? "이을 카드를 판에서 눌러 주세요. 빈 곳을 누르거나 Esc 를 누르면 그만둡니다." : "잇기를 그만뒀습니다.");
      } }),
      more, menu, closeBtn());
    return h("div", { class: "ohead" }, ot, tools);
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
    if (state.justOpened) cardEl.classList.add("animate");
    cardEl.classList.add("open");
    cardEl.insertBefore(openHead(c), cardEl.firstChild);
    panel = h("div", { class: "detail box" + (state.justOpened ? " animate" : "") });
    cardEl.appendChild(panel);
    var body = h("div");
    panel.appendChild(body);
    if (c.kind === "memo") {
      readOrEdit(body, c, c.text, "메모 글", "글 고치기", function (t) { return act({ op: "text", target: c.card_id, text: t }, "메모를 고쳤습니다."); }, false);
      if (c.created_by) body.appendChild(h("p", { class: "hint", text: "만든 사람: " + c.created_by }));
    } else {
      if (webAI(c.kind)) {
        body.appendChild(h("div", { class: "text", text: str(c.text) }));
        body.appendChild(h("p", { class: "hint", text: c.kind === "summary"
          ? "telescope 웹 화면의 stella 가 만든 AI 정리입니다. 주장과 근거는 웹 화면에서 볼 수 있고, 여기서는 근거로 쓰지 않습니다."
          : "telescope 웹 화면의 애널리스트 Agent(예측 모델과 AI)가 만든 투자의견 카드의 제목입니다. 모델 기반 참고 의견이며, 의견과 확률은 웹 화면에서 볼 수 있고 여기서는 근거로 쓰지 않습니다." }));
      } else {
        body.appendChild(h("div", { class: "skel", role: "status", "aria-label": "불러오는 중입니다" }, h("i"), h("i"), h("i")));
        content(c.card_id).then(function (j) {
          if (!state.sel || state.sel.id !== c.card_id) return;
          body.textContent = "";
          renderContent(body, c, j);
          paint(body, c);
          if (!cardEl._growing) requestAnimationFrame(function () { ensureVisible(cardEl); }); // 내용이 늦게 와 길어져도 화면 안에 둔다
        }).catch(function (e) {
          if (!state.sel || state.sel.id !== c.card_id) return;
          body.textContent = "";
          body.appendChild(h("p", { class: "hint", text: e.message }));
        });
      }
      var memoBox = h("div");
      panel.appendChild(h("h3", { text: "카드 메모" }));
      panel.appendChild(memoBox);
      readOrEdit(memoBox, c, c.memo, "이 카드에 붙일 메모", c.memo ? "메모 고치기" : "메모 달기", function (t) { return act({ op: "text", target: c.card_id, text: t }, t ? "카드 메모를 저장했습니다." : "카드 메모를 지웠습니다."); }, true);
    }
    linkedList(c);
    panel.appendChild(markBar(c));
    penEvents(panel, c);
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
    ta.addEventListener("keydown", function (e) { // ⌘/Ctrl+Enter 로 저장한다
      if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && !row.hidden && !btn.disabled) { e.preventDefault(); btn.click(); }
    });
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
      var k = kindOf(other);
      return h("li", null, h("a", { text: k[0] + " · " + title(other), onclick: function () { select({ type: "card", id: other.card_id }); } }),
        l.memo ? h("div", { class: "hint", text: "선 메모: " + l.memo }) : null);
    })));
  }

  function linkPanel(id) {
    var l = state.links.filter(function (x) { return x.link_id === id; })[0];
    if (!l) return;
    var a = state.byId[l.source_card_id], b = state.byId[l.target_card_id];
    var pa = a ? center(a) : [0, 0], pb = b ? center(b) : pa, mid = state.linkMid && state.linkMid[id];
    var box = mid ? pop(mid[0], mid[1]) : pop((pa[0] + pb[0]) / 2, (pa[1] + pb[1]) / 2); // 굽은 선의 가운데에 띄운다
    panel = box;
    panel.appendChild(h("button", { type: "button", class: "x", title: "닫기", "aria-label": "닫기", text: "✕", onclick: function () { select(null); } }));
    panel.appendChild(h("h2", { text: "연결" }));
    panel.appendChild(h("ul", null,
      a ? h("li", null, h("a", { text: title(a), onclick: function () { select({ type: "card", id: a.card_id }); } })) : null,
      b ? h("li", null, h("a", { text: title(b), onclick: function () { select({ type: "card", id: b.card_id }); } })) : null));
    panel.appendChild(h("h3", { text: "선 메모" }));
    var memoBox = h("div");
    panel.appendChild(memoBox);
    var touchesSummary = (a && webAI(a.kind)) || (b && webAI(b.kind));
    editor(memoBox, l.memo, "선 메모", function (t) { return act({ op: "text", target: l.link_id, text: t }, t ? "선 메모를 저장했습니다." : "선 메모를 지웠습니다."); }, true);
    if (touchesSummary) panel.appendChild(h("p", { class: "hint", text: "웹 AI 카드에 닿은 선입니다. telescope 페이지였다면 이런 선에는 메모를 달 수 없습니다." }));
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
    var put = h("button", { type: "button", class: "primary", title: "⌘/Ctrl+Enter", text: "판에 올리기", onclick: function () {
      if (!ta.value.trim()) { notice("메모에 쓸 글을 넣어 주세요.", true); return; }
      var p = at;
      put.disabled = true;
      act({ op: "memo", text: ta.value, x: Math.round(p[0]), y: Math.round(p[1]) }, "메모를 올렸습니다.").then(function (j) {
        state.editing = false;
        select(j.card ? { type: "card", id: j.card } : null);
      }).catch(function () { put.disabled = false; });
    } });
    panel.appendChild(h("div", { class: "row" }, put,
      h("button", { type: "button", text: "그만두기", onclick: function () { state.editing = false; select(null); } })));
    ta.addEventListener("input", function () { state.editing = !!ta.value.trim(); });
    ta.addEventListener("keydown", function (e) {
      if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && !put.disabled) { e.preventDefault(); put.click(); }
    });
    finishOpen(box);
    ta.focus();
  }

  // ---- 카드 내용 ----
  // ---- 강조: 카드에서 눈여겨볼 곳을 형광펜이나 굵게로 칠한다 ----
  // 내가 칠한 것(by user)과 stella 가 짚은 것(by stella)을 따로 저장하고, 카드 제목·맛보기·펼친 내용·메모 어디에 있든 같은 글자를 함께 칠한다.
  var PEN = { mark: "형광펜", bold: "굵게", erase: "지우개" };
  var DONE = { mark: "형광펜으로 칠했습니다.", bold: "굵게 표시했습니다." };
  var MAX_MARK = 300;
  function whoName(m) { return m.by === "stella" ? "stella 가 짚음" : "내가 칠함"; }
  function markTip(m) { return whoName(m) + (m.style === "bold" ? " · 굵게" : " · 형광펜") + (m.note ? "\n" + m.note : ""); }
  function markSummary(c) {
    var ms = c.marks || [], ai = ms.filter(function (m) { return m.by === "stella"; }).length;
    return "강조 " + ms.length + "곳" + (ai ? " (stella 가 짚은 곳 " + ai + ")" : "") + ". 펼치면 칠한 곳과 이유가 보입니다.";
  }
  // paint 는 root 안에서 강조한 행·줄에 표시를 달고, 강조한 글자를 칠한다. 이미 칠한 글자는 건드리지 않는다.
  function paint(root, c) {
    var ms = (c && c.marks) || [];
    if (!ms.length || !root) return;
    ms.forEach(function (m) {
      var sel = m.row !== undefined && m.row !== null ? '[data-r="' + Number(m.row) + '"]' : m.line !== undefined && m.line !== null ? '[data-n="' + Number(m.line) + '"]' : "";
      if (!sel) return;
      var list = root.querySelectorAll(sel);
      if (root.matches && root.matches(sel)) list = [root].concat(Array.prototype.slice.call(list));
      Array.prototype.forEach.call(list, function (el) {
        el.classList.add(m.style === "bold" ? "bd" : "mk");
        if (m.by === "stella") el.classList.add("ai");
        el.title = markTip(m);
      });
    });
    var texts = ms.filter(function (m) { return m.text; }).slice().sort(function (a, b) { return b.text.length - a.text.length; });
    if (!texts.length) return;
    // 앞서 칠한 글자를 풀어 글을 한 덩이로 되돌린 뒤 모두 다시 칠한다(칠한 낱말에 걸친 새 강조도 찾도록)
    Array.prototype.slice.call(root.querySelectorAll(".mkx, .bdx")).forEach(function (w) {
      if (!w._mark) return; // 강조 목록의 이름표처럼 칠하기로 만든 것이 아니면 둔다
      var p = w.parentNode;
      p.replaceChild(document.createTextNode(w.textContent), w);
      p.normalize();
    });
    var walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
      acceptNode: function (n) {
        var p = n.parentNode;
        if (!n.data.trim() || !p || p.closest("svg, textarea, button, select, input, .mkx, .bdx, .k, .mkcount, .markbar, .n")) return NodeFilter.FILTER_REJECT;
        return NodeFilter.FILTER_ACCEPT;
      }
    });
    var nodes = [];
    while (walker.nextNode()) nodes.push(walker.currentNode);
    nodes.forEach(function (n) {
      var data = n.data, spans = [];
      texts.forEach(function (m) {
        var re = markRe(m.text);
        if (!re) return;
        for (var x = re.exec(data); x; x = re.exec(data)) {
          var a = x.index, b = a + x[0].length;
          if (b === a) { re.lastIndex++; continue; }
          if (!spans.some(function (s) { return a < s.b && b > s.a; })) spans.push({ a: a, b: b, m: m });
        }
      });
      if (!spans.length) return;
      spans.sort(function (x, y) { return x.a - y.a; });
      var frag = document.createDocumentFragment(), at = 0;
      spans.forEach(function (s) {
        if (s.a > at) frag.appendChild(document.createTextNode(data.slice(at, s.a)));
        var w = h(s.m.style === "bold" ? "b" : "mark", { class: (s.m.style === "bold" ? "bdx" : "mkx") + (s.m.by === "stella" ? " ai" : ""), title: markTip(s.m) });
        w.textContent = data.slice(s.a, s.b);
        w._mark = s.m; // 지우개로 누르면 이 강조 하나만 지운다
        frag.appendChild(w);
        at = s.b;
      });
      if (at < data.length) frag.appendChild(document.createTextNode(data.slice(at)));
      n.parentNode.replaceChild(frag, n);
    });
  }
  // markRe 는 강조한 글자를 찾는 식이다. 줄바꿈과 겹친 빈칸은 하나의 빈칸과 같게 본다.
  function markRe(text) {
    var parts = str(text).trim().split(/\s+/).filter(Boolean);
    if (!parts.length) return null;
    return new RegExp(parts.map(function (p) { return p.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"); }).join("\\s+"), "g");
  }
  function plainMark(m) {
    var o = {};
    ["row", "line", "text", "unit", "where", "style", "note"].forEach(function (k) { if (m[k] !== undefined && m[k] !== null && m[k] !== "") o[k] = m[k]; });
    return o;
  }
  function marksBy(c, by) { return (c.marks || []).filter(function (m) { return (m.by || "user") === by; }).map(plainMark); }
  // saveOps 는 강조를 더하거나 빼는 조작을 차례로 보낸다. 서버가 페이지 잠금 안에서 지금 강조에 더하거나 빼므로,
  // 화면이 아직 다시 읽지 못한 에이전트의 강조를 지우지 않는다.
  var markQ = Promise.resolve();
  function saveOps(c, ops, msg) {
    if (state.editing) { notice("쓰던 메모를 먼저 저장하거나 되돌린 뒤에 칠해 주세요.", true); return markQ; }
    ops = ops.filter(function (o) { return o.marks.length; });
    if (!ops.length) { status("바뀐 강조가 없습니다."); return markQ; }
    ops.forEach(function (o) {
      markQ = markQ.then(function () { return act({ op: "marks", card: c.card_id, by: o.by, mode: o.mode, marks: o.marks }, msg); }).catch(function () {});
    });
    return markQ;
  }
  function sameSpot(m, k, v) { return m[k] !== undefined && m[k] !== null && Number(m[k]) === Number(v); }
  // spot 은 행(row)이나 줄(line)을 지금 고른 펜으로 칠하거나 지운다. 같은 펜으로 다시 누르면 지운다.
  function spot(c, k, v) {
    c = state.byId[c.card_id] || c; // 펼친 뒤 다시 읽은 최신 강조로 판단한다
    var pen = state.pen, o = {};
    o[k] = Number(v);
    if (pen === "erase") {
      saveOps(c, ["user", "stella"].map(function (by) {
        return { by: by, mode: "remove", marks: marksBy(c, by).some(function (m) { return sameSpot(m, k, v); }) ? [o] : [] };
      }), "강조를 지웠습니다.");
      return;
    }
    var had = marksBy(c, "user").filter(function (m) { return sameSpot(m, k, v); })[0];
    if (had && had.style === pen) { saveOps(c, [{ by: "user", mode: "remove", marks: [o] }], "강조를 지웠습니다."); return; }
    o.style = pen;
    saveOps(c, [{ by: "user", mode: "add", marks: [o] }], DONE[pen]);
  }
  // word 는 고른 글자를 칠하거나, 지우개면 그 글자와 겹치는 강조를 지운다.
  function word(c, text) {
    c = state.byId[c.card_id] || c;
    text = text.replace(/\s+/g, " ").trim();
    if (!text) return;
    if (state.pen === "erase") {
      var hit = function (m) { var t = str(m.text).replace(/\s+/g, " ").trim(); return t && (t.indexOf(text) >= 0 || text.indexOf(t) >= 0); };
      saveOps(c, ["user", "stella"].map(function (by) {
        return { by: by, mode: "remove", marks: marksBy(c, by).filter(hit) };
      }), "강조를 지웠습니다.");
      return;
    }
    if (text.length > MAX_MARK) { notice("한 번에 " + MAX_MARK + "자까지 칠할 수 있습니다. 조금 짧게 골라 주세요.", true); return; }
    saveOps(c, [{ by: "user", mode: "add", marks: [{ text: text, style: state.pen }] }], "고른 글자를 " + DONE[state.pen]);
  }
  // markBar 는 펼친 카드 맨 아래의 강조 목록이다(펜은 머리 띠에 있다). 강조가 없을 때만 쓰는 방법을 길게 적는다.
  function markBar(c) {
    var ms = c.marks || [];
    if (!ms.length) return h("div", { class: "markbar" }, h("p", { class: "hint", text: "머리 띠에서 펜을 고른 뒤 글자를 끌어 고르거나 표의 행, 사내 자료의 줄을 누르면 칠합니다. stella 에게 \"근거를 칠해 줘\"라고 하면 stella 도 짚어 둡니다." }));
    var ai = ms.filter(function (m) { return m.by === "stella"; }).length;
    var bar = h("details", { class: "markbar" }, h("summary", { text: "강조 " + ms.length + "곳" + (ai ? " (stella 가 짚은 곳 " + ai + ")" : "") }));
    if (state.marksOpen) bar.open = true;
    bar.addEventListener("toggle", function () { state.marksOpen = bar.open; }); // 저장 뒤 다시 그려도 펼친 채로 둔다
    var raw = state.raw[c.card_id], rows = {};
    ((raw && raw.table && raw.table.rows) || []).forEach(function (r, i) { rows[r.r === undefined || r.r === null ? i : Number(r.r)] = str(r.label); });
    bar.appendChild(h("ul", { class: "marks" }, ms.map(function (m) {
      var what = m.row !== undefined && m.row !== null ? "행 " + (rows[Number(m.row)] || "r" + m.row) : m.line ? m.line + "번째 줄" : "“" + short(m.text, 40) + "”";
      return h("li", { class: m.by === "stella" ? "ai" : null },
        h("span", { class: (m.style === "bold" ? "bdx" : "mkx") + (m.by === "stella" ? " ai" : ""), text: what }),
        h("span", { class: "hint", text: " " + whoName(m) + (m.note ? " · " + m.note : "") }),
        h("button", { type: "button", class: "x", title: "이 강조 지우기", "aria-label": "이 강조 지우기", text: "✕", onclick: function () {
          saveOps(c, [{ by: m.by === "stella" ? "stella" : "user", mode: "remove", marks: [plainMark(m)] }], "강조를 지웠습니다.");
        } }));
    })));
    return bar;
  }
  // blockOf 는 글자가 든 칸(표의 칸, 메모 글, 줄 하나 등)을 찾는다. 칠한 글자 덕에 글이 여러 조각이어도 같은 칸으로 본다.
  function blockOf(n) {
    var el = n && (n.nodeType === 1 ? n : n.parentElement);
    return el ? el.closest("td, th, .text, .ln, .passage, .t, .m, .sum, li, p, pre, .v span") : null;
  }
  // penEvents 는 펼친 카드에서 펜을 든 동안 글자 고르기와 행·줄 누르기를 강조로 바꾼다.
  function penEvents(box, c) {
    box.classList.toggle("pen-on", !!state.pen);
    var marked = false;
    box.addEventListener("mouseup", function (e) {
      if (!state.pen || e.target.closest("textarea, button, select, input, .markbar")) return;
      var s = window.getSelection(), t = s ? s.toString() : "";
      if (e.detail > 1) { if (s) s.removeAllRanges(); marked = true; return; } // 두 번 누르기는 한 번 누른 것으로 본다(행·줄을 칠하고 낱말까지 칠하지 않게)
      if (!t.trim() || !box.contains(s.anchorNode)) return;
      marked = true;
      var rg = s.rangeCount ? s.getRangeAt(0) : null;
      s.removeAllRanges();
      if (rg && blockOf(rg.startContainer) !== blockOf(rg.endContainer) && state.pen !== "erase") {
        notice("한 칸이나 한 글 안의 글자만 칠할 수 있습니다. 표의 여러 칸이나 여러 줄은 행·줄을 눌러 칠해 주세요.", true);
        return;
      }
      word(c, t);
    });
    box.addEventListener("click", function (e) {
      if (marked) { marked = false; return; }
      if (!state.pen || e.target.closest("textarea, button, select, input, .markbar, a")) return;
      var w = state.pen === "erase" && e.target.closest(".mkx, .bdx");
      if (w && box.contains(w) && w._mark) {
        saveOps(c, [{ by: w._mark.by === "stella" ? "stella" : "user", mode: "remove", marks: [plainMark(w._mark)] }], "강조를 지웠습니다.");
        return;
      }
      var r = e.target.closest("[data-r]"), n = e.target.closest("[data-n]");
      if (r && box.contains(r)) spot(c, "row", r.getAttribute("data-r"));
      else if (n && box.contains(n)) spot(c, "line", n.getAttribute("data-n"));
    });
  }
  // readOrEdit 는 글을 칠한 채로 보여 주고, 단추를 누르면 고치는 칸으로 바꾼다. 글이 없으면 바로 쓰는 칸을 연다.
  function readOrEdit(box, c, value, label, btnText, save, allowEmpty) {
    if (!str(value).trim()) { editor(box, value, label, save, allowEmpty); return; }
    var view = h("div", { class: "text" + (c.kind === "memo" ? " memotext" : ""), text: str(value) });
    box.appendChild(view);
    paint(view, c);
    box.appendChild(h("div", { class: "row" }, h("button", { type: "button", text: btnText, onclick: function () {
      box.textContent = "";
      editor(box, value, label, save, allowEmpty);
      var ta = box.querySelector("textarea");
      if (ta) ta.focus();
    } })));
  }

  // ---- 조회 창: 공시 표를 낱말로 바로 찾아 보고 판에 올리며, 회사의 주요 지표를 기간별로 본다 ----
  // 모두 telescope 에서 그때그때 읽는다(같은 것을 2분 안에 다시 보면 stella 가 받아 둔 것을 씁니다).
  var look = { tab: "find", seq: 0, tseq: 0, mseq: 0, timer: 0, keys: null, rerender: null };
  // 회사 목록과 연도 범위는 여기 적어 두지 않고 telescope 가 가진 것을 읽어 온다(loadScope). 읽기 전에는 비어 있다.
  var COMPANIES = [];
  var YEARS = [];
  // ---- 도구 창: 재무제표 조회(look) · 비교(cmp) · 시각화(viz). 한 번에 하나만 연다 ----
  // 넓은 창에서는 판 오른쪽에 붙어 판이 좁아지고, 가운데 폭에서는 판 위에 뜨며, 좁은 창에서는 아래에서 올라온다(app.css).
  var PANELS = { look: "btnLook", cmp: "btnCmp", viz: "btnViz" };
  var panelHide = {};
  var panelClosedAt = 0;
  function panelOpen() { return Object.keys(PANELS).filter(function (n) { return $(n).classList.contains("show"); })[0] || ""; }
  function lookOpen() { return $("look").classList.contains("show"); }
  function openPanel(name, on) {
    Object.keys(PANELS).forEach(function (n) {
      var el = $(n), want = !!on && n === name;
      $(PANELS[n]).setAttribute("aria-pressed", want ? "true" : "false");
      clearTimeout(panelHide[n]);
      if (want) {
        if (el.classList.contains("show")) return;
        el.hidden = false;
        void el.offsetWidth; // 한 번 그린 뒤 미끄러져 들어오게
        el.classList.add("show");
      } else if (on) { // 다른 창으로 바꿀 때는 앞 창을 바로 닫는다(넓은 창에서 두 창이 잠깐 나란히 서지 않게)
        el.classList.remove("show"); el.hidden = true;
      } else if (n === name || el.classList.contains("show")) {
        el.classList.remove("show");
        panelClosedAt = Date.now();
        panelHide[n] = setTimeout(function () { el.hidden = true; }, 220);
      }
    });
    document.querySelector("main").classList.toggle("looking", !!on); // 판 위 띠가 조회 창 머리를 가리지 않게
    noticeLift(); // 도구 창을 열면 고른 카드 띠가 한 줄 위로 올라갈 수 있다
  }
  // closePanel 은 열린 도구 창을 닫고 그 창의 단추로 초점을 돌린다.
  function closePanel() {
    var n = panelOpen();
    if (!n) return false;
    openPanel(n, false);
    $(PANELS[n]).focus();
    return true;
  }
  // openLook 은 조회 창을 열거나 닫는다.
  function openLook(on) {
    openPanel("look", on);
    if (on) lookTab(look.tab);
  }
  // 비교·시각화 창의 내용은 toolFill.cmp / toolFill.viz 가 채운다(ids: 미리 담을 카드 번호, 없으면 빈 배열).
  var toolFill = { cmp: null, viz: null };
  function openTool(name, ids) {
    ids = (ids || state.picked).filter(function (id) { return state.byId[id]; });
    openPanel(name, true);
    if (toolFill[name]) { toolFill[name](ids); return; }
    var body = $(name + "Body");
    body.textContent = "";
    body.appendChild(h("p", { class: "hint", text: ids.length ? "고른 카드 " + ids.length + "장을 담아 엽니다." : "판에서 카드를 고르거나, 이 창에서 값을 골라 시작합니다." }));
  }
  function openCompare(ids) { openTool("cmp", ids); }
  function openViz(ids) { openTool("viz", ids); }
  // panelCover 는 도구 창이 판을 덮는 폭이다. 넓은 창에서는 판이 이미 좁아졌고, 좁은 창의 시트는 아래를 덮으므로 0 이다.
  function panelCover() {
    var n = panelOpen();
    if (!n) return 0;
    return getComputedStyle($(n)).position === "absolute" ? $(n).offsetWidth : 0;
  }
  // freeCenter 는 도구 창에 가리지 않는 판 가운데(판 좌표)다. 아래 시트가 떠 있으면 시트 위쪽 가운데다.
  function freeCenter() {
    var w = board.clientWidth - panelCover(), hgt = board.clientHeight, n = panelOpen();
    if (n && getComputedStyle($(n)).position === "fixed") hgt = Math.max(120, board.getBoundingClientRect().height - $(n).offsetHeight + 40);
    return toWorld(Math.max(w, 300) / 2, hgt / 2);
  }
  function lookCenter() { return freeCenter(); }
  function lookTab(t) {
    look.tab = t;
    $("tabFind").setAttribute("aria-selected", t === "find" ? "true" : "false");
    $("tabMetric").setAttribute("aria-selected", t === "metric" ? "true" : "false");
    $("tabFind").tabIndex = t === "find" ? 0 : -1;
    $("tabMetric").tabIndex = t === "metric" ? 0 : -1;
    $("lookFind").hidden = t !== "find";
    $("lookMetric").hidden = t !== "metric";
    if (t === "find") $("lookQ").focus(); else loadKeys();
  }
  function lookHint(box, text, err) { box.textContent = ""; box.appendChild(h("p", { class: "hint" + (err ? " err" : ""), text: text })); }
  function findSoon() { clearTimeout(look.timer); look.timer = setTimeout(findNow, 350); }
  // lookFilter 는 조회 창에서 고른 회사와 기간입니다.
  function lookFilter() {
    var on = $("lookCo").querySelector('[aria-pressed="true"]');
    return { company: on ? on.getAttribute("data-v") : "", period: periodParam($("lookYear").value, $("lookQtr").value) };
  }
  function setLookCo(v) {
    Array.prototype.forEach.call($("lookCo").querySelectorAll("button"), function (b) { b.setAttribute("aria-pressed", b.getAttribute("data-v") === v ? "true" : "false"); });
  }
  // lookActive 는 지금 걸린 범위를 작은 표시로 보입니다. 고른 것은 ✕ 로 풀고, 검색어에서 읽은 기간은 그렇다고 적습니다.
  function lookActive(j, f) {
    var box = $("lookActive");
    box.textContent = "";
    if (!j) return;
    var chips = [];
    if (j.company) chips.push(h("button", { type: "button", class: "chip on", title: "회사 고르기를 풉니다", text: j.company + " ✕", onclick: function () { setLookCo(""); findNow(); } }));
    var pw = periodWord(j.period);
    if (pw && f.period) chips.push(h("button", { type: "button", class: "chip on", title: "기간 고르기를 풉니다", text: pw + " ✕", onclick: function () { $("lookYear").value = ""; $("lookQtr").value = ""; findNow(); } }));
    else if (pw) chips.push(h("span", { class: "chip on", title: "검색어에서 기간 낱말을 지우면 풀립니다", text: pw + " · 검색어에서 읽음" }));
    chips.forEach(function (c) { box.appendChild(c); });
    var n = (j.tables || []).length;
    if (n) box.appendChild(h("span", { class: "hint", text: "표 " + n + "개" }));
    if (j.dropped > 0) box.appendChild(h("span", { class: "hint", text: "기간이 맞지 않아 뺀 표 " + j.dropped + "개" }));
  }
  function findNow() {
    var q = $("lookQ").value.trim(), my = ++look.seq, list = $("lookList"), f = lookFilter();
    if (q.length < 2 && !f.company && !f.period) { lookActive(null); lookHint(list, "두 글자 이상 치면 바로 찾습니다. 위에서 회사나 기간을 고르거나, 검색어에 연도를 넣어도 좁혀집니다(예: KT 26 리스부채, 2026 1분기 영업이익)."); return; }
    lookHint(list, "찾는 중입니다…");
    var qs = "q=" + encodeURIComponent(q) + (f.company ? "&company=" + encodeURIComponent(f.company) : "") + (f.period ? "&period=" + encodeURIComponent(f.period) : "");
    api("GET", "/api/search?" + qs).then(function (j) {
      if (my !== look.seq) return;
      list.textContent = "";
      lookActive(j, f);
      var ts = j.tables || [];
      if (!ts.length) {
        var tips = ["계정 이름을 짧게 줄여 보세요(예: 영업이익, 리스부채)."];
        if (j.period) tips.push("기간을 '기간 전체'로 두거나 검색어의 연도를 빼 보세요. 오래된 기간은 회사와 표 이름을 함께 넣으면 잘 나옵니다(예: SKT 2023 손익계산서).");
        if (j.company) tips.push("회사를 '전체'로 바꿔 보세요.");
        if (!j.period && !j.company) tips.push("회사 이름이나 표 이름(재무상태표, 손익계산서, 현금흐름표)을 함께 넣어 보세요.");
        list.appendChild(h("p", { class: "hint", text: "맞는 표를 찾지 못했습니다." }));
        list.appendChild(h("ul", { class: "hint tips" }, tips.map(function (t) { return h("li", { text: t }); })));
        if (j.note && j.period) list.appendChild(h("p", { class: "hint", text: j.note }));
        return;
      }
      ts.forEach(function (t) {
        var hits = (t.hits || []).map(function (x) { return x.r; });
        list.appendChild(h("button", { type: "button", class: "hit", onclick: function () {
          Array.prototype.forEach.call(list.querySelectorAll(".hit"), function (b) { b.classList.remove("on"); });
          this.classList.add("on");
          showLookTable(t.tableId, hits);
        } }, h("b", { text: [t.company, t.title].filter(Boolean).join(" · ") }),
          h("div", { class: "hint", text: [t.basis, t.period, t.unit ? "단위 " + t.unit : ""].filter(Boolean).join(" · ") }),
          (t.hits || []).length ? h("div", { class: "hint", text: "맞은 행: " + t.hits.slice(0, 4).map(function (x) { return x.label; }).join(", ") }) : null));
      });
      if (j.note) list.appendChild(h("p", { class: "hint", text: j.note }));
    }).catch(function (e) { if (my === look.seq) { lookActive(null); lookHint(list, e.message, true); } });
  }
  // showLookTable 은 고른 표를 읽어 행과 기간을 골라 판에 올릴 수 있게 보인다.
  function showLookTable(id, hits, label) {
    var box = $("lookTable"), my = ++look.tseq;
    look.rerender = null; // 읽는 동안 단위를 바꿔도 앞의 표를 다시 그리지 않게
    lookTab("find");
    lookHint(box, "표를 읽는 중입니다…");
    box.scrollIntoView({ block: "nearest" });
    api("GET", "/api/table?id=" + encodeURIComponent(id)).then(function (t) {
      if (my !== look.tseq) return;
      var names = t.cols || [], rows = t.rows || [];
      var rowNo = function (r, i) { return r.r === undefined || r.r === null ? i : Number(r.r); };
      var pick = {};
      (hits || []).forEach(function (r) { pick[Number(r)] = true; });
      if (label && !Object.keys(pick).length) rows.forEach(function (r, i) { if (str(r.label).replace(/\s/g, "").indexOf(label) >= 0) pick[rowNo(r, i)] = true; });
      var first = Object.assign({}, pick); // "처음 고른 행" 단추가 되돌릴 자리(검색에 맞은 행이나 지표 이름에 맞은 행)
      var colOn = names.map(function () { return true; });
      function render() {
        box.textContent = "";
        box.appendChild(h("div", { class: "lt" }, h("b", { text: tableTitle(t) || id }),
          h("div", { class: "hint", text: [t.period ? "기준일 " + t.period : "", t.rceptDate ? "접수 " + t.rceptDate : ""].filter(Boolean).join(" · ") })));
        var cols = names.map(function (_, i) { return i; }).filter(function (i) { return colOn[i]; });
        var sc = scaler(t, cols, null);
        var head = h("tr", null, h("th", { text: "계정" }), names.map(function (n, i) {
          var cb = h("input", { type: "checkbox", "aria-label": str(n) + " 열 담기" });
          cb.checked = colOn[i];
          cb.addEventListener("change", function () { colOn[i] = cb.checked; render(); });
          return h("th", null, h("label", null, cb, " " + str(n)));
        }));
        var body = rows.map(function (r, i) {
          var no = rowNo(r, i), cb = h("input", { type: "checkbox", "aria-label": str(r.label) + " 행 담기" });
          cb.checked = !!pick[no];
          var tr = h("tr", { class: pick[no] ? "pick" : null }, h("td", null, h("label", null, cb, " " + str(r.label))),
            names.map(function (_, ci) { return h("td", { class: colOn[ci] ? null : "off", text: sc.fmt((r.values || [])[ci], r.label) }); }));
          cb.addEventListener("change", function () { pick[no] = cb.checked; tr.classList.toggle("pick", cb.checked); count(); });
          return tr;
        });
        box.appendChild(h("p", { class: "hint", text: [t.basis, sc.label ? "단위 " + sc.label : ""].filter(Boolean).join(" · ") }));
        box.appendChild(h("div", { class: "tw" }, h("table", { class: "t" }, h("thead", null, head), h("tbody", null, body))));
        if (t.truncated) box.appendChild(h("p", { class: "hint", text: "표가 길어 앞부분만 읽었습니다." }));
        var add = h("button", { type: "button", class: "primary" });
        function count() {
          var n = Object.keys(pick).filter(function (k) { return pick[k]; }).length;
          add.textContent = n ? "고른 행 " + n + "개를 판에 올리기" : "행을 골라 주세요";
          add.disabled = !n || !cols.length;
        }
        add.addEventListener("click", function () {
          var rs = Object.keys(pick).filter(function (k) { return pick[k]; }).map(Number).sort(function (a, b) { return a - b; });
          var p = lookCenter(); // 조회 창이 열려 있으면 창에 가리지 않는 곳에 올린다
          add.disabled = true;
          act({ op: "table", table: id, rows: rs, cols: cols, x: Math.round(p[0] - cardW() / 2), y: Math.round(p[1] - 40) }, "표를 판에 올렸습니다.")
            .then(function (j) {
              if (!j || !j.card) return;
              select({ type: "card", id: j.card });
              markFresh({ cards: [j.card], links: [], marked: [] }, true);
              var el = world.querySelector('[data-id="' + j.card + '"]');
              if (el) el.classList.add("fresh");
            })
            .catch(function () {}).then(count);
        });
        count();
        box.appendChild(h("div", { class: "row" }, add, Object.keys(first).length ? h("button", { type: "button", text: "처음 고른 행으로", onclick: function () {
          pick = Object.assign({}, first); render();
        } }) : null, h("button", { type: "button", text: "모두 비우기", onclick: function () { pick = {}; render(); } })));
      }
      look.rerender = render;
      render();
    }).catch(function (e) { if (my === look.tseq) lookHint(box, e.message, true); });
  }
  // ---- 주요 지표 ----
  var DEFAULT_KEYS = { rev: 1, op: 1, ni: 1 };
  function loadKeys() {
    if (look.keys) return;
    lookHint($("mKeys"), "지표 목록을 읽는 중입니다…");
    api("GET", "/api/metric-keys").then(function (j) {
      look.keys = (j.metrics || []).filter(function (m) { return m.kind === "flow" || m.kind === "stock"; });
      var box = $("mKeys");
      box.textContent = "";
      look.keys.forEach(function (m) {
        var cb = h("input", { type: "checkbox", value: m.id });
        cb.checked = !!DEFAULT_KEYS[m.id];
        cb.addEventListener("change", runMetrics);
        box.appendChild(h("label", { class: "key", title: m.quarterly ? "분기 값이 있습니다" : "연간 값만 있습니다" }, cb, " " + m.name));
      });
      runMetrics();
    }).catch(function (e) { look.keys = null; lookHint($("mKeys"), e.message, true); });
  }
  function runMetrics() {
    var out = $("mOut"), my = ++look.mseq;
    var keys = Array.prototype.map.call($("mKeys").querySelectorAll("input:checked"), function (x) { return x.value; });
    if (!keys.length) { look.metric = null; lookHint(out, "볼 지표를 하나 이상 골라 주세요."); return; }
    var from = $("mFrom").value.trim(), to = $("mTo").value.trim();
    var q = "company=" + encodeURIComponent($("mCompany").value) + "&metrics=" + encodeURIComponent(keys.join(",")) +
      (from ? "&from=" + encodeURIComponent(from) : "") + (to ? "&to=" + encodeURIComponent(to) : "");
    look.metric = null; // 새로 읽는 동안이나 실패하면 앞의 표를 다시 그리지 않는다
    lookHint(out, "telescope 에서 읽는 중입니다…");
    var company = $("mCompany").value;
    api("GET", "/api/metrics?" + q).then(function (j) {
      if (my !== look.mseq) return;
      look.metric = { j: j, keys: keys, company: company };
      drawMetrics();
    }).catch(function (e) { if (my === look.mseq) lookHint(out, e.message, true); });
  }
  function drawMetrics() {
    var out = $("mOut"), mt = look.metric;
    if (!mt) return;
    var q = $("mPer").value === "q", basis = $("mBasis").value;
    var names = {};
    (look.keys || []).forEach(function (m) { names[m.id] = m.name; });
    var vals = (mt.j.values || []).filter(function (v) { return v.basis === basis && (q ? /Q/.test(v.period) : !/Q/.test(v.period)); });
    var periods = [];
    vals.forEach(function (v) { if (periods.indexOf(v.period) < 0) periods.push(v.period); });
    periods.sort();
    var cell = {};
    vals.forEach(function (v) { cell[v.metric + "|" + v.period] = v; });
    out.textContent = "";
    if (!periods.length) { lookHint(out, q ? "분기 값이 없습니다. 분기 값은 매출·영업이익 등 일부 지표에만 있습니다." : "이 범위에 값이 없습니다."); return; }
    var keys = mt.keys.filter(function (k) { return periods.some(function (p) { return cell[k + "|" + p]; }); });
    var empty = mt.keys.filter(function (k) { return keys.indexOf(k) < 0; }).map(function (k) { return names[k] || k; });
    var t = { unit: "원", rows: keys.map(function (k) { return { label: names[k] || k, values: periods.map(function (p) { var v = cell[k + "|" + p]; return v ? v.value : null; }) }; }) };
    var sc = scaler(t, periods.map(function (_, i) { return i; }), null);
    var head = h("tr", null, h("th", { text: "지표" }), periods.map(function (p) { return h("th", { text: p.replace("Q", " Q") }); }));
    var rows = keys.map(function (k) {
      return h("tr", null, h("td", { text: names[k] || k }), periods.map(function (p) {
        var v = cell[k + "|" + p];
        if (!v) return h("td", { class: "off", text: "" });
        var src = v.tableId || (v.derived && v.derived.inputs && v.derived.inputs[0] && v.derived.inputs[0].tableId);
        var td = h("td", { class: src ? "go" : null, text: sc.fmt(v.value, names[k]) + (v.derived ? "*" : ""),
          title: (v.derived ? "계산한 값: " + str(v.derived.expr) + "\n" : "") + (src ? "누르면 근거 공시 표를 엽니다" : "") });
        if (src) td.addEventListener("click", function () { showLookTable(src, [], str(names[k]).split("(")[0].replace(/\s/g, "")); });
        return td;
      }));
    });
    out.appendChild(h("p", { class: "hint", text: mt.company + " · " + (basis === "separate" ? "별도" : "연결") + " · " + (q ? "분기" : "연간") + (sc.label ? " · 단위 " + sc.label : "") }));
    out.appendChild(h("div", { class: "tw" }, h("table", { class: "t" }, h("thead", null, head), h("tbody", null, rows))));
    if (empty.length) out.appendChild(h("p", { class: "hint", text: (q ? "분기 값이 없어 뺀 지표: " : "이 범위에 값이 없어 뺀 지표: ") + empty.join(", ") }));
    out.appendChild(h("p", { class: "hint", text: "칸을 누르면 그 값이 나온 공시 표를 열어 판에 올릴 수 있습니다. *는 telescope 가 계산한 값(예: 4분기 = 연간 − 3분기 누적)입니다." + (mt.j.note ? " " + mt.j.note : "") }));
  }

  // ---- 비교·시각화 창: 값 고르기, 미리 계산, 판에 올리기 ----
  // 두 창은 같은 틀(값 칸, 제목, 미리보기, 아래 단추 줄)을 쓰고, 무엇을 계산할지만 창마다 다릅니다.
  // 만든 것은 계산 카드(calc)로 저장되며, 카드에는 계산 규격만 담기고 볼 때마다 telescope 에서 값을 다시 읽어 계산합니다.

  // periodParam 은 조회 창의 연도·분기 고르기를 서버에 보낼 기간 글로 바꿉니다. 분기만 고르면 모든 해의 그 분기입니다.
  function periodParam(year, quarter) {
    var y = str(year).trim(), q = str(quarter).trim();
    if (y && q) return y + "Q" + q;
    if (y) return y;
    if (q) return q + "분기";
    return "";
  }
  // periodWord 는 서버가 돌려준 기간("2026", "2026Q3", "Q3")을 읽기 좋은 말로 바꿉니다.
  function periodWord(p) {
    var m = /^(\d{4})?Q([1-4])$/.exec(str(p).trim()), y = /^(\d{4})$/.exec(str(p).trim());
    if (m) return (m[1] ? m[1] + "년 " : "") + m[2] + "분기";
    if (y) return y[1] + "년";
    return "";
  }
  // newSlot 은 값 칸 하나의 처음 모습입니다. 출처는 주요 지표(metric), 고른 표 칸(cell), 직접 넣은 값(number) 가운데 하나입니다.
  function newSlot(src) {
    var y = new Date().getFullYear();
    return { src: src || "metric", metric: "", mname: "", companies: COMPANIES.slice(), from: String(YEARS.length ? Math.max(YEARS[0], YEARS[YEARS.length - 1] - 3) : y - 4), to: String(YEARS.length ? YEARS[YEARS.length - 1] : y - 1),
      freq: "year", basis: "consolidated", cell: null, number: "", unit: "억원", note: "", card: "" };
  }
  // slotName 은 값 칸을 줄 이름과 제목에 쓸 짧은 이름으로 부릅니다.
  function slotName(s) {
    var t = "";
    if (!s) return "";
    if (s.src === "metric") t = s.mname || s.metric || "지표";
    else if (s.src === "cell") t = s.cell && s.cell.rowName ? (s.cell.company ? s.cell.company + " " : "") + s.cell.rowName : "표 칸";
    else t = str(s.note).trim() || "직접 넣은 값";
    t = str(t).replace(/\s+/g, " ").trim();
    return t.length > 18 ? t.slice(0, 18) + "…" : t;
  }
  // varOf 는 값 칸 하나를 계산 규격의 값(vars 의 한 칸)으로 바꿉니다. 덜 고른 것이 있으면 err 에 고칠 것을 적습니다.
  function varOf(s) {
    if (!s) return { err: "값을 골라 주세요." };
    if (s.src === "metric") {
      if (!s.metric) return { err: "지표를 골라 주세요." };
      var cs = (s.companies || []).filter(Boolean);
      if (!cs.length) return { err: "회사를 하나 이상 골라 주세요." };
      if (s.from && s.to && Number(s.from) > Number(s.to)) return { err: "기간의 시작이 끝보다 뒤입니다." };
      var v = { metric: s.metric, companies: cs.slice(), freq: s.freq === "quarter" ? "quarter" : "year" };
      if (s.from) v.from = String(s.from);
      if (s.to) v.to = String(s.to);
      if (s.basis === "separate") v.basis = "separate";
      return { v: v };
    }
    if (s.src === "cell") {
      var c = s.cell;
      if (!c || !c.tableId) return { err: "표를 골라 주세요." };
      if (c.row === null || c.row === undefined || c.row === "" || isNaN(Number(c.row))) return { err: "표에서 행을 골라 주세요." };
      return { v: { cell: { tableId: str(c.tableId), row: Number(c.row), col: Number(c.col) || 0 } } };
    }
    if (s.src === "number") {
      var raw = str(s.number).replace(/[,\s]/g, "");
      var n = raw === "" ? NaN : Number(raw);
      if (!isFinite(n)) return { err: "숫자를 넣어 주세요." };
      var note = str(s.note).trim();
      if (!note) return { err: "직접 넣은 값은 어디서 온 값인지 메모를 꼭 적어 주세요." };
      var out = { number: n, note: note.slice(0, 100) };
      if (s.unit && s.unit !== "없음") out.unit = s.unit;
      return { v: out };
    }
    return { err: "값의 출처를 골라 주세요." };
  }
  // cmpTemplates 는 비교 창의 계산 방법입니다. need 는 필요한 값의 수, series 는 기간이 있는 주요 지표여야 하는지입니다.
  function cmpTemplates() {
    return {
      ratio: { label: "비율", hint: "A 를 B 로 나눈 값을 %로 봅니다(예: 영업이익 ÷ 매출).", need: 2,
        rows: function (a, b) { return [{ name: a + " ÷ " + b, expr: "A / B * 100", format: "percent" }]; } },
      diff: { label: "차이", hint: "A 에서 B 를 뺀 값을 봅니다.", need: 2,
        rows: function (a, b) { return [{ name: a + " − " + b, expr: "A - B" }]; } },
      share: { label: "비중", hint: "A 가 B 에서 차지하는 몫을 %로 봅니다.", need: 2,
        rows: function (a, b) { return [{ name: a + " 비중(" + b + " 대비)", expr: "share(A, B)", format: "percent" }]; } },
      growth: { label: "증감률", hint: "A 가 바로 앞 기간보다 얼마나 늘고 줄었는지 봅니다.", need: 1, series: true,
        rows: function (a) { return [{ name: a, expr: "A" }, { name: a + " 증감률", expr: "growth(A)", format: "percent" }]; } },
      yoy: { label: "전년 대비", hint: "A 를 한 해 앞 같은 기간과 견줍니다. 분기로 보면 작년 같은 분기와 견줍니다.", need: 1, series: true,
        rows: function (a) { return [{ name: a, expr: "A" }, { name: a + " 전년 대비", expr: "yoy(A)", format: "percent" }]; } },
      cagr: { label: "연평균 성장률", hint: "A 의 처음과 마지막 값으로 한 해 평균 몇 %씩 자랐는지 봅니다.", need: 1, series: true,
        rows: function (a) { return [{ name: a, expr: "A" }, { name: a + " 연평균 성장률", expr: "cagr(A)", format: "percent" }]; } },
      custom: { label: "직접 식", hint: "A 와 B 로 식을 직접 씁니다.", need: 0 }
    };
  }
  // cmpTitle 은 비교 창의 기본 제목입니다.
  function cmpTitle(st) {
    var T = cmpTemplates()[st.tpl] || {}, a = slotName(st.slots[0]), b = slotName(st.slots[1]);
    if (st.tpl === "custom") return "직접 식 비교";
    if (T.need === 2) return a + (st.tpl === "diff" ? " − " : st.tpl === "share" ? " 비중 · " : " ÷ ") + b + " 비교";
    return a + " " + T.label + " 비교";
  }
  // cmpSpec 은 비교 창에서 고른 것을 계산 규격으로 만듭니다. 고칠 것이 있으면 err 를 돌려줍니다.
  function cmpSpec(st) {
    var T = cmpTemplates()[st.tpl];
    if (!T) return { err: "무엇을 볼지 골라 주세요." };
    var vars = {}, used = [], rows;
    if (st.tpl === "custom") {
      var expr = str(st.expr).trim();
      if (!expr) return { err: "식을 넣어 주세요(예: (A - B) / B * 100)." };
      if (/\bA\b/.test(expr)) used.push(0);
      if (/\bB\b/.test(expr)) used.push(1);
      if (!used.length) return { err: "식에 A 나 B 를 넣어 주세요." };
      rows = [{ name: (str(st.title).trim() || "직접 식").slice(0, 40), expr: expr }];
      if (st.fmt) rows[0].format = st.fmt;
    } else {
      for (var i = 0; i < T.need; i++) used.push(i);
      if (T.series && (!st.slots[0] || st.slots[0].src !== "metric")) return { err: T.label + "은 기간이 있는 주요 지표로만 냅니다. A 를 주요 지표로 골라 주세요." };
      rows = T.rows(slotName(st.slots[0]), slotName(st.slots[1]));
    }
    for (var k = 0; k < used.length; k++) {
      var L = "AB".charAt(used[k]), r = varOf(st.slots[used[k]]);
      if (r.err) return { err: L + ": " + r.err };
      vars[L] = r.v;
    }
    var spec = { title: (str(st.title).trim() || cmpTitle(st)).slice(0, 80), vars: vars, rows: rows };
    if (st.chart === "none") spec.chart = { type: "none" };
    else {
      var pct = rows.filter(function (x) { return x.format === "percent"; }).length;
      spec.chart = { type: pct && pct < rows.length ? "combo" : "bars" };
    }
    return { spec: spec };
  }
  // vizTitle 은 시각화 창의 기본 제목입니다.
  function vizTitle(st) {
    var names = (st.slots || []).map(slotName).filter(Boolean);
    return (names.length ? names.slice(0, 3).join(" · ") + (names.length > 3 ? " 외" : "") : "값") + " 그림";
  }
  // vizSpec 은 시각화 창에서 고른 값(1~4개)을 그림 규격으로 만듭니다. 값마다 줄 하나이고, 증감률을 함께 고르면 주요 지표마다 증감률 줄을 더합니다(모두 6줄까지).
  function vizSpec(st) {
    var slots = st.slots || [];
    if (!slots.length) return { err: "그릴 값을 하나 이상 골라 주세요." };
    var vars = {}, rows = [], seen = {}, note = "";
    for (var i = 0; i < slots.length && i < 4; i++) {
      var L = "ABCD".charAt(i), r = varOf(slots[i]);
      if (r.err) return { err: "값 " + (i + 1) + ": " + r.err };
      vars[L] = r.v;
      var nm = slotName(slots[i]);
      if (seen[nm]) nm = nm + " (" + (i + 1) + ")";
      seen[nm] = true;
      rows.push({ name: nm, expr: L });
    }
    if (st.growth) {
      var series = rows.filter(function (x, i) { return slots[i].src === "metric"; });
      if (!series.length) note = "증감률은 주요 지표에만 붙습니다.";
      series.forEach(function (x) {
        if (rows.length >= 6) { note = "줄은 6개까지라 증감률은 앞의 값부터 넣었습니다."; return; }
        rows.push({ name: x.name + " 증감률", expr: "growth(" + x.expr + ")", format: "percent" });
      });
    }
    var spec = { title: (str(st.title).trim() || vizTitle(st)).slice(0, 80), vars: vars, rows: rows };
    if (st.chart && st.chart !== "auto") spec.chart = { type: st.chart };
    return { spec: spec, note: note };
  }
  // dashMetric 은 지표 카드(대시보드 칸 "v2:그림:회사:y|q:기준:단위")에서 값 칸에 담을 지표를 짐작합니다. 한 지표로 정해지지 않는 그림은 비웁니다.
  function dashMetric(panel) {
    var p = str(panel).split(":");
    if (p.length !== 6 || p[0] !== "v2") return null;
    var m = { perf_combo: "rev", growth_rev_op: "rev", peer_opm: "op", bs_le: "L", cf_act: "cfo", capex_combo: "capex" }[p[1]];
    if (!m) return null;
    return { metric: m, companies: p[2] ? [p[2]] : [], freq: p[3] === "q" ? "quarter" : "year", basis: p[4] === "separate" ? "separate" : "consolidated" };
  }
  // prefillSlots 는 고른 카드로 값 칸을 미리 채웁니다. 표 카드는 그 표의 칸, 계산 카드는 그 카드가 쓴 첫 지표, 지표 카드는 그 지표입니다.
  function prefillSlots(cards, max) {
    var out = [];
    (cards || []).forEach(function (c) {
      if (!c || out.length >= max) return;
      var s;
      if (c.kind === "table" && c.table_id && !isDocTable(c)) {
        s = newSlot("cell");
        s.cell = { tableId: str(c.table_id), row: c.rows && c.rows.length ? Number(c.rows[0]) : null, col: c.cols && c.cols.length ? Number(c.cols[0]) : 0, rowName: "" };
      } else if (c.kind === "calc" && c.spec && c.spec.vars) {
        var names = Object.keys(c.spec.vars).sort(), mv = null;
        for (var i = 0; i < names.length && !mv; i++) if (c.spec.vars[names[i]] && c.spec.vars[names[i]].metric) mv = c.spec.vars[names[i]];
        if (!mv) return;
        s = newSlot("metric");
        s.metric = mv.metric;
        if (mv.companies && mv.companies.length) s.companies = mv.companies.slice();
        if (mv.from) s.from = str(mv.from).slice(0, 4);
        if (mv.to) s.to = str(mv.to).slice(0, 4);
        s.freq = mv.freq === "quarter" ? "quarter" : "year";
        s.basis = mv.basis === "separate" ? "separate" : "consolidated";
      } else if (c.kind === "dash") {
        var d = dashMetric(c.panel);
        if (!d) return;
        s = newSlot("metric");
        s.metric = d.metric; s.freq = d.freq; s.basis = d.basis;
        if (d.companies.length) s.companies = d.companies;
      } else return;
      s.card = c.card_id;
      out.push(s);
    });
    return out;
  }

  var bld = { keys: null, keysP: null, tables: {}, cmp: null, viz: null };
  var BLD = {
    cmp: { max: 2, done: "✓ 비교 카드를 올렸습니다.", empty: "판에서 표나 지표 카드를 고른 뒤 열면 값이 미리 담깁니다. 여기서 바로 골라도 됩니다." },
    viz: { max: 4, done: "✓ 그림 카드를 올렸습니다.", empty: "그릴 값을 1~4개 고릅니다. 판에서 카드를 고른 뒤 열면 미리 담깁니다." }
  };
  var UNITS = ["원", "천원", "백만원", "억원", "십억원", "조원", "%", "배", "없음"];
  function bldKeys() {
    if (!bld.keysP) bld.keysP = api("GET", "/api/metric-keys").then(function (j) {
      bld.keys = (j.metrics || []).filter(function (m) { return m.kind !== "none"; });
      return bld.keys;
    }).catch(function (e) { bld.keysP = null; throw e; });
    return bld.keysP;
  }
  function keyName(id) {
    var k = (bld.keys || []).filter(function (m) { return m.id === id; })[0];
    return k ? k.name : "";
  }
  function sameIds(a, b) { return (a || []).join("|") === (b || []).join("|"); }
  // bldOpen 은 창을 엽니다. 같은 카드로 다시 열거나 아무 카드도 고르지 않고 열면 고르던 것을 그대로 둡니다.
  // 다른 카드를 골라 열면 그 카드로 새로 채우고, 고치던 것이 있었으면 "이전 설정으로 되돌리기"로 되살릴 수 있게 남겨 둡니다.
  function bldOpen(name, ids) {
    var P = bld[name], old = null;
    if (!P || (ids.length && !sameIds(P.ids, ids))) {
      if (P && P.dirty && !P.busy) old = P;
      var cards = ids.map(function (id) { return state.byId[id]; }).filter(Boolean);
      var slots = prefillSlots(cards, BLD[name].max);
      if (name === "cmp") {
        while (slots.length < 2) slots.push(newSlot("metric"));
        if (!slots[0].metric && slots[0].src === "metric") slots[0].metric = "op";
        if (!slots[1].metric && slots[1].src === "metric") slots[1].metric = "rev";
        var one = slots[0].card && !slots[1].card && slots[0].src === "metric"; // 지표 하나만 담겼으면 그 지표의 전년 대비부터 봅니다
        P = { name: name, ids: ids.slice(), seq: 0, timer: 0, st: { tpl: one ? "yoy" : "ratio", slots: slots, expr: "", fmt: "", chart: "bars", title: "" } };
      } else {
        if (!slots.length) { slots.push(newSlot("metric")); slots[0].metric = "rev"; }
        P = { name: name, ids: ids.slice(), seq: 0, timer: 0, st: { slots: slots, chart: "auto", growth: false, title: "" } };
      }
      if (old) { clearTimeout(old.timer); old.undo = null; P.undo = old; }
      bld[name] = P;
    }
    P.st.slots.forEach(function (s) { if (s.src === "cell" && s.cell && s.cell.tableId) loadTable(P, s.cell.tableId); });
    bldDraw(P);
    bldKeys().then(function () { fillNames(P); if (bld[name] === P) bldDraw(P); }).catch(function (e) { P.keysErr = e.message; if (bld[name] === P) bldDraw(P); });
  }
  // bldRestore 는 다른 카드로 다시 채우기 전의 설정을 되살립니다. 지금 설정을 고쳤으면 그쪽으로 다시 돌아올 수 있게 남깁니다.
  function bldRestore(P) {
    var old = P.undo;
    if (!old || bld[P.name] !== P) return;
    clearTimeout(P.timer);
    P.undo = null;
    old.undo = P.dirty ? P : null;
    old.last = null; // 그사이 판이 바뀌었을 수 있어 미리보기를 다시 계산합니다
    old.ok = false;
    bld[P.name] = old;
    old.st.slots.forEach(function (s) { if (s.src === "cell" && s.cell && s.cell.tableId) loadTable(old, s.cell.tableId); });
    bldDraw(old);
    status("이전 설정으로 되돌렸습니다.");
  }
  function fillNames(P) { P.st.slots.forEach(function (s) { if (s.src === "metric" && s.metric) s.mname = keyName(s.metric) || s.mname; }); }
  // loadTable 은 고른 표 카드의 표를 읽어 행과 열 이름을 고를 수 있게 합니다.
  function loadTable(P, tid) {
    if (bld.tables[tid]) { // 이미 읽은 표면 행·열 이름만 채웁니다
      if (bld.tables[tid].t) P.st.slots.forEach(function (s) { if (s.src === "cell" && s.cell && s.cell.tableId === tid && !s.cell.rowName) cellNames(s); });
      return;
    }
    bld.tables[tid] = { loading: true };
    api("GET", "/api/table?id=" + encodeURIComponent(tid)).then(function (t) {
      bld.tables[tid] = { t: t };
      P.st.slots.forEach(function (s) { if (s.src === "cell" && s.cell && s.cell.tableId === tid) cellNames(s); });
      if (bld[P.name] === P) bldDraw(P);
    }).catch(function (e) { bld.tables[tid] = { err: e.message }; if (bld[P.name] === P) bldDraw(P); });
  }
  function tableRows(t) { return (t.rows || []).map(function (r, i) { return { no: r.r === undefined || r.r === null ? i : Number(r.r), label: str(r.label) }; }); }
  function cellNames(s) {
    var e = bld.tables[s.cell.tableId], t = e && e.t;
    if (!t) return;
    var rs = tableRows(t);
    if (s.cell.row === null || s.cell.row === undefined) s.cell.row = rs.length ? rs[0].no : null;
    var hit = rs.filter(function (r) { return r.no === Number(s.cell.row); })[0];
    s.cell.rowName = hit ? hit.label.trim() : "";
    s.cell.colName = str((t.cols || [])[Number(s.cell.col) || 0]);
    s.cell.tname = tableTitle(t);
    s.cell.company = str(t.company); // 두 회사의 같은 계정을 견줄 때 줄 이름으로 가립니다
  }
  function bldSpec(P) { return P.name === "cmp" ? cmpSpec(P.st) : vizSpec(P.st); }
  function bldTitle(P) { return P.name === "cmp" ? cmpTitle(P.st) : vizTitle(P.st); }

  // seg 는 하나만 고르는 단추 묶음입니다.
  function seg(label, opts, cur, onPick, k) {
    return h("div", { class: "seg", role: "group", "aria-label": label }, opts.map(function (o) {
      return h("button", { type: "button", "data-k": k + ":" + o[0], "aria-pressed": o[0] === cur ? "true" : "false", title: o[2] || null, disabled: o[3] ? "" : null,
        onclick: function () { if (o[0] !== cur) onPick(o[0]); }, text: o[1] });
    }));
  }
  function field(label, el, hint) { return h("label", { class: "fld" }, h("span", { class: "fl", text: label }), el, hint ? h("span", { class: "hint", text: hint }) : null); }
  function yearOptions(sel, cur) {
    var y = new Date().getFullYear();
    for (var i = y; i >= 2019; i--) sel.appendChild(h("option", { value: String(i), text: i + "년" }));
    sel.value = cur;
    return sel;
  }

  // slotEl 은 값 칸 하나(출처 고르기와 그 출처의 입력)입니다.
  function slotEl(P, i, label, removable) {
    var s = P.st.slots[i], k = P.name + i;
    var tables = P.ids.map(function (id) { return state.byId[id]; }).filter(function (c) { return c && c.kind === "table" && !isDocTable(c); }); // 원문 표 칸은 에이전트의 doc_cell 로만 씁니다
    var box = h("fieldset", { class: "slot" });
    box.appendChild(h("legend", null, h("b", { class: "sl", text: label }), h("span", { class: "sn", text: slotName(s) })));
    if (removable) box.appendChild(h("button", { type: "button", class: "x sx", title: "이 값을 뺍니다", "aria-label": label + " 빼기", text: "✕", onclick: function () {
      P.st.slots.splice(i, 1); bldDraw(P);
    } }));
    box.appendChild(seg(label + " 값의 출처", [
      ["metric", "주요 지표", "telescope 의 회사별 주요 지표를 기간별로 씁니다"],
      ["cell", "고른 표 칸", tables.length ? "판에서 고른 표 카드의 칸 하나를 씁니다" : "판에서 표 카드를 고른 뒤 이 창을 열면 쓸 수 있습니다", !tables.length && s.src !== "cell"],
      ["number", "직접 넣은 값", "계획 값처럼 직접 아는 숫자를 씁니다. 어디서 온 값인지 메모를 꼭 적습니다"]
    ], s.src, function (v) {
      s.src = v;
      s.card = ""; // 출처를 바꾸면 처음 담은 카드와는 더 이어지지 않습니다
      if (v === "metric" && !s.metric) { s.metric = "rev"; s.mname = keyName("rev"); }
      if (v === "cell" && !s.cell && tables[0]) { s.cell = { tableId: str(tables[0].table_id), row: tables[0].rows && tables[0].rows.length ? Number(tables[0].rows[0]) : null, col: 0 }; s.card = tables[0].card_id; loadTable(P, s.cell.tableId); cellNames(s); }
      bldDraw(P);
    }, k + "src"));
    var body = h("div", { class: "sb" });
    box.appendChild(body);
    if (s.src === "metric") {
      var ms = h("select", { "aria-label": label + " 지표", "data-k": k + "m" });
      if (!bld.keys) ms.appendChild(h("option", { value: s.metric, text: P.keysErr ? "지표 목록을 읽지 못했습니다" : "지표 목록을 읽는 중입니다…" }));
      else bld.keys.forEach(function (m) { ms.appendChild(h("option", { value: m.id, text: m.name + (m.quarterly ? "" : " (연간만)") })); });
      ms.value = s.metric;
      ms.addEventListener("change", function () { s.metric = ms.value; s.mname = keyName(ms.value); s.card = ""; bldDraw(P); });
      body.appendChild(field("지표", ms, P.keysErr || null));
      body.appendChild(h("div", { class: "fld" }, h("span", { class: "fl", text: "회사" }), h("div", { class: "chips" }, COMPANIES.map(function (co) {
        var on = s.companies.indexOf(co) >= 0;
        return h("button", { type: "button", class: "chip", "data-k": k + "co" + co, "aria-pressed": on ? "true" : "false", text: co, onclick: function () {
          if (on) s.companies = s.companies.filter(function (x) { return x !== co; });
          else s.companies = COMPANIES.filter(function (x) { return x === co || s.companies.indexOf(x) >= 0; });
          bldDraw(P);
        } });
      }))));
      var from = yearOptions(h("select", { "aria-label": label + " 시작 연도", "data-k": k + "f" }), s.from);
      var to = yearOptions(h("select", { "aria-label": label + " 끝 연도", "data-k": k + "t" }), s.to);
      var fq = h("select", { "aria-label": label + " 연간 또는 분기", "data-k": k + "q" }, h("option", { value: "year", text: "연간" }), h("option", { value: "quarter", text: "분기" }));
      fq.value = s.freq;
      var bs = h("select", { "aria-label": label + " 연결 또는 별도", "data-k": k + "b" }, h("option", { value: "consolidated", text: "연결" }), h("option", { value: "separate", text: "별도" }));
      bs.value = s.basis;
      from.addEventListener("change", function () { s.from = from.value; bldChanged(P); });
      to.addEventListener("change", function () { s.to = to.value; bldChanged(P); });
      fq.addEventListener("change", function () { s.freq = fq.value; bldDraw(P); });
      bs.addEventListener("change", function () { s.basis = bs.value; bldChanged(P); });
      var km = (bld.keys || []).filter(function (m) { return m.id === s.metric; })[0];
      body.appendChild(h("div", { class: "fld" }, h("span", { class: "fl", text: "기간" }), h("div", { class: "inl" }, from, " ~ ", to, fq, bs),
        s.freq === "quarter" && km && !km.quarterly ? h("span", { class: "hint warn", text: "이 지표는 분기 값이 없습니다. 연간으로 바꿔 주세요." }) : null,
        s.freq === "quarter" && Number(s.to) - Number(s.from) >= 6 ? h("span", { class: "hint warn", text: "분기는 24개 기간까지입니다. 기간을 6년 안으로 좁혀 주세요." }) : null));
    } else if (s.src === "cell") {
      if (!tables.length) { body.appendChild(h("p", { class: "hint", text: "고른 표 카드가 없습니다. 판에서 표 카드를 고른 뒤 이 창을 다시 열어 주세요." })); return box; }
      var cs = h("select", { "aria-label": label + " 표 카드", "data-k": k + "c" }, tables.map(function (c) {
        return h("option", { value: c.card_id, text: state.titles[c.card_id] || ("공시 표 " + str(c.table_id)) });
      }));
      var cur = tables.filter(function (c) { return s.cell && str(c.table_id) === s.cell.tableId; })[0];
      if (cur) cs.value = cur.card_id;
      cs.addEventListener("change", function () {
        var c = state.byId[cs.value];
        s.card = c.card_id;
        s.cell = { tableId: str(c.table_id), row: c.rows && c.rows.length ? Number(c.rows[0]) : null, col: c.cols && c.cols.length ? Number(c.cols[0]) : 0 };
        loadTable(P, s.cell.tableId); cellNames(s); bldDraw(P);
      });
      body.appendChild(field("표", cs));
      var e = s.cell && bld.tables[s.cell.tableId];
      if (!e || e.loading) body.appendChild(h("p", { class: "hint", text: "표를 읽는 중입니다…" }));
      else if (e.err) body.appendChild(h("p", { class: "hint err", text: e.err }));
      else {
        var picked = {};
        if (cur) (cur.rows || []).forEach(function (r) { picked[Number(r)] = true; });
        var rs = tableRows(e.t);
        var rsel = h("select", { "aria-label": label + " 행", "data-k": k + "r" }, rs.map(function (r) {
          return h("option", { value: String(r.no), text: (picked[r.no] ? "● " : "") + (r.label.trim() || "(이름 없는 행)") });
        }));
        rsel.value = String(s.cell.row);
        var csel = h("select", { "aria-label": label + " 열", "data-k": k + "l" }, (e.t.cols || []).map(function (n, ci) { return h("option", { value: String(ci), text: str(n) }); }));
        csel.value = String(s.cell.col || 0);
        rsel.addEventListener("change", function () { s.cell.row = Number(rsel.value); cellNames(s); bldDraw(P); });
        csel.addEventListener("change", function () { s.cell.col = Number(csel.value); cellNames(s); bldChanged(P); });
        body.appendChild(field("행", rsel, Object.keys(picked).length ? "● 는 카드에서 고른 행입니다." : null));
        body.appendChild(field("열", csel));
      }
    } else {
      var num = h("input", { type: "text", inputmode: "decimal", "aria-label": label + " 숫자", placeholder: "예: 1,250", "data-k": k + "n" });
      num.value = s.number;
      num.addEventListener("input", function () { s.number = num.value; bldChanged(P); });
      var us = h("select", { "aria-label": label + " 단위", "data-k": k + "u" }, UNITS.map(function (u) { return h("option", { value: u, text: u }); }));
      us.value = s.unit || "없음";
      us.addEventListener("change", function () { s.unit = us.value; bldChanged(P); });
      var note = h("input", { type: "text", "aria-label": label + " 메모", maxlength: "100", placeholder: "어디서 온 값인지 (예: 2026 사업계획)", "data-k": k + "o" });
      note.value = s.note;
      note.addEventListener("input", function () { s.note = note.value; bldChanged(P); });
      body.appendChild(h("div", { class: "fld" }, h("span", { class: "fl", text: "값" }), h("div", { class: "inl" }, num, us)));
      body.appendChild(field("메모 (꼭 적기)", note, "직접 넣은 값은 telescope 에서 확인할 수 없어 출처를 함께 남깁니다."));
    }
    return box;
  }

  // bldDraw 는 창 전체를 다시 그립니다. 초점과 스크롤 자리는 그대로 둡니다.
  function bldDraw(P) {
    var body = $(P.name + "Body"), foot = $(P.name + "Foot");
    var focusK = document.activeElement && body.contains(document.activeElement) ? document.activeElement.getAttribute("data-k") : null;
    var top = body.scrollTop, st = P.st;
    body.textContent = "";
    var form = h("div", { class: "bld" });
    body.appendChild(form);
    var docOnly = P.ids.filter(function (id) { return isDocTable(state.byId[id]); }).length;
    form.appendChild(h("p", { class: "hint", text: (P.ids.length ? "고른 카드 " + P.ids.length + "장으로 엽니다. 값 칸에 쓸 수 있는 것은 미리 담았습니다." : BLD[P.name].empty) +
      (docOnly ? " 원문 표 카드 " + docOnly + "장은 여기서 값으로 쓸 수 없어 뺐습니다. 원문 표의 값은 대화에서 계산을 부탁해 주세요." : "") }));
    if (P.undo) form.appendChild(h("p", { class: "hint undo" }, "다른 카드를 골라 새로 채웠습니다. ",
      h("button", { type: "button", class: "linkbtn", "data-k": P.name + "Undo", text: "이전 설정으로 되돌리기", onclick: function () { bldRestore(P); } })));
    if (P.name === "cmp") {
      var T = cmpTemplates();
      form.appendChild(h("div", { class: "fld" }, h("span", { class: "fl", text: "무엇을 볼까요" }),
        seg("계산 방법", Object.keys(T).map(function (k) { return [k, T[k].label, T[k].hint]; }), st.tpl, function (v) { st.tpl = v; bldDraw(P); }, "cmpTpl"),
        h("span", { class: "hint", text: T[st.tpl].hint })));
      if (st.tpl === "custom") {
        var ex = h("input", { type: "text", "aria-label": "식", placeholder: "예: (A - B) / B * 100", "data-k": "cmpExpr", spellcheck: "false" });
        ex.value = st.expr;
        ex.addEventListener("input", function () { st.expr = ex.value; bldChanged(P); });
        var fm = h("select", { "aria-label": "결과 형식", "data-k": "cmpFmt" }, [["", "형식 자동"], ["amount", "금액"], ["percent", "%"], ["number", "숫자"], ["times", "배"]].map(function (o) { return h("option", { value: o[0], text: o[1] }); }));
        fm.value = st.fmt;
        fm.addEventListener("change", function () { st.fmt = fm.value; bldChanged(P); });
        form.appendChild(h("div", { class: "fld" }, h("span", { class: "fl", text: "식" }), h("div", { class: "inl" }, ex, fm),
          h("span", { class: "hint", text: "+ − * / 와 괄호, 함수 growth(A) 전기 대비, yoy(A) 전년 대비, diff(A) 앞 기간과 차이, lag(A, 1) 앞 기간 값, cagr(A) 연평균 성장률, sum(A)·avg(A) 합계·평균, share(A, B) 비중을 씁니다. %는 5% 를 5 로 셉니다." })));
      }
      var need = st.tpl === "custom" ? 2 : T[st.tpl].need;
      for (var i = 0; i < need; i++) form.appendChild(slotEl(P, i, "AB".charAt(i), false));
    } else {
      st.slots.forEach(function (_, i) { form.appendChild(slotEl(P, i, "값 " + (i + 1), st.slots.length > 1)); });
      if (st.slots.length < 4) form.appendChild(h("button", { type: "button", class: "addv", "data-k": "vizAdd", text: "＋ 값 더하기", onclick: function () {
        var last = st.slots[st.slots.length - 1], s = newSlot("metric");
        if (last && last.src === "metric") { s.companies = last.companies.slice(); s.from = last.from; s.to = last.to; s.freq = last.freq; s.basis = last.basis; }
        s.metric = "op"; s.mname = keyName("op");
        st.slots.push(s); bldDraw(P);
      } }));
      form.appendChild(h("div", { class: "fld" }, h("span", { class: "fl", text: "그림" }),
        seg("그림 모양", [["auto", "자동", "금액은 막대, 비율은 선으로 알아서 고릅니다"], ["lines", "선"], ["bars", "막대"], ["combo", "섞음", "금액은 막대, 비율은 선으로 겹쳐 그립니다"]], st.chart, function (v) { st.chart = v; bldDraw(P); }, "vizChart")));
      var gr = h("input", { type: "checkbox", "data-k": "vizGrowth" });
      gr.checked = st.growth;
      gr.addEventListener("change", function () { st.growth = gr.checked; bldChanged(P); });
      form.appendChild(h("label", { class: "chk" }, gr, " 증감률도 함께 그립니다(앞 기간 대비)"));
    }
    var ti = h("input", { type: "text", "aria-label": "카드 제목", maxlength: "80", "data-k": P.name + "Title", placeholder: bldTitle(P) });
    ti.value = st.title;
    ti.addEventListener("input", function () { st.title = ti.value; bldChanged(P); });
    P.titleEl = ti;
    form.appendChild(field("카드 제목", ti, "비워 두면 위의 회색 글이 제목이 됩니다."));
    if (P.name === "cmp") form.appendChild(h("div", { class: "fld" }, h("span", { class: "fl", text: "보기" }),
      seg("보기", [["bars", "막대와 표"], ["none", "표만"]], st.chart, function (v) { st.chart = v; bldDraw(P); }, "cmpChart")));
    if (!P.prev) P.prev = h("div", { class: "prev", "aria-live": "polite" }); // 다시 그려도 미리보기는 그대로 두고, 바뀐 것이 있을 때만 새로 계산합니다
    body.appendChild(h("h3", { class: "ph", text: "미리보기" }));
    body.appendChild(P.prev);
    foot.hidden = false;
    foot.textContent = "";
    P.add = h("button", { type: "button", class: "primary", text: "판에 올리기", onclick: function () { bldSubmit(P); } });
    bldBtn(P);
    P.msg = h("span", { class: "hint fmsg" });
    foot.appendChild(P.add);
    foot.appendChild(h("span", { class: "kbd", text: "⌘/Ctrl+Enter" }));
    foot.appendChild(P.msg);
    body.scrollTop = top;
    if (focusK) { var f = body.querySelector('[data-k="' + focusK + '"]'); if (f) f.focus({ preventScroll: true }); }
    bldChanged(P);
  }
  // bldChanged 는 고른 것이 바뀔 때마다 부릅니다. 400ms 뒤에 미리 계산합니다.
  function bldChanged(P) {
    if (P.titleEl) P.titleEl.placeholder = bldTitle(P);
    var r = bldSpec(P);
    P.msg.textContent = r.note || "";
    if (r.err) {
      clearTimeout(P.timer);
      P.seq++; P.last = null; P.ok = false;
      bldBtn(P);
      P.prev.textContent = "";
      P.prev.appendChild(h("p", { class: "hint", text: r.err }));
      return;
    }
    var key = JSON.stringify(r.spec);
    if (key === P.last) return; // 같은 것을 이미 계산했거나 계산하는 중입니다
    if (key !== P.sent) P.sent = null; // 올린 뒤 한 번이라도 바꾸면 같은 계산도 다시 올릴 수 있습니다
    clearTimeout(P.timer);
    P.last = key;
    P.ok = false;
    bldBtn(P);
    P.prev.classList.add("wait");
    if (!P.prev.firstChild || P.prev.querySelector(".hint:only-child")) { P.prev.textContent = ""; P.prev.appendChild(h("p", { class: "hint", text: "미리 계산하는 중입니다…" })); }
    var my = ++P.seq;
    P.timer = setTimeout(function () {
      api("POST", "/api/calc-preview", { spec: r.spec }).then(function (j) {
        if (my !== P.seq) return;
        P.prev.classList.remove("wait");
        P.prev.textContent = "";
        renderCalc(P.prev, j.calc || {});
        P.ok = true; bldBtn(P);
      }).catch(function (e) {
        if (my !== P.seq) return;
        P.prev.classList.remove("wait");
        P.prev.textContent = "";
        P.prev.appendChild(h("p", { class: "hint err", text: e.message }));
        P.last = null; // 같은 것을 다시 고르면 한 번 더 해 봅니다
      });
    }, 400);
  }
  // bldPlace 는 새 카드를 둘 자리입니다. 고른 카드가 있으면 그 오른쪽, 없으면 창에 가리지 않는 판 가운데입니다.
  function bldPlace(ids) {
    var cs = ids.map(function (id) { return state.byId[id]; }).filter(Boolean), at;
    if (cs.length) {
      var right = -Infinity, topY = Infinity;
      cs.forEach(function (c) { right = Math.max(right, (+c.x || 0) + cardW()); topY = Math.min(topY, +c.y || 0); });
      at = [Math.round(right + 80), Math.round(topY)];
    } else {
      var p = freeCenter();
      at = [Math.round(p[0] - cardW() / 2), Math.round(p[1] - 40)];
    }
    return freeSpot(at, cardW(), 140);
  }
  // freeSpot 은 at 에 w×h 카드를 두면 다른 카드와 겹칠 때, 가까운 곳부터 둘러보며 비어 있는 자리를 찾습니다.
  function freeSpot(at, w, h) {
    var rs = [], m = cardRects(), PAD = 24;
    Object.keys(m).forEach(function (k) { rs.push(m[k]); });
    var clear = function (x, y) {
      return rs.every(function (r) { return x + w + PAD <= r.x || x >= r.x + r.w + PAD || y + h + PAD <= r.y || y >= r.y + r.h + PAD; });
    };
    if (clear(at[0], at[1])) return at;
    for (var ring = 1; ring <= 12; ring++) {
      var s = ring * 60, best = null, bd = Infinity;
      for (var dx = -ring; dx <= ring; dx++) for (var dy = -ring; dy <= ring; dy++) {
        if (Math.max(Math.abs(dx), Math.abs(dy)) !== ring) continue;
        var x = at[0] + dx * 60, y = at[1] + dy * 60, d = Math.abs(dx) * 60 + Math.abs(dy) * 60 + (dx < 0 ? 30 : 0);
        if (d < bd && clear(x, y)) { best = [x, y]; bd = d; }
      }
      if (best) return [Math.round(best[0]), Math.round(best[1])];
    }
    return at;
  }
  // bldFrom 은 새 카드와 이을 카드입니다. 값 칸에 실제로 쓴 카드와, 고른 카드 가운데 메모(질문)입니다.
  function bldFrom(P) {
    var need = P.name === "cmp" ? (P.st.tpl === "custom" ? 2 : cmpTemplates()[P.st.tpl].need) : P.st.slots.length;
    var out = [];
    P.st.slots.slice(0, need).forEach(function (s) {
      var used = s.card && ((s.src === "cell" && s.cell && state.byId[s.card] && str(state.byId[s.card].table_id) === s.cell.tableId) || s.src === "metric");
      if (used && state.byId[s.card] && out.indexOf(s.card) < 0) out.push(s.card);
    });
    P.ids.forEach(function (id) { var c = state.byId[id]; if (c && c.kind === "memo" && out.indexOf(id) < 0) out.push(id); });
    return out;
  }
  // bldBtn 은 "판에 올리기" 단추를 지금 상태에 맞춥니다. 미리 계산이 끝났고, 올리는 중이 아니며, 방금 올린 것과 같지 않아야 누를 수 있습니다.
  function bldBtn(P) {
    if (!P.add) return;
    var dup = !!P.sent && P.sent === P.last;
    P.add.disabled = !P.ok || !!P.busy || dup;
    P.add.title = dup ? "이미 올린 계산입니다" : P.busy ? "올리는 중입니다" : "⌘/Ctrl+Enter";
  }
  function bldSubmit(P) {
    if (P.busy) return; // 올리는 중에 다시 누른 글쇠는 무시합니다
    var r = bldSpec(P);
    if (r.err) { notice(r.err, true); return; }
    if (!P.ok) { notice("미리 계산이 끝난 뒤에 올려 주세요. 오류가 있으면 고친 뒤에 올립니다.", true); return; }
    var key = JSON.stringify(r.spec);
    if (P.sent && P.sent === key) { notice("이미 올린 계산입니다. 값이나 방법을 바꾼 뒤에 다시 올려 주세요."); return; }
    var at = bldPlace(P.ids), from = bldFrom(P);
    P.busy = true; bldBtn(P);
    act({ op: "add_calc", spec: r.spec, x: at[0], y: at[1], from: from }, false).then(function (j) {
      var id = j && (j.card_id || j.card);
      P.sent = key; P.dirty = false; P.undo = null;
      notice(BLD[P.name].done);
      if (!id) return;
      markFresh({ cards: [id], links: j.links || [], marked: [] }, true);
      var el = world.querySelector('[data-id="' + id + '"]');
      if (el) { el.classList.add("fresh"); ensureVisible(el, true); }
    }).catch(function () {}).then(function () { P.busy = false; bldBtn(P); });
  }
  toolFill.cmp = function (ids) { bldOpen("cmp", ids); };
  toolFill.viz = function (ids) { bldOpen("viz", ids); };
  ["cmp", "viz"].forEach(function (n) {
    $(n).addEventListener("keydown", function (e) {
      if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && bld[n]) { e.preventDefault(); if (!e.repeat) bldSubmit(bld[n]); }
    });
    // 사용자가 창 안에서 무엇이든 고치면 기억해 둡니다(다른 카드로 다시 채울 때 되돌릴 수 있게). 코드로 바꾼 값은 이벤트가 나지 않습니다.
    var mark = function (e) {
      if (!bld[n] || (e.target.closest && e.target.closest('[data-k$="Undo"]'))) return;
      if (e.type === "click" && !(e.target.closest && e.target.closest("button"))) return;
      bld[n].dirty = true;
    };
    ["input", "change", "click"].forEach(function (t) { $(n + "Body").addEventListener(t, mark); });
  });

  // ---- 그림(대시보드·비교 카드) ----
  var CHARTY = { dash: 1, compare: 1, chart: 1, calc: 1 };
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
    if (ch.heat && !small) {
      // 주요 지표 전년 대비 증감: 행 = 지표, 열 = 연도. 칸마다 그해 값과 한 해 앞과의 증감을 색의 진하기로 보인다.
      box.appendChild(h("table", { class: "heat" },
        h("thead", null, h("tr", null, [h("th", { text: "" })].concat((ch.heat.head || []).map(function (y) { return h("th", { text: str(y) }); })))),
        h("tbody", null, (ch.heat.rows || []).map(function (r) {
          return h("tr", null, [h("td", { class: "lab", text: str(r.name) + (r.unit ? " (" + r.unit + ")" : "") })].concat((r.cells || []).map(function (x) {
            return h("td", { class: x.ch ? (x.up ? "up" : "down") + " lv" + x.lv : "" }, h("div", { text: str(x.v) || "—" }), x.ch ? h("small", { text: x.ch }) : null);
          })));
        }))));
      box.appendChild(h("p", { class: "hint", text: "칸마다 그해 값과 한 해 앞과의 증감입니다. 금액은 증감률, 비율은 차이(%p)이고, 진할수록 크게 바뀐 것입니다." }));
    } else if (ch.cards && ch.cards.length) {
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
    if (j.calc) return renderCalc(body, j.calc);
    if (j.table) return renderTable(body, c, j.table);
    if (j.doc) return renderDoc(body, j.doc, c, j.focus);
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
    return /주당|\b(EPS|BPS|DPS)\b|주식\s*수|주식의\s*수|발행주식|수\s*\(주\)\s*$|\(%\)\s*$|%\s*$|(율|비율|배수)\s*(\([^)]*\))?\s*$/i.test(l);
  }
  function scaler(t, cols, pick) {
    var base = str(t.unit).replace(/\s/g, ""), mult = WON[base], choice = $("unit").value;
    var plain = { label: str(t.unit), fmt: function (v) { return fmt(v); }, changed: false };
    if (t.doc) return { label: str(t.unit), fmt: function (v) { return str(v); }, changed: false }; // 원문 표는 글자 그대로 둡니다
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
        if (c) refreshSum(c.card_id);
      });
      Array.prototype.forEach.call(world.querySelectorAll(".detail, .pop"), function (box) {
        Array.prototype.forEach.call(box.querySelectorAll("*"), function (n) { if (n._rerender) n._rerender(); });
      });
    } else draw();
    fetchTitles();
    if (look.rerender) look.rerender();
    drawMetrics();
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
      var head = h("tr", null, h("th", { text: t.doc ? str(t.labelHead) : "계정" }), cols.map(function (i) { return h("th", { text: str(names[i]) }); }));
      var rows = (t.rows || []).map(function (r, i) {
        var no = r.r === undefined || r.r === null ? i : Number(r.r);
        if (only && !pick[no]) return null;
        var vals = r.values || [];
        return h("tr", { class: pick[no] && !only ? "pick" : null, "data-r": no }, h("td", { text: str(r.label) }), cols.map(function (ci) { return h("td", { text: sc.fmt(vals[ci], r.label) }); }));
      });
      wrap.appendChild(h("table", { class: t.doc ? "t doc" : "t" }, h("thead", null, head), h("tbody", null, rows)));
      meta.textContent = t.doc
        ? ["원문 표(검산하지 않은 글자 그대로)", t.unit ? "단위 " + t.unit : "", t.note].filter(Boolean).join(" · ")
        : [t.basis, sc.label ? "단위 " + sc.label : "", sc.changed && sc.rawUsed() ? "주당 금액·주식 수·비율 행은 그대로" : ""].filter(Boolean).join(" · ");
      meta.hidden = !meta.textContent;
      if (!only) wrap.appendChild(h("p", { class: "hint", text: "옅은 파란 줄이 이 카드에 고른 행입니다." }));
      paint(wrap, c);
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

  function renderDoc(body, d, c, f) {
    var kinds = { dart: "공시 원문", ir: "IR 자료", prelim: "잠정실적", news: "뉴스" };
    var dl = [["종류", kinds[d.kind] || d.kind], ["회사", d.company], ["발행일", d.date], ["출처", d.publisher]];
    dl.forEach(function (x) { if (x[1]) body.appendChild(h("div", null, h("span", { class: "hint", text: x[0] + "  " }), str(x[1]))); });
    if (d.url && /^https?:\/\//.test(d.url)) body.appendChild(h("div", null, h("span", { class: "hint", text: "원문  " }), h("a", { class: "ext", href: d.url, target: "_blank", rel: "noopener noreferrer", text: d.url })));
    if (f) renderFocus(body, f);
    if (d.summary && (d.summaryNote || f)) body.appendChild(h("p", { class: "hint", text: f
      ? "자동 요약: 문서를 고르는 데 쓰는 요약이라 근거가 아닙니다. 근거는 위의 원문 대목입니다."
      : "자동 요약: telescope 가 적재할 때 모델로 만든 요약입니다. 근거는 원문에서 확인합니다." }));
    if (d.summary) body.appendChild(h("p", { class: "text" + (d.summaryNote || f ? " auto" : ""), text: d.summary }));
    if (d.note) body.appendChild(h("p", { class: "hint", text: d.note }));
    var ps = ((c && c.marks) || []).filter(function (m) { return m.unit && m.text; });
    if (ps.length) {
      body.appendChild(h("h3", { text: "눈여겨볼 원문 대목" }));
      ps.forEach(function (m) {
        body.appendChild(h("div", { class: "passage" }, h("div", { class: "text", text: m.text }),
          h("div", { class: "hint", text: [m.where || m.unit, m.by === "stella" ? "stella 가 짚음" : "내가 칠함", m.note].filter(Boolean).join(" · ") })));
      });
    }
  }

  // renderFocus 는 문서 카드에 담긴 근거 대목을 그 단위의 원문에서 앞뒤와 함께 칠해 보입니다.
  function renderFocus(body, f) {
    body.appendChild(h("h3", { text: "근거 대목 · " + str(f.where || f.unit) }));
    if (f.error) { body.appendChild(h("p", { class: "hint", text: "원문을 읽지 못했습니다: " + f.error })); return; }
    body.appendChild(h("div", { class: "passage focus" }, h("div", { class: "text" }, (f.pieces || []).map(function (p) {
      return p.m ? h("mark", { class: "fq", text: str(p.t) }) : document.createTextNode(str(p.t));
    }))));
    if ((f.missing || []).length) body.appendChild(h("p", { class: "hint warn", text: "원문에서 찾지 못한 구절: " + f.missing.join(" / ") + ". 문서가 다시 적재되었을 수 있습니다." }));
    if (f.reading) body.appendChild(h("p", { class: "hint", text: f.reading }));
    body.appendChild(h("p", { class: "hint", text: "칠한 곳이 stella 가 근거로 고른 구절이고, 앞뒤는 원문 그대로입니다." }));
  }

  // renderCalc 는 계산 카드를 펼친 내용이다: 그림, 표(줄 × 기간, 회사별), 식, 계산에 쓴 값.
  // 숫자는 모두 stella 가 telescope 의 값으로 계산해 읽기 좋게 적어 보낸 글 그대로다.
  function renderCalc(body, k) {
    if (k.svg || k.note) body.appendChild(chartEl({ svg: k.svg, legend: k.legend, sub: k.sub, note: k.note }, false));
    else if (k.sub) body.appendChild(h("p", { class: "hint", text: k.sub }));
    var head = h("tr", null, [h("th", { text: "" })].concat((k.head || []).map(function (l) { return h("th", { text: str(l) }); })));
    var rows = (k.rows || []).map(function (r) {
      return h("tr", null, [h("td", { text: str(r.name) })].concat((r.cells || []).map(function (x) {
        return h("td", { text: str(x.v) || "—", title: (x.cites || []).join(" ") || null });
      })));
    });
    body.appendChild(h("div", { class: "tw" }, h("table", { class: "t" }, h("thead", null, head), h("tbody", null, rows))));
    body.appendChild(h("h3", { text: "식" }));
    body.appendChild(h("ul", { class: "calcx" }, (k.exprs || []).map(function (e) {
      return h("li", null, h("b", { text: str(e.name) }), " = ", h("code", { text: str(e.expr) }));
    })));
    body.appendChild(h("h3", { text: "계산에 쓴 값" }));
    body.appendChild(h("ul", { class: "calcin" }, (k.inputs || []).map(function (x) {
      var where = [x.company, x.label].filter(Boolean).join(" ");
      var src = str(x.source) + (x.cite ? " · " + x.cite : x.tableId ? " · 표 " + x.tableId : "");
      return h("li", null, h("span", { class: "k " + (x.kind === "internal" ? "file" : x.kind === "number" ? "memo" : "other"), text: str(x.badge || x.kind) }),
        h("b", { text: str(x.var) + (where ? " · " + where : "") }), " ", h("span", { text: str(x.v) }),
        src ? h("div", { class: "hint", text: src }) : null);
    })));
    (k.warnings || []).forEach(function (w) { body.appendChild(h("p", { class: "hint warn", text: "주의: " + str(w) })); });
    body.appendChild(h("p", { class: "hint", text: calcSourceNote(k) }));
  }

  // calcSourceNote 는 계산 카드가 값을 어디서 읽는지 실제로 쓴 출처에 맞춰 알린다.
  function calcSourceNote(k) {
    return "카드에는 계산 규격만 있고, 볼 때마다 " + (k.remote ? "telescope 에서 값을 다시 읽어" : "적어 둔 값과 사내 자료로") + " 계산합니다." +
      (k.internal ? " 사내 자료 값은 이 컴퓨터에서만 읽고 telescope 로 보내지 않습니다." : "");
  }

  function renderFile(body, f) {
    var where = (f.lines || []).length ? " 전체 " + f.total + "줄 가운데 " + f.from + "~" + f.to + "줄입니다." : "";
    body.appendChild(h("p", { class: "hint", text: "파일은 볼 때마다 이 컴퓨터의 사내 자료 폴더에서 읽습니다." + where }));
    var pre = h("pre", { class: "lines" });
    (f.lines || []).forEach(function (l) {
      pre.appendChild(h("span", { class: "ln", "data-n": l.n }, h("span", { class: "n", text: ("    " + l.n).slice(-4) + "  " }), str(l.text).replace(/\t/g, "  ") + "\n"));
    });
    body.appendChild(pre);
    if (f.note) body.appendChild(h("p", { class: "hint", text: f.note }));
  }


  // ---- 정리: 기준에 따라 카드를 묶어 다시 놓는다 ----
  var GROUP_KEY = "stella-group", PAD = 18, LABEL = 30, GAP = 14, GROUP_GAP = 40, PER_ROW = 5;
  var KIND_ORDER = ["memo", "table", "doc", "file", "compare", "chart", "dash", "calc", "summary", "analyst_view"];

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
      var fixed = COMPANIES;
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
      out.push({ name: "메모 · " + short(firstLine(m.text), 30), ids: [m.card_id].concat(ev), memo: m.card_id });
    });
    if (lonely.length) out.push({ name: "이어진 근거가 없는 메모", ids: lonely });
    var rest = cards.filter(function (c) { return c.kind !== "memo" && !owner[c.card_id]; });
    rest.sort(function (a, b) { return (KIND_ORDER.indexOf(a.kind) - KIND_ORDER.indexOf(b.kind)) || byPlace(a, b); });
    rest.forEach(function (c) { put("k:" + c.kind, "이어지지 않은 " + (KIND[c.kind] || [c.kind])[0], c.card_id); });
    return out;
  }

  // 정리는 요약과 자세히 가운데 큰 쪽의 크기로 자리를 잡는다. 정리한 뒤 키워 자세히로 바뀌어도 카드끼리 겹치지 않게 하려는 것이다.
  // 두 모양은 판의 class 하나로 갈리므로, 잠깐 바꿔 재고 되돌린다(그리기 전이라 화면에는 보이지 않는다).
  var sizeMemo = null;
  function measureBoth() {
    var out = {}, was = world.classList.contains("lv-sum");
    [false, true].forEach(function (sum) {
      world.classList.toggle("lv-sum", sum);
      Array.prototype.forEach.call(world.querySelectorAll(".card[data-id]"), function (el) {
        var o = out[el.dataset.id] || (out[el.dataset.id] = { w: 0, h: 0 });
        o.w = Math.max(o.w, el.offsetWidth || 0); o.h = Math.max(o.h, el.offsetHeight || 0);
      });
    });
    world.classList.toggle("lv-sum", was);
    return out;
  }
  function heightOf(id) {
    if (sizeMemo && sizeMemo[id]) return sizeMemo[id].h || 70;
    var el = world.querySelector('[data-id="' + id + '"]');
    return el ? el.offsetHeight : 70;
  }
  function layoutW() { return sizeMemo ? CARD_W : cardW(); }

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
        pos[id] = { x: x + PAD + col * (layoutW() + GAP), y: y + LABEL + PAD + colY[col] };
        colY[col] += heightOf(id) + GAP;
        if (k === 0 && cols > 1) colY[1] = colY[0]; // 머리 카드 옆은 비워 둔다
      });
      var w = cols * layoutW() + (cols - 1) * GAP + 2 * PAD;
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
        nodes.push({ id: id, g: gi, w: layoutW(), h: hh, x: (+o.x || 0) + layoutW() / 2, y: (+o.y || 0) + hh / 2 });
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
    var K = layoutW() * 0.55 + sp * 1.4; // 이어진 카드 사이의 알맞은 거리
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
    sizeMemo = measureBoth();
    try { var pos = $("arrStyle").value === "grid" ? gridLayout(gs, sp) : naturalLayout(gs, sp, orig); }
    finally { sizeMemo = null; }
    return { groups: gs, pos: pos };
  }

  // drawFrames 는 묶음 테두리를 그린다. fade 이면 천천히 나타난다(정리해 카드가 미끄러진 뒤).
  function drawFrames(fade) {
    if (state.dragging === "group") return; // 끄는 중인 묶음 이름을 지우지 않게, 끝난 뒤 다시 그린다
    fade = fade === true;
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
        x1 = Math.max(x1, (+c.x || 0) + cardW()); y1 = Math.max(y1, (+c.y || 0) + heightOf(id));
      });
      if (!n) return;
      var label = h("span", { text: g.name + " · " + n + "장", title: "끌면 이 묶음의 카드가 함께 움직입니다" });
      var col = g.memo ? tint.color[g.memo] : ""; // 연결 기준의 메모 묶음은 그 메모의 색으로 두른다
      var el = h("div", { class: "group" + (col ? " tinted" : "") + (fade ? " fadein" : "") }, label);
      if (col) el.style.setProperty("--mc", col);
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
        scheduleLinks();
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
  var ARR_KEY = "stella-arrange"; // 정리 띠에서 고른 기준·모양·간격(이 창을 닫을 때까지 기억)
  function saveArrPrefs() {
    sessionStorage.setItem(ARR_KEY, JSON.stringify({ by: $("arrangeBy").value, style: $("arrStyle").value, gap: $("arrGap").value }));
  }
  function loadArrPrefs() {
    var p = {};
    try { p = JSON.parse(sessionStorage.getItem(ARR_KEY) || "{}") || {}; } catch (e) { p = {}; }
    [["arrangeBy", p.by], ["arrStyle", p.style], ["arrGap", p.gap]].forEach(function (x) {
      var sel = $(x[0]);
      if (x[1] && Array.prototype.some.call(sel.options, function (o) { return o.value === x[1]; })) sel.value = x[1];
    });
  }
  function lockArrange(on) { $("btnArrange").disabled = on; $("btnArrange").setAttribute("aria-pressed", on ? "true" : "false"); }

  // slide 는 카드를 지금 state 의 자리로 미끄러지게 옮긴다. 다 옮긴 뒤 선과 묶음 테두리를 다시 그린다.
  var slideTimer = 0;
  function slide(after) {
    clearTimeout(slideTimer);
    document.body.classList.add("sliding");
    Array.prototype.forEach.call(world.querySelectorAll(".card"), function (el) {
      var c = state.byId[el.getAttribute("data-id")];
      if (c) place(el, c);
    });
    Array.prototype.slice.call(world.querySelectorAll(".group")).forEach(function (el) { el.remove(); }); // 옛 테두리는 먼저 걷는다
    fit(true);
    slideTimer = setTimeout(function () {
      document.body.classList.remove("sliding");
      drawLinks();
      drawFrames(true);
      if (after) after();
    }, 260);
  }

  // startArrange 는 "정리"를 누르면 미리보기를 시작한다. 띠에서 기준·모양·간격을 바꾸면 바로 다시 놓는다.
  function startArrange() {
    if (state.preview || state.arranging || !state.cards.length) return;
    if (state.editing && !confirm("고치던 글이 저장되지 않았습니다. 그대로 정리할까요?")) return;
    state.editing = false;
    setLinkFrom(null);
    select(null); // 펼친 카드의 높이로 재지 않게 접고 시작한다
    if (state.levelPref === "auto") { state.levelForced = true; updateLevel(false); } // 정리는 요약 카드 크기로 놓고 요약으로 보인다
    state.arranging = true;
    lockArrange(true);
    $("arrangeText").textContent = "카드 제목을 다 불러온 뒤 놓습니다…";
    $("btnArrSave").disabled = true;
    $("arrangeBar").hidden = false;
    status("카드 제목을 다 불러온 뒤 정리합니다…");
    // 제목이 들어오면 카드 높이가 바뀌므로, 어느 기준이든 제목을 기다린 뒤 높이를 잰다
    waitTitles(10000).then(function () {
      state.arranging = false;
      if (state.preview || state.gone || $("arrangeBar").hidden) { lockArrange(!!state.preview); return; } // 그사이 되돌렸으면 그만둔다
      var mode = $("arrangeBy").value;
      var orig = {};
      state.cards.forEach(function (c) { orig[c.card_id] = { x: c.x, y: c.y }; });
      state.preview = { mode: mode, style: $("arrStyle").value, gap: $("arrGap").value, orig: orig, base: groups(mode), groups: [], stamp: state.stamp };
      document.body.classList.add("arranging");
      relayout();
      $("btnArrSave").disabled = false;
      status("마음에 들면 이대로 저장을, 아니면 되돌리기를 눌러 주세요. 미리 보는 동안에는 카드를 고칠 수 없습니다.");
    });
  }
  // relayout 은 미리보기 중에 원래 자리에서 다시 놓는다(기준·모양·간격을 바꿨을 때). 기준이 바뀌면 원래 자리로 묶음을 다시 정한다.
  function relayout() {
    var pv = state.preview;
    if (!pv) { saveArrPrefs(); return; }
    if ((pv.moved && !confirm("미리보기에서 옮긴 묶음 자리는 사라지고 새로 놓습니다. 계속할까요?")) ||
        (state.editing && !confirm("고치던 글이 저장되지 않았습니다. 그대로 다시 놓을까요?"))) {
      // 그만두면 띠의 고른 값도 지금 보이는 모습으로 되돌린다
      $("arrangeBy").value = pv.mode; $("arrStyle").value = pv.style; $("arrGap").value = pv.gap;
      return;
    }
    state.editing = false;
    select(null); // 펼친 카드의 높이로 재지 않게 접는다
    pv.moved = false;
    var mode = $("arrangeBy").value;
    if (mode !== pv.mode) {
      state.cards.forEach(function (c) { var o = pv.orig[c.card_id]; if (o) { c.x = o.x; c.y = o.y; } });
      pv.mode = mode;
      pv.base = groups(mode); // 같은 설정이면 늘 같은 모습이 나오게 원래 자리로 묶는다
    }
    var r = computeLayout(pv.mode, pv.orig, pv.base);
    state.cards.forEach(function (c) { if (r.pos[c.card_id]) { c.x = r.pos[c.card_id].x; c.y = r.pos[c.card_id].y; } });
    pv.groups = r.groups;
    pv.style = $("arrStyle").value;
    pv.gap = $("arrGap").value;
    saveArrPrefs();
    $("arrangeText").textContent = MODE_NAME[pv.mode] + " 미리 보는 중입니다. 기준·모양·간격을 바꾸면 바로 다시 놓습니다.";
    slide();
  }
  function endPreview() {
    state.preview = null;
    state.arranging = false;
    $("arrangeBar").hidden = true;
    document.body.classList.remove("arranging");
    lockArrange(false);
  }
  function undoArrange(msg) {
    if (!state.preview) { // 제목을 기다리는 중이면 시작하지 않고 띠만 닫는다
      if (state.arranging) { endPreview(); status("정리를 그만뒀습니다."); }
      return;
    }
    var orig = state.preview.orig;
    state.cards.forEach(function (c) { if (orig[c.card_id]) { c.x = orig[c.card_id].x; c.y = orig[c.card_id].y; } });
    endPreview();
    slide();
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
      saving(true);
      status("자리를 저장하는 중입니다…");
      var chain = Promise.resolve();
      chunks.forEach(function (ch) { chain = chain.then(function () { return api("POST", "/api/do", { op: "arrange", places: ch }); }); });
      return chain.finally(function () { state.inflight--; }).then(function () {
        endPreview();
        state.frameMode = pv.mode;
        setFrames(true);
        return load(false).then(function () {
          saving(false);
          status("카드 " + places.length + "장의 자리를 저장했습니다.");
        });
      }, function (e) {
        endPreview();
        saving(false, true);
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
    loadArrPrefs(); // 정리 띠에서 마지막으로 고른 기준·모양·간격을 앞세운다
  })();
  $("btnArrange").addEventListener("click", startArrange);
  (function () { var u = sessionStorage.getItem(UNIT_KEY); if (u && Array.prototype.some.call($("unit").options, function (o) { return o.value === u; })) $("unit").value = u; })();
  $("unit").addEventListener("change", restyle);
  $("arrangeBy").addEventListener("change", relayout);
  $("arrStyle").addEventListener("change", relayout);
  $("arrGap").addEventListener("change", relayout);
  $("btnArrSave").addEventListener("click", saveArrange);
  $("btnArrUndo").addEventListener("click", function () { undoArrange(); });
  $("btnFrames").addEventListener("click", function () {
    if (!state.frames) state.frameMode = state.frameMode || $("arrangeBy").value;
    setFrames(!state.frames);
  });
  $("btnLinkStop").addEventListener("click", function () { stopLinking(); });
  $("btnMemo").addEventListener("click", function () { select({ type: "new" }); });
  $("emptyMemo").addEventListener("click", function () { select({ type: "new" }); });
  $("btnLook").addEventListener("click", function () { openLook(!lookOpen()); });
  $("emptyLook").addEventListener("click", function () { openLook(true); });
  $("lookClose").addEventListener("click", function () { openLook(false); $("btnLook").focus(); });
  $("btnCmp").addEventListener("click", function () { if (panelOpen() === "cmp") closePanel(); else openCompare(); });
  $("btnViz").addEventListener("click", function () { if (panelOpen() === "viz") closePanel(); else openViz(); });
  $("cmpClose").addEventListener("click", closePanel);
  $("vizClose").addEventListener("click", closePanel);
  ["cmp", "viz"].forEach(function (n) { $(n).addEventListener("wheel", function (e) { e.stopPropagation(); }, { passive: true }); });
  $("btnSelCmp").addEventListener("click", function () { openCompare(state.picked); });
  $("btnSelViz").addEventListener("click", function () { openViz(state.picked); });
  $("btnSelLink").addEventListener("click", linkPicked);
  $("btnSelDel").addEventListener("click", removePicked);
  $("btnSelClear").addEventListener("click", function () { setPicked([]); status("고른 것을 풀었습니다."); });
  // 도움말: 도구줄 아래 끝의 ? 단추로 쓰는 법과 단축키를 펼친다. 밖을 누르거나 Esc 로 닫는다
  function showHelp(on) { $("help").hidden = !on; $("btnHelp").setAttribute("aria-expanded", on ? "true" : "false"); }
  $("btnHelp").addEventListener("click", function () { showHelp($("help").hidden); });
  document.addEventListener("pointerdown", function (e) { if (!$("help").hidden && !e.target.closest("#help, #btnHelp")) showHelp(false); });
  $("tabFind").addEventListener("click", function () { lookTab("find"); });
  $("tabMetric").addEventListener("click", function () { lookTab("metric"); });
  $("lookQ").addEventListener("input", findSoon);
  $("lookQ").addEventListener("keydown", function (e) { if (e.key === "Enter") { clearTimeout(look.timer); findNow(); } });
  // loadScope 는 telescope 가 가진 회사와 연도를 읽어 조회 창의 회사 단추, 연도 고르기, 지표 탭의 기본 기간을 채운다.
  // 읽지 못하면 조금 뒤에 다시 읽는다(로그인이 풀렸거나 서버에 닿지 않을 때).
  function applyScope(sc) {
    COMPANIES = (sc.companies || []).slice();
    YEARS = (sc.years || []).slice();
    var co = $("lookCo"), cur = lookFilter().company;
    Array.prototype.slice.call(co.querySelectorAll('button[data-v]:not([data-v=""])')).forEach(function (b) { co.removeChild(b); });
    COMPANIES.forEach(function (c) { co.appendChild(h("button", { type: "button", "data-v": c, "aria-pressed": c === cur ? "true" : "false", text: c })); });
    var ys = $("lookYear"), keep = ys.value;
    while (ys.options.length > 1) ys.remove(1);
    // 공시는 지표의 마지막 연간 값보다 한 해 앞서 나올 수 있어, 올해까지 고를 수 있게 둔다
    var last = Math.max(YEARS.length ? YEARS[YEARS.length - 1] : 0, new Date().getFullYear()), first = YEARS.length ? YEARS[0] : last;
    for (var i = last; i >= first; i--) ys.appendChild(h("option", { value: String(i), text: i + "년" }));
    ys.value = keep;
    var sel = $("mCompany"), was = sel.value;
    sel.textContent = "";
    COMPANIES.forEach(function (c) { sel.appendChild(h("option", { value: c, text: c })); });
    if (was && COMPANIES.indexOf(was) >= 0) sel.value = was;
    if (!$("mFrom").value && YEARS.length) { $("mFrom").value = String(Math.max(YEARS[0], YEARS[YEARS.length - 1] - 3)); $("mTo").value = String(YEARS[YEARS.length - 1]); }
  }
  function loadScope(tries) {
    api("GET", "/api/scope").then(applyScope).catch(function () {
      if ((tries || 0) < 5) setTimeout(function () { loadScope((tries || 0) + 1); }, 4000);
    });
  }
  $("lookCo").addEventListener("click", function (e) {
    var b = e.target.closest("button");
    if (!b) return;
    setLookCo(b.getAttribute("data-v"));
    clearTimeout(look.timer); findNow();
  });
  ["lookYear", "lookQtr"].forEach(function (id) { $(id).addEventListener("change", function () { clearTimeout(look.timer); findNow(); }); });
  loadScope(0);
  ["mCompany", "mFrom", "mTo"].forEach(function (id) { $(id).addEventListener("change", runMetrics); });
  ["mPer", "mBasis"].forEach(function (id) { $(id).addEventListener("change", drawMetrics); });
  $("look").addEventListener("wheel", function (e) { e.stopPropagation(); }, { passive: true });
  $("btnFit").addEventListener("click", function () { fit(true); });
  loadLevelPref();
  Array.prototype.forEach.call(document.querySelectorAll("#lvSeg [data-lv]"), function (b) {
    b.addEventListener("click", function () { pickLevel(b.getAttribute("data-lv")); });
  });
  $("btnIn").addEventListener("click", function () { zoom(1.2); });
  $("btnOut").addEventListener("click", function () { zoom(1 / 1.2); });
  $("btnZoom").addEventListener("click", function () { zoom(1 / state.view.z); }); // 판 가운데를 기준으로 100% 로
  $("noticeClose").addEventListener("click", hideNotice);
  $("btnReload").addEventListener("click", function () {
    state.content = {}; state.titles = {}; state.snips = {}; state.raw = {}; state.snipKey = {};
    load(false).then(function () { notice("페이지를 다시 읽었습니다."); }).catch(function (e) { notice(e.message, true); });
  });

  // ---- 글쇠 ----
  // Esc 는 한 단계씩 닫는다: 도움말 → 펜 → 잇기 → 도구 창 → 펼친 카드·작은 창 → 고른 카드 → 정리 미리보기.
  // 글 칸 밖에서 N 새 메모, F 조회, C 비교, V 시각화, 0 전체 보기, +/− 확대, Delete 고른(없으면 펼친) 카드 지우기.
  function stopLinking() { setLinkFrom(null); world.querySelectorAll(".ohead [aria-pressed]").forEach(function (b) { if (!b.classList.contains("pen")) b.setAttribute("aria-pressed", "false"); }); status("잇기를 그만뒀습니다."); }
  function escape() {
    var menu = world.querySelector(".omenu:not([hidden])");
    if (menu) { menu.hidden = true; return true; }
    if (!$("help").hidden) { showHelp(false); $("btnHelp").focus(); return true; }
    if (state.pen) { setPen(null); status("강조 펜을 내려놓았습니다."); return true; }
    if (state.linkFrom) { stopLinking(); return true; }
    if (closePanel()) return true;
    if (state.sel) { select(null); return true; }
    if (state.picked.length) { setPicked([]); status("고른 것을 풀었습니다."); return true; }
    if (state.preview || state.arranging) { undoArrange(); return true; }
    return false;
  }
  document.addEventListener("pointerdown", dismissError, true);
  window.addEventListener("resize", function () { if (!$("notice").hidden) noticeLift(); });
  document.addEventListener("keydown", function (e) {
    if (e.isComposing || e.keyCode === 229) return; // 한글을 조합하는 중에는 글쇠로 보지 않는다
    if (e.key !== "Escape" && !e.defaultPrevented) dismissError(e); // 글 칸이 이미 처리한 글쇠(⌘/Ctrl+Enter)가 방금 띄운 알림은 남긴다
    var tag = e.target.tagName;
    // 비교·시각화 창이 열려 있으면 초점이 판에 있어도 ⌘/Ctrl+Enter 로 판에 올린다(창 안의 글쇠는 창이 먼저 받는다)
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && !e.defaultPrevented && tag !== "TEXTAREA") {
      var pn = panelOpen();
      if ((pn === "cmp" || pn === "viz") && bld[pn]) { e.preventDefault(); if (!e.repeat) bldSubmit(bld[pn]); return; }
    }
    if (tag === "TEXTAREA") {
      if (e.key !== "Escape") return;
      if (state.editing) {
        status(state.sel && state.sel.type === "new" ? "판에 올리려면 ⌘/Ctrl+Enter 를, 버리려면 그만두기를 누릅니다." : "저장하려면 ⌘/Ctrl+Enter 를, 버리려면 되돌리기를 누릅니다.");
        return;
      }
      e.preventDefault();
      e.target.blur();
      select(null); // 바뀐 것이 없으면 닫는다
      return;
    }
    if (e.key === "Escape") {
      if ($("notice").classList.contains("show") && $("notice").classList.contains("error") && !state.gone) { hideNotice(); return; }
      if (escape()) e.preventDefault();
      return;
    }
    if (tag === "INPUT" || tag === "SELECT" || (e.target.closest && e.target.closest(".tpanel, #help")) || e.metaKey || e.ctrlKey || e.altKey) return;
    if (state.preview && e.code !== "Digit0" && e.key !== "+" && e.key !== "=" && e.key !== "-") return;
    if (e.code === "KeyN") { e.preventDefault(); select({ type: "new" }); }
    else if (e.code === "KeyF") { e.preventDefault(); look.tab = "find"; openLook(true); }
    else if (e.code === "KeyC") { e.preventDefault(); if (panelOpen() !== "cmp") openCompare(); } // 이미 열려 있으면 고르던 것을 그대로 둔다
    else if (e.code === "KeyV") { e.preventDefault(); if (panelOpen() !== "viz") openViz(); }
    else if (e.key === "0" || e.code === "Digit0" || e.code === "Numpad0") { e.preventDefault(); fit(true); }
    else if (e.key === "+" || e.key === "=" || e.code === "NumpadAdd") { e.preventDefault(); zoom(1.2); }
    else if (e.key === "-" || e.code === "NumpadSubtract") { e.preventDefault(); zoom(1 / 1.2); }
    else if ((e.key === "Delete" || e.key === "Backspace") && state.picked.some(function (id) { return state.byId[id]; })) { e.preventDefault(); removePicked(); }
    else if ((e.key === "Delete" || e.key === "Backspace") && state.sel && state.sel.type === "card" && state.byId[state.sel.id]) { e.preventDefault(); removeCard(state.byId[state.sel.id]); }
  });
  window.addEventListener("beforeunload", function (e) { if (state.editing) { e.preventDefault(); e.returnValue = ""; } });

  // ---- 다른 곳(대화 화면, /view)에서 고친 것을 따라 읽는다 ----
  // 늘어난 카드, 선, 강조를 세어 알리고 잠깐 짚어 보인다. 이 화면이 보낸 조작의 결과에는 하지 않는다.
  function poll() {
    if (document.hidden || state.busy || state.gone || state.inflight || state.preview || state.editing) return; // 쓰던 글이 있으면 다 쓴 뒤에 다시 읽는다
    var acted = state.acting;
    api("GET", "/api/stamp").then(function (j) {
      if (acted !== state.acting) return; // 확인하는 사이에 이 화면이 고쳤다. 그 결과는 이미 다시 읽었다
      if (j.stamp && j.stamp !== state.stamp && !state.busy) {
        state.stamp = j.stamp;
        var before = snapshot(), d = null;
        load(false, function () { d = diffSince(before); markFresh(d, true); }).then(function () {
          var text = d ? changeText(d) : "";
          if (!text) { notice("다른 곳에서 페이지를 고쳐 다시 읽었습니다."); return; }
          var first = d.cards[0] || d.marked[0];
          notice(text, false, false, first ? { label: "보기", fn: function () {
            var el = world.querySelector('[data-id="' + first + '"]');
            if (el) ensureVisible(el, true); // 이미 화면 안이면 판을 옮기지 않는다
          } } : null);
        });
      }
    }).catch(function () {});
  }

  if (!key) {
    $("name").textContent = "이 화면을 열 수 없습니다";
    $("empty").querySelector("b").textContent = "이 화면을 열 수 없습니다";
    $("emptyText").textContent = "stella 에서 페이지 화면을 다시 열어 주세요. 대화 화면에서는 /open 을 입력하고, 터미널에서는 stella page open 을 실행합니다.";
    $("emptyBtns").hidden = true;
    $("empty").hidden = false;
    return;
  }
  load(true).catch(function (e) {
    $("name").textContent = "페이지를 읽지 못했습니다";
    notice(e.message, true);
  });
  pollTimer = setInterval(poll, 2000);
})();
