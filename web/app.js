"use strict";
/* 주가 예측(주관) 화면. 빌드 없이 동작하는 단일 파일.
   흐름: 검색(자동완성) -> Enter -> loading... -> 차트와 예측.
   처음 보는 종목은 POST /api/stocks/{code}/load 로 작업을 시작하고 /api/jobs/{id}를 물어보며 기다린다. */

const app = document.getElementById("app");
let navId = 0;          // 화면을 바꿀 때마다 올려서, 오래된 비동기 작업이 화면을 덮어쓰지 않게 한다
let chart = null;

// ---------------------------------------------------------------- 도구
function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "text") el.textContent = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid == null || kid === false) continue;
    el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return el;
}
const norm = (s) => String(s || "").replace(/\s+/g, "").toLowerCase();
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const won = (n) => (n == null ? "-" : Math.round(n).toLocaleString("ko-KR"));
const sgn = (v, d = 2) => (v == null ? "-" : (v > 0 ? "+" : "") + v.toFixed(d));
const dir = (v) => (v > 0 ? "up" : v < 0 ? "down" : "");
const WD = ["일", "월", "화", "수", "목", "금", "토"];
function fmtDate(iso) {
  if (!iso) return "-";
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  return `${m}/${d}(${WD[new Date(y, m - 1, d).getDay()]})`;
}
function fmtDT(iso) {
  if (!iso) return "-";
  return `${fmtDate(iso)} ${iso.slice(11, 16)}`;
}

async function api(path, options) {
  const res = await fetch(path, options);
  let body = null;
  try { body = await res.json(); } catch (_) { /* 본문이 JSON이 아닐 수 있다 */ }
  if (!res.ok) {
    const err = new Error((body && body.detail) || `요청이 실패했습니다 (${res.status})`);
    err.status = res.status;
    throw err;
  }
  return body;
}

function clearChart() {
  if (chart) { chart.remove(); chart = null; }
}
function setView(...nodes) {
  clearChart();
  app.replaceChildren(...nodes.flat().filter(Boolean));
}

// ---------------------------------------------------------------- 검색 상자
function searchBox({ compact = false } = {}) {
  let items = [], active = -1, seq = 0, timer = null;
  const mode = h("select", { "aria-label": "검색 기준" }, h("option", { value: "name" }, "종목명"), h("option", { value: "code" }, "종목코드"));
  const input = h("input", { type: "search", placeholder: "종목명을 입력하세요", autocomplete: "off", spellcheck: "false", "aria-label": "검색어" });
  const list = h("ul", { class: "suggest", role: "listbox", hidden: true });
  const hint = h("div", { class: "hint" });
  const form = h("form", { class: "search", onsubmit: (e) => e.preventDefault() },
    h("div", { class: "row" }, mode, input, h("button", { class: "go", type: "submit" }, "조회")), list, hint);

  const filtered = (rows, q) => {
    const qn = norm(q);
    return rows.filter((i) => (mode.value === "code" ? i.code.toLowerCase().startsWith(qn) : norm(i.name).includes(qn)));
  };
  const hide = () => { list.hidden = true; active = -1; };
  const paint = () => {
    list.replaceChildren(...items.map((it, idx) => h("li", {
      class: (idx === active ? "on " : "") + it.state, role: "option",
      onmousedown: (e) => { e.preventDefault(); choose(it); },
    }, h("span", { class: "nm" }, it.name), h("span", { class: "meta" }, `${it.code} · ${it.market}`),
      it.state === "available" ? h("span", { class: "tag" }, "처음 조회") : it.state === "unsupported" ? h("span", { class: "tag" }, "지원 안 함") : null)));
    list.hidden = items.length === 0;
  };
  async function refresh() {
    const q = input.value.trim();
    const my = ++seq;
    if (!q) { items = []; hide(); hint.textContent = ""; return; }
    try {
      const body = await api(`/api/search?q=${encodeURIComponent(q)}&limit=15`);
      if (my !== seq) return;                              // 더 새로운 검색이 이미 나갔다
      items = filtered(body.items, q).slice(0, 10);
      active = -1;
      paint();
      hint.textContent = items.length ? "" : mode.value === "name" && /^\d+$/.test(q) ? "숫자는 왼쪽 선택을 '종목코드'로 바꿔 검색하세요." : "검색 결과가 없습니다.";
    } catch (err) {
      if (my === seq) hint.textContent = "검색하지 못했습니다: " + err.message;
    }
  }
  function choose(it) { hide(); input.blur(); location.hash = `#/stock/${it.code}`; }

  input.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(refresh, 150); });
  input.addEventListener("blur", () => setTimeout(hide, 120));
  input.addEventListener("focus", () => { if (items.length) list.hidden = false; });
  mode.addEventListener("change", () => {
    input.placeholder = mode.value === "code" ? "종목코드 6자리를 입력하세요" : "종목명을 입력하세요";
    refresh();
  });
  input.addEventListener("keydown", async (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      if (!items.length) return;
      e.preventDefault();
      active = (active + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
      paint();
    } else if (e.key === "Escape") {
      hide();
    } else if (e.key === "Enter") {
      e.preventDefault();
      clearTimeout(timer);
      if (active >= 0 && items[active]) return choose(items[active]);
      await refresh();                                     // 방금 친 글자까지 반영한 결과로 고른다
      if (items[0]) choose(items[0]);
    }
  });
  form.addEventListener("submit", () => input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter" })));
  return h("div", { class: compact ? "compact" : "" }, form);
}

// ---------------------------------------------------------------- 화면: 처음
function showHome() {
  const box = searchBox();
  setView(h("section", { class: "hero" }, h("h1", { text: "다음 거래일 주가 예측" }),
    h("p", { text: "종목명이나 종목코드로 검색하면 일봉 차트와 다음 거래일 예상 수익률을 보여줍니다." }), box));
  box.querySelector("input").focus();
}

// ---------------------------------------------------------------- 화면: 로딩과 안내
function showLoading(text, sub) {
  const subEl = h("div", { class: "sub-msg" }, sub || "");
  setView(h("section", { class: "loading", "aria-live": "polite" }, h("div", { class: "big" }, "loading", h("span", { class: "dots" })), h("div", {}, text || ""), subEl));
  return (t) => { subEl.textContent = t; };
}
function showNotice(title, message, actions = []) {
  setView(searchBox({ compact: true }), h("section", { class: "notice" }, h("h2", { text: title }), h("p", { class: "muted", text: message }),
    actions.map((a) => h("button", { class: "btn", onclick: a.onclick }, a.label))));
}

// ---------------------------------------------------------------- 작업(종목 편입) 기다리기
async function runLoad(code, my, setSub) {
  let job = await api(`/api/stocks/${code}/load`, { method: "POST" });
  const started = Date.now();
  while (!job.finished) {
    if (my !== navId) return null;
    if (Date.now() - started > 180000) throw new Error("시간이 오래 걸리고 있습니다. 잠시 뒤 다시 시도해 주세요.");
    setSub(`${Math.round((Date.now() - started) / 1000)}초 경과`);
    await sleep(1000);
    job = await api(`/api/jobs/${job.id}`);
  }
  return my === navId ? job : null;
}

// ---------------------------------------------------------------- 화면: 종목
async function showStock(code) {
  const my = ++navId;
  const setSub = showLoading("데이터를 불러오는 중입니다");
  try {
    let view = await api(`/api/stocks/${encodeURIComponent(code)}?days=500`);
    if (my !== navId) return;
    let note = "";
    const needsLoad = view.stock.state === "available";
    const needsPrediction = view.stock.state === "ready" && view.status.is_open && view.prediction.kind !== "current";
    if (needsLoad || needsPrediction) {
      setSub(needsLoad ? "처음 조회하는 종목입니다. 일봉을 받아 오는 중입니다" : "이번 예측을 만드는 중입니다");
      const job = await runLoad(code, my, setSub);
      if (!job) return;
      if (job.status === "unsupported") return showNotice(`${view.stock.name} (${code})`, job.message || "지원하지 않는 종목입니다.", [{ label: "처음으로", onclick: () => (location.hash = "#/") }]);
      if (job.status === "failed" && needsLoad) return showNotice("데이터를 가져오지 못했습니다", job.message, [{ label: "다시 시도", onclick: () => showStock(code) }]);
      if (job.status !== "done") note = job.message;
      else if (/예측 보류/.test(job.message)) note = job.message;
      view = await api(`/api/stocks/${encodeURIComponent(code)}?days=500`);
      if (my !== navId) return;
    }
    if (view.stock.state === "unsupported") {
      return showNotice(`${view.stock.name} (${code})`, "지원하지 않는 종목입니다(ETF, 우선주, 상장폐지, 신규 상장 등).", [{ label: "처음으로", onclick: () => (location.hash = "#/") }]);
    }
    renderStock(view, note);
  } catch (err) {
    if (my !== navId) return;
    if (err.status === 404) showNotice("존재하지 않는 종목입니다", `종목코드 ${code}를 찾을 수 없습니다.`, [{ label: "처음으로", onclick: () => (location.hash = "#/") }]);
    else showNotice("불러오지 못했습니다", err.message, [{ label: "다시 시도", onclick: () => showStock(code) }]);
  }
}

function statusBanner(status, pred) {
  if (status.is_open && status.window) {
    const w = status.window;
    return h("div", { class: "banner open" }, `예측 구간이 열려 있습니다 · 대상일 ${fmtDate(w.target_date)} · ${fmtDT(w.start)} ~ ${fmtDT(w.end)}`);
  }
  return h("div", { class: "banner wait" }, `지금은 예측 대기 시간입니다. 새 예측은 ${fmtDT(status.next_open_at)}에 열리며, 그때까지는 직전 예측을 읽기만 할 수 있습니다.`);
}

function renderStock(view, note) {
  const { stock, status, candles, prediction: p, history } = view;
  const last = candles[candles.length - 1], prev = candles[candles.length - 2];
  const chg = last && prev ? ((last.close / prev.close - 1) * 100) : null;
  const chartEl = h("div", { id: "chart" });
  const maPanel = h("div", { class: "ma-panel" });
  setView(
    searchBox({ compact: true }),
    h("div", { class: "head" }, h("h1", { text: stock.name }), h("span", { class: "muted", text: stock.code }), h("span", { class: "badge", text: stock.market })),
    h("div", { class: "sub" }, last ? [`${fmtDate(last.time)} 종가 `, h("b", {}, won(last.close)), "원 ", chg == null ? null : h("span", { class: "chg " + dir(chg) }, `(${sgn(chg)}%)`)] : "일봉이 없습니다"),
    statusBanner(status, p),
    note ? h("div", { class: "banner wait", text: note }) : null,
    h("div", { class: "card" }, h("h2", { text: "일봉 차트" }), h("div", { class: "chart-wrap" }, chartEl, maPanel)),
    predictionCard(p, status),
    p.components ? componentsCard(p) : null,
    historyCard(history),
  );
  drawChart(chartEl, candles, p, maPanel);
}

// ---------------------------------------------------------------- 예측 카드
function predictionCard(p, status) {
  if (p.kind === "none") {
    return h("div", { class: "card" }, h("h2", { text: "다음 거래일 예측" }), h("p", { class: "muted", text: "보여줄 예측이 아직 없습니다. 예측 구간이 열려 있을 때 조회하면 만들어집니다." }));
  }
  const readonly = p.readonly;
  const expected = p.base_close * (1 + p.pred_return_pct / 100);
  const title = readonly ? "직전 예측" : "다음 거래일 예측";
  const roTag = readonly ? h("span", { class: "tagro", text: status.is_open ? "새 예측 준비 중 · 읽기 전용" : "대기 중 · 읽기 전용" }) : null;
  const settled = p.actual_close != null;
  return h("div", { class: "card" + (readonly ? " ro" : "") },
    h("h2", {}, `${title} · 대상일 ${fmtDate(p.target_date)}`, roTag),
    h("div", { class: "pred-top" },
      h("div", { class: "stat" }, h("div", { class: "k", text: "예상 수익률" }), h("div", { class: "v " + dir(p.pred_return_pct) }, `${sgn(p.pred_return_pct, 2)}%`)),
      h("div", { class: "stat" }, h("div", { class: "k", text: "상승 확률" }), h("div", { class: "v" }, p.up_prob == null ? "-" : `${(p.up_prob * 100).toFixed(1)}%`)),
      h("div", { class: "stat" }, h("div", { class: "k", text: "예상 가격(범위)" }), h("div", { class: "v" }, won(expected), h("small", {}, "원")),
        h("div", { class: "muted", text: p.price_low == null ? "" : `${won(p.price_low)} ~ ${won(p.price_high)}` }))),
    h("div", { class: "muted", text: `기준일 ${fmtDate(p.base_date)} 종가 ${won(p.base_close)}원 · 모델 ${p.version}` }),
    p.model_note ? h("div", { class: "note", text: p.model_note }) : null,
    settled ? h("div", { class: "result" }, `실제 결과: 종가 ${won(p.actual_close)}원 (${sgn(p.actual_return_pct, 2)}%) · `, h("span", { class: "hit " + (p.hit ? "y" : "n") }, p.hit ? "적중" : "빗나감")) : null);
}

function componentsCard(p) {
  const rows = p.components;
  const maxAbs = Math.max(...rows.map((c) => Math.abs(c.contribution)), 1e-9);
  const cells = [];
  for (const c of rows) {
    const w = (Math.abs(c.contribution) / maxAbs) * 38;         // 한쪽 최대 38%(숫자 라벨 자리를 남긴다)
    const pos = c.contribution >= 0;
    const label = h("div", { class: "lab" }, c.label, h("small", {}, c.score == null ? "" : `점수 ${c.score.toFixed(2)} × 가중치 ${c.weight}`));
    const val = h("b", { style: pos ? `left:calc(50% + ${w + 1}%)` : `right:calc(50% + ${w + 1}%)` }, `${sgn(c.contribution, 3)}`);
    cells.push(label, h("div", { class: "bar" }, h("i", { class: pos ? "pos" : "neg", style: `width:${w}%` }), val));
  }
  return h("div", { class: "card" + (p.readonly ? " ro" : "") }, h("h2", { text: "예측에 영향을 준 요소 (%p)" }), h("div", { class: "comp" }, cells),
    h("p", { class: "muted", text: "각 요소의 점수에 가중치를 곱한 값입니다. 합계가 예상 수익률이며, 가중치는 모델 버전마다 다릅니다(v1은 미국 증시 영향 하나만 사용)." }));
}

function historyCard(hs) {
  if (!hs.items.length) {
    return h("div", { class: "card" }, h("h2", { text: "적중 기록" }), h("p", { class: "muted", text: "아직 결과가 확정된 예측이 없습니다. 예측한 날의 종가가 확정되면 이곳에 쌓입니다." }));
  }
  const rate = hs.hit_rate == null ? "-" : `${(hs.hit_rate * 100).toFixed(0)}%`;
  return h("div", { class: "card" }, h("h2", { text: "적중 기록" }),
    h("p", {}, `최근 ${hs.settled}건 중 `, h("b", {}, `${hs.hits}건`), ` 적중 (${rate}) `, h("span", { class: "muted", text: "· 방향(오름·내림)이 맞으면 적중" })),
    h("table", {}, h("thead", {}, h("tr", {}, ["대상일", "예상", "실제", "결과"].map((t) => h("th", { text: t })))),
      h("tbody", {}, hs.items.map((r) => h("tr", {}, h("td", { text: fmtDate(r.target_date) }),
        h("td", { class: dir(r.pred_return_pct) }, `${sgn(r.pred_return_pct)}%`), h("td", { class: dir(r.actual_return_pct) }, `${sgn(r.actual_return_pct)}%`),
        h("td", { class: "hit " + (r.hit ? "y" : "n") }, r.hit ? "적중" : "빗나감"))))));
}

// ---------------------------------------------------------------- 차트
// 이동평균선: 종가의 단순 이동평균(점수 계산과 같은 정의). 기간이 모자란 앞부분은 그리지 않는다.
const MA_LINES = [
  { days: 7, cssVar: "--ma7" }, { days: 14, cssVar: "--ma14" }, { days: 30, cssVar: "--ma30" }, { days: 120, cssVar: "--ma120" },
];
const MA_STORE_KEY = "stock.maVisible";

function loadMaVisible() {
  const all = Object.fromEntries(MA_LINES.map((m) => [m.days, true]));
  try {
    const saved = JSON.parse(localStorage.getItem(MA_STORE_KEY) || "null");
    if (saved && typeof saved === "object") for (const m of MA_LINES) if (typeof saved[m.days] === "boolean") all[m.days] = saved[m.days];
  } catch (e) { /* 저장소를 못 읽으면 기본값(모두 표시) */ }
  return all;
}
function saveMaVisible(state) {
  try { localStorage.setItem(MA_STORE_KEY, JSON.stringify(state)); } catch (e) { /* 저장 실패는 무시 */ }
}
function movingAverage(candles, days) {
  const out = [];
  let sum = 0;
  for (let i = 0; i < candles.length; i++) {
    sum += candles[i].close;
    if (i >= days) sum -= candles[i - days].close;
    if (i >= days - 1) out.push({ time: candles[i].time, value: sum / days });
  }
  return out;
}

function drawChart(el, candles, p, maPanel) {
  if (typeof LightweightCharts === "undefined") {
    el.append(h("p", { class: "muted", text: "차트 라이브러리를 불러오지 못했습니다. 인터넷 연결을 확인한 뒤 새로고침해 주세요." }));
    return;
  }
  if (!candles.length) { el.append(h("p", { class: "muted", text: "표시할 일봉이 없습니다." })); return; }
  const css = getComputedStyle(document.documentElement);
  const v = (n) => css.getPropertyValue(n).trim();
  const up = v("--up"), down = v("--down");
  chart = LightweightCharts.createChart(el, {
    autoSize: true,
    layout: { background: { type: "solid", color: v("--chart-bg") }, textColor: v("--muted") },
    grid: { vertLines: { color: v("--chart-grid") }, horzLines: { color: v("--chart-grid") } },
    rightPriceScale: { borderColor: v("--line") },
    timeScale: { borderColor: v("--line"), rightOffset: 6 },
    localization: { locale: "ko-KR" },
  });
  const series = chart.addCandlestickSeries({
    upColor: up, downColor: down, borderUpColor: up, borderDownColor: down, wickUpColor: up, wickDownColor: down,
    priceFormat: { type: "price", precision: 0, minMove: 1 },
  });
  series.setData(candles.map((c) => ({ time: c.time, open: c.open, high: c.high, low: c.low, close: c.close })));
  series.priceScale().applyOptions({ scaleMargins: { top: 0.06, bottom: 0.25 } });
  const vol = chart.addHistogramSeries({ priceFormat: { type: "volume" }, priceScaleId: "" });
  vol.priceScale().applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
  vol.setData(candles.map((c) => ({ time: c.time, value: c.volume, color: (c.close >= c.open ? up : down) + "66" })));
  // 이동평균선과 오른쪽 켜기/끄기 버튼
  if (maPanel) {
    const state = loadMaVisible();
    maPanel.append(h("div", { class: "ma-title", text: "이동평균선" }));
    for (const m of MA_LINES) {
      const color = v(m.cssVar);
      const line = chart.addLineSeries({
        color, lineWidth: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false,
        visible: state[m.days],
      });
      line.setData(movingAverage(candles, m.days));
      const btn = h("button", { type: "button", class: "ma-btn" + (state[m.days] ? " on" : ""), "aria-pressed": String(state[m.days]),
        title: `${m.days}일 이동평균선 ${state[m.days] ? "끄기" : "켜기"}` },
        h("span", { class: "ma-dot", style: `background:${color}` }), `${m.days}일`);
      btn.addEventListener("click", () => {
        state[m.days] = !state[m.days];
        line.applyOptions({ visible: state[m.days] });
        btn.classList.toggle("on", state[m.days]);
        btn.setAttribute("aria-pressed", String(state[m.days]));
        btn.title = `${m.days}일 이동평균선 ${state[m.days] ? "끄기" : "켜기"}`;
        saveMaVisible(state);
      });
      maPanel.append(btn);
    }
  }
  // 가장 최근 예측의 예상 범위를 점선으로 표시(예측의 기준일이 마지막 일봉일 때만)
  if (p && p.kind !== "none" && p.price_low != null && p.base_date === candles[candles.length - 1].time) {
    const mk = (price, title) => series.createPriceLine({ price, color: v("--accent"), lineWidth: 1, lineStyle: LightweightCharts.LineStyle.Dashed, axisLabelVisible: true, title });
    mk(p.price_high, "예상 상단"); mk(p.price_low, "예상 하단");
  }
  const n = candles.length;
  if (n > 120) chart.timeScale().setVisibleLogicalRange({ from: n - 120, to: n + 6 });
  else chart.timeScale().fitContent();
}

// ---------------------------------------------------------------- 라우터
function route() {
  const m = location.hash.match(/^#\/stock\/([^/?#]+)/);
  if (m) showStock(decodeURIComponent(m[1]));
  else { navId++; showHome(); }
}
window.addEventListener("hashchange", route);
route();
