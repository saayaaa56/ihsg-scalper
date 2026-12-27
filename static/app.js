"use strict";

/* IHSG Spot front end: fetch one analysis payload, fill the cards, draw the chart. Spot only: long trades. */

const state = {
  ticker: "IHSG", tf: "5m", fee: 0.20, slip: 0.05, data: null, hover: null, reqId: 0,
  watchlist: [], sigs: {}, auto: true, busy: false, idleTicks: 0,
  view: { count: null, offset: 0 }, fund: null, fundFor: null,
  mtf: null, mtfReq: 0, journal: [], journalLimits: { dailyLoss: 0, maxDrawdown: 0 },
};

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

const COL = {
  up: "#26a69a", down: "#ef5350",
  ema9: "#f5c542", ema21: "#42a5f5", ema50: "#c084fc",
  bb: "rgba(144,164,174,0.55)", bbMid: "rgba(144,164,174,0.32)", bbFill: "rgba(144,164,174,0.07)",
  volMa: "#f5c542", rsi: "#f5c542", macd: "#42a5f5", sig: "#ff8a65",
  grid: "rgba(255,255,255,0.055)", axis: "#8b97a8", cross: "rgba(255,255,255,0.30)",
  target: "#26a69a", stop: "#ef5350", text: "#e6edf3",
};

/* ---------------- formatting ---------------- */

const nfCache = {};
function nf(dec) {
  if (!nfCache[dec]) nfCache[dec] = new Intl.NumberFormat("en-US", { minimumFractionDigits: dec, maximumFractionDigits: dec });
  return nfCache[dec];
}
function isNum(v) { return v !== null && v !== undefined && Number.isFinite(Number(v)); }
function fmtNum(v, dec = 2) { return isNum(v) ? nf(dec).format(Number(v)) : "–"; }
function fmtPrice(v, kind) { return fmtNum(v, kind === "index" ? 2 : 0); }
function priceText(v, kind) {
  if (!isNum(v)) return "–";
  return kind === "index" ? fmtNum(v, 2) + " pts" : "Rp " + fmtNum(v, 0);
}
function fmtSigned(v, dec = 2, suffix = "") {
  if (!isNum(v)) return "–";
  const n = Number(v);
  return (n > 0 ? "+" : "") + nf(dec).format(n) + suffix;
}
function fmtPct(v, dec = 2) { return fmtSigned(v, dec, "%"); }
function fmtVol(v) {
  if (!isNum(v)) return "–";
  const n = Number(v), a = Math.abs(n);
  if (a >= 1e12) return (n / 1e12).toFixed(2) + "T";
  if (a >= 1e9) return (n / 1e9).toFixed(2) + "B";
  if (a >= 1e6) return (n / 1e6).toFixed(2) + "M";
  if (a >= 1e3) return (n / 1e3).toFixed(1) + "K";
  return String(Math.round(n));
}
function esc(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

/* ---------------- loading ---------------- */

function updateChips() {
  $$("#ticker-buttons .chip").forEach((b) => b.classList.toggle("active", b.dataset.id === state.ticker));
  $$("#watchlist-buttons .wl-main").forEach((b) => b.classList.toggle("active", b.dataset.wl === state.ticker));
  $$("#tf-buttons .chip").forEach((b) => b.classList.toggle("active", b.dataset.id === state.tf));
  updateWatchToggle();
}

/* ---------------- watchlist ---------------- */

const WL_KEY = "ihsg_scalper_watchlist_v1";

function loadWatchlist() {
  try {
    const raw = localStorage.getItem(WL_KEY);
    const arr = raw ? JSON.parse(raw) : [];
    if (Array.isArray(arr)) {
      return arr.filter((x) => typeof x === "string" && /^(\^?[A-Z0-9]{1,6})$/.test(x))
        .filter((x, i, a) => a.indexOf(x) === i).slice(0, 20);
    }
  } catch (_) { /* storage blocked: keep an in-memory list */ }
  return [];
}

function saveWatchlist() {
  try { localStorage.setItem(WL_KEY, JSON.stringify(state.watchlist)); } catch (_) {}
}

function updateWatchToggle() {
  const btn = $("#watch-toggle");
  if (!btn) return;
  const cur = state.ticker || "";
  const inList = state.watchlist.includes(cur);
  btn.textContent = inList ? "★ In watchlist" : "+ Watchlist";
  btn.classList.toggle("on", inList);
  btn.title = inList ? `Remove ${cur} from your watchlist` : `Add ${cur} to your watchlist`;
}

function renderWatchlist() {
  const wrap = $("#watchlist-buttons");
  if (!wrap) return;
  const list = state.watchlist;
  $("#watchlist-empty").classList.toggle("hidden", list.length > 0);
  wrap.innerHTML = list.map((t) => {
    const s = state.sigs[t];
    const lab = s && s.label ? s.label : "…";
    const cls = s && s.label ? s.label.toLowerCase() : "wait";
    const active = t === state.ticker ? " active" : "";
    const tip = s && s.label
      ? `${t}: ${s.label}${isNum(s.score) ? ` (score ${s.score > 0 ? "+" + s.score : s.score})` : " (score not ready)"} · ${priceText(s.close, s.kind)} · ${s.tf} bars`
      : `${t}: signal not loaded yet on ${state.tf} bars`;
    return `<span class="wl-chip"><button type="button" class="chip wl-main${active}" data-wl="${esc(t)}" title="${esc(tip)}">${esc(t)}<span class="wl-sig ${cls}">${esc(lab)}</span></button><button type="button" class="wl-x" data-remove="${esc(t)}" aria-label="Remove ${esc(t)} from watchlist" title="Remove from watchlist">×</button></span>`;
  }).join("");
  updateWatchToggle();
}

function toggleWatch() {
  const cur = state.ticker;
  if (!cur) return;
  const i = state.watchlist.indexOf(cur);
  if (i >= 0) {
    state.watchlist.splice(i, 1);
    delete state.sigs[cur];
    saveWatchlist();
    renderWatchlist();
  } else {
    if (state.watchlist.length >= 20) {
      const box = $("#error-box");
      box.textContent = "The watchlist is full (20 stocks). Remove one stock first.";
      box.classList.remove("hidden");
      return;
    }
    state.watchlist.push(cur);
    saveWatchlist();
    renderWatchlist();
    refreshWatchSigs();
  }
}

let wlReq = 0;
async function refreshWatchSigs() {
  const list = state.watchlist.slice();
  if (!list.length) return;
  const my = ++wlReq;
  const tfNow = state.tf;
  const sigs = {};
  await Promise.all(list.map(async (t) => {
    try {
      const qs = `ticker=${encodeURIComponent(t)}&tf=${encodeURIComponent(tfNow)}&fee=${encodeURIComponent(state.fee)}&slip=${encodeURIComponent(state.slip)}&light=1`;
      const res = await fetch(`/api/analyze?${qs}`, { cache: "no-store" });
      if (!res.ok) throw new Error("HTTP " + res.status);
      const d = await res.json();
      sigs[t] = { label: d.signal.label, score: d.signal.score, close: d.values.close, kind: d.meta.kind, tf: tfNow };
    } catch (_) { /* keep the old badge for this stock */ }
  }));
  if (my !== wlReq) return;
  list.forEach((t) => { if (sigs[t]) state.sigs[t] = sigs[t]; });
  renderWatchlist();
}

function renderLiveStatus(d) {
  const el = $("#live-status");
  if (!el || !d) return;
  const m = d.meta.market || {};
  el.className = "live-status " + (m.state || "closed");
  const auto = !state.auto
    ? "Auto-refresh is off. Press ↻ Refresh to load new prices."
    : m.open
      ? "Auto-refresh on: new prices load every 20 s."
      : "Auto-refresh on: the market is closed, so prices reload about once a minute.";
  el.innerHTML = `<span class="live-dot" aria-hidden="true"></span><span>${esc(m.now || "")} · ${esc(m.text || "")} ${esc(auto)} Yahoo data can be delayed by about 15 min.</span>`;
}

function setLoading(on) {
  $("#chart-loading").classList.toggle("hidden", !on);
}

function showError(msg) {
  const box = $("#error-box");
  box.textContent = "Could not load the analysis: " + msg;
  box.classList.remove("hidden");
}

async function load(ticker, tf, opts) {
  const silent = !!(opts && opts.silent);
  ticker = String(ticker || "").trim().toUpperCase();
  if (!ticker) return;
  if (silent && state.busy) return;
  const prevTicker = state.data ? state.data.meta.ticker : state.ticker;
  const sameView = state.data && state.data.meta.ticker === ticker && state.data.meta.tf === tf;
  if (!silent) {
    state.ticker = ticker;
    state.tf = tf;
    state.hover = null;
    state.busy = true;
    if (!sameView) state.view = { count: null, offset: 0 };
    updateChips();
    $("#tooltip").classList.add("hidden");
  }
  const id = ++state.reqId;
  if (!silent) setLoading(true);
  try {
    const qs = `ticker=${encodeURIComponent(ticker)}&tf=${encodeURIComponent(tf)}&fee=${encodeURIComponent(state.fee)}&slip=${encodeURIComponent(state.slip)}`;
    const res = await fetch(`/api/analyze?${qs}`, { cache: "no-store" });
    let data = null;
    try { data = await res.json(); } catch (_) { data = null; }
    if (!res.ok) throw new Error((data && data.error) || `server error (HTTP ${res.status})`);
    if (id !== state.reqId) return;
    state.data = data;
    state.ticker = data.meta.ticker;
    state.tf = data.meta.tf;
    if ($("#ticker-input")) $("#ticker-input").value = data.meta.ticker;
    updateChips();
    if (state.fundFor !== state.ticker) loadFundamentals(state.ticker);
    renderAll();
    refreshWatchSigs();
    loadMtf();
  } catch (err) {
    if (id !== state.reqId) return;
    if (silent) return;
    state.ticker = prevTicker;
    if ($("#ticker-input")) $("#ticker-input").value = prevTicker;
    updateChips();
    showError(err && err.message ? err.message : String(err));
  } finally {
    if (!silent) state.busy = false;
    if (id === state.reqId) setLoading(false);
  }
}

/* ---------------- rendering ---------------- */

function renderAll() {
  const d = state.data;
  if (!d) return;
  $("#error-box").classList.add("hidden");
  renderLiveStatus(d);
  $("#timeframe-note").textContent = d.meta.timeframe_note;
  $("#meta-line").textContent = `${d.meta.name} · ${d.meta.desc} · ${d.meta.symbol} · Last bar: ${d.meta.last_bar}`;
  renderSignal(d);
  renderReasons(d);
  renderValues(d);
  renderHistory(d);
  renderFactors(d);
  renderFundamentals(d);
  renderPosition();
  renderJournal();
  drawChart();
}

function renderSignal(d) {
  const m = d.meta, s = d.signal, k = m.kind;
  $("#signal-title").textContent = m.name;
  const chg = isNum(m.change_pct) ? ` (${fmtPct(m.change_pct)} vs previous close)` : "";
  $("#signal-desc").textContent = `${m.desc} · last price ${priceText(d.values.close, k)}${chg}`;
  $("#signal-tf-chip").textContent = `Signal timeframe: ${m.tf_label} bars`;
  const badge = $("#signal-badge");
  badge.textContent = s.label;
  badge.className = "badge " + s.label.toLowerCase();
  $("#signal-card").dataset.label = s.label;

  // A ticker with too few bars has no score. Do not draw a marker that reads as neutral.
  const hasScore = isNum(s.score);
  const pos = hasScore ? Math.max(0, Math.min(100, ((s.score + s.max_score) / (2 * s.max_score)) * 100)) : 50;
  $("#score-marker").style.left = pos + "%";
  $("#score-marker").classList.toggle("hidden", !hasScore);
  $("#score-text").textContent = hasScore
    ? `Score ${s.score > 0 ? "+" : ""}${s.score} of ±${s.max_score}`
    : "Score not ready";
  $("#score-sub").textContent = `BUY = buy now at +${s.buy_at} or more · SELL = sell now at ${s.sell_at} or less · WAIT = hold in between`;
  $("#signal-summary").textContent = s.summary;
  const fl = $("#signal-filter");
  if (fl) {
    fl.textContent = s.filter_note || "";
    fl.classList.toggle("hidden", !s.filter_note);
  }

  const lq = $("#signal-liquidity");
  if (lq) {
    const liq = s.liquidity;
    lq.textContent = liq && liq.low ? liq.text : "";
    lq.classList.toggle("hidden", !(liq && liq.low));
  }

  const stale = $("#signal-stale");
  if (stale) {
    const age = Number(m.data_age_min);
    const limit = { "1m": 10, "5m": 25, "15m": 60, "1h": 180, "1d": 2880 }[m.tf] || 60;
    let msg = "";
    if (m.stale) msg = "Yahoo did not answer. This is the last saved copy, so it may be old.";
    else if (m.market && m.market.open && Number.isFinite(age) && age > limit) {
      msg = `The last bar is about ${Math.round(age)} minutes old. Check the data before you act.`;
    }
    stale.textContent = msg;
    stale.classList.toggle("hidden", !msg);
  }
  renderMtf();

  const sellNow = s.label === "SELL";
  const entryLab = $("#lv-entry-label");
  if (entryLab) entryLab.textContent = sellNow ? "Sell now" : "Entry";
  $("#lv-entry").textContent = priceText(s.entry, k);
  $("#lv-stop").textContent = priceText(s.stop, k);
  $("#lv-target").textContent = priceText(s.target, k);
  $("#lv-risk").textContent = isNum(s.risk_pct) ? `${fmtNum(s.risk_pct, 2)}% · ${priceText(s.risk, k)}` : "–";
  $("#lv-reward").textContent = isNum(s.reward_pct) ? `${fmtPct(s.reward_pct)} · ${priceText(s.reward, k)}` : "–";
  $("#lv-rr").textContent = isNum(s.rr) ? `${fmtNum(s.rr, 2)} : 1` : "–";
  $("#plan-note").textContent = s.plan_note;
  $("#trade-note").textContent = s.trade_note;
}

function renderReasons(d) {
  $("#reasons").innerHTML = d.signal.reasons.map((r) => {
    const pts = r.points > 0 ? "+" + r.points : String(r.points);
    return `<li class="reason ${esc(r.kind)}"><span class="pts">${pts}</span><div><div class="r-name">${esc(r.name)}</div><div class="r-text">${esc(r.text)}</div></div></li>`;
  }).join("");
}

function renderValues(d) {
  const v = d.values, k = d.meta.kind;
  const rows = [
    ["Last price", priceText(v.close, k)],
    ["EMA 9 (fast)", priceText(v.ema9, k)],
    ["EMA 21 (slow)", priceText(v.ema21, k)],
    ["EMA 50 (trend)", priceText(v.ema50, k)],
    ["RSI 14", fmtNum(v.rsi, 1)],
    ["MACD line", fmtNum(v.macd, 2)],
    ["MACD signal", fmtNum(v.macd_signal, 2)],
    ["MACD histogram", fmtSigned(v.macd_hist, 2)],
    ["Bollinger upper", priceText(v.bb_upper, k)],
    ["Bollinger middle", priceText(v.bb_mid, k)],
    ["Bollinger lower", priceText(v.bb_lower, k)],
    ["ATR 14 (volatility)", priceText(v.atr, k)],
    ["ADX 14 (trend strength)", fmtNum(v.adx, 1)],
    ["Resistance (20-bar high)", priceText(v.sr_high, k)],
    ["Support (20-bar low)", priceText(v.sr_low, k)],
    ["Volume, last bar", isNum(v.volume) ? fmtVol(v.volume) : "Not available"],
    ["Volume vs 20-bar avg", isNum(v.vol_ratio) ? fmtNum(v.vol_ratio, 2) + "×" : "Not available"],
  ];
  $("#values").innerHTML = rows.map(([a, b]) => `<dt>${esc(a)}</dt><dd>${esc(b)}</dd>`).join("");
}

function renderHistory(d) {
  const h = d.history, st = h.stats, k = d.meta.kind;
  $("#history-sub").textContent =
    `Each change to BUY opens one spot trade, which ends at target, stop, or after ${st.horizon_bars} bars. SELL signals are exits for shares you hold and are not counted as trades. Signals do not overlap. Costs are taken out of every trade (net). A BUY is skipped when its 2×ATR target is smaller than twice the round-trip cost.`;

  const spreadPct = isNum(st.spread_cost_pct) ? st.spread_cost_pct : 0;
  const perTrade = isNum(st.avg_cost_pct) ? st.avg_cost_pct
    : (Number(st.fee_cost_pct) || 0) + (Number(st.slip_cost_pct) || 0) + spreadPct;
  $("#cost-note").textContent =
    `Cost per round trip: ${fmtNum(perTrade, 2)}% total = broker fee ${fmtNum(st.fee_cost_pct, 2)}% (${fmtNum(st.fee_pct, 2)}% × 2 sides) ` +
    `+ slippage ${fmtNum(st.slip_cost_pct, 2)}% (${fmtNum(st.slip_pct, 2)}% × 2 sides) + bid/ask spread ${fmtNum(spreadPct, 2)}% (1 tick).`;

  // Share of BUY entries the cost filter keeps: the trades taken out of the entries
  // that would have opened a trade.
  const entries = Number(st.buy_entries) || 0;
  const kept = Number(st.trades_taken) || 0;
  const keptText = entries
    ? `${kept} of ${entries} (${fmtNum((kept / entries) * 100, 1)}%)`
    : "–";

  const statRows = [
    ["Closed signals", String(st.closed), ""],
    ["Net win rate", isNum(st.win_rate) ? fmtNum(st.win_rate, 1) + "%" : "–", ""],
    ["Gross win rate", isNum(st.gross_win_rate) ? fmtNum(st.gross_win_rate, 1) + "%" : "–", ""],
    ["Avg net per trade", fmtPct(st.avg_pct), toneOf(st.avg_pct)],
    ["Avg cost per trade", isNum(st.avg_cost_pct) ? fmtNum(st.avg_cost_pct, 2) + "%" : "–", ""],
    ["Avg move before cost", fmtPct(st.avg_gross_pct), toneOf(st.avg_gross_pct)],
    ["Best net trade", fmtPct(st.best_pct), toneOf(st.best_pct)],
    ["Worst net trade", fmtPct(st.worst_pct), toneOf(st.worst_pct)],
    ["Wins turned to loss by cost", String(st.flipped_by_cost), ""],
    ["BUYs kept by cost filter", keptText, ""],
    ["BUYs skipped by cost filter", String(st.blocked_by_cost ?? 0), ""],
  ];
  const warn = $("#history-warn");
  if (st.few_trades) {
    const n = Number(st.closed) || 0;
    warn.textContent =
      `Small sample: only ${n} closed trade${n === 1 ? "" : "s"} passed the cost filter. ` +
      `Below ${st.min_trades} trades the win rate and the averages say little. Do not read a pattern into them.`;
    warn.classList.remove("hidden");
  } else {
    warn.classList.add("hidden");
    warn.textContent = "";
  }
  $("#history-stats").innerHTML = statRows
    .map(([a, b, cls]) => `<div class="stat"><span>${esc(a)}</span><b class="${cls}">${esc(b)}</b></div>`)
    .join("");

  // Say it plainly when this timeframe loses after cost. With a small sample the
  // small-sample note above already says the averages say little, so this waits.
  const edge = $("#history-edge");
  const nClosed = Number(st.closed) || 0;
  if (isNum(st.avg_pct) && nClosed >= Number(st.min_trades) && Number(st.avg_pct) <= 0) {
    edge.textContent =
      `No edge on ${d.meta.tf_label} bars at these costs: average net ${fmtPct(st.avg_pct)} per trade over ` +
      `${nClosed} closed trade${nClosed === 1 ? "" : "s"}. The BUYs lose money after cost here, so treat ` +
      `the signal as a reading aid, not as a way to make money.`;
    edge.classList.remove("hidden");
  } else {
    edge.classList.add("hidden");
    edge.textContent = "";
  }

  renderEquity(d);
  renderStress(st);

  const tbody = $("#history-body");
  if (!h.rows.length) {
    tbody.innerHTML = `<tr><td colspan="10" class="empty">No BUY signals in the loaded data yet.</td></tr>`;
    return;
  }
  tbody.innerHTML = h.rows.map((r) => {
    const resCls = r.result_kind === "win" ? "win" : r.result_kind === "loss" ? "loss" : "open";
    return `<tr>
      <td title="${esc(r.signal_time_full)}">${esc(r.signal_time)}</td>
      <td><span class="chip-sig ${r.label.toLowerCase()}">${esc(r.label)}</span></td>
      <td class="num">${fmtPrice(r.entry, k)}</td>
      <td class="num">${fmtPrice(r.stop, k)}</td>
      <td class="num">${fmtPrice(r.target, k)}</td>
      <td>${esc(r.exit_time)}</td>
      <td><span class="res ${resCls}">${esc(r.result)}</span></td>
      <td class="num ${toneOf(r.gross_pct)}">${fmtPct(r.gross_pct)}</td>
      <td class="num cost">−${fmtNum(r.cost_pct, 2)}%</td>
      <td class="num ${toneOf(r.net_pct)}">${fmtPct(r.net_pct)}</td>
    </tr>`;
  }).join("");
}

/* Equity curve: net % after cost, added up trade by trade. */
function renderEquity(d) {
  const eq = (d.history && d.history.stats && d.history.stats.equity) || { labels: [], values: [], trades: 0 };
  const info = $("#equity-info"), note = $("#equity-note"), cv = $("#equity");
  const vals = eq.values || [];
  if (!cv) return;
  if (!vals.length) {
    info.textContent = "";
    note.textContent = "No closed trades yet, so there is no equity curve.";
    const ctx = cv.getContext("2d");
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    cv.width = Math.max(1, cv.width);
    cv.height = Math.max(1, cv.height);
    ctx.clearRect(0, 0, cv.width, cv.height);
    return;
  }
  const last = vals[vals.length - 1];
  const nTxt = `${eq.trades} trade${eq.trades === 1 ? "" : "s"}`;
  info.textContent = `${nTxt} · final ${fmtPct(last)}`;
  note.textContent =
    `One point per closed trade. The line adds up net % after cost, so a run of small losses shows as a fall ` +
    `and the final number is the total of all trades. Final total ${fmtPct(last)} from ${nTxt}.`;
  drawEquity(cv, eq);
}

function drawEquity(cv, eq) {
  const W = cv.clientWidth || 600, H = cv.clientHeight || 150;
  const dpr = window.devicePixelRatio || 1;
  if (cv.width !== Math.round(W * dpr) || cv.height !== Math.round(H * dpr)) {
    cv.width = Math.round(W * dpr);
    cv.height = Math.round(H * dpr);
  }
  const ctx = cv.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, W, H);

  const vals = eq.values, labels = eq.labels || [];
  const padL = 10, padR = 54, padT = 10, padB = 18;
  const plotW = Math.max(10, W - padL - padR), plotH = Math.max(10, H - padT - padB);
  let mn = Math.min(0, ...vals), mx = Math.max(0, ...vals);
  if (mx - mn < 1e-9) { mx += 1; mn -= 1; }
  const pad = (mx - mn) * 0.08;
  mn -= pad; mx += pad;
  const y = (v) => padT + ((mx - v) / (mx - mn)) * plotH;
  const x = (i) => padL + (vals.length === 1 ? plotW : (i / (vals.length - 1)) * plotW);

  const y0 = Math.round(y(0)) + 0.5;
  ctx.strokeStyle = COL.grid;
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(padL, y0);
  ctx.lineTo(padL + plotW, y0);
  ctx.stroke();

  const flat = vals.length === 1;
  const col = vals[vals.length - 1] >= 0 ? COL.up : COL.down;
  const fill = vals[vals.length - 1] >= 0 ? "rgba(38,166,154,0.14)" : "rgba(239,83,80,0.14)";

  ctx.beginPath();
  ctx.moveTo(x(0), y(0));
  vals.forEach((v, i) => ctx.lineTo(x(i), y(v)));
  if (!flat) ctx.lineTo(x(vals.length - 1), y(0));
  ctx.closePath();
  ctx.fillStyle = fill;
  ctx.fill();

  if (!flat) {
    ctx.beginPath();
    vals.forEach((v, i) => (i ? ctx.lineTo(x(i), y(v)) : ctx.moveTo(x(i), y(v))));
    ctx.strokeStyle = col;
    ctx.lineWidth = 1.6;
    ctx.stroke();
  }

  // The last point always shows, even when the record holds one trade.
  ctx.fillStyle = col;
  ctx.beginPath();
  ctx.arc(x(vals.length - 1), y(vals[vals.length - 1]), 3, 0, Math.PI * 2);
  ctx.fill();

  ctx.font = font(10.5);
  ctx.textAlign = "left";
  ctx.textBaseline = "middle";
  ctx.fillStyle = COL.axis;
  ctx.fillText(fmtPct(mx, 1), padL + plotW + 6, padT + 4);
  ctx.fillText(fmtPct(mn, 1), padL + plotW + 6, padT + plotH - 4);
  ctx.textBaseline = "alphabetic";
  if (labels.length) {
    ctx.fillText(labels[0], padL, H - 4);
    const lastTxt = labels[labels.length - 1];
    const tw = ctx.measureText(lastTxt).width;
    ctx.fillText(lastTxt, Math.max(padL + plotW - tw, padL), H - 4);
  }
}

/* Cost stress table: average net at a few fee levels, and the break-even point. */
function renderStress(st) {
  const cs = st.cost_stress || { rows: [] };
  const body = $("#stress-body"), note = $("#stress-note");
  if (!body) return;
  if (!cs.rows || !cs.rows.length) {
    body.innerHTML = `<tr><td colspan="5" class="empty">No closed trades yet, so there is no break-even to show.</td></tr>`;
    note.textContent = cs.note || "";
    return;
  }
  body.innerHTML = cs.rows.map((r) => {
    const res = Number(r.avg_net_pct) > 0
      ? `<span class="res win">Makes money</span>`
      : Number(r.avg_net_pct) === 0
        ? `<span class="res open">Zero</span>`
        : `<span class="res loss">Loses</span>`;
    const feeTxt = `${fmtNum(r.fee_pct, 2)}%${r.current ? ` <span class="best-tag">now</span>` : ""}`;
    return `<tr class="${r.current ? "now" : ""}">
      <td>${feeTxt}</td>
      <td class="num cost">${fmtNum(r.cost_pct, 2)}%</td>
      <td class="num ${toneOf(r.avg_net_pct)}">${fmtPct(r.avg_net_pct)}</td>
      <td class="num ${toneOf(r.total_net_pct)}">${fmtSigned(r.total_net_pct, 1, "%")}</td>
      <td>${res}</td>
    </tr>`;
  }).join("");
  note.textContent = cs.note || "";
}

function renderFactors(d) {
  const f = d.factors;
  if (!f || !f.rows) return;
  $("#factor-sub").textContent =
    "Each rule runs on the same loaded bars, with the same target, stop, horizon and costs as the signal history. Only BUY entries are simulated. Net is after costs. Trades are closed positions only.";
  const vd = $("#factor-verdict");
  vd.className = "factor-verdict " + (f.beats_cost ? "good" : "bad");
  vd.textContent = f.verdict;
  $("#factor-body").innerHTML = f.rows.map((r) => {
    const res = !r.trades
      ? `<span class="res open">No trades</span>`
      : r.beats_cost
        ? `<span class="res win">Beats cost</span>`
        : `<span class="res loss">Loses to cost</span>`;
    const star = r.best ? ` <span class="best-tag">best</span>` : "";
    const cost = isNum(r.avg_cost_pct) ? "−" + fmtNum(r.avg_cost_pct, 2) + "%" : "–";
    return `<tr class="${r.best ? "best" : ""}">
      <td><div class="f-name">${esc(r.name)}</div><div class="f-rule">${esc(r.rule)}</div></td>
      <td class="num">${r.trades}</td>
      <td class="num">${isNum(r.win_rate) ? fmtNum(r.win_rate, 1) + "%" : "–"}</td>
      <td class="num ${toneOf(r.avg_gross_pct)}">${fmtPct(r.avg_gross_pct)}</td>
      <td class="num cost">${cost}</td>
      <td class="num ${toneOf(r.avg_net_pct)}">${fmtPct(r.avg_net_pct)}</td>
      <td class="num ${toneOf(r.total_net_pct)}">${isNum(r.total_net_pct) ? fmtSigned(r.total_net_pct, 1, "%") : "–"}</td>
      <td>${res}${star}</td>
    </tr>`;
  }).join("");
}

function toneOf(v) {
  if (!isNum(v)) return "";
  return Number(v) > 0 ? "pos" : Number(v) < 0 ? "neg" : "";
}

/* ---------------- local storage ---------------- */

function readStore(key, fallback) {
  try {
    const raw = localStorage.getItem(key);
    return raw ? JSON.parse(raw) : fallback;
  } catch (_) { return fallback; }
}
function writeStore(key, value) {
  try { localStorage.setItem(key, JSON.stringify(value)); } catch (_) {}
}

/* ---------------- position size ---------------- */

const POS_KEY = "ihsg_scalper_position_v1";

function renderPosition() {
  const out = $("#pos-out");
  if (!out) return;
  const d = state.data, s = d && d.signal, k = d && d.meta.kind;
  const cap = Number($("#pos-capital").value);
  const risk = Number($("#pos-risk").value);
  if (s && s.label === "SELL") {
    out.textContent = "SELL means sell now. Position size is set for a BUY entry, so it is not used here.";
    return;
  }
  if (!s || !isNum(s.entry) || !isNum(s.stop) || !Number.isFinite(cap) || !Number.isFinite(risk) || cap <= 0 || risk <= 0) {
    out.textContent = "Enter your capital and the risk you accept for one trade.";
    return;
  }
  const riskRp = cap * risk / 100;
  const dist = Math.abs(s.entry - s.stop);
  if (!(dist > 0)) {
    out.textContent = "The stop is at the entry price, so the size cannot be set.";
    return;
  }
  const lots = Math.floor(riskRp / (dist * 100));
  const value = lots * 100 * s.entry;
  out.innerHTML =
    `<div><span>Risk budget</span><b>Rp ${fmtNum(riskRp, 0)}</b></div>` +
    `<div><span>Distance to stop</span><b>${fmtPrice(dist, k)}</b></div>` +
    `<div><span>Size</span><b>${fmtNum(lots, 0)} lot${lots === 1 ? "" : "s"}</b></div>` +
    `<div><span>Value</span><b>Rp ${fmtNum(value, 0)}</b></div>` +
    (lots === 0
      ? `<p class="cost-note">The risk budget is smaller than one lot (100 shares) at this stop distance.</p>`
      : value > cap
        ? `<p class="cost-note">This size costs more than your capital. Lower the risk or widen the stop.</p>`
        : "");
}

/* ---------------- trade journal ---------------- */

const J_KEY = "ihsg_scalper_journal_v1";
const JL_KEY = "ihsg_scalper_journal_limits_v1";

function loadJournal() {
  const arr = readStore(J_KEY, []);
  if (!Array.isArray(arr)) return [];
  return arr.filter((e) => e && typeof e === "object").slice(0, 500);
}
function saveJournal() { writeStore(J_KEY, state.journal); }
function saveLimits() { writeStore(JL_KEY, state.journalLimits); }

function dayKey(iso) {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : d.toDateString();
}

function renderJournal() {
  const body = $("#journal-body");
  if (!body) return;
  const list = state.journal;
  const pnls = list.map((e) => Number(e.pnl) || 0);
  const decided = pnls.filter((v) => v !== 0);
  const wins = decided.filter((v) => v > 0).length;
  const total = pnls.reduce((a, b) => a + b, 0);
  const today = new Date().toDateString();
  const todayLoss = list
    .filter((e) => dayKey(e.date) === today)
    .map((e) => Number(e.pnl) || 0)
    .filter((v) => v < 0)
    .reduce((a, b) => a + b, 0);

  const asc = [...list].sort((a, b) => String(a.date).localeCompare(String(b.date)));
  let run = 0, peak = 0, dd = 0;
  asc.forEach((e) => {
    run += Number(e.pnl) || 0;
    if (run > peak) peak = run;
    if (peak - run > dd) dd = peak - run;
  });
  const capEl = $("#pos-capital");
  const cap = capEl ? Number(capEl.value) || 0 : 0;
  const ddPct = cap > 0 ? (dd / cap) * 100 : null;

  const stats = [
    ["Trades", String(list.length), ""],
    ["Total P/L", (total >= 0 ? "+" : "−") + "Rp " + fmtNum(Math.abs(total), 0), toneOf(total)],
    ["Win rate", decided.length ? fmtNum((wins / decided.length) * 100, 1) + "%" : "–", ""],
    ["Loss today", todayLoss ? "−Rp " + fmtNum(Math.abs(todayLoss), 0) : "Rp 0", todayLoss ? "neg" : ""],
    ["Max drawdown", "Rp " + fmtNum(dd, 0) + (ddPct === null ? "" : ` · ${fmtNum(ddPct, 1)}%`), ""],
  ];
  const st = $("#journal-stats");
  if (st) st.innerHTML = stats.map(([a, b, c]) => `<div class="stat"><span>${esc(a)}</span><b class="${c}">${esc(b)}</b></div>`).join("");

  const alert = $("#journal-alert");
  if (alert) {
    const lim = state.journalLimits;
    const lossHit = lim.dailyLoss > 0 && todayLoss <= -lim.dailyLoss;
    const ddHit = lim.maxDrawdown > 0 && ddPct !== null && ddPct >= lim.maxDrawdown;
    if (lossHit || ddHit) {
      alert.textContent = lossHit
        ? `Daily loss limit reached: −Rp ${fmtNum(Math.abs(todayLoss), 0)} today against a limit of Rp ${fmtNum(lim.dailyLoss, 0)}. Stop trading for today.`
        : `Maximum drawdown reached: ${fmtNum(ddPct, 1)}% against a limit of ${fmtNum(lim.maxDrawdown, 1)}%. Stop and review your plan.`;
      alert.classList.remove("hidden");
    } else {
      alert.classList.add("hidden");
      alert.textContent = "";
    }
  }

  if (!list.length) {
    body.innerHTML = `<tr><td colspan="9" class="empty">No trades in the journal yet. Press “+ Log this signal”.</td></tr>`;
  } else {
    body.innerHTML = list.map((e) => {
      const pnl = Number(e.pnl) || 0;
      return `<tr>
        <td>${esc(new Date(e.date).toLocaleDateString("en-GB", { day: "2-digit", month: "short" }))}</td>
        <td>${esc(e.ticker)}</td>
        <td>${esc(e.tf || "–")}</td>
        <td><span class="chip-sig ${String(e.label || "wait").toLowerCase()}">${esc(e.label || "–")}</span></td>
        <td class="num">${fmtPrice(e.entry, "stock")}</td>
        <td class="num">${fmtPrice(e.stop, "stock")}</td>
        <td class="num">${fmtPrice(e.target, "stock")}</td>
        <td class="num"><input class="j-pnl" data-jid="${esc(e.id)}" type="number" step="1000" value="${pnl}" aria-label="Profit or loss in rupiah"></td>
        <td><button type="button" class="wl-x" data-jdel="${esc(e.id)}" aria-label="Delete this journal entry">×</button></td>
      </tr>`;
    }).join("");
  }

  const note = $("#journal-note");
  if (note) note.textContent = "P/L is in rupiah. A negative number is a loss. The daily loss limit and drawdown limit only warn; they do not place or block orders.";
}

function addJournal() {
  const d = state.data;
  if (!d || !d.signal) return;
  const s = d.signal;
  state.journal.unshift({
    id: String(Date.now()) + "-" + Math.random().toString(36).slice(2, 7),
    date: new Date().toISOString(),
    ticker: d.meta.ticker,
    tf: d.meta.tf_label,
    label: s.label,
    entry: s.entry,
    stop: s.stop,
    target: s.target,
    pnl: 0,
  });
  state.journal = state.journal.slice(0, 500);
  saveJournal();
  renderJournal();
}

/* ---------------- longer timeframe check ---------------- */

const TF_ORDER = ["1m", "5m", "15m", "1h", "1d"];

async function loadMtf() {
  const box = $("#mtf-confirm");
  if (!box) return;
  if (!box.checked || !state.data) {
    state.mtf = null;
    renderMtf();
    return;
  }
  const cur = state.data.meta.tf;
  const i = TF_ORDER.indexOf(cur);
  if (i < 0 || i >= TF_ORDER.length - 1) {
    state.mtf = { note: "This is the longest timeframe, so there is no longer one to check." };
    renderMtf();
    return;
  }
  const tf = TF_ORDER[i + 1];
  const ticker = state.data.meta.ticker;
  const my = ++state.mtfReq;
  state.mtf = null;
  renderMtf();
  try {
    const qs = `ticker=${encodeURIComponent(ticker)}&tf=${encodeURIComponent(tf)}&light=1`;
    const res = await fetch(`/api/analyze?${qs}`, { cache: "no-store" });
    if (!res.ok) throw new Error("HTTP " + res.status);
    const d = await res.json();
    if (my !== state.mtfReq) return;
    state.mtf = { tf, label: d.signal.label, score: d.signal.score };
  } catch (_) {
    if (my !== state.mtfReq) return;
    state.mtf = { tf, error: true };
  }
  renderMtf();
}

function renderMtf() {
  const el = $("#signal-mtf");
  if (!el) return;
  const m = state.mtf;
  if (!m) { el.classList.add("hidden"); el.textContent = ""; return; }
  el.classList.remove("hidden");
  if (m.error) { el.textContent = "The longer timeframe check failed. Try again later."; return; }
  if (m.note) { el.textContent = m.note; return; }
  const s = state.data && state.data.signal;
  const agree = s && m.label === s.label;
  const sc = isNum(m.score) ? ` (score ${m.score > 0 ? "+" : ""}${m.score})` : "";
  el.textContent = `Longer timeframe ${m.tf}: ${m.label}${sc}. ` +
    (agree ? "It agrees with this signal." : "It differs from this signal, so wait for both to agree.");
}

/* ---------------- fundamentals ---------------- */

let fundReq = 0;
async function loadFundamentals(ticker) {
  const my = ++fundReq;
  state.fund = null;
  state.fundFor = null;
  if (state.data) renderFundamentals(state.data);
  try {
    const res = await fetch(`/api/fundamentals?ticker=${encodeURIComponent(ticker)}`, { cache: "no-store" });
    let data = null;
    try { data = await res.json(); } catch (_) { data = null; }
    if (!res.ok) throw new Error((data && data.error) || `server error (HTTP ${res.status})`);
    if (my !== fundReq) return;
    state.fund = data;
    state.fundFor = ticker;
  } catch (err) {
    if (my !== fundReq) return;
    state.fund = {
      available: false,
      reason: "Could not load fundamental data: " + (err && err.message ? err.message : String(err)),
    };
    state.fundFor = ticker;
  }
  if (state.data) renderFundamentals(state.data);
}

function renderFundamentals(d) {
  const sub = $("#fund-sub"), vd = $("#fund-verdict"), dl = $("#fund-values"), vl = $("#fund-value");
  if (!sub || !vd || !dl) return;
  if (vl) { vl.className = "val-line"; vl.innerHTML = ""; }
  const ev = $("#fund-events");
  if (ev) { ev.classList.add("hidden"); ev.textContent = ""; }
  const f = state.fundFor === state.ticker ? state.fund : null;
  if (!f) {
    sub.textContent = "Loading the company snapshot for " + esc(state.ticker) + "…";
    vd.className = "factor-verdict";
    vd.textContent = "Loading fundamental data…";
    dl.innerHTML = "";
    return;
  }
  if (!f.available) {
    sub.textContent = f.ticker ? `Ticker ${f.ticker}` : "Company snapshot";
    vd.className = "factor-verdict";
    vd.textContent = f.reason || "No fundamental data for this ticker.";
    dl.innerHTML = "";
    return;
  }
  if (vl && f.valuation) {
    const v = f.valuation;
    const rp = (x) => "Rp " + fmtNum(x, 0);
    const warns = (v.warnings || []).map((w) => "⚠ " + esc(w));
    vl.className = "val-line " + (v.kind || "fair");
    vl.innerHTML =
      `<span class="val-badge">${esc(v.label)}</span>` +
      `<span class="val-text">Fair value ≈ ${rp(v.fair)} · price ${rp(v.price)} ` +
      `(${fmtSigned(v.diff_pct, 1)}%) · range ${rp(v.low)} – ${rp(v.high)}</span>` +
      (v.estimates ? `<span class="val-note">${esc(v.estimates)}</span>` : "") +
      (warns.length ? `<span class="val-warn">${warns.join("<br>")}</span>` : "");
  }
  if (ev && f.events && f.events.near) {
    ev.textContent = f.events.text;
    ev.classList.remove("hidden");
  }
  sub.textContent = `${f.name} (${f.ticker}) · slow context check, separate from the spot signal`;
  const cls = f.score >= 2 ? "good" : f.score <= -2 ? "bad" : "";
  vd.className = "factor-verdict" + (cls ? " " + cls : "");
  vd.textContent = f.verdict;
  dl.innerHTML = f.rows.map((r) =>
    `<dt title="${esc(r.note || "")}">${esc(r.label)}</dt><dd${r.note ? ` title="${esc(r.note)}"` : ""}>${esc(r.value)}</dd>`
  ).join("");
}

/* ---------------- chart ---------------- */

function roundRect(ctx, x, y, w, h, r) {
  ctx.beginPath();
  if (ctx.roundRect) { ctx.roundRect(x, y, w, h, r); return; }
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + w, y, x + w, y + h, r);
  ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r);
  ctx.arcTo(x, y, x + w, y, r);
  ctx.closePath();
}

function font(size, weight) { return `${weight || "400"} ${size}px ui-sans-serif, system-ui, "Segoe UI", Roboto, Arial, sans-serif`; }

function rangeOf(arrays, extra, from = 0, to = Infinity) {
  let mn = Infinity, mx = -Infinity;
  for (const arr of arrays) {
    const stop = Math.min(arr.length, to);
    for (let i = Math.max(0, from); i < stop; i++) {
      const v = arr[i];
      if (v === null || v === undefined || !Number.isFinite(v)) continue;
      if (v < mn) mn = v;
      if (v > mx) mx = v;
    }
  }
  if (extra) {
    for (const v of extra) {
      if (!Number.isFinite(v)) continue;
      if (v < mn) mn = v;
      if (v > mx) mx = v;
    }
  }
  return [mn, mx];
}

function layoutOf(W, H) {
  const padL = 10, padR = 66, padT = 8, padB = 24, gap = 16;
  const plotW = W - padL - padR;
  const avail = H - padT - padB - gap * 3;
  const hP = Math.round(avail * 0.58);
  const hV = Math.round(avail * 0.12);
  const hR = Math.round(avail * 0.14);
  const hM = Math.max(30, avail - hP - hV - hR);
  const P = { top: padT, h: hP };
  const V = { top: P.top + hP + gap, h: hV };
  const R = { top: V.top + hV + gap, h: hR };
  const M = { top: R.top + hR + gap, h: hM };
  return { padL, padR, padT, padB, plotW, P, V, R, M };
}

const DEFAULT_BARS = 120;  // bars visible at first load
const MIN_BARS = 20;       // most zoomed-in view

function clampBars(n, c) {
  const minBars = Math.min(n, MIN_BARS);
  return Math.max(minBars, Math.min(n, Math.round(c)));
}

/* Fewer bars by default on a narrow screen, so the candles stay readable. */
function defaultBars() {
  return window.innerWidth <= 640 ? 60 : DEFAULT_BARS;
}

/* The visible slice of bars: count bars starting at (n - count - offset). */
function viewOf(n) {
  const count = state.view.count == null ? Math.min(n, defaultBars()) : clampBars(n, state.view.count);
  const offset = Math.max(0, Math.min(n - count, Math.round(state.view.offset || 0)));
  state.view.count = count;
  state.view.offset = offset;
  const start = n - count - offset;
  return { count, offset, start, end: start + count };
}

function hideTooltipNow() {
  state.hover = null;
  const tt = $("#tooltip");
  if (tt) tt.classList.add("hidden");
}

function resetView() {
  if (!state.data) return;
  state.view = { count: null, offset: 0 };
  hideTooltipNow();
  drawChart();
}

/* Show every bar loaded for this ticker and timeframe. */
function showAllBars() {
  const d = state.data;
  if (!d) return;
  const n = d.chart.close.length;
  state.view = { count: n, offset: 0 };
  hideTooltipNow();
  drawChart();
}

/* factor < 1 zooms in, > 1 zooms out. anchor is the 0..1 position in the plot that stays put
   (default 1 = right edge, the latest bar in view). */
function zoomView(factor, anchor) {
  const d = state.data;
  if (!d) return;
  const n = d.chart.close.length;
  const v = viewOf(n);
  const a = anchor === undefined ? 1 : Math.max(0, Math.min(1, anchor));
  const anchorIdx = v.start + a * v.count;
  const count = clampBars(n, v.count * factor);
  const newStart = anchorIdx - a * count;
  state.view.count = count;
  state.view.offset = Math.round(n - count - newStart);
  hideTooltipNow();
  drawChart();
}

function drawChart() {
  const d = state.data;
  if (!d) return;
  const wrap = $("#chart-wrap"), cv = $("#chart");
  const W = wrap.clientWidth, H = wrap.clientHeight;
  if (W < 60 || H < 60) return;

  const dpr = window.devicePixelRatio || 1;
  if (cv.width !== Math.round(W * dpr) || cv.height !== Math.round(H * dpr)) {
    cv.width = Math.round(W * dpr);
    cv.height = Math.round(H * dpr);
  }
  const ctx = cv.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, W, H);

  const c = d.chart, sig = d.signal, kind = d.meta.kind;
  const n = c.close.length;
  if (!n) return;

  const L = layoutOf(W, H);
  const { padL, padR, padT, padB, plotW, P, V, R, M } = L;
  const view = viewOf(n);
  const { start, end, count } = view;
  const slot = plotW / count;
  const x = (i) => padL + (i - start + 0.5) * slot;
  const bodyW = Math.max(1, Math.min(9, slot * 0.62));
  const baseline = padL + plotW;

  const mkScale = (p, mn, mx, padFrac = 0.04) => {
    let lo = mn, hi = mx;
    if (!Number.isFinite(lo) || !Number.isFinite(hi)) { lo = 0; hi = 1; }
    if (hi - lo < 1e-9) { hi = lo + 1; }
    const pad = (hi - lo) * padFrac;
    lo -= pad; hi += pad;
    const span = hi - lo;
    return {
      mn: lo, mx: hi,
      y: (v) => p.top + ((hi - v) / span) * p.h,
    };
  };

  const polyline = (arr, scale, color, width, dash) => {
    ctx.save();
    ctx.strokeStyle = color;
    ctx.lineWidth = width || 1;
    ctx.setLineDash(dash || []);
    ctx.beginPath();
    let started = false;
    for (let i = start; i < end; i++) {
      const v = arr[i];
      if (v === null || v === undefined || !Number.isFinite(v)) { started = false; continue; }
      const px = x(i), py = scale.y(v);
      if (!started) { ctx.moveTo(px, py); started = true; } else { ctx.lineTo(px, py); }
    }
    ctx.stroke();
    ctx.restore();
  };

  const panelBg = (p) => { ctx.fillStyle = "rgba(255,255,255,0.016)"; ctx.fillRect(padL, p.top, plotW, p.h); };

  const panelLabel = (p, text) => {
    ctx.font = font(10.5, "700");
    const tw = ctx.measureText(text).width;
    ctx.fillStyle = "rgba(11,15,21,0.72)";
    roundRect(ctx, padL + 4, p.top + 4, tw + 12, 18, 4);
    ctx.fill();
    ctx.fillStyle = COL.axis;
    ctx.textAlign = "left";
    ctx.textBaseline = "middle";
    ctx.fillText(text, padL + 10, p.top + 13.5);
  };

  /* ---------- price panel ---------- */
  const levels = end >= n ? [sig.entry, sig.stop, sig.target] : [];
  const pmn0 = rangeOf([c.low, c.high, c.bb_lower, c.bb_upper, c.ema9, c.ema21, c.ema50], levels, start, end);
  const S = mkScale(P, pmn0[0], pmn0[1]);
  panelBg(P);

  const axisDec = kind === "index" ? ((S.mx - S.mn) < 15 ? 2 : 1) : ((S.mx - S.mn) < 10 ? 1 : 0);
  ctx.font = font(10.5);
  ctx.textAlign = "left";
  ctx.textBaseline = "middle";
  for (let q = 0; q <= 4; q++) {
    const v = S.mn + ((S.mx - S.mn) * q) / 4;
    const py = Math.round(S.y(v)) + 0.5;
    ctx.strokeStyle = COL.grid;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(padL, py);
    ctx.lineTo(baseline, py);
    ctx.stroke();
    ctx.fillStyle = COL.axis;
    ctx.fillText(fmtNum(v, axisDec), baseline + 6, py);
  }

  // Bollinger band fill
  let b0 = end;
  for (let i = start; i < end; i++) {
    if (Number.isFinite(c.bb_upper[i]) && Number.isFinite(c.bb_lower[i])) { b0 = i; break; }
  }
  if (b0 < end) {
    ctx.beginPath();
    ctx.moveTo(x(b0), S.y(c.bb_upper[b0]));
    for (let i = b0 + 1; i < end; i++) ctx.lineTo(x(i), S.y(c.bb_upper[i]));
    for (let i = end - 1; i >= b0; i--) ctx.lineTo(x(i), S.y(c.bb_lower[i]));
    ctx.closePath();
    ctx.fillStyle = COL.bbFill;
    ctx.fill();
  }
  polyline(c.bb_upper, S, COL.bb, 1);
  polyline(c.bb_lower, S, COL.bb, 1);
  polyline(c.bb_mid, S, COL.bbMid, 1, [3, 3]);

  // candles
  for (let i = start; i < end; i++) {
    const o = c.open[i], h = c.high[i], l = c.low[i], cl = c.close[i];
    if (![o, h, l, cl].every(Number.isFinite)) continue;
    const col = cl >= o ? COL.up : COL.down;
    const cx = Math.round(x(i)) + 0.5;
    ctx.strokeStyle = col;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(cx, S.y(h));
    ctx.lineTo(cx, S.y(l));
    ctx.stroke();
    const yo = S.y(o), yc = S.y(cl);
    const top = Math.min(yo, yc), bh = Math.max(1, Math.abs(yc - yo));
    ctx.fillStyle = col;
    ctx.fillRect(Math.round(cx - bodyW / 2), Math.round(top), Math.max(1, Math.round(bodyW)), Math.max(1, Math.round(bh)));
  }

  // EMAs
  polyline(c.ema9, S, COL.ema9, 1.3);
  polyline(c.ema21, S, COL.ema21, 1.3);
  polyline(c.ema50, S, COL.ema50, 1.3);

  // stop / target levels of the current signal
  const levelLine = (v, text, color) => {
    if (!Number.isFinite(v)) return;
    const py = Math.round(S.y(v)) + 0.5;
    if (py < P.top + 2 || py > P.top + P.h - 2) return;
    ctx.save();
    ctx.strokeStyle = color;
    ctx.lineWidth = 1;
    ctx.setLineDash([4, 4]);
    ctx.beginPath();
    ctx.moveTo(padL, py);
    ctx.lineTo(baseline, py);
    ctx.stroke();
    ctx.restore();
    ctx.font = font(10.5, "700");
    const tw = ctx.measureText(text).width;
    ctx.fillStyle = "rgba(11,15,21,0.86)";
    roundRect(ctx, baseline - tw - 18, py - 9, tw + 12, 18, 4);
    ctx.fill();
    ctx.fillStyle = color;
    ctx.textAlign = "left";
    ctx.textBaseline = "middle";
    ctx.fillText(text, baseline - tw - 12, py + 0.5);
  };
  levelLine(sig.entry, `Entry ${fmtPrice(sig.entry, kind)}`, COL.text);
  levelLine(sig.target, `Target ${fmtPrice(sig.target, kind)}`, COL.target);
  levelLine(sig.stop, `Stop ${fmtPrice(sig.stop, kind)}`, COL.stop);

  // last price line + right tag
  const lastClose = c.close[n - 1];
  if (Number.isFinite(lastClose)) {
    const pLast = Math.round(S.y(lastClose)) + 0.5;
    ctx.save();
    ctx.strokeStyle = "rgba(230,237,243,0.35)";
    ctx.lineWidth = 1;
    ctx.setLineDash([1, 3]);
    ctx.beginPath();
    ctx.moveTo(padL, pLast);
    ctx.lineTo(baseline, pLast);
    ctx.stroke();
    ctx.restore();
    const txt = fmtPrice(lastClose, kind);
    ctx.font = font(10.5, "700");
    const tw = ctx.measureText(txt).width;
    const ty = Math.max(P.top + 9, Math.min(P.top + P.h - 9, pLast));
    ctx.fillStyle = lastClose >= c.open[n - 1] ? COL.up : COL.down;
    roundRect(ctx, baseline + 3, ty - 9, Math.max(tw + 10, padR - 6), 18, 4);
    ctx.fill();
    ctx.fillStyle = "#06121a";
    ctx.textAlign = "left";
    ctx.textBaseline = "middle";
    ctx.fillText(txt, baseline + 8, ty + 0.5);
  }
  panelLabel(P, "Price");

  /* ---------- volume panel ---------- */
  panelBg(V);
  const volOk = c.vol_available && c.volume.some((v) => Number.isFinite(v) && v > 0);
  if (!volOk) {
    panelLabel(V, "Volume");
    ctx.font = font(11);
    ctx.fillStyle = COL.axis;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    // A narrow chart cannot fit the long sentence, so fall back to a short one.
    const volMsg = "Volume is not available for this symbol on this timeframe";
    ctx.fillText(
      ctx.measureText(volMsg).width > plotW - 12 ? "Volume not available" : volMsg,
      padL + plotW / 2, V.top + V.h / 2 + 4
    );
  } else {
    const vmax = rangeOf([c.volume, c.vol_ma], null, start, end)[1] || 1;
    const yv = (v) => V.top + V.h - 2 - (v / vmax) * (V.h - 8);
    for (let i = start; i < end; i++) {
      const v = c.volume[i];
      if (!Number.isFinite(v)) continue;
      const up = c.close[i] >= c.open[i];
      ctx.fillStyle = up ? "rgba(38,166,154,0.55)" : "rgba(239,83,80,0.55)";
      const y0 = yv(v);
      ctx.fillRect(Math.round(x(i) - bodyW / 2), Math.round(y0), Math.max(1, Math.round(bodyW)), Math.max(1, Math.round(V.top + V.h - 2 - y0)));
    }
    polyline(c.vol_ma, { y: yv }, COL.volMa, 1.1);
    ctx.font = font(10);
    ctx.fillStyle = COL.axis;
    ctx.textAlign = "left";
    ctx.textBaseline = "middle";
    ctx.fillText(fmtVol(vmax), baseline + 6, V.top + 9);
    panelLabel(V, "Volume · 20-bar avg");
  }

  /* ---------- RSI panel ---------- */
  panelBg(R);
  const yR = (v) => R.top + (1 - v / 100) * R.h;
  ctx.fillStyle = "rgba(239,83,80,0.07)";
  ctx.fillRect(padL, R.top, plotW, Math.max(0, yR(70) - R.top));
  ctx.fillStyle = "rgba(38,166,154,0.07)";
  ctx.fillRect(padL, yR(30), plotW, Math.max(0, R.top + R.h - yR(30)));
  ctx.save();
  ctx.strokeStyle = "rgba(255,255,255,0.16)";
  ctx.lineWidth = 1;
  ctx.setLineDash([3, 3]);
  [30, 70].forEach((v) => {
    const py = Math.round(yR(v)) + 0.5;
    ctx.beginPath();
    ctx.moveTo(padL, py);
    ctx.lineTo(baseline, py);
    ctx.stroke();
  });
  ctx.restore();
  polyline(c.rsi, { y: yR }, COL.rsi, 1.25);
  ctx.font = font(10);
  ctx.fillStyle = COL.axis;
  ctx.textAlign = "left";
  ctx.textBaseline = "middle";
  ctx.fillText("70", baseline + 6, yR(70));
  ctx.fillText("30", baseline + 6, yR(30));
  panelLabel(R, "RSI 14");

  /* ---------- MACD panel ---------- */
  panelBg(M);
  const mArr = [c.macd, c.macd_signal, c.macd_hist];
  const mmax = Math.max(1e-9, Math.max(Math.abs(rangeOf([c.macd], null, start, end)[0] || 0), Math.abs(rangeOf([c.macd], null, start, end)[1] || 0), Math.abs(rangeOf([c.macd_signal], null, start, end)[0] || 0), Math.abs(rangeOf([c.macd_signal], null, start, end)[1] || 0), Math.abs(rangeOf([c.macd_hist], null, start, end)[0] || 0), Math.abs(rangeOf([c.macd_hist], null, start, end)[1] || 0)));
  const yM = (v) => M.top + M.h / 2 - (v / (mmax * 1.12)) * (M.h / 2 - 3);
  const m0 = Math.round(yM(0)) + 0.5;
  ctx.strokeStyle = COL.grid;
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(padL, m0);
  ctx.lineTo(baseline, m0);
  ctx.stroke();
  for (let i = start; i < end; i++) {
    const v = c.macd_hist[i];
    if (!Number.isFinite(v)) continue;
    ctx.fillStyle = v >= 0 ? "rgba(38,166,154,0.62)" : "rgba(239,83,80,0.62)";
    const y1 = yM(v);
    ctx.fillRect(Math.round(x(i) - bodyW / 2), Math.round(Math.min(m0, y1)), Math.max(1, Math.round(bodyW)), Math.max(1, Math.round(Math.abs(y1 - m0))));
  }
  polyline(c.macd, { y: yM }, COL.macd, 1.25);
  polyline(c.macd_signal, { y: yM }, COL.sig, 1.25);
  panelLabel(M, "MACD 12, 26, 9");

  /* ---------- x axis ---------- */
  const maxLabels = Math.max(2, Math.floor(plotW / 118));
  const step = Math.max(1, Math.ceil(count / maxLabels));
  ctx.font = font(10.5);
  ctx.fillStyle = COL.axis;
  ctx.textAlign = "center";
  ctx.textBaseline = "top";
  for (let i = end - 1; i >= start; i -= step) {
    const t = c.labels[i];
    const tw = ctx.measureText(t).width;
    const cx = Math.max(padL + tw / 2, Math.min(baseline - tw / 2, x(i)));
    ctx.fillText(t, cx, H - padB + 7);
  }

  /* ---------- crosshair ---------- */
  const hv = state.hover;
  if (hv && hv.i >= start && hv.i < end) {
    const hx = Math.round(x(hv.i)) + 0.5;
    ctx.save();
    ctx.strokeStyle = COL.cross;
    ctx.lineWidth = 1;
    ctx.setLineDash([3, 3]);
    ctx.beginPath();
    ctx.moveTo(hx, P.top);
    ctx.lineTo(hx, M.top + M.h);
    ctx.stroke();
    if (Number.isFinite(hv.y) && hv.y >= P.top && hv.y <= P.top + P.h) {
      const hy = Math.round(hv.y) + 0.5;
      ctx.beginPath();
      ctx.moveTo(padL, hy);
      ctx.lineTo(baseline, hy);
      ctx.stroke();
    }
    ctx.restore();

    const dot = (arr, col) => {
      const v = arr[hv.i];
      if (!Number.isFinite(v)) return;
      ctx.fillStyle = col;
      ctx.beginPath();
      ctx.arc(hx, S.y(v), 3, 0, Math.PI * 2);
      ctx.fill();
    };
    dot(c.close, COL.text);
    dot(c.ema9, COL.ema9);
    dot(c.ema21, COL.ema21);
    dot(c.ema50, COL.ema50);

    const t = c.full_labels[hv.i];
    ctx.font = font(10.5, "700");
    const tw = ctx.measureText(t).width;
    const bx = Math.max(padL, Math.min(baseline - tw - 12, hx - tw / 2 - 6));
    ctx.fillStyle = "rgba(35,44,57,0.98)";
    roundRect(ctx, bx, H - padB + 1, tw + 12, 19, 4);
    ctx.fill();
    ctx.fillStyle = COL.text;
    ctx.textAlign = "left";
    ctx.textBaseline = "middle";
    ctx.fillText(t, bx + 6, H - padB + 11);
  }

  const zi = $("#zoom-info");
  if (zi) zi.textContent = `Showing ${count} of ${n} bars · ${c.labels[start]} – ${c.labels[end - 1]}`;
}

/* ---------------- hover / tooltip ---------------- */

function hideHover() {
  hideTooltipNow();
  drawChart();
}

function onMove(ev) {
  const d = state.data;
  if (!d) return;
  const cv = $("#chart");
  const rect = cv.getBoundingClientRect();
  const mx = ev.clientX - rect.left, my = ev.clientY - rect.top;
  const n = d.chart.close.length;
  const L = layoutOf(rect.width, rect.height);
  if (mx < L.padL || mx > L.padL + L.plotW) { hideHover(); return; }
  const v = viewOf(n);
  const i = Math.max(v.start, Math.min(v.end - 1, v.start + Math.floor((mx - L.padL) / (L.plotW / v.count))));
  state.hover = { i, y: my };
  showTooltip(d, i, mx, my, rect);
  drawChart();
}

function showTooltip(d, i, mx, my, rect) {
  const c = d.chart, kind = d.meta.kind, tt = $("#tooltip");
  const price = (v) => (isNum(v) ? fmtPrice(v, kind) : "–");
  const row = (label, val, cls) => `<div class="tt-row ${cls || ""}"><span>${esc(label)}</span><b>${esc(val)}</b></div>`;
  let html = `<div class="tt-time">${esc(c.full_labels[i])}</div>`;
  html += row("Open", price(c.open[i]));
  html += row("High", price(c.high[i]));
  html += row("Low", price(c.low[i]));
  html += row("Close", price(c.close[i]), c.close[i] >= c.open[i] ? "up" : "down");
  html += `<div class="tt-sep"></div>`;
  html += row("Volume", isNum(c.volume[i]) && c.vol_available ? fmtVol(c.volume[i]) : "–");
  html += row("EMA 9", price(c.ema9[i]));
  html += row("EMA 21", price(c.ema21[i]));
  html += row("EMA 50", price(c.ema50[i]));
  html += row("Bollinger upper", price(c.bb_upper[i]));
  html += row("Bollinger lower", price(c.bb_lower[i]));
  html += row("RSI 14", fmtNum(c.rsi[i], 1));
  html += row("MACD", fmtNum(c.macd[i], 2));
  html += row("MACD signal", fmtNum(c.macd_signal[i], 2));
  html += row("Histogram", fmtSigned(c.macd_hist[i], 2));

  tt.innerHTML = html;
  tt.classList.remove("hidden");
  const tw = tt.offsetWidth, th = tt.offsetHeight;
  let left = mx + 18;
  if (left + tw > rect.width - 4) left = mx - tw - 18;
  left = Math.max(4, Math.min(left, rect.width - tw - 4));
  let top = Math.min(Math.max(4, my - th / 2), rect.height - th - 4);
  tt.style.left = left + "px";
  tt.style.top = Math.max(4, top) + "px";
}

/* ---------------- init ---------------- */

function init() {
  $$("#ticker-buttons .chip").forEach((b) => b.addEventListener("click", () => load(b.dataset.id, state.tf)));

  const tIn = $("#ticker-input");
  const goTicker = () => {
    const v = tIn.value.trim();
    if (v) load(v, state.tf);
  };
  $("#ticker-go").addEventListener("click", goTicker);
  tIn.addEventListener("keydown", (ev) => { if (ev.key === "Enter") { ev.preventDefault(); goTicker(); } });
  tIn.addEventListener("change", () => { if (tIn.value.trim().toUpperCase() !== state.ticker) goTicker(); });

  state.watchlist = loadWatchlist();
  renderWatchlist();
  $("#watch-toggle").addEventListener("click", toggleWatch);
  $("#watchlist-buttons").addEventListener("click", (ev) => {
    const rm = ev.target.closest("[data-remove]");
    if (rm) {
      const t = rm.dataset.remove;
      state.watchlist = state.watchlist.filter((x) => x !== t);
      delete state.sigs[t];
      saveWatchlist();
      renderWatchlist();
      return;
    }
    const open = ev.target.closest("[data-wl]");
    if (open) load(open.dataset.wl, state.tf);
  });

  const autoEl = $("#auto-refresh");
  autoEl.checked = state.auto;
  autoEl.addEventListener("change", () => {
    state.auto = autoEl.checked;
    if (state.data) renderLiveStatus(state.data);
  });
  setInterval(() => {
    if (!state.auto || state.busy || document.hidden) return;
    const m = state.data && state.data.meta.market;
    if (m && m.open) {
      state.idleTicks = 0;
      load(state.ticker, state.tf, { silent: true });
    } else {
      state.idleTicks += 1;
      if (state.idleTicks >= 3) {
        state.idleTicks = 0;
        load(state.ticker, state.tf, { silent: true });
      }
    }
  }, 20000);
  $$("#tf-buttons .chip").forEach((b) => b.addEventListener("click", () => load(state.ticker, b.dataset.id)));
  $("#refresh").addEventListener("click", () => load(state.ticker, state.tf));

  /* Position size inputs */
  const posCapital = $("#pos-capital"), posRisk = $("#pos-risk");
  if (posCapital && posRisk) {
    const saved = readStore(POS_KEY, { capital: 10000000, risk: 1 });
    posCapital.value = saved.capital;
    posRisk.value = saved.risk;
    const onPos = () => {
      writeStore(POS_KEY, { capital: Number(posCapital.value) || 0, risk: Number(posRisk.value) || 0 });
      renderPosition();
      renderJournal();
    };
    posCapital.addEventListener("input", onPos);
    posRisk.addEventListener("input", onPos);
  }

  /* Journal and its limits */
  state.journal = loadJournal();
  state.journalLimits = readStore(JL_KEY, { dailyLoss: 0, maxDrawdown: 0 });
  const jl = $("#j-loss-limit"), jd = $("#j-dd-limit");
  if (jl) jl.value = state.journalLimits.dailyLoss || "";
  if (jd) jd.value = state.journalLimits.maxDrawdown || "";
  const onLimits = () => {
    state.journalLimits = {
      dailyLoss: Math.max(0, Number(jl && jl.value) || 0),
      maxDrawdown: Math.max(0, Number(jd && jd.value) || 0),
    };
    saveLimits();
    renderJournal();
  };
  if (jl) jl.addEventListener("input", onLimits);
  if (jd) jd.addEventListener("input", onLimits);
  const jadd = $("#journal-add");
  if (jadd) jadd.addEventListener("click", addJournal);
  const jbody = $("#journal-body");
  if (jbody) {
    jbody.addEventListener("input", (ev) => {
      const inp = ev.target.closest("[data-jid]");
      if (!inp) return;
      const e = state.journal.find((x) => String(x.id) === inp.dataset.jid);
      if (e) { e.pnl = Number(inp.value) || 0; saveJournal(); }
    });
    jbody.addEventListener("change", () => renderJournal());
    jbody.addEventListener("click", (ev) => {
      const del = ev.target.closest("[data-jdel]");
      if (!del) return;
      state.journal = state.journal.filter((x) => String(x.id) !== del.dataset.jdel);
      saveJournal();
      renderJournal();
    });
  }
  const mtfBox = $("#mtf-confirm");
  if (mtfBox) mtfBox.addEventListener("change", loadMtf);
  renderJournal();

  const feeEl = $("#cost-fee"), slipEl = $("#cost-slip");
  feeEl.value = state.fee.toFixed(2);
  slipEl.value = state.slip.toFixed(2);
  let costTimer = null;
  const readCost = (el, fallback) => {
    const n = Number(el.value);
    if (el.value === "" || !Number.isFinite(n)) return fallback;
    return Math.max(0, Math.min(5, n));
  };
  const onCost = () => {
    clearTimeout(costTimer);
    costTimer = setTimeout(() => {
      state.fee = readCost(feeEl, state.fee);
      state.slip = readCost(slipEl, state.slip);
      load(state.ticker, state.tf);
    }, 300);
  };
  feeEl.addEventListener("input", onCost);
  slipEl.addEventListener("input", onCost);
  feeEl.addEventListener("change", () => { feeEl.value = Math.round(readCost(feeEl, state.fee) * 100) / 100; });
  slipEl.addEventListener("change", () => { slipEl.value = Math.round(readCost(slipEl, state.slip) * 100) / 100; });

  const cv = $("#chart");
  let drag = null;
  cv.addEventListener("pointerdown", (ev) => {
    if (!state.data || (ev.pointerType === "mouse" && ev.button !== 0)) return;
    const rect = cv.getBoundingClientRect();
    const mx = ev.clientX - rect.left;
    const L = layoutOf(rect.width, rect.height);
    if (mx < L.padL || mx > L.padL + L.plotW) return;
    const n = state.data.chart.close.length;
    drag = { x: ev.clientX, offset: state.view.offset || 0, slot: L.plotW / viewOf(n).count };
    try { cv.setPointerCapture(ev.pointerId); } catch (_) { /* older browsers */ }
  });
  cv.addEventListener("pointermove", (ev) => {
    if (drag) {
      const dx = ev.clientX - drag.x;
      state.view.offset = drag.offset + Math.round(dx / drag.slot);
      hideTooltipNow();
      cv.classList.add("dragging");
      drawChart();
      return;
    }
    onMove(ev);
  });
  const endDrag = () => { drag = null; cv.classList.remove("dragging"); };
  cv.addEventListener("pointerup", endDrag);
  cv.addEventListener("pointercancel", endDrag);
  cv.addEventListener("pointerleave", () => { if (!drag) hideHover(); });
  cv.addEventListener("dblclick", resetView);
  cv.addEventListener("wheel", (ev) => {
    const d = state.data;
    if (!d) return;
    const rect = cv.getBoundingClientRect();
    const mx = ev.clientX - rect.left, my = ev.clientY - rect.top;
    const L = layoutOf(rect.width, rect.height);
    if (mx < L.padL || mx > L.padL + L.plotW || my < L.P.top || my > L.M.top + L.M.h) return;
    ev.preventDefault();
    zoomView(ev.deltaY > 0 ? 1.25 : 0.8, (mx - L.padL) / L.plotW);
  }, { passive: false });
  $("#zoom-in").addEventListener("click", () => zoomView(0.7));
  $("#zoom-out").addEventListener("click", () => zoomView(1.4));
  $("#zoom-all").addEventListener("click", showAllBars);
  $("#zoom-reset").addEventListener("click", resetView);

  if (window.ResizeObserver) {
    new ResizeObserver(() => drawChart()).observe($("#chart-wrap"));
  } else {
    window.addEventListener("resize", drawChart);
  }
  window.addEventListener("resize", () => { if (state.data) renderEquity(state.data); });

  load("IHSG", "5m");
}

if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
else init();
