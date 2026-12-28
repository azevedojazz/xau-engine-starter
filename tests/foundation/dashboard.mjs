// DOM mínimo para exercitar o módulo real com respostas HTTP controladas.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";

class Element {
  checked = false;
  dataset = {};
  children = [];
  get firstChild() { return this.children[0]; }
  attrs = {};
  classes = new Set();
  classList = {
    toggle: (name, on) => on ? this.classes.add(name) : this.classes.delete(name),
    contains: name => this.classes.has(name),
  };
  elements = { namedItem: name => get(name) };
  append(...items) {
    for (const item of items) if (item instanceof Element) item.parentNode = this;
    this.children.push(...items);
  }
  replaceChildren(...items) { this.children = items; }
  getAttribute(name) { return this.attrs[name]; }
  setAttribute(name, value) { this.attrs[name] = String(value); }
  reset() {}
  reportValidity() { return true; }
  focus() { document.activeElement = this; }
  addEventListener(name, listener) { this["on" + name] = listener; }
  removeAttribute(name) { delete this.attrs[name]; }
  prepend(item) { this.children.unshift(item); }
  scrollIntoView() {}
  querySelector() { return this.button ??= {}; }
}
const elements = new Map();
function get(id) {
  if (!elements.has(id)) elements.set(id, new Element());
  return elements.get(id);
}
for (const name of ["fill_price", "close_price", "manual_result_r"]) {
  Object.defineProperty(get(name), "valueAsNumber", {
    get() { return this.value === "" ? NaN : Number(this.value); },
  });
}
const steps = ["opMacro", "opSession", "opTrigger", "opTarget", "opJournal"];
const source = "xm_mt5";
const to = "2026-12-10T20:41:07Z";
const snapshot = {
  price_source: source, asof_utc: to, dossier_id: "d1", price: { last_close_m15: 100 }, session: {},
  fimathe: {
    state: "buy_triggered", state_detail: {}, consumed: {}, side_resolved: "buy",
    cr: { checks: {} }, marking: {}, armed: {}, targets: [], trigger: {},
    last_close_vs_50: {}, stop_suggestion: {},
  },
  management: { active: true, status: "hold", reasons: [] },
  volume: { volume_regime: "normal" }, flow: { adx: {}, vwap: {} }, volatility: {},
  calendar: { news_risk: { score_1_5: 1 }, source: {}, next_high_impact: {} },
  data_quality: { stale_sources: [], warnings: [] },
  trend: { d1: {}, h4: {}, h1: {} },
};
const requests = [];
const delays = [];
const attempts = [];
let responses = [];
const drawn = [];
let verdictStatus = 200;
let verdictCalls = 0, detailCalls = 0, planIdsCalls = 0;
let verdictList = [], openList, releaseHealth, detailResponse;
let weeklyCalls = 0, dossierCalls = 0, openCalls = 0;
let resets = 0;
let rendered;
let drawnSide, chartMessage, drawnPoints, drawnEntry;
const plan = { plan_id: "p2", status: "active", side: "sell", created_at: to };
let currentDossier = snapshot;
let filteredResponse;
const patches = [];
const writes = [], persisted = [];
let postStatus = 201;
const deferred = new Map();
function delayNext(path) {
  const request = Promise.withResolvers();
  deferred.set("/v1/" + path, request.promise);
  return request.resolve;
}
let buyPlan = "p1";
let testPlans = false;
const reply = data => ({ ok: true, json: () => data });
let gateEnabled = false, destination;
const removed = [];
const storage = { removeItem: name => removed.push(name), getItem: name => name === "xau.key" ? "test" : "dark" };
const background = [get("header"), get("decision"), get("footer")];
const document = {
  querySelectorAll: () => background,
  getElementById: get, createElement: () => new Element(), body: new Element(), documentElement: new Element(),
  createElementNS(ns) {
    assert.equal(ns, "http://www.w3.org/2000/svg");
    return new Element();
  },
};
const listeners = {};
const panes = [{ setStretchFactor() {} }, {}];
const studies = new Set();
let range;
const chartOptions = [];
const priceLines = new Set();
const chart = {
  panes: () => panes, subscribeCrosshairMove() {},
  applyOptions(opts) { chartOptions.push(opts); },
  timeScale: () => ({ getVisibleLogicalRange: () => range, setVisibleLogicalRange(value) { range = value; } }),
  addSeries(type, options, pane) {
    const series = {
      attachPrimitive() {}, applyOptions() {}, priceScale: () => ({ applyOptions() {} }),
      createPriceLine(line) {
        this.line = line;
        const handle = { line, applyOptions() {} };
        priceLines.add(handle);
        return handle;
      },
      removePriceLine(handle) { assert.ok(priceLines.delete(handle)); },
      setData(data) { this.data = data; },
    };
    if (pane === 2) {
      assert.equal(type, "Line");
      panes[2] = {};
      studies.add(series);
    }
    return series;
  },
  removeSeries(series) { assert.ok(studies.delete(series)); },
  removePane(index) { assert.equal(index, 2); panes.pop(); },
};
const chartCode = readFileSync(new URL("../../src/xau/ui/assets/chart.js", import.meta.url), "utf8");
const styles = readFileSync(new URL("../../src/xau/ui/assets/app.css", import.meta.url), "utf8");
function themeColors() {
  const root = document.documentElement.dataset.theme === "dark" ? ':root[data-theme="dark"]' : ":root";
  const palette = styles.split(root + " {")[1].split("}")[0];
  return { getPropertyValue: name => palette.split(name + ": ")[1]?.split(";")[0] ?? "" };
}
const charts = runInNewContext(chartCode.replaceAll("export ", "") + "\n({ indicators, setBars, setLevels, resetZoom, theme, price })", {
  document, LightweightCharts: { createChart: (_, options) => { assert.equal(options.layout.panes.enableResize, false); return chart; }, LineStyle: { Solid: 0 }, LineSeries: "Line" },
  getComputedStyle: themeColors,
});
const { indicators } = charts;
const code = readFileSync(new URL("../../src/xau/ui/assets/app.js", import.meta.url), "utf8");
assert.doesNotMatch(code, /demo/i);
assert.doesNotMatch(readFileSync(new URL("../../src/xau/ui/index.html", import.meta.url), "utf8"), /demo/i);
let formatPrice = String;
let elapsedMs = 0, timerTick, fixedNow, scheduled;
const app = runInNewContext(code.replace(/^import .*;/, "") +
  "\n({ get activePlan() { return activePlan; }, set testKey(value) { key = value; }, set testVerdictAccess(value) { verdictAccessDenied = !value; }, controls, set testData(value) { dossier = value; }, openDetail, awaitingReopenBar, latestReopenMs, pct, closedMessage, channelGuidance, renderManualPreview, renderDossier, decisionContext, configureLogout, api, health, decision, loadVerdicts, loadOpenVerdicts, refresh, weekly, showPlan, loadDossier, showDetail, loadBars, cards, duration, sparkline, countdown, renderSourceAge })", {
  location: { replace(path) { destination = path; } },
  Date: class extends Date { static now() { return (fixedNow ?? Date.parse(to)) + elapsedMs; } },
  document, indicators, resetZoom: charts.resetZoom,
  Node: Element, sessionStorage: storage, localStorage: storage, window: { addEventListener(name, fn) { listeners[name] = fn; } },
  FormData: class {
    *[Symbol.iterator]() { yield* [["cr_low", "95"], ["cr_high", "105"], ["side", "buy"]]; }
  },
  URLSearchParams, AbortSignal, clearTimeout, setInterval(fn) { timerTick = fn; }, theme() {}, brt: String, price: value => formatPrice(value),
  setLevels(f, vwap, entry) { drawnSide = f?.side_resolved; drawnEntry = entry?.entry; }, setBars(data, message, points) {
    chartMessage = message;
    drawnPoints = points;
    if (data.bars.length) { drawn.push(data); rendered = data; }
    else { resets++; rendered = undefined; }
  },
  TypeError,
  setTimeout(resolve, delay) {
    if (get("interval").value === "close") {
      scheduled = { resolve, delay };
      return;
    }
    assert.equal(get("updated").textContent, "Acordando servidor…");
    assert.equal(get("statusBanner").textContent, "Acordando servidor…");
    assert.equal(get("error").textContent, "");
    delays.push(delay);
    resolve();
  },
  fetch(path, options) {
    if (deferred.has(path)) {
      const next = deferred.get(path);
      deferred.delete(path);
      return next;
    }
    if (path === "/ui/session") return reply({ gate_enabled: gateEnabled, authenticated: true });
    if (path === "/ui/logout") {
      assert.equal(options.method, "POST");
      assert.equal(options.headers["X-Requested-With"], "xau-ui");
      return reply({ ok: true });
    }
    if (path === "/v1/probe") {
      attempts.push(options.method);
      const next = responses.shift();
      if (next instanceof Error) throw next;
      if (next === 200) return reply("ok");
      return { status: next, headers: { get: () => "1" }, json: () => ({ error: { message: "bad" } }) };
    }
    if (path === "/v1/health") return releaseHealth ? reply(live) : new Promise(resolve => { releaseHealth = resolve; });
    if (path.startsWith("/v1/news/")) return reply({ items: [{ title: "RSS", tags: [] }], source_status: { rss: "stale" } });
    if (path.startsWith("/v1/calendar/")) return reply({ events: [{ title: "Evento" }], source: { stale: true } });
    if (path === "/v1/verdicts?open_only=true&limit=101&order=desc") {
      openCalls++;
      return openList === null ? { status: 500 } : reply({ verdicts: openList ?? verdictList.filter(v =>
        v.action === "enter" && v.executed && !v.superseded_by?.length &&
        [v.closed_at, v.manual_result_r, v.close_price].every(value => value === "missing")) });
    }
    if (path === "/v1/verdicts/saved") return reply({ ...approved, verdict_id: "saved", action: "enter" });
    if (path.endsWith("/open-verdicts")) {
      planIdsCalls++;
      const plan_id = decodeURIComponent(path.split("/").at(-2));
      const verdict_ids = (openList ?? []).filter(v => v.plan_id === plan_id).map(v => v.verdict_id);
      return reply({ plan_id, verdict_ids, count: verdict_ids.length });
    }
    if (path.startsWith("/v1/verdicts/") && options.method === "GET") detailCalls++;
    if (detailResponse && path === "/v1/verdicts/" + detailResponse.verdict_id) return reply(detailResponse);
    if (path.startsWith("/v1/verdicts/") && options.method === "GET") {
      const id = decodeURIComponent(path.split("/").at(-1));
      const row = [...(openList ?? []), ...verdictList].find(v => v.verdict_id === id);
      return row ? reply(row) : { status: 404 };
    }
    if (path.startsWith("/v1/dossier/") && !path.includes("persist=true")) dossierCalls++;
    if (options.method === "POST") {
      writes.push({ path, body: JSON.parse(options.body) });
      if (path === "/v1/fimathe/plans" && postStatus === 409) buyPlan = "replacement";
      return postStatus === 201 ? { ...reply({ verdict_id: "saved", plan_id: "p2", price_source: source }), status: 201 }
        : { status: postStatus, json: async () => ({ error: { message: "regra" } }) };
    }
    if (path === "/v1/calibration/weekly") { weeklyCalls++; return { status: 500 }; }
    if (path === "/v1/fimathe/plans") return reply({ plans: [
      { plan_id: "sell", status: "active", side: "sell" }, { plan_id: buyPlan, status: "active", side: "buy" },
    ] });
    if (testPlans && path === "/v1/fimathe/plans/active") return reply({ plan });
    if (path.includes("persist=true")) persisted.push(path);
    if (testPlans && path.startsWith("/v1/bars/")) {
      const tf = new URL(path, "https://test").searchParams.get("tf");
      return reply({ ...bars, tf });
    }
    if (path === "/v1/fimathe/plans/active") return reply({ plan: "missing" });
    if (path.startsWith("/v1/dossier/")) return currentDossier ? reply(currentDossier) : { status: 500 };
    if (path.startsWith("/v1/bars/")) {
      return new Promise(resolve => requests.push({ path, send: data => resolve(reply(data)) }));
    }
    if (options.method === "PATCH") {
      patches.push(JSON.parse(options.body));
      if (path.startsWith("/v1/verdicts/ver_trade") || path.startsWith("/v1/verdicts/ver_pending")) {
        verdictList = [{ ...verdictList[0], ...patches.at(-1) }];
        return reply(verdictList[0]);
      }
      return reply(verdict);
    }
    if (path.includes("&action=")) return filteredResponse;
    assert.equal(path, "/v1/verdicts?limit=20&order=desc");
    verdictCalls++;
    return verdictStatus === 200 ? reply({ verdicts: verdictList }) : { status: verdictStatus };
  },
});

await new Promise(resolve => setImmediate(resolve));
assert.equal(app.pct(-0.001), "0%");
assert.equal(app.pct(-0.01), "-0,01%");
for (const open of [false, true, false]) {
  for (const id of ["quoteToggle", "contextDetailsToggle"]) {
    const button = get(id);
    if (button.attrs["aria-expanded"] !== String(open)) button.onclick();
    assert.equal(button.attrs["aria-expanded"], String(open));
  }
  assert.equal(get("costs").hidden, !open);
  assert.equal(get("quoteToggle").textContent, open ? "Ocultar cotação ▴" : "Detalhes da cotação ▾");
  assert.equal(get("decisionContext").classList.contains("details-open"), open);
  assert.equal(get("contextDetailsToggle").textContent, open ? "Ocultar ▴" : "Detalhes ▾");
}
function checkStep(id, text, tone) {
  assert.equal(get(id).textContent, text);
  assert.equal(get(id).className, tone);
  const stages = get("opStages").children;
  assert.equal(stages.length, 5);
  assert.equal(stages[steps.indexOf(id)].className, tone);
  assert.equal(stages[steps.indexOf(id)].textContent, "");
}
checkStep("opSession", "—", "muted");
checkStep("opTrigger", "Aguardando", "muted");
checkStep("opJournal", "—", "muted");
assert.equal(get("opSummary").textContent, "Sem dossiê");
assert.equal(get("pause").textContent, "—");
const pipeline = structuredClone(snapshot);
pipeline.fimathe.trigger.occurred = false;
app.decisionContext(pipeline);
checkStep("opJournal", "Aguardando", "muted");
assert.equal(get("delayMeter").children.length, 0);
assert.equal(get("delay").textContent, "Aparece quando uma vela M15 fechar além da ZN.");
assert.equal(get("delayHint").textContent, "Expansão 1 · limite ≤ 50%");
pipeline.session = { liquidity_session: "market_closed", ny_daily_pause_in_minutes: 0 };
app.decisionContext(pipeline);
assert.equal(get("opSummary").textContent, "Mercado fechado");
assert.equal(get("nySession").firstChild.children[1].textContent, "Fechado");
pipeline.trend.d1 = { bars_available: 200, ema50_gt_ema200: true };
pipeline.trend.h4 = { ...pipeline.trend.d1 };
pipeline.session = { liquidity_session: "ny_overlap", ny_daily_pause_in_minutes: 61 };
pipeline.fimathe.trigger.occurred = true;
pipeline.fimathe.consumed = { trigger_close_consumed_pct: 50, expansion1_consumed_pct: 50, current_expansion1_consumed_pct: 30 };
pipeline.price = { bid: 100, ask: 101 };
formatPrice = charts.price;
for (const [side, quote, stop, expected] of [
  ["buy", pipeline.price, 90.5, "US$ 10,50"],
  ["sell", pipeline.price, 112.25, "US$ 12,25"],
  ["buy", {}, 90.5, "US$ 11,50"],
  ["buy", pipeline.price, 101.5, "—"],
  ["sell", pipeline.price, undefined, "—"],
]) {
  app.decisionContext({ ...pipeline, price: quote, fimathe: {
    ...pipeline.fimathe, side_resolved: side, reference_entry: { price: 102 }, stop_suggestion: { price: stop },
  } });
  const costs = get("costHighlights").firstChild.children;
  assert.equal(get("costs").children.length, 3);
  assert.equal(get("costSpread").firstChild.firstChild.textContent, "Spread atual");
  assert.match(costs.at(-1).title, quote.ask ? /Ask\/Bid.*XM GOLD/ : /sem cotação ao vivo/);
  assert.equal(costs.at(-2).firstChild.textContent, "R estimado");
  assert.equal(costs.at(-1).firstChild.textContent, quote.ask ? "Risco agora · 0,01" : "Risco ref. · 0,01");
  assert.equal(costs.at(-1).children[1].textContent, expected);
}
formatPrice = String;
pipeline.execution = { estimated_r_t2: 1, spread_to_risk_pct: 4 };
pipeline.trend.h4.bars_available = 299;
app.decisionContext(pipeline);
checkStep("opMacro", "Alinhado (aquec.)", "muted");
assert.equal(get("macroHint").textContent, "EMA200 · requer 300 barras");
assert.equal(get("opSummary").textContent, "3 de 4 critérios · T2 ≥ 1R");
const dailyBadge = get("macro").firstChild.firstChild.children[1];
assert.equal(dailyBadge.className, "badge muted");
assert.equal(dailyBadge.textContent, "Alinhado · Alta (aquec.)");
pipeline.trend.d1.bars_available = 300;
app.decisionContext(pipeline);
checkStep("opMacro", "Alinhado (aquec.)", "muted");
pipeline.trend.h4.bars_available = 300;
app.decisionContext(pipeline);
checkStep("opTarget", "✓ T2 ≥ 1R", "positive");
assert.equal(get("opSummary").textContent, "4 de 4 critérios · T2 ≥ 1R");
app.renderDossier({ data: pipeline });
elapsedMs = 60000;
app.countdown();
checkStep("opSession", "! Atenção", "gold");
assert.equal(get("pause").className, "gold");
assert.equal(get("opSummary").textContent, "3 de 4 critérios · T2 ≥ 1R");
elapsedMs = 0;
app.renderDossier();
pipeline.execution.estimated_r_t2 = 0.99;
app.decisionContext(pipeline);
checkStep("opTarget", "! T2 < 1R", "gold");
assert.match(get("costHighlights").firstChild.firstChild.children[1].textContent, /T2 0.99$/);
assert.equal(get("opSummary").textContent, "4 de 4 critérios · T2 < 1R");
pipeline.execution.estimated_r_t2 = 1.25;
app.decisionContext(pipeline);
for (const id of ["opMacro", "opSession", "opTrigger"]) checkStep(id, "✓ OK", "positive");
checkStep("opTarget", "✓ T2 ≥ 1R", "positive");
assert.equal(get("opSummary").textContent, "4 de 4 critérios · T2 ≥ 1R");
assert.equal(get("macroHint").textContent, "D1 a favor · H4 não contra");
assert.equal(get("macro").firstChild.firstChild.children[1].textContent, "Alinhado · Alta");
assert.equal(get("nySession").firstChild.children[1].textContent, "NY Overlap");
assert.deepEqual(get("delay").firstChild.children.map(group => group.firstChild.textContent),
  ["Fechamento", "Máximo", "Último M15"]);
assert.equal(get("delay").firstChild.children[1].title, "Inclui a vela do gatilho");
assert.equal(get("delayMeter").children.length, 7);
assert.equal(get("delayMeter").children[1].attrs.class, "positive");
assert.match(get("costSpread").firstChild.children[1].textContent, /4% 1R/);
checkStep("opJournal", "✓ Gestão limpa", "positive");
const neutralH4 = { ...pipeline.trend.h4, ema50: 100, ema200: 100 };
app.decisionContext({ ...pipeline, trend: { ...pipeline.trend, h4: neutralH4 } });
checkStep("opMacro", "✓ OK", "positive");
assert.equal(get("macro").children[2].firstChild.children[1].textContent, "Neutro");
pipeline.fimathe.consumed.late_threshold_pct = 50;
pipeline.fimathe.consumed.late_flag = true;
pipeline.execution.estimated_r_t2 = "missing";
pipeline.management.alerts = [{ severity: "caution" }];
app.decisionContext(pipeline);
checkStep("opTrigger", "! Atrasado (extremo)", "gold");
checkStep("opTarget", "T2 indisponível", "muted");
assert.match(get("costSpread").firstChild.children[1].textContent, /4% 1R/);
checkStep("opJournal", "! Atenção", "gold");
pipeline.fimathe.consumed.late_threshold_pct = 49;
pipeline.execution.spread_to_risk_pct = "missing";
app.decisionContext(pipeline);
checkStep("opTrigger", "! Atrasado", "gold");
assert.equal(get("delay").firstChild.firstChild.children[1].textContent, "! 50%");
assert.equal(get("delayHint").textContent, "Expansão 1 · limite ≤ 49%");
assert.equal(get("delayMeter").children.at(-1).attrs.x1, "98");
assert.equal(get("delayMeter").children[1].attrs.class, "gold");
assert.doesNotMatch(get("costSpread").firstChild.children[1].textContent, /1R/);
delete pipeline.fimathe.consumed.late_threshold_pct;
delete pipeline.fimathe.consumed.late_flag;
pipeline.trend.h4.ema50_gt_ema200 = false;
pipeline.session.liquidity_session = "ny_late";
pipeline.fimathe.consumed.trigger_close_consumed_pct = 50.01;
pipeline.price = {};
pipeline.management.alerts = [{ severity: "low" }, { severity: "high" }];
app.decisionContext(pipeline);
checkStep("opMacro", "! Atenção", "gold");
checkStep("opSession", "! Atenção", "gold");
checkStep("opTrigger", "! Atrasado", "gold");
checkStep("opTarget", "Sem cotação", "muted");
assert.equal(get("costs").firstChild.children[1].textContent, "Aguarda XM Live");
checkStep("opJournal", "! Alerta alto", "negative");
pipeline.trend.d1.bars_available = 199;
pipeline.session = { liquidity_session: "london", ny_daily_pause_in_minutes: 60 };
pipeline.fimathe.state_detail.invalidated = true;
pipeline.management.alerts = [];
app.decisionContext(pipeline);
checkStep("opMacro", "Sem histórico", "muted");
checkStep("opSession", "! Atenção", "gold");
checkStep("opTrigger", "✕ Invalidado", "negative");
checkStep("opJournal", "✕ Invalidado", "negative");
app.decisionContext();
assert.equal(get("delayMeter").children.length, 0);
assert.equal(get("logout").hidden, true);
gateEnabled = true;
await app.configureLogout();
assert.equal(get("logout").hidden, false);

for (const [last_ok_utc, stale, tone, label] of [
  ["missing", true, "neutral", "XM Sem dados"],
  [to, true, "amber", "XM Desatualizado"],
  [to, false, "green", "XM Live"],
]) {
  app.health({ price_source: source, price_source_is_fallback: false, market_open: true,
    status: "ok", sources: { ["price." + source]: { last_ok_utc, stale } } });
  assert.equal(get("source").dataset.tone, tone);
  assert.equal(get("source").textContent, label);
}
for (const [age_s, suffix] of [[14, "há 14s"], [120, "há 2min"], [10800, "há 3h"], [172800, "há 2d"]]) {
  app.health({ price_source: source, price_source_is_fallback: false, market_open: true,
    status: "ok", sources: { ["price." + source]: { last_ok_utc: to, stale: false, age_s } } });
  assert.equal(get("source").textContent, "XM Live · " + suffix);
}

const tick = () => new Promise(resolve => setImmediate(resolve));
const loading = app.loadDossier();
await tick();
assert.equal(get("chartSync").hidden, false);
get("timeframes").onclick({ target: { tagName: "BUTTON", textContent: "H1" } });
await tick();
assert.equal(get("chartSync").hidden, false);
assert.equal(requests.length, 3);
for (const [i, tf] of ["M15", "H1"].entries()) {
  const params = new URL(requests[i].path, "https://example.org").searchParams;
  assert.equal(params.get("limit"), "180");
  assert.deepEqual([params.get("source"), params.get("to"), params.get("tf")], [source, to, tf]);
}
const bars = { source, to_utc: to, tf: "H1", bars: [{ c: 100 }] };
requests[1].send(bars);
requests[2].send({ ...bars, tf: "M15" });
await tick();
requests[0].send({ ...bars, tf: "M15" });
await loading;
assert.equal(get("chartSync").hidden, true);
const atrBars = Array.from({ length: 21 }, (_, i) => ({ h: i === 19 ? 105 : 101, l: 100, c: 100 }));
const simple = indicators(atrBars, { period: 2, method: "sma" });
const wilder = indicators(atrBars, { period: 2, method: "rma" });
assert.equal(simple.at(-1).atr_ratio_20, 2.5);
assert.equal(wilder.at(-1).atr_ratio_20, 1.7391);
assert.equal(wilder.at(-2).atr_ratio_20, undefined);
currentDossier = { ...snapshot, volatility: { atr_period: 2, atr_method: "rma" } };
const beforeRefresh = resets;
const reloading = app.loadDossier();
await tick();
assert.equal(resets, beforeRefresh);
const sameInstant = { ...bars, bars: atrBars, to_utc: to.replace("Z", ".000Z") };
requests[3].send(sameInstant);
requests[4].send({ ...bars, tf: "M15" });
await reloading;
assert.equal(resets, beforeRefresh);
assert.equal(get("context").children[1].firstChild.textContent, "ATR(2) RMA");
assert.equal(drawnPoints.at(-1).atr_ratio_20, 1.7391);
function chartState() {
  return [get("close").textContent, drawnSide, rendered?.bars.at(-1).c];
}
currentDossier = { ...snapshot, price: { last_close_m15: 90 },
  fimathe: { ...snapshot.fimathe, state: "sell_triggered", side_resolved: "sell" } };
const selling = app.loadDossier();
await tick();
assert.deepEqual(chartState(), ["100", "buy", 100]);
const sellBars = { ...bars, bars: [{ c: 90 }] };
requests.at(-2).send(sellBars);
await tick();
assert.deepEqual(chartState(), ["100", "buy", 100]);
requests.at(-1).send({ ...sellBars, tf: "M15" });
await selling;
assert.deepEqual(chartState(), ["90", "sell", 90]);
const failedBars = app.loadDossier();
await tick();
requests.at(-2).send({ ...sellBars, source: "wrong" });
requests.at(-1).send({ ...sellBars, tf: "M15" });
await failedBars;
assert.deepEqual(chartState(), ["90", undefined, undefined]);
const optionalM15Fail = app.loadDossier();
await tick();
requests.at(-2).send(sellBars);
requests.at(-1).send({ ...sellBars, tf: "M15", source: "wrong" });
await optionalM15Fail;
assert.deepEqual(chartState(), ["90", "sell", 90]);
const redraw = app.loadBars(source, to);
requests.at(-1).send(sellBars);
await redraw;
assert.deepEqual(chartState(), ["90", "sell", 90]);
currentDossier = undefined;
await app.loadDossier();
assert.deepEqual(chartState(), ["undefined", undefined, undefined]);
currentDossier = snapshot;
const recovering = app.loadDossier();
await tick();
requests.at(-2).send(bars);
requests.at(-1).send({ ...bars, tf: "M15" });
await recovering;
for (const mismatch of [{ source: "twelvedata" }, { to_utc: "2026-12-10T20:42:00Z" }, { tf: "M15" }]) {
  const loadingBars = app.loadBars(source, to);
  requests.at(-1).send({ ...bars, ...mismatch });
  await loadingBars;
}
assert.deepEqual(drawn, [bars, sameInstant, sellBars, sellBars, sellBars, bars]);
assert.equal(get("reason").textContent, "Sem veredito para este dossiê");
assert.equal(get("signal").textContent, "Gatilho M15 detectado");
assert.equal(get("decision").dataset.tone, "amber");
const gate = { passed: true, version: "gate.fimathe.v2" };
get("filter").value = "all";
const answers = {
  action: { answer: "enter", p: .8 }, late: { answer: "no" }, news_risk: { score: 1 },
  cr_valid: {}, closed_beyond_zn: {}, with_50_context: {},
};
snapshot.fimathe.trigger.occurred = true;
app.decisionContext(snapshot);
let approved = { dossier_id: "d1", verdict_id: "v1", gate, answers, superseded_by: [] };
for (const change of [{ dossier_id: "d2" }, { verdict_id: "v0", superseded_by: ["v1"] }]) {
  verdictList = [{ ...approved, ...change }];
  await Promise.all([app.loadVerdicts(), app.loadOpenVerdicts()]);
  assert.equal(get("decision").dataset.tone, "amber");
  assert.equal(get("opJournalNote").textContent, "Sem registro no Diário");
}
verdictList = [approved];
await app.loadVerdicts();
assert.equal(get("opJournalNote").textContent, "Veredito registrado");
app.renderDossier({ data: { ...snapshot, dossier_id: "d2" } });
assert.equal(get("opJournalNote").textContent, "Sem registro no Diário");
app.renderDossier({ data: snapshot });
assert.equal(get("opJournalNote").textContent, "Veredito registrado");
for (const [severity, status] of [["high", "! Alerta alto"], ["caution", "! Atenção"]]) {
  snapshot.management.alerts = [{ severity }];
  app.decisionContext(snapshot);
  await Promise.all([app.loadVerdicts(), app.loadOpenVerdicts()]);
  assert.equal(get("opJournalNote").textContent, "Veredito registrado");
  assert.equal(get("opJournal").textContent, status);
}
delete snapshot.management.alerts;
delete snapshot.fimathe.trigger.occurred;
app.decisionContext(snapshot);
await app.loadVerdicts();
assert.equal(get("managementHint").textContent, "Sem gatilho · aguardar ou pass");
assert.equal(get("opJournalNote").textContent, "Veredito registrado");
assert.equal(get("decision").dataset.tone, "green");
assert.equal(get("reason").textContent, "Compra · Gate aprovado · Modo observacional");
assert.equal(get("signal").textContent, "Gatilho M15 · gate aprovado");
for (const [severity, code, tone] of [
  ["info", "volume_climax_against", "green"], ["caution", "returned_inside_zn", "amber"],
  ["high", "volatility_expanding_against", "red"],
]) {
  snapshot.management.status = "reduce_or_exit";
  snapshot.management.alerts = [{ code, severity }];
  app.cards(snapshot);
  app.decision(approved);
  assert.equal(get("decision").dataset.tone, tone);
  assert.equal(get("management").dataset.tone, tone);
  assert.equal(get("reasons").children.length, 1);
  if (severity === "info") {
    app.decisionContext(snapshot);
    assert.equal(get("management").textContent, "Acompanhar · Pico de volume contra");
    checkStep("opJournal", "Acompanhar · info", "positive");
    assert.equal(get("managementHint").textContent, "Pico de volume contra");
    assert.match(get("costHighlights").firstChild.firstChild.title, /gate não exige R:R mínimo/);
  }
  delete snapshot.management.alerts;
  snapshot.management.reasons = [code];
  app.cards(snapshot);
  app.decision(approved);
  assert.equal(get("management").dataset.tone, tone);
  assert.equal(get("decision").dataset.tone, tone);
}
snapshot.management.reasons = [];
snapshot.management.status = "hold";
delete snapshot.management.alerts;
const live = { price_source: source, price_source_is_fallback: false, market_open: true,
  status: "ok", sources: { ["price." + source]: { last_ok_utc: to, stale: false } } };
for (const [price_source_is_fallback, market_open] of [[true, true], [false, false], [true, false]]) {
  app.health({ ...live, price_source_is_fallback, market_open });
  app.decision(approved);
  assert.equal(get("decision").dataset.tone, "amber");
  assert.equal(get("signal").textContent, "Compra · Atenção");
  assert.equal(get("reason").textContent, [!market_open && "Mercado fechado", price_source_is_fallback && "Nuvem Fallback"].filter(Boolean).join(" · "));
}
for (const state of ["no_cr", "armed"]) {
  snapshot.fimathe.state = state;
  app.decision();
  assert.equal(get("signal").textContent, "Aguardando gatilho");
  assert.equal(get("reason").textContent, "Mercado fechado · Nuvem Fallback");
}
snapshot.fimathe.state = "buy_triggered";
app.health(live);
app.decision(approved);
assert.equal(get("decision").dataset.tone, "green");
for (const reopen of ["2026-12-13T23:00:00Z", "2026-07-06T22:00:00Z", "2026-03-08T22:00:00Z", "2026-11-01T23:00:00Z"]) {
  const start = Date.parse(reopen);
  for (const elapsed of [7, 47, 80]) {
    fixedNow = start + elapsed * 60000;
    snapshot.asof_utc = new Date(fixedNow).toISOString();
    assert.equal(app.latestReopenMs(fixedNow), start);
    for (const close of ["missing", reopen, new Date(start - 3600000).toISOString()]) {
      snapshot.price.last_bar_close_utc = close;
      app.decision(approved);
      assert.match(get("reason").textContent, /Aguardando 1º M15 da reabertura/);
    }
    if (elapsed >= 15) {
      snapshot.price.last_bar_close_utc = new Date(start + 900000).toISOString();
      app.decision(approved);
      assert.equal(get("decision").dataset.tone, "green");
    }
  }
}
fixedNow = undefined;
snapshot.asof_utc = to;
delete snapshot.price.last_bar_close_utc;
get("interval").value = "off";
get("filter").value = "enter";
let finishFilter;
filteredResponse = new Promise(resolve => { finishFilter = resolve; });
get("filter").onchange();
assert.equal(get("decision").dataset.tone, "amber");
await tick();
assert.equal(get("decision").dataset.tone, "green");
finishFilter(reply({ verdicts: [{ ...approved, superseded_by: ["v2"] }] }));
await tick();
assert.equal(get("decision").dataset.tone, "amber");
filteredResponse = reply({ verdicts: [{ ...approved, superseded_by: ["v2"] }] });
get("filter").onchange();
await tick();
assert.equal(get("decision").dataset.tone, "amber");
filteredResponse = { status: 500 };
get("filter").value = "wait";
get("filter").onchange();
await tick();
assert.equal(get("decision").dataset.tone, "amber");
assert.equal(get("reason").textContent, "Erro ao consultar vereditos");
get("filter").value = "all";
get("filter").onchange();
await tick();
assert.equal(get("decision").dataset.tone, "amber");
approved = { ...approved, verdict_id: "v2" };
verdictList = [approved];
await app.loadVerdicts();
assert.equal(get("decision").dataset.tone, "green");
for (const [object, field, value] of [
  [snapshot.fimathe.consumed, "late_flag", true],
  [snapshot.calendar.source, "stale", true],
  [snapshot.data_quality, "stale_sources", ["price.xm_mt5"]],
  [snapshot.data_quality, "stale_sources", ["calendar.ff"]],
  [snapshot.data_quality, "warnings", ["m15_bars_missing"]],
]) {
  const old = object[field];
  object[field] = value;
  app.decision({ gate });
  assert.equal(get("decision").dataset.tone, "amber");
  object[field] = old;
}

// datetime-local normaliza :00 e descarta os milissegundos exibidos.
const verdict = { verdict_id: "v_datetime", gate, closed_at: "2026-12-10T20:41:00.123Z" };
Object.defineProperty(get("closed_at"), "value", {
  set(value) { this.normalized = value.replace(/:00$/, ""); },
  get() { return this.normalized; },
});
get("filter").value = "all";
const observed = { asof_utc: "2026-12-10T18:00:00Z", atr: 1.3999, rvol: 2, body_source: "last",
  strength: {
    m15: { status: "ok", close_utc: to, adx: 15.12, plus_di: 18.18, minus_di: 21.11, direction: "sell" },
    h1: { status: "ok", close_utc: to, adx: 34, plus_di: 30, minus_di: 15, direction: "buy" },
    h4: { status: "stale", close_utc: to },
  },
  h1_direction: "buy", h1_close_utc: to, body_atr: 0.6225, rvol_alert: true, filters: { atr: true, rvol: true, h1: true } };
app.cards({ ...currentDossier, observation: observed });
assert.match(get("adxPeriods").children[2].textContent, /divergentes/);
assert.equal(get("adxPeriods").firstChild.children[3].textContent, "Compradora");
assert.deepEqual(get("adxPeriods").firstChild.children[2].children.map(el => el.attrs.width),
  [String(200 * 30 / 45), String(200 - 200 * 30 / 45)]);
assert.match(get("diReadings").children[1].textContent, /\+DI 30.*−DI 15/);
assert.equal(get("adxPeriods").children[1].children[1].textContent, "Vela desatualizada");
assert.match(get("doubleH1").textContent, /Alta.*a favor da compra/);
assert.match(get("doubleH1").textContent, /fechamento .*\sBRT/);
assert.equal(get("macroH1").hidden, false);
for (const id of ["volume", "atr", "adx", "body"]) {
  const info = get(id + "Info"), help = get(id + "Help");
  info.onclick();
  assert.equal(info.getAttribute("aria-expanded"), "true");
  assert.equal(help.hidden, false);
  info.onclick();
  assert.equal(help.hidden, true);
}
assert.equal(get("volumeRef").textContent, "Dentro");
assert.equal(get("volumeMeter").children[1].attrs.width, "200");
for (const [value, regime, status] of [
  ["0.7721", "Comprimida", "Fora"], ["0.8", "Normal", "Dentro"], ["1.25", "Normal", "Dentro"],
  ["1.3", "Expandindo", "Dentro"], ["1.4", "Expandindo", "Dentro"], ["1.4001", "Expandindo", "Fora"],
]) {
  get("atrSlider").value = value;
  get("atrSlider").oninput();
  assert.equal(get("atrSimRegime").textContent, regime);
  assert.ok(get("atrSimStatus").textContent.includes(status));
  const sim = get("atrSimMeter").children;
  assert.equal(sim[4].attrs.x, "80");
  assert.equal(sim[4].attrs.width, "60");
  for (const marker of sim.slice(-2)) assert.equal(Number(marker.attrs.cx), Number(value) * 100);
}
get("atrPresets").onclick({ target: { dataset: { ratio: "1.30" } } });
assert.equal(get("atrSimValue").textContent, "1,30×");
assert.equal(get("atrSimRegime").textContent, "Expandindo");
assert.equal(get("atrSimStatus").textContent, "✓ Dentro");
assert.equal(get("atr").textContent, "1,3999×");
assert.equal(Number(get("atrMeter").children[3].attrs.cx), observed.atr * 100);
assert.equal(get("atrRef").textContent, "Dentro");
assert.match(get("volumeAlert").textContent, /1,80×/);
for (const [atr, regime, label, inside] of [
  [0.7721, "compressed", "Comprimida", false], [0.8, "normal", "Normal", true],
  [1.25, "normal", "Normal", true], [1.2501, "expanding", "Expandindo", true],
  [1.4, "expanding", "Expandindo", true], [1.4001, "expanding", "Expandindo", false],
]) {
  app.cards({ ...currentDossier, volatility: { atr_ratio_20: atr, volatility_regime: regime },
    observation: { ...observed, atr, filters: { atr: inside } } });
  assert.equal(get("volatility").textContent, label);
  assert.equal(get("atrRef").classList.contains("gold"), !inside);
  const [weak, normal, expanding, marker] = get("atrMeter").children;
  assert.deepEqual([weak, normal, expanding].map(el => el.attrs.x), ["0", "80", "125"]);
  assert.equal(Number(marker.attrs.cx), atr * 100);
}
app.cards({ ...currentDossier, volatility: { volatility_regime: "normal" }, volume: { volume_regime: "normal" },
  observation: { atr: "missing", rvol: "missing", filters: { atr: "missing", rvol: "missing" } } });
assert.equal(get("atrMeter").children.length, 3);
assert.equal(get("volumeMeter").children.length, 2);
assert.equal(get("volatility").textContent, "");
assert.equal(get("volumeRegime").textContent, "");
app.showDetail({ ...verdict, observation: { ...observed, h1_direction: "sell", filters: { h1: false } } });
assert.match(get("frozenFacts").children[3].textContent, /Baixa.*contra a compra/);
app.cards({ ...currentDossier, flow: { adx: { adx_14: 42, plus_di: 34, minus_di: 6 } },
  observation: { ...observed, strength: { m15: { status: "stale" } } } });
assert.equal(get("strength").textContent, "Vela desatualizada");
assert.equal(get("diBias").textContent, "");
app.cards({ ...currentDossier, observation: { ...observed, rvol: 0.76, rvol_alert: false,
  filters: { rvol: false, atr: "missing" } } });
assert.match(get("volumeRef").textContent, /^Fora/);
assert.match(get("atrRef").textContent, /^Sem dados/);
app.cards(currentDossier);
assert.equal(get("volumeRef").classList.contains("gold"), false);
assert.equal(get("diReadings").children.length, 0);
assert.equal(get("volumeAlert").textContent, "");
assert.equal(get("adxPeriods").children.length, 0);
assert.match(get("frozenFacts").children[4].children[2].textContent, /divergentes/);
assert.equal(get("doubleH1").textContent, "");
assert.match(get("frozenFacts").children[3].textContent, /Baixa.*contra a compra/);
app.showDetail(verdict);
assert.equal(get("frozenFacts").children.length, 0);
get("executed").value = "true";
await get("result").onsubmit({ preventDefault() {} });
assert.deepEqual(patches, [{ executed: true }]);
assert.equal(get("verdictError").textContent, "");
verdictStatus = 500;
await app.loadVerdicts();
assert.equal(get("decision").dataset.tone, "amber");
assert.equal(get("reason").textContent, "Erro ao consultar vereditos");
assert.equal(get("opJournalNote").textContent, "Diário indisponível");
testPlans = true;
verdictStatus = 200;
releaseHealth(reply(live));
await tick();
for (const id of ["news", "events"]) {
  assert.equal(get(id).firstChild.className, "gold");
  assert.equal(get(id).children.length, 2);
}
fixedNow = Date.parse("2026-12-10T20:45:05Z");
get("interval").value = "close";
get("interval").onchange();
const priorDossier = currentDossier;
currentDossier = { ...snapshot, price: { ...snapshot.price, last_bar_close_utc: to } };
for (const delay of [20000, 20000, 20000, 900000, 20000]) {
  await scheduled.resolve();
  assert.equal(scheduled.delay, delay);
}
currentDossier.price.last_bar_close_utc = "missing";
await scheduled.resolve();
assert.equal(scheduled.delay, 20000);
currentDossier.price.last_bar_close_utc = "2026-12-10T20:45:00Z";
await scheduled.resolve();
assert.equal(scheduled.delay, 900000);
get("interval").value = "off";
get("interval").onchange();
currentDossier = priorDossier;
fixedNow = undefined;
app.weekly({ enter_filters: { minimum: 4, by_source: { mt5_push: { atr: {
  n_eligible: 2, n_kept: 1, n_excluded: 1, n_unknown: 3, status: "inconclusive", avg_r_per_entry: 0.0012 } } } },
  week: "2026-W50", horizon_h: 24, totals: { verdicts: 3, enter: 2, wait_retest: 0, pass: 1 },
  warnings: ["multiple gate versions"], enter_all: { n: 2, n_t1: 1, n_t2: 2, status: "ok", status_t1: "inconclusive", status_t2: "ok" }, excluded: { pending: 2, unavailable: 1 },
  manual_vs_mechanical: { by_target_label: {} }, opportunity_summary: {}, passes: { n: 1, n_t1: 1, n_t2: 0, status: "ok", status_t1: "ok", status_t2: "inconclusive" },
  enter_by_probability: [], enter_by_target_label: {}, enter_by_volume_regime: {}, enter_by_volatility_regime: {} });
assert.match(get("week").textContent, /2026-W50 · 07\/12–13\/12 UTC.*enter 2 · wait_retest 0 · pass 1/);
assert.equal(get("pairSummary").children.at(-1).textContent, "multiple gate versions");
assert.match(get("buckets").firstChild.children[2].firstChild, /n_t1=1/);
assert.match(get("buckets").firstChild.children[5].firstChild, /T1 inconcl/);
assert.match(get("buckets").children[1].children[5].firstChild, /T2 inconcl/);
assert.match(get("buckets").children[1].children[5].title, /n=1 · n_t1=1 · n_t2=0/);
const filterCard = get("filterSummary").children.at(-1).firstChild;
assert.match(filterCard.firstChild.textContent, /ATR · Inconclusiva/);
assert.match(filterCard.children[1].textContent, /2 elegíveis.*3 desconhecidas/);
assert.match(filterCard.children[2].textContent, /R\/entrada 0,0012/);
assert.match(get("week").textContent, /pendentes 2 · indisponíveis 1/);
assert.match(get("pairSummary").firstChild.textContent, /Simulação mecânica/);
assert.match(get("pairSummary").children[1].textContent, /Executadas/);
app.weekly();
assert.equal(get("filterSummary").children.length, 0);
{
  const trade = structuredClone(snapshot);
  currentDossier = trade;
  const f = trade.fimathe;
  Object.assign(f, { state: "sell_triggered", side_resolved: "sell", marking: { plan_id: plan.plan_id } });
  f.trigger.occurred = true;
  f.consumed = { late_flag: true, trigger_close_consumed_pct: 40, expansion1_consumed_pct: 75,
    current_expansion1_consumed_pct: -71.28 };
  trade.price = { bid: 104, ask: 104.5, spread: 0.5, last_close_m15: 100 };
  trade.session = { liquidity_session: "ny_overlap", ny_daily_pause_in_minutes: 61 };
  const open = { ...approved, plan_id: plan.plan_id, dossier_id: "previous", verdict_id: "ver_trade", action: "enter",
    executed: true, side: "sell", created_at: to, fill_price: 99, entry: 98, target_label: "T1",
    target: 90, stop: 110, closed_at: "missing", close_price: "missing", manual_result_r: "missing" };
  const beforeEntry = (reason = "Entrada atrasada") => {
    assert.equal(get("signal").textContent, "Venda · Atenção");
    assert.equal(get("reason").textContent, reason);
    assert.equal(drawnEntry, undefined);
  };
  verdictList = [];
  await Promise.all([app.loadVerdicts(), app.loadOpenVerdicts()]);
  await app.loadDossier();
  beforeEntry();
  verdictList = [open];
  openList = null;
  await Promise.all([app.loadVerdicts(), app.loadOpenVerdicts()]);
  await tick();
  beforeEntry("Posições abertas desatualizadas · Entrada atrasada");
  openList = [];
  await app.loadOpenVerdicts();
  beforeEntry();
  verdictList = [];
  await app.loadVerdicts();
  for (const plan_id of [undefined, "missing", "other"]) {
    openList = [{ ...open, plan_id }];
    if (!plan_id) delete openList[0].plan_id;
    await app.loadOpenVerdicts();
    beforeEntry("Posição aberta fora deste plano (ver_trade) · Entrada atrasada");
    assert.equal(get("orphanOpen").hidden, false);
    assert.match(get("orphanOpen").firstChild.textContent, plan_id === "other" ? /plano other/ : /sem plano \/ manual/);
    get("orphanOpen").firstChild.onclick();
    await tick();
    assert.equal(get("verdicts").open, true);
    assert.match(get("selected").textContent, /ver_trade/);
  }
  openList = [{ ...open, plan_id: plan.plan_id }];
  f.targets = [{ label: "T1", price: 91 }, { label: "T2", price: 80 }];
  f.trigger.bar_open_utc = "2026-12-10T20:15:00Z";
  f.trigger.bar = { o: 100, h: 101, l: 97, c: 98 };
  f.state_detail.events = [1, 2].map(n => ({ type: "tp" + n + "_reached", time_utc: to }));
  await app.loadOpenVerdicts();
  assert.equal(drawnEntry, 99);
  assert.equal(get("orphanOpen").hidden, true);
  assert.equal(get("ruler").attrs["aria-label"], "Stop 110, Entrada 99, T1 90, T2 80, saída atual 104.5");
  assert.equal(get("distances").textContent, "Base: entrada registrada (saída atual) · Alvo reg. T1 90 · plano T1 91 (tocado) · T2 24.5 (tocado)");
  assert.deepEqual(get("reasons").children.map(el => el.textContent), ["T1 tocado · " + to, "T2 tocado · " + to]);
  assert.equal(get("openActiveTrade").hidden, false);
  get("openActiveTrade").onclick();
  await tick();
  assert.match(get("selected").textContent, /ver_trade/);
  // R9-A1 / M1: a selected position cannot hide another stop or borrow a different feed.
  const r9Other = { ...open, verdict_id: "r9_other", plan_id: "other", stop: 103, price_source: source };
  const foreign = { ...r9Other, verdict_id: "r9_foreign", plan_id: plan.plan_id, price_source: "twelvedata" };
  openList = [foreign];
  await app.loadOpenVerdicts();
  assert.match(get("reason").textContent, /Posição aberta neste plano \(r9_foreign\)/);
  checkStep("opJournal", "! Stop não monitorado", "gold");
  assert.match(get("managementHint").textContent, /r9_foreign/);
  assert.equal(get("management").textContent, "Stop não monitorado · Conferir");
  assert.equal(get("management").dataset.tone, "amber");
  openList = [open, foreign];
  await app.loadOpenVerdicts();
  assert.doesNotMatch(get("reason").textContent, /Stop registrado ultrapassado/);
  assert.equal(get("decision").dataset.tone, "amber");
  assert.match(get("reason").textContent, /Stop não monitorado.*r9_foreign/);
  app.health({ ...live, price_source: "twelvedata", price_source_is_fallback: true });
  await app.loadOpenVerdicts();
  assert.match(get("reason").textContent, /Fonte em transição/);
  assert.doesNotMatch(get("reason").textContent, /Nuvem Fallback/);
  app.health(live);
  openList.push(r9Other, { ...r9Other, verdict_id: "r9_another" });
  await app.loadOpenVerdicts();
  assert.equal(get("decision").dataset.tone, "red");
  assert.match(get("reason").textContent, /r9_other.*Venda.*Stop 103.*\+ 1 outro/);
  assert.doesNotMatch(get("reason").textContent, /ultrapassado em r9_foreign/);
  assert.match(get("reason").textContent, /Stop não monitorado \(r9_foreign: fonte twelvedata ≠ xm_mt5\)/);
  const foreignChip = get("orphanOpen").children.find(el => el.textContent.includes("r9_foreign"));
  assert.match(foreignChip.textContent, /fonte twelvedata ≠ xm_mt5 · stop não monitorado/);
  assert.doesNotMatch(foreignChip.textContent, /acompanhar/);
  assert.match(get("orphanOpen").firstChild.textContent, /! Stop ultrapassado/);
  checkStep("opJournal", "! Stop em outra posição", "negative");
  assert.match(get("managementHint").textContent, /r9_other.*2/);
  assert.equal(get("management").textContent, "Stop ultrapassado em r9_other · Conferir");
  trade.price.ask = 102;
  await app.loadOpenVerdicts();
  assert.equal(get("decision").dataset.tone, "amber");
  assert.match(get("reason").textContent, /Stop observado anteriormente em outra posição: r9_other.*104.5/);
  checkStep("opJournal", "! Stop observado", "gold");
  assert.equal(get("management").textContent, "Stop observado · Conferir");
  trade.price.ask = 104.5;
  openList = [r9Other];
  trade.price_source = "twelvedata";
  await app.loadOpenVerdicts();
  assert.match(get("reason").textContent, /Stop observado anteriormente em 104.5.*r9_other.*Stop não monitorado/);
  checkStep("opJournal", "! Stop observado", "gold");
  assert.equal(get("management").textContent, "Stop observado · Conferir");
  trade.price_source = source;
  // R9-M6: an old dossier still warns about the next pause.
  openList = [open];
  await app.loadOpenVerdicts();
  fixedNow = Date.parse("2026-12-11T21:59:30Z");
  app.countdown();
  assert.equal(get("decision").dataset.tone, "red");
  assert.match(get("reason").textContent, /Pausa 17h NY em < 1 min.*Sessão reaberta/);
  fixedNow = undefined;
  app.countdown();
  const detailTrade = { ...open, verdict_id: "ver_detail" };
  openList = [detailTrade];
  trade.price = { ...trade.price, bid: 89.5, ask: 90 };
  await app.loadOpenVerdicts();
  trade.price = { ...trade.price, bid: 104, ask: 104.5 };
  await app.loadOpenVerdicts();
  assert.match(get("reason").textContent, /Alvo observado anteriormente em 90/);
  detailResponse = { ...detailTrade, close_price: 90 };
  get("openActiveTrade").onclick();
  await tick();
  beforeEntry();
  await app.loadOpenVerdicts();
  beforeEntry("Posições abertas desatualizadas · Entrada atrasada");
  detailResponse = undefined;
  openList = [open];
  const livePrice = trade.price;
  for (const timing of [{ quote_time_utc: "2026-12-10T20:41:06Z" }, { quote_age_s: 2 }]) {
    trade.price = { ...timing, bid: 111, ask: 112, last_close_m15: 89, last_bar_close_utc: "2026-12-10T20:30:00Z" };
    await app.loadOpenVerdicts();
    assert.match(get("reason").textContent, /Aguardando cotação ou M15 após a entrada/);
    assert.doesNotMatch(get("reason").textContent, /Stop registrado|Alvo T1 atingido/);
    assert.match(get("costSpread").firstChild.textContent, /Aguardando cotação/);
    trade.price.last_bar_close_utc = "2026-12-10T20:45:00Z";
    await app.loadOpenVerdicts();
    assert.match(get("reason").textContent, /Alvo T1 atingido.*estimativa M15/);
  }
  trade.price = { bid: "missing", ask: "missing", last_close_m15: 112, last_bar_close_utc: "2026-12-10T20:30:00Z" };
  await app.loadOpenVerdicts();
  assert.match(get("reason").textContent, /Aguardando cotação ou M15 após a entrada/);
  assert.doesNotMatch(get("reason").textContent, /Stop registrado ultrapassado/);
  assert.match(get("costSpread").firstChild.textContent, /Aguardando cotação/);
  trade.price.last_bar_close_utc = "2026-12-10T20:45:00Z";
  await app.loadOpenVerdicts();
  assert.match(get("reason").textContent, /Stop registrado ultrapassado.*estimativa M15/);
  trade.price.last_close_m15 = 89;
  await app.loadOpenVerdicts();
  assert.match(get("reason").textContent, /Alvo T1 atingido.*estimativa M15/);
  trade.price = { ...livePrice, ask: 90 };
  await app.loadOpenVerdicts();
  assert.match(get("reason").textContent, /Stop observado anteriormente em 112 \(estimativa M15\).*Alvo T1 atingido/);
  trade.price = livePrice;
  await app.loadOpenVerdicts();
  assert.match(get("reason").textContent, /Stop observado anteriormente em 112/);
  const originalSession = trade.session;
  for (const pause of ["2026-12-10T22:00:00Z", "2026-07-06T21:00:00Z"]) {
    fixedNow = Date.parse(pause) - 30000;
    trade.asof_utc = new Date(fixedNow).toISOString();
    trade.session = { liquidity_session: "ny_late", ny_daily_pause_in_minutes: 0, next_daily_pause_utc: pause };
    app.countdown();
    assert.match(get("reason").textContent, /Pausa 17h NY em < 1 min/);
    fixedNow += 30000;
    app.countdown();
    checkStep("opSession", "! Em pausa", "negative");
    assert.equal(get("market").textContent, "Em pausa diária");
    assert.equal(get("decision").dataset.tone, "red");
    fixedNow += 1234567;
    trade.asof_utc = new Date(fixedNow).toISOString();
    trade.session.next_daily_pause_utc = new Date(Date.parse(pause) + 86400000).toISOString();
    await app.loadOpenVerdicts();
    assert.match(get("reason").textContent, /Em pausa diária/);
    app.decision(approved);
    assert.equal(get("decision").dataset.tone, "red");
    assert.match(get("reason").textContent, /Em pausa diária/);
    fixedNow = Date.parse(pause) + 3600000;
    app.countdown();
    checkStep("opSession", "! Atualizar", "gold");
    assert.equal(get("decision").dataset.tone, "amber");
    assert.match(get("pause").textContent, /Sessão reaberta às 18h NY/);
    assert.match(get("reason").textContent, /atualizar dados/);
  }
  for (const [friday, sunday] of [["2026-03-06T22:00Z", "2026-03-08T22:00Z"],
    ["2026-10-30T21:00Z", "2026-11-01T23:00Z"]]) {
    trade.asof_utc = new Date(Date.parse(friday) - 30000).toISOString();
    trade.session = { liquidity_session: "ny_late", next_daily_pause_utc: friday };
    for (fixedNow of [Date.parse(friday), Date.parse(friday) + 86400000, Date.parse(sunday) - 1]) {
      app.countdown();
      checkStep("opSession", "! Fechado", "negative");
      assert.equal(get("decision").dataset.tone, "red");
      assert.match(get("reason").textContent, /Mercado fechado — conferir posição aberta/);
      assert.match(get("pause").textContent, /reabre dom 18h/);
    }
    fixedNow = Date.parse(friday);
    delayNext("fimathe/plans/active")(reply({ plan: "missing" }));
    await app.loadDossier();
    assert.equal(app.activePlan, undefined);
    assert.equal(get("signal").textContent, "Posição aberta · Mercado fechado");
    assert.equal(get("decision").dataset.tone, "red");
    assert.match(get("reason").textContent, /ver_trade .*Venda/);
    assert.doesNotMatch(get("reason").textContent, /Entrada|Stop|T1/);
    assert.equal(drawnEntry, undefined);
    checkStep("opSession", "! Fechado", "negative");
    const savedDossier = currentDossier;
    currentDossier = undefined;
    openList = Array.from({ length: 101 }, (_, i) => ({ ...open, verdict_id: "vw_" + i }));
    await app.loadOpenVerdicts();
    currentDossier = savedDossier;
    delayNext("fimathe/plans/active")(reply({ plan: "missing" }));
    await app.loadDossier();
    assert.equal(get("signal").textContent, "Posição aberta · Mercado fechado");
    assert.equal(get("decision").dataset.tone, "red");
    assert.match(get("reason").textContent, /Lista de posições abertas parcial \(100\+\)/);
    currentDossier = undefined;
    await app.loadDossier();
    assert.equal(get("signal").textContent, "Posição aberta · Mercado fechado");
    assert.equal(get("decision").dataset.tone, "red");
    checkStep("opSession", "! Fechado", "negative");
    assert.match(get("reason").textContent, /Dossiê indisponível/);
    assert.match(get("reason").textContent, /Lista de posições abertas parcial \(100\+\)/);
    currentDossier = savedDossier;
    openList = [open];
    await app.loadOpenVerdicts();
    await app.loadDossier();
    // R7-B2: closing last open position while dossier is unavailable clears #opSession and #opSummary.
    currentDossier = undefined;
    await app.loadDossier();
    checkStep("opSession", "! Fechado", "negative");
    openList = [];
    await app.loadOpenVerdicts();
    checkStep("opSession", "—", "muted");
    assert.equal(get("opSummary").textContent, "Sem dossiê");
    assert.equal(get("signal").textContent, "Sem dados atuais");
    // R7-B3: countdown() with dossier unavailable updates #pause and banner live (Thu 16:46 -> 16:59:30 NY).
    openList = [open];
    await app.loadOpenVerdicts();
    fixedNow = Date.parse("2026-12-10T21:46:00Z");
    app.countdown();
    assert.match(get("pause").textContent, /14 min/);
    assert.match(get("reason").textContent, /14 min/);
    fixedNow = Date.parse("2026-12-10T21:59:30Z");
    app.countdown();
    assert.match(get("pause").textContent, /< 1 min/);
    assert.match(get("reason").textContent, /< 1 min/);
    currentDossier = savedDossier;
    await app.loadDossier();
    fixedNow = Date.parse(sunday);
    app.countdown();
    checkStep("opSession", "! Atualizar", "gold");
    trade.asof_utc = friday;
    trade.session = { liquidity_session: "market_closed", ny_daily_pause_in_minutes: 0 };
    app.countdown();
    assert.match(get("pause").textContent, /Sessão reaberta/);
  }
  fixedNow = undefined;
  trade.asof_utc = to;
  trade.session = originalSession;
  await app.loadDossier();
  const lateList = delayNext("verdicts?limit=20&order=desc");
  const pendingList = app.loadVerdicts();
  openList = [];
  await app.loadOpenVerdicts();
  const count = openCalls;
  const retryList = delayNext("verdicts?limit=20&order=desc");
  lateList(reply({ verdicts: [open] }));
  await tick();
  assert.equal(get("rows").firstChild.children[3].firstChild, "Atualizando…");
  assert.equal(deferred.has("/v1/verdicts?limit=20&order=desc"), false);
  retryList(reply({ verdicts: [] }));
  await pendingList;
  beforeEntry();
  assert.equal(openCalls, count);
  verdictList = [open];
  await app.loadVerdicts();
  await tick();
  assert.equal(openCalls, count + 1);
  assert.equal(get("rows").firstChild.children[3].firstChild, "Atualizando…");
  beforeEntry();
  // R6-M1: list arrives open, open_only returns empty -> atualizando…, stays after retry, detail closes to fechada.
  const r6m1 = { ...open, verdict_id: "ver_r6_m1" };
  verdictList = openList = [r6m1];
  await app.loadOpenVerdicts();
  await app.loadVerdicts();
  assert.equal(get("rows").firstChild.children[3].firstChild, "Aberta");
  const retryRows = delayNext("verdicts?limit=20&order=desc");
  openList = [];
  await app.loadOpenVerdicts();
  assert.equal(get("rows").firstChild.children[3].firstChild, "Atualizando…");
  assert.equal(deferred.has("/v1/verdicts?limit=20&order=desc"), false);
  retryRows(reply({ verdicts: [r6m1] }));
  await tick();
  assert.equal(get("rows").firstChild.children[3].firstChild, "Atualizando…");
  detailResponse = { ...r6m1, manual_result_r: 0 };
  await app.openDetail(r6m1.verdict_id);
  assert.equal(get("rows").firstChild.children[3].firstChild, "Fechada");
  assert.equal(get("rows").firstChild.children[6].firstChild, "0");
  detailResponse = undefined;
  const outdated = { ...open, verdict_id: "ver_delayed" };
  const lateDetail = delayNext("verdicts/ver_delayed");
  const pendingDetail = app.openDetail(outdated.verdict_id);
  verdictList = [{ ...outdated, superseded_by: ["new_id"] }];
  await app.loadVerdicts();
  detailResponse = outdated;
  lateDetail(reply(outdated));
  await pendingDetail;
  assert.equal(get("result").inert, true);
  assert.equal(get("result").querySelector("button").disabled, true);
  assert.match(get("resultStatus").textContent, /substituído por new_id/);
  assert.equal(get("correctOpen").hidden, true);
  assert.deepEqual(JSON.parse(get("json").textContent).superseded_by, ["new_id"]);
  assert.match(get("resultStatus").textContent, /Detalhe desatualizado/);
  detailResponse = undefined;
  verdictList = [];
  const other = { ...open, verdict_id: "ver_second" };
  openList = [open, other, { ...open, verdict_id: "ver_manual", plan_id: "missing" }];
  await app.loadOpenVerdicts();
  assert.equal(get("orphanOpen").children.length, 2);
  assert.match(get("orphanOpen").firstChild.firstChild.textContent, /Outra posição aberta neste plano · ver_second/);
  assert.match(get("orphanOpen").children[1].textContent, /ver_manual.*sem plano/);
  get("orphanOpen").firstChild.firstChild.onclick();
  assert.match(get("opSummary").textContent, /ver_second/);
  assert.equal(get("orphanOpen").firstChild.children[1].textContent, "Diário");
  get("orphanOpen").firstChild.firstChild.onclick();
  assert.match(get("opSummary").textContent, /ver_trade/);
  const positions = openList;
  openList = Array.from({ length: 100 }, (_, i) => ({ ...open, verdict_id: "v_" + i }));
  await app.loadOpenVerdicts();
  assert.doesNotMatch(get("reason").textContent, /Lista de posições abertas parcial/);
  assert.equal(get("orphanOpen").children.length, 99);
  openList.push({ ...open, verdict_id: "v_extra" });
  await app.loadOpenVerdicts();
  assert.equal(get("orphanOpen").children.length, 100);
  assert.match(get("reason").textContent, /Lista de posições abertas parcial/);
  assert.match(get("orphanOpen").firstChild.textContent, /limitada a 100/);
  openList = positions;
  await app.loadOpenVerdicts();
  app.renderDossier();
  assert.equal(get("orphanOpen").hidden, false);
  assert.equal(get("orphanOpen").children.length, 3);
  await app.loadDossier();
  openList = null;
  await app.loadOpenVerdicts();
  assert.equal(get("orphanOpen").children.length, 2);
  assert.equal(get("decision").dataset.tone, "amber");
  await get("closePlan").onclick();
  const previousPosts = writes.length;
  await get("confirmPlan").onclick();
  assert.equal(writes.length, previousPosts);
  assert.match(get("planStatus").textContent, /desatualizadas/);
  openList = [open];
  await get("confirmPlan").onclick();
  assert.equal(writes.length, previousPosts);
  assert.match(get("planStatus").textContent, /posições abertas mudaram/);
  const releasePending = delayNext("verdicts?limit=20&order=desc");
  const pendingBeforeStop = app.loadVerdicts();
  trade.price.ask = 110.55;
  await app.loadOpenVerdicts();
  releasePending(reply({ verdicts: [{ ...open, executed: false }] }));
  await pendingBeforeStop;
  assert.equal(get("decision").dataset.tone, "red");
  assert.match(get("reason").textContent, /Stop registrado ultrapassado/);
  checkStep("opJournal", "! Stop ultrapassado", "negative");
  assert.equal(get("managementHint").textContent, "Conferir posição e registrar fechamento no Diário");
  assert.equal(get("management").textContent, "Stop ultrapassado · Conferir");
  assert.equal(get("management").dataset.tone, "red");
  trade.price.ask = 90;
  await app.loadOpenVerdicts();
  assert.equal(get("decision").dataset.tone, "amber");
  assert.match(get("reason").textContent, /Stop observado anteriormente em 110.55/);
  assert.match(get("reason").textContent, /Alvo T1 atingido/);
  checkStep("opJournal", "! Alvo atingido", "gold");
  assert.equal(get("managementHint").textContent, "Alvo T1 atingido · conferir saída no Diário");
  assert.equal(get("management").textContent, "Alvo T1 atingido · Conferir");
  assert.equal(get("management").dataset.tone, "amber");
  const priorManagement = trade.management;
  trade.management = { ...priorManagement, alerts: [{ severity: "caution", code: "returned_inside_zn" }] };
  await app.loadOpenVerdicts();
  checkStep("opJournal", "! Alvo atingido", "gold");
  assert.match(get("managementHint").textContent, /conferir saída no Diário \(.+\)/);
  trade.management = { ...priorManagement, alerts: [{ severity: "high", code: "critical" }] };
  await app.loadOpenVerdicts();
  checkStep("opJournal", "! Alerta alto", "negative");
  assert.equal(get("managementHint").textContent, "Revisar posição");
  assert.equal(get("management").textContent, "Alerta de gestão");
  assert.equal(get("management").dataset.tone, "red");
  trade.management = priorManagement;
  trade.price.ask = 104.5;
  openList = [{ ...open, target_label: "other", target: 88 }];
  await app.loadOpenVerdicts();
  assert.match(get("ruler").attrs["aria-label"], /Entrada 99, T1 91, Alvo 88, T2 80/);
  assert.match(get("distances").textContent, /Alvo reg. 88/);
  const targets = f.targets;
  f.targets = [targets[1]];
  openList = [{ ...open, target_label: "T2", target: 80 }];
  await app.loadOpenVerdicts();
  assert.match(get("ruler").attrs["aria-label"], /Entrada 99, T2 80/);
  assert.doesNotMatch(get("distances").textContent, /T1 —/);
  assert.doesNotMatch(get("distances").textContent, /Régua indisponível/);
  f.targets = targets;
  openList = [{ ...open, target_label: "T2", target: 80, fill_price: 89 }];
  await app.loadOpenVerdicts();
  assert.match(get("ruler").attrs["aria-label"], /Entrada 89, T2 80/);
  trade.price.ask = 80;
  await app.loadOpenVerdicts();
  assert.equal(get("decision").dataset.tone, "amber");
  checkStep("opJournal", "! Alvo atingido", "gold");
  assert.equal(get("managementHint").textContent, "Alvo T2 atingido · conferir saída no Diário");
  assert.equal(get("management").textContent, "Alvo T2 atingido · Conferir");
  assert.equal(get("management").dataset.tone, "amber");
  trade.price.ask = 104.5;
  openList = [open];
  await app.loadOpenVerdicts();
  assert.match(get("reason").textContent, /Stop observado anteriormente em 110.55/);
  checkStep("opJournal", "! Stop observado", "gold");
  assert.match(get("managementHint").textContent, /Stop observado anteriormente em 110.55/);
  assert.equal(get("management").dataset.tone, "amber");
  const cleanTrade = { ...open, verdict_id: "ver_clean" };
  openList = [cleanTrade];
  await app.loadOpenVerdicts();
  assert.equal(get("decision").dataset.tone, "green");
  assert.doesNotMatch(get("reason").textContent, /observado anteriormente/);
  openList = [open];
  await app.loadOpenVerdicts();
  assert.match(get("planWarning").textContent, /operação aberta ver_trade continuará pendente/);
  app.health({ ...live, price_source_is_fallback: true });
  await app.showPlan({ previous: plan.plan_id, body: { side: "sell" } });
  assert.match(get("planWarning").textContent, /operação aberta ver_trade.*já tem gatilho.*fonte fallback/);
  get("cancelPlan").onclick();
  app.health(live);
  trade.calendar.news_risk.reasons = ["no matching High/Medium USD/other-currency rule"];
  trade.calendar.next_high_impact.title = "USD · CPI";
  const ask = trade.price.ask;
  delete trade.price.ask;
  await app.loadDossier();
  assert.equal(get("event").textContent, "Próximo USD: USD · CPI");
  assert.match(get("distances").textContent, /fech. M15.*T1 90 /);
  assert.equal(get("bodySource").textContent, "Vela do gatilho M15 · 2026-12-10T20:30:00.000Z");
  for (const [reason, score, label] of [
    ["High USD within [-15,30] min (m=2)", 5, /USD · evento de impacto alto na janela de risco/],
    ["High USD behind in [-60,-15) min (m=-20)", 4, /alto recente/],
    ["High EUR within score-5 window [-15,30] min (m=2)", 4, /EUR · evento de impacto alto/],
    ["Medium USD ahead in (30,240] min (m=40)", 2, /médio próximo/],
  ]) {
    trade.calendar.news_risk = { score_1_5: score, reasons: [reason] };
    app.cards(trade);
    assert.match(get("riskReason").textContent, label);
  }
  trade.calendar.news_risk = { score_1_5: "missing", reasons: ["calendar snapshot unavailable at asof", "calendar source is stale"] };
  trade.calendar.next_high_impact.minutes_until = 12;
  trade.management.next_event_minutes = 25;
  app.cards(trade);
  assert.equal(get("riskReason").textContent, "Calendário indisponível neste instante · Fonte do calendário desatualizada");
  assert.equal(get("event").textContent, "Próximo USD: USD · CPI");
  assert.equal(get("countdown").textContent, "em 12 min");
  delete trade.calendar.next_high_impact.minutes_until;
  delete trade.management.next_event_minutes;
  trade.calendar.news_risk = { score_1_5: 1, reasons: ["no matching High/Medium USD/other-currency rule"] };
  app.cards(trade);
  assert.equal(get("riskReason").textContent, "");
  trade.price.ask = ask;
  openList = undefined;
  verdictList = [{ ...open, action: "pass", plan_id: plan.plan_id }];
  await Promise.all([app.loadVerdicts(), app.loadOpenVerdicts()]);
  assert.equal(get("opJournalNote").textContent, "Decisão anterior · pass (ver_trade)");
  assert.match(get("distances").textContent, /^Plano M15 .*\(tocado\)/);
  delete f.state_detail.events;
  delete f.trigger.bar;
  f.targets = [];
  for (const change of [{ action: "pass" }, { superseded_by: ["v2"] }, { executed: false }]) {
    verdictList = [{ ...open, ...change,
      ...(change.executed === false ? { fill_price: "missing", entry: 99 } : {}),
      verdict_id: change.superseded_by ? "ver_old" : change.executed === false ? "ver_pending" : open.verdict_id }];
    await Promise.all([app.loadVerdicts(), app.loadOpenVerdicts()]);
    beforeEntry();
  }
  formatPrice = charts.price;
  const resultValues = () => ["executed", "fill_price", "close_price", "closed_at", "manual_result_r"]
    .map(name => get(name).value);
  for (const [side, dir] of [["buy", 1], ["sell", -1]]) {
    app.showDetail({ ...open, side, stop: 100 - dir * 10, close_price: 99 });
    assert.equal(get("resultPreview").textContent, "R calculado pela saída: 0,00R (US$ 0,00 em 0,01 lote) · base: entrada real");
    get("fill_price").value = "100";
    get("manual_result_r").value = "3";
    for (const [delta, label, tone] of [
      [5, "+0,50R (+US$ 5,00", "positive"], [-5, "-0,50R (-US$ 5,00", "negative"],
      [0, "0,00R (US$ 0,00", ""], [-0.001, "0,00R (US$ 0,00", ""],
    ]) {
      get("close_price").value = String(100 + dir * delta);
      const before = resultValues();
      get("result").oninput();
      assert.deepEqual(resultValues(), before);
      assert.equal(get("resultPreview").textContent, "R calculado pela saída: " + label + " em 0,01 lote) · base: entrada real · difere do R manual");
      assert.equal(get("resultPreview").className, tone);
    }
    get("close_price").value = "";
    get("result").oninput();
    assert.equal(get("resultPreview").textContent, "");
    get("fill_price").value = "";
    get("close_price").value = "99";
    get("result").oninput();
    assert.match(get("resultPreview").textContent, /: 0,00R/);
    get("dismiss").onclick();
    assert.equal(get("resultPreview").textContent, "");
  }
  app.showDetail({ ...open, fill_price: "missing", close_price: 98, manual_result_r: 0.1 });
  assert.match(get("resultPreview").textContent, /base: entrada de referência · difere do R manual/);
  formatPrice = String;
  app.showDetail(open);
  get("executed").value = "false";
  await get("result").onsubmit({ preventDefault() {} });
  assert.equal(get("resultStatus").textContent, "Marque Executado = Sim para manter preços ou resultado.");
  app.showDetail({ ...open, superseded_by: ["new"] });
  assert.ok(get("result").inert && get("result").querySelector("button").disabled);
  assert.match(get("resultStatus").textContent, /substituído por new/);
  app.showDetail(verdictList[0]);
  assert.ok(!get("result").inert && !get("result").querySelector("button").disabled);
  assert.equal(get("rows").firstChild.children[3].firstChild, "Pendente");
  get("fill_price").value = "100";
  await get("result").onsubmit({ preventDefault() {} });
  assert.match(get("resultStatus").textContent, /Marque Executado/);
  app.showDetail(verdictList[0]);
  const weeklyBefore = weeklyCalls;
  get("weekly").open = true;
  get("executed").value = "true";
  await get("result").onsubmit({ preventDefault() {} });
  assert.equal(weeklyCalls, weeklyBefore + 1);
  get("weekly").open = false;
  assert.equal(get("rows").firstChild.children[3].firstChild, "Aberta");
  assert.equal(get("signal").textContent, "Em operação · Venda");
  assert.equal(get("opJournalNote").textContent, "Em operação · ver_pending");
  verdictList = [open];
  await Promise.all([app.loadVerdicts(), app.loadOpenVerdicts()]);
  assert.equal(get("opJournalNote").textContent, "Em operação · ver_trade");
  assert.equal(get("origin").textContent, "Fatos do dossiê M15");
  assert.equal(get("checks").children.find(li => li.title === "late_no").children.at(-1).textContent, "Não");
  assert.equal(drawnEntry, 99);
  assert.equal(get("opSummary").textContent, "Em operação · ver_trade");
  checkStep("opTrigger", "Posição aberta", "muted");
  assert.equal(get("delayHint").textContent, "Apenas novas entradas · limite ≤ 50%");
  assert.equal(get("delayMeter").children.length, 7);
  const readings = rows => rows.map(row => row.children.map(cell => cell.textContent));
  const tiles = () => get("costHighlights").firstChild.children;
  const distances = () => readings(get("costSpread").children);
  assert.deepEqual(readings(get("delay").firstChild.children), [
    ["Fechamento", "40%"], ["Máximo", "! 75%"], ["Último M15", "-71,28%"],
  ]);
  elapsedMs = 60000;
  app.countdown();
  checkStep("opSession", "! Atenção", "gold");
  assert.equal(get("opSummary").textContent, "Em operação · ver_trade");
  assert.equal(get("interval").value, "off");
  for (const remaining of [45, 16, 15, 12, 0]) {
    elapsedMs = (61 - remaining) * 60000;
    timerTick();
    const urgent = remaining > 0 && remaining <= 15;
    checkStep("opSession", !remaining ? "! Em pausa" : urgent ? "! Encerrar < 17h" : "! Atenção",
      remaining <= 15 ? "negative" : "gold");
    if (!remaining) {
      assert.match(get("reason").textContent, /Em pausa diária/);
      assert.equal(get("decision").dataset.tone, "red");
      continue;
    }
    assert.equal(get("decision").dataset.tone, urgent ? "red" : "amber");
    const action = urgent ? "encerrar antes da pausa" : "preparar encerramento";
    assert.ok(get("reason").textContent.includes("Pausa 17h NY em " + remaining + " min — " + action));
  }
  elapsedMs = 0;
  trade.session.liquidity_session = "market_closed";
  await Promise.all([app.loadVerdicts(), app.loadOpenVerdicts()]);
  app.countdown();
  assert.equal(get("opSummary").textContent, "Em operação · Fechado");
  trade.session.liquidity_session = "ny_overlap";

  formatPrice = charts.price;
  const delayedPage = delayNext("verdicts?open_only=true&limit=101&order=desc");
  const pendingPage = app.loadOpenVerdicts();
  trade.price.ask = 104;
  openList = [{ ...open, fill_price: 107 }];
  await app.openDetail(open.verdict_id);
  checkStep("opTarget", "+1,00R", "positive");
  const refreshPage = delayNext("verdicts?open_only=true&limit=101&order=desc");
  delayedPage(reply({ verdicts: [{ ...open, fill_price: "missing" }] }));
  await tick();
  checkStep("opTarget", "+1,00R", "positive");
  refreshPage(reply({ verdicts: openList }));
  await pendingPage;
  checkStep("opTarget", "+1,00R", "positive");
  // R6-A1 Repro 1: detail started first (fill_price=107), open_only started later (fill_price=missing).
  const r6Repro1 = { ...open, verdict_id: "ver_r6_1", fill_price: "missing" };
  openList = [r6Repro1];
  await app.loadOpenVerdicts();
  const r6Detail = delayNext("verdicts/ver_r6_1");
  const r6DetailPromise = app.openDetail(r6Repro1.verdict_id);
  const r6Open = delayNext("verdicts?open_only=true&limit=101&order=desc");
  const r6OpenPromise = app.loadOpenVerdicts();
  r6Detail(reply({ ...r6Repro1, fill_price: 107 }));
  await r6DetailPromise;
  checkStep("opTarget", "+1,00R", "positive");
  const r6Refresh = delayNext("verdicts?open_only=true&limit=101&order=desc");
  r6Open(reply({ verdicts: [r6Repro1] }));
  await tick();
  checkStep("opTarget", "+1,00R", "positive");
  assert.equal(JSON.parse(get("json").textContent).fill_price, 107);
  r6Refresh(reply({ verdicts: [{ ...r6Repro1, fill_price: 107 }] }));
  await r6OpenPromise;
  checkStep("opTarget", "+1,00R", "positive");
  // R6-A1 Repro 2: open_only confirms executed=true + fill_price=107 + stop breach; later detail returns executed=false.
  trade.price.ask = 111;
  const r6Repro2 = { ...open, verdict_id: "ver_r6_2", fill_price: 107, stop: 110 };
  openList = [r6Repro2];
  await app.loadOpenVerdicts();
  assert.equal(get("decision").dataset.tone, "red");
  assert.match(get("reason").textContent, /Stop registrado ultrapassado/);
  checkStep("opTarget", "-1,33R", "negative");
  const r6Repro2Refresh = delayNext("verdicts?open_only=true&limit=101&order=desc");
  detailResponse = { ...r6Repro2, executed: false, fill_price: "missing" };
  await app.openDetail(r6Repro2.verdict_id);
  assert.equal(get("signal").textContent, "Em operação · Venda");
  assert.equal(get("decision").dataset.tone, "red");
  assert.match(get("reason").textContent, /Stop registrado ultrapassado/);
  checkStep("opTarget", "-1,33R", "negative");
  r6Repro2Refresh(reply({ verdicts: [r6Repro2] }));
  await tick();
  assert.equal(get("signal").textContent, "Em operação · Venda");
  assert.equal(get("decision").dataset.tone, "red");
  assert.match(get("reason").textContent, /Stop registrado ultrapassado/);
  checkStep("opTarget", "-1,33R", "negative");
  // R6-A1 Repro 2b: executed=true without fill_price, later partial detail returns executed=false.
  const r6Repro2b = { ...open, verdict_id: "ver_r6_2b", fill_price: "missing" };
  openList = [r6Repro2b];
  await app.loadOpenVerdicts();
  const r6PendingOpen = delayNext("verdicts?open_only=true&limit=101&order=desc");
  detailResponse = { ...r6Repro2b, executed: false };
  await app.openDetail(r6Repro2b.verdict_id);
  assert.equal(deferred.has("/v1/verdicts?open_only=true&limit=101&order=desc"), false);
  assert.equal(get("signal").textContent, "Em operação · Venda");
  r6PendingOpen(reply({ verdicts: [r6Repro2b] }));
  await tick();
  // R9-M4 / B3: a complete snapshot confirms the reversal and clears the old crossing.
  const stale = { ...open, verdict_id: "r9_stale", fill_price: "missing", stop: 100 };
  openList = [stale];
  detailResponse = stale;
  await app.loadOpenVerdicts();
  await app.openDetail(stale.verdict_id);
  assert.match(get("reason").textContent, /Stop registrado ultrapassado/);
  get("manual_result_r").value = "1.75";
  const beforeSync = detailCalls;
  openList = [];
  detailResponse = { ...stale, executed: false };
  await app.loadOpenVerdicts();
  await tick();
  await app.loadOpenVerdicts();
  assert.equal(detailCalls, beforeSync + 1);
  assert.equal(get("executed").value, "false");
  assert.equal(get("manual_result_r").value, "1.75");
  openList = [{ ...stale, stop: 200 }];
  await app.loadOpenVerdicts();
  assert.doesNotMatch(get("reason").textContent, /Stop observado anteriormente/);
  // R6-M2: sync open detail & correctForm when fill_price arrives, preserve local edit, lock on inverse supersedes.
  const r6Edit = { ...open, verdict_id: "ver_r6_edit", fill_price: "missing" };
  detailResponse = r6Edit;
  openList = [r6Edit];
  await app.loadOpenVerdicts();
  await app.openDetail(r6Edit.verdict_id);
  get("manual_result_r").value = "1.5";
  get("correctOpen").onclick();
  assert.equal(get("correctFillWrap").hidden, true);
  openList = [{ ...r6Edit, fill_price: 107 }];
  await app.loadOpenVerdicts();
  assert.equal(get("manual_result_r").value, "1.5");
  assert.equal(get("correctFillWrap").hidden, false);
  assert.equal(get("correctFillValue").textContent, "107,00");
  assert.match(get("resultStatus").textContent, /Entrada real atualizada para 107,00/);
  // R7-B1: external fill_price change 107 -> 99 while #correctForm is open updates #correctFillValue & warns.
  openList = [{ ...r6Edit, fill_price: 99 }];
  await app.loadOpenVerdicts();
  assert.equal(get("correctFillValue").textContent, "99,00");
  assert.match(get("resultStatus").textContent, /Entrada real atualizada para 99,00/);
  get("correctNotes").value = "Correção com fill";
  const r6WritesBefore = writes.length;
  await get("correctForm").onsubmit({ preventDefault() {} });
  assert.equal(writes.length, r6WritesBefore + 1);
  assert.equal(writes.pop().body.fill_price, 99);
  // R8-B1: external fill_price update preserves explicit unchecked #correctKeepFill.
  const r8Keep = { ...open, verdict_id: "ver_r8_keep", fill_price: 107 };
  detailResponse = r8Keep;
  openList = [r8Keep];
  await app.loadOpenVerdicts();
  await app.openDetail(r8Keep.verdict_id);
  get("correctOpen").onclick();
  assert.equal(get("correctKeepFill").checked, true);
  get("correctKeepFill").checked = false;
  openList = [{ ...r8Keep, fill_price: 99 }];
  await app.loadOpenVerdicts();
  assert.equal(get("correctFillValue").textContent, "99,00");
  assert.match(get("resultStatus").textContent, /Entrada real atualizada para 99,00/);
  assert.equal(get("correctKeepFill").checked, false);
  get("correctNotes").value = "Sem fill";
  const r8KeepWrites = writes.length;
  await get("correctForm").onsubmit({ preventDefault() {} });
  assert.equal(writes.length, r8KeepWrites + 1);
  assert.equal("fill_price" in writes.pop().body, false);
  // Wave I — a reconsulta de um detalhe tardio não descarta edições locais.
  {
    const row = { ...open, verdict_id: "wave_late", fill_price: "missing" };
    openList = [row];
    await app.loadOpenVerdicts();
    const path = "verdicts/" + row.verdict_id;
    const late = delayNext(path);
    const pending = app.openDetail(row.verdict_id);
    openList = [];
    await app.loadOpenVerdicts();
    const fail = delayNext(path);
    late(reply(row));
    await pending;
    assert.match(get("resultStatus").textContent, /sincronizando detalhe/);
    assert.ok(get("result").querySelector("button").disabled && get("correctOpen").hidden);
    get("fill_price").value = "101";
    fail({ status: 500 });
    await tick();
    assert.match(get("resultStatus").textContent, /Não foi possível sincronizar.*500.*recarregue/);
    assert.ok(get("result").querySelector("button").disabled);
    openList = [row];
    await app.loadOpenVerdicts();
    assert.equal(get("fill_price").value, "101");
    assert.ok(!get("result").querySelector("button").disabled && !get("correctOpen").hidden);
    get("dismiss").onclick();
  }
  // R11-M2: detalhe ainda aberto após a lista vazia, com e sem convergência.
  for (const resolves of [false, true]) {
    const row = { ...open, verdict_id: "wave_sync_" + resolves, fill_price: "missing" };
    openList = [row];
    await app.loadOpenVerdicts();
    detailResponse = row;
    await app.openDetail(row.verdict_id);
    get("fill_price").value = "101";
    const sync = delayNext("verdicts/" + row.verdict_id);
    openList = [];
    await app.loadOpenVerdicts();
    const calls = openCalls;
    if (resolves) openList = [row];
    sync(reply(row));
    await tick();
    assert.equal(openCalls, calls + 1);
    assert.equal(get("fill_price").value, "101");
    assert.equal(get("result").querySelector("button").disabled, !resolves);
    assert.match(get("resultStatus").textContent, resolves ? /Detalhe sincronizado/ :
      /Divergência persistente entre detalhe e posições abertas — recarregue o Diário antes de salvar/);
    get("dismiss").onclick();
  }
  for (const edited of [false, true]) {
    const row = { ...open, verdict_id: "wave_exec_" + edited, executed: false, fill_price: "missing" };
    detailResponse = row;
    await app.openDetail(row.verdict_id);
    get("correctOpen").onclick();
    const exec = get("correctExecuted");
    assert.equal(exec.dataset.initial, "false");
    if (edited) exec.value = "true";
    get("correctNotes").value = "preservar";
    openList = [{ ...row, executed: true, fill_price: 99 }];
    await app.loadOpenVerdicts();
    assert.equal(exec.value, "true");
    assert.equal(exec.dataset.initial, "true");
    assert.equal(exec.dataset.needsReview, edited ? "true" : undefined);
    assert.match(get("resultStatus").textContent, /Execução atualizada/);
    if (edited) {
      const before = writes.length;
      await get("correctForm").onsubmit({ preventDefault() {} });
      assert.equal(writes.length, before);
      assert.equal(exec.dataset.needsReview, undefined);
    }
    assert.equal(get("correctFillWrap").hidden, false);
    assert.equal(get("correctNotes").value, "preservar");
    get("cancelCorrect").onclick();
    assert.equal(exec.dataset.initial, undefined);
    get("dismiss").onclick();
    detailResponse = undefined;
  }
  // R7-M1: external PATCH executed true -> false (no fill_price) confirmed by empty open_only settles without loop.
  const r7Ext = { ...open, verdict_id: "ver_r7_ext", fill_price: "missing", executed: true };
  verdictList = openList = [r7Ext];
  await app.loadOpenVerdicts();
  await app.loadVerdicts();
  assert.equal(get("rows").firstChild.children[3].firstChild, "Aberta");
  openList = [];
  await app.loadOpenVerdicts();
  const r7OpenBefore = openCalls;
  verdictList = [{ ...r7Ext, executed: false }];
  detailResponse = { ...r7Ext, executed: false };
  await app.loadVerdicts();
  await app.openDetail(r7Ext.verdict_id);
  await tick();
  assert.equal(get("rows").firstChild.children[3].firstChild, "Pendente");
  assert.equal(get("executed").value, "false");
  assert.equal(openCalls, r7OpenBefore);
  // R8-M1: outside 20 recent, detail executed=false arrives before empty open_only, plus reverse & per-ID retry.
  const r8m1 = { ...open, verdict_id: "ver_r8_m1", fill_price: "missing", executed: true };
  verdictList = [];
  openList = [r8m1];
  await app.loadOpenVerdicts();
  const r8m1FollowUp = delayNext("verdicts?open_only=true&limit=101&order=desc");
  detailResponse = { ...r8m1, executed: false };
  await app.openDetail(r8m1.verdict_id);
  assert.equal(get("detail").hidden, false);
  assert.equal(get("executed").value, "true");
  r8m1FollowUp(reply({ verdicts: [] }));
  await tick();
  assert.equal(get("executed").value, "false");
  assert.equal(JSON.parse(get("json").textContent).executed, false);
  openList = [];
  await app.loadOpenVerdicts();
  assert.equal(get("executed").value, "false");
  assert.equal(JSON.parse(get("json").textContent).executed, false);
  const r8m1Rev = { ...open, verdict_id: "ver_r8_m1_rev", fill_price: "missing", executed: true };
  openList = [r8m1Rev];
  await app.loadOpenVerdicts();
  openList = [];
  await app.loadOpenVerdicts();
  const r8m1RevOpenBefore = openCalls;
  detailResponse = { ...r8m1Rev, executed: false };
  await app.openDetail(r8m1Rev.verdict_id);
  await tick();
  assert.equal(get("executed").value, "false");
  assert.equal(JSON.parse(get("json").textContent).executed, false);
  assert.equal(openCalls, r8m1RevOpenBefore);
  const r8RowA = { ...open, verdict_id: "ver_r8_a", fill_price: "missing", executed: true };
  const r8RowB = { ...open, verdict_id: "ver_r8_b", fill_price: "missing", executed: true };
  verdictList = openList = [r8RowA, r8RowB];
  await app.loadOpenVerdicts();
  await app.loadVerdicts();
  openList = [r8RowB];
  await app.loadOpenVerdicts();
  assert.equal(get("rows").children[0].children[3].firstChild, "Atualizando…");
  assert.equal(get("rows").children[1].children[3].firstChild, "Aberta");
  const r8CallsAfterA = verdictCalls;
  openList = [];
  verdictList = [{ ...r8RowA, executed: true }, { ...r8RowB, executed: false }];
  await app.loadOpenVerdicts();
  await tick();
  assert.ok(verdictCalls > r8CallsAfterA);
  assert.equal(get("rows").children[1].children[3].firstChild, "Pendente");
  const r6Sub = { ...open, verdict_id: "ver_r6_sub" };
  detailResponse = r6Sub;
  openList = [r6Sub];
  await app.loadOpenVerdicts();
  await app.openDetail(r6Sub.verdict_id);
  assert.equal(get("result").inert, false);
  openList = [{ ...open, verdict_id: "ver_r6_succ", supersedes: "ver_r6_sub" }];
  await app.loadOpenVerdicts();
  assert.equal(get("result").inert, true);
  assert.equal(get("correctOpen").hidden, true);
  assert.match(get("resultStatus").textContent, /substituído por ver_r6_succ/);
  detailResponse = undefined;
  verdictList = [open];
  openList = undefined;
  trade.price.ask = 104.5;
  await Promise.all([app.loadVerdicts(), app.loadOpenVerdicts()]);
  checkStep("opTarget", "-0,50R", "gold");
  assert.deepEqual(readings(tiles()), [["PnL atual · 0,01", "-US$ 5,50"], ["Risco orig. · 0,01", "US$ 11,00"]]);
  assert.match(tiles()[0].title, /Saída atual \(Ask\)/);
  assert.equal(tiles()[0].children[1].className, "negative");
  assert.deepEqual(distances(), [["Alvo real", "T1 0,82R · falta 14,50"], ["Até stop · spread", "5,50 · 0,50"]]);
  for (const [ask, amount, result, tone] of [
    [99, "US$ 0,00", "0,00R", "muted"], [99.004, "US$ 0,00", "0,00R", "muted"],
    [99.01, "-US$ 0,01", "0,00R", "muted"], [110, "-US$ 11,00", "-1,00R", "negative"],
    [121, "-US$ 22,00", "-2,00R", "negative"],
  ]) {
    app.decisionContext({ ...trade, price: { bid: ask - 0.5, ask, spread: 0.5 } });
    checkStep("opTarget", result, tone);
    assert.equal(tiles()[0].children[1].textContent, amount);
    if (ask >= 110) assert.equal(distances()[1][1], "atingido · 0,50");
  }
  app.decisionContext({ ...trade, price: { last_close_m15: 88 } });
  assert.deepEqual(readings(tiles())[0], ["PnL M15 · 0,01", "+US$ 11,00"]);
  assert.match(tiles()[0].title, /sem cotação ao vivo/);
  checkStep("opTarget", "+1,00R", "positive");
  const incomplete = { ...open, stop: "missing", target: "missing" };
  app.decisionContext({ ...trade, price: {} }, incomplete);
  checkStep("opTarget", "Posição aberta", "muted");
  assert.deepEqual(readings(tiles()), [["PnL M15 · 0,01", "—"], ["Risco orig. · 0,01", "—"]]);
  assert.deepEqual(distances(), [["Alvo real", "—"], ["Até stop · spread", "— · —"]]);
  app.decisionContext({ ...trade, fimathe: { ...f, stop_suggestion: { price: 110 } } }, incomplete);
  checkStep("opTarget", "-0,50R", "gold");
  app.decisionContext(trade, { ...open, stop: 98 });
  checkStep("opTarget", "Posição aberta", "muted");
  assert.equal(distances()[0][1], "T1 · falta 14,50");
  formatPrice = String;
  for (const [warning, label] of [["quote_missing_or_stale", "Sem cotação"], ["bar_gaps_m15", "Lacunas M15"],
    ["closed", "Mercado fechado"], ["fallback", "Nuvem Fallback"]]) {
    app.health({ ...live, market_open: warning !== "closed", price_source_is_fallback: warning === "fallback" });
    trade.data_quality.warnings = [warning];
    f.consumed.late_flag = false;
    for (const position of [undefined, open]) {
      app.decision(approved, position);
      assert.equal(get("decision").dataset.tone, "amber");
      assert.ok(get("reason").textContent.includes(label));
      if (position) assert.equal(get("signal").textContent, "Em operação · Venda");
    }
  }
  app.health(live);
  f.consumed.late_flag = true;
  trade.data_quality.warnings = [];
  const facts = "Stop observado anteriormente em 110.55 — conferir posição · ver_trade · Entrada 99 · T1 90 · Stop 110";
  trade.volume.volume_regime = "low";
  await app.loadDossier();
  assert.equal(get("decision").dataset.tone, "amber");
  assert.equal(get("reason").textContent, facts);
  assert.equal(drawnEntry, 99);
  for (const [object, key, value, tone, warning] of [
    [trade.calendar.news_risk, "score_1_5", 4, "red", "Alto risco de notícia (4 de 5)"],
    [f.state_detail, "invalidated", true, "red", "Gatilho invalidado"],
    [trade.management, "alerts", [{ severity: "high", code: "critical" }], "red", "critical"],
    [trade.management, "alerts", [{ severity: "caution", code: "protect" }], "amber", "protect"],
    [trade.calendar.news_risk, "score_1_5", 3, "amber", "Notícia próxima"],
    [trade.data_quality, "stale_sources", ["price.xm_mt5"], "amber", "Preço desatualizado"],
    [trade.calendar.source, "stale", true, "amber", "Calendário desatualizado"],
    [trade.data_quality, "warnings", ["m15_bars_missing"], "amber", "Sem velas M15"],
    [trade, "price_source", "other", "amber", "Fonte em transição"],
  ]) {
    const old = object[key];
    object[key] = value;
    await Promise.all([app.loadVerdicts(), app.loadOpenVerdicts()]);
    assert.equal(get("decision").dataset.tone, tone);
    assert.equal(get("reason").textContent, warning + " · " + facts);
    if (key === "invalidated") {
      assert.equal(get("management").textContent, "Plano invalidado · Conferir posição");
      checkStep("opTrigger", "✕ Invalidado", "negative");
      assert.match(get("managementHint").textContent, /Conferir posição aberta/);
    }
    object[key] = old;
  }
  trade.volume.volume_regime = "normal";
  for (const [object, key, value, expected] of [
    [plan, "status", "closed", "Stop observado anteriormente em 110.55 (ver_trade) — conferir posição · Posição aberta em plano inativo (ver_trade) · Entrada atrasada"],
    [f.marking, "plan_id", "other", "Stop observado anteriormente em 110.55 (ver_trade) — conferir posição · Posição aberta fora deste plano (ver_trade) · Entrada atrasada"],
    [trade.management, "reasons", ["plan_not_active"], "Stop observado anteriormente em 110.55 (ver_trade) — conferir posição · Posição aberta em plano inativo (ver_trade) · Entrada atrasada · plan_not_active"],
  ]) {
    const old = object[key];
    object[key] = value;
    await Promise.all([app.loadVerdicts(), app.loadOpenVerdicts()]);
    beforeEntry(expected);
    object[key] = old;
  }
  plan.side = "buy";
  verdictList = [{ ...open, verdict_id: "ver_buy_nofill", side: "buy", fill_price: "missing", target_label: "missing", stop: "missing" }, approved];
  await Promise.all([app.loadVerdicts(), app.loadOpenVerdicts()]);
  assert.equal(get("signal").textContent, "Em operação · Compra");
  assert.equal(get("reason").textContent, "Alvo atingido — conferir posição · ver_buy_nofill · Entrada 98 · Alvo 90");
  assert.equal(get("origin").textContent, approved.verdict_id);
  assert.equal(drawnEntry, 98);
  formatPrice = charts.price;
  verdictList = [{ ...open, verdict_id: "ver_buy_other", side: "buy", fill_price: "missing", target_label: "other", target: 104, stop: 95 }];
  await Promise.all([app.loadVerdicts(), app.loadOpenVerdicts()]);
  assert.equal(get("reason").textContent, "Alvo atingido — conferir posição · ver_buy_other · Entrada 98,00 · Alvo 104,00 · Stop 95,00");
  checkStep("opTarget", "+2,00R", "positive");
  assert.deepEqual(readings(tiles()), [["PnL atual · 0,01", "+US$ 6,00"], ["Risco orig. · 0,01", "US$ 3,00"]]);
  assert.match(tiles()[0].title, /Saída atual \(Bid\)/);
  assert.equal(tiles()[0].children[1].className, "positive");
  assert.deepEqual(distances(), [["Alvo real", "Alvo 2,00R · atingido"], ["Até stop · spread", "9,00 · 0,50"]]);
  formatPrice = String;
  plan.side = "sell";
  get("filter").value = "enter";
  filteredResponse = reply({ verdicts: [{ ...open, superseded_by: ["v2"] }] });
  verdictList = [open];
  get("filter").onchange();
  await tick();
  beforeEntry("Posições abertas desatualizadas · Entrada atrasada");
  get("filter").value = "all";
  for (const [name, value] of [["closed_at", "2026-12-10T18:15"], ["close_price", 101], ["manual_result_r", 0]]) {
    const closing = { ...open, verdict_id: "ver_trade_" + name };
    verdictList = [closing];
    await Promise.all([app.loadVerdicts(), app.loadOpenVerdicts()]);
    assert.equal(drawnEntry, 99);
    app.showDetail(closing);
    get(name).value = String(value);
    await get("result").onsubmit({ preventDefault() {} });
    assert.ok(Object.hasOwn(patches.at(-1), name));
    openList = [closing];
    const calls = openCalls;
    await app.loadOpenVerdicts();
    assert.equal(openCalls, calls + 2);
    assert.equal(drawnEntry, undefined);
    openList = undefined;
    await app.loadOpenVerdicts();
    assert.equal(get("rows").firstChild.children[3].firstChild, "Fechada");
    assert.equal(get("opSummary").textContent, "2 de 4 critérios");
    checkStep("opTrigger", "! Atrasado (extremo)", "gold");
    assert.equal(get("delayHint").textContent, "Expansão 1 · limite ≤ 50%");
    assert.deepEqual(tiles().map(tile => tile.firstChild.textContent), ["R estimado", "Risco agora · 0,01"]);
    assert.equal(get("costSpread").firstChild.firstChild.textContent, "Spread atual");
    beforeEntry();
  }
  verdictList = [{ ...open, verdict_id: "ver_manual_check" }];
  await Promise.all([app.loadVerdicts(), app.loadOpenVerdicts()]);
  get("manual").onsubmit({ preventDefault() {}, target: get("manual") });
  await tick();
  beforeEntry("Posição aberta neste plano (ver_manual_check) · Entrada atrasada");
  assert.equal(app.activePlan, undefined);
  currentDossier = snapshot;
  verdictList = [approved];
  get("auto").onclick();
  await tick();
  await Promise.all([app.loadVerdicts(), app.loadOpenVerdicts()]);
  {
    // R8-M3: plan_not_active still surfaces open-position stop breach and inactive-plan notice.
    const m3 = { ...approved, plan_id: plan.plan_id, dossier_id: "previous", verdict_id: "ver_r8_m3",
      action: "enter", executed: true, side: "sell", created_at: "2026-12-10T20:00:00Z",
      fill_price: 107, entry: 106, target_label: "T1", target: 90, stop: 110,
      closed_at: "missing", close_price: "missing", manual_result_r: "missing" };
    const baseDossier = { ...structuredClone(snapshot), price_source: source, asof_utc: to,
      fimathe: { ...structuredClone(snapshot.fimathe), state: "sell_triggered", side_resolved: "sell",
        marking: { plan_id: plan.plan_id }, consumed: { late_flag: false } },
      management: { active: false, status: "missing", alerts: [], reasons: ["plan_not_active"] },
      price: { bid: 110.5, ask: 111, spread: 0.5, quote_time_utc: to } };
    formatPrice = charts.price;
    currentDossier = baseDossier;
    openList = [m3];
    await Promise.all([app.loadDossier(), app.loadOpenVerdicts()]);
    assert.equal(get("decision").dataset.tone, "red");
    assert.equal(get("signal").textContent, "Posição aberta · Stop ultrapassado");
    assert.match(get("reason").textContent, /Stop registrado ultrapassado.*ver_r8_m3.*107,00.*110,00.*Plano inativo/);
    assert.match(get("orphanOpen").firstChild.textContent, /neste plano \(inativo\).*Stop ultrapassado/);
    delayNext("health")({ status: 500 });
    await app.refresh();
    assert.equal(get("decision").dataset.tone, "red");
    assert.equal(get("signal").textContent, "Posição aberta · Stop ultrapassado");
    assert.match(get("reason").textContent, /Saúde da API indisponível.*ver_r8_m3/);
    assert.equal(get("journal").hidden, true);
    app.health(live);
    currentDossier = undefined;
    await app.loadDossier();
    assert.match(get("reason").textContent, /Dossiê indisponível.*Stop observado anteriormente em 111,00.*ver_r8_m3/);
    currentDossier = { ...baseDossier, price: { bid: 107.5, ask: 108, spread: 0.5, quote_time_utc: to } };
    await app.loadDossier();
    assert.equal(get("decision").dataset.tone, "amber");
    assert.match(get("reason").textContent, /Stop observado anteriormente em 111,00.*Posição aberta em plano inativo \(ver_r8_m3\)/);
    checkStep("opJournal", "! Stop observado", "gold");
    assert.match(get("managementHint").textContent, /111,00.*ver_r8_m3.*\(plano inativo\)/);
    assert.doesNotMatch(get("reason").textContent, /Fluxo não confirmado/);
    openList = [{ ...m3, verdict_id: "ver_r8_m3_clean" }];
    await app.loadOpenVerdicts();
    assert.equal(get("decision").dataset.tone, "amber");
    assert.match(get("reason").textContent, /Posição aberta em plano inativo \(ver_r8_m3_clean\)/);
    assert.doesNotMatch(get("reason").textContent, /Fluxo não confirmado/);
    currentDossier = { ...baseDossier, price_source: "twelvedata" };
    openList = [{ ...m3, verdict_id: "ver_r8_m3_fb", plan_id: "other" }];
    await Promise.all([app.loadDossier(), app.loadOpenVerdicts()]);
    assert.equal(get("decision").dataset.tone, "amber");
    assert.match(get("reason").textContent, /Posição aberta fora deste plano/);
    currentDossier = { ...baseDossier, price: { bid: 110.5, ask: 111, spread: 0.5,
      quote_time_utc: "2026-12-10T19:59:00Z", last_bar_close_utc: "2026-12-10T19:45:00Z" } };
    openList = [{ ...m3, verdict_id: "ver_r8_m3_pre" }];
    await Promise.all([app.loadDossier(), app.loadOpenVerdicts()]);
    assert.notEqual(get("signal").textContent, "Posição aberta · Stop ultrapassado");
    assert.equal(get("decision").dataset.tone, "amber");
    // R8-B3: stale Friday health market_open=false without dossier across DST transitions.
    currentDossier = undefined;
    openList = [m3];
    await Promise.all([app.loadDossier(), app.loadOpenVerdicts()]);
    for (const [friday, beforeReopen, atReopen, afterReopen] of [
      ["2026-03-06T22:05:00Z", "2026-03-08T21:59:59Z", "2026-03-08T22:00:00Z", "2026-03-08T22:05:00Z"],
      ["2026-10-30T21:05:00Z", "2026-11-01T22:59:59Z", "2026-11-01T23:00:00Z", "2026-11-01T23:05:00Z"],
    ]) {
      app.health({ ...live, market_open: false, time_utc: friday });
      fixedNow = Date.parse(beforeReopen);
      app.countdown();
      assert.equal(get("decision").dataset.tone, "red");
      assert.equal(get("signal").textContent, "Posição aberta · Mercado fechado");
      checkStep("opSession", "! Fechado", "negative");
      fixedNow = Date.parse(atReopen);
      app.countdown();
      assert.equal(get("decision").dataset.tone, "amber");
      assert.equal(get("signal").textContent, "Posição aberta · Sem dossiê");
      assert.match(get("reason").textContent, /Sessão reaberta às 18h NY — atualizar dados/);
      checkStep("opSession", "! Atualizar", "gold");
      assert.match(get("pause").textContent, /Sessão reaberta às 18h NY/);
      assert.equal(get("market").textContent, "Reabertura pendente de atualização");
      fixedNow += (23 * 60 - 10) * 60000;
      app.countdown();
      assert.equal(get("decision").dataset.tone, "red");
      assert.match(get("reason").textContent, /Pausa 17h NY em 10 min.*Sessão reaberta/);
      assert.equal(get("market").textContent, "Dados desatualizados");
      fixedNow = Date.parse(afterReopen);
      app.health({ ...live, market_open: false, time_utc: afterReopen });
      app.countdown();
      assert.equal(get("decision").dataset.tone, "red");
      assert.equal(get("signal").textContent, "Posição aberta · Mercado fechado");
    }
    fixedNow = Date.parse("2026-12-25T15:00:00Z");
    app.health({ ...live, market_open: false, time_utc: "2026-12-25T14:55:00Z" });
    app.countdown();
    assert.equal(get("decision").dataset.tone, "red");
    assert.equal(get("signal").textContent, "Posição aberta · Mercado fechado");
    fixedNow = undefined;
    formatPrice = String;
    app.health(live);
    currentDossier = snapshot;
    openList = undefined;
    verdictList = [approved];
    await app.loadDossier();
    await Promise.all([app.loadVerdicts(), app.loadOpenVerdicts()]);
  }
}
await get("savePlan").onclick();
assert.match(get("planWarning").textContent, /lado oposto \(Venda · sell\) continuará ativo em segundo plano/);
assert.match(get("planWarning").textContent, /^Salvar Compra .*Substituirá p1/);
assert.equal(get("closeControls").hidden, true);
assert.equal(writes.length, 0);
postStatus = 409;
await get("confirmPlan").onclick();
assert.equal(writes.pop().body.expected_active_plan_id, "p1");
assert.equal(get("planStatus").textContent, "O plano ativo mudou. Revise e confirme novamente.");
assert.match(get("planWarning").textContent, /Substituirá replacement/);
postStatus = 201;
snapshot.fimathe.marking.plan_id = "p2";
await get("confirmPlan").onclick();
assert.match(get("planStatus").textContent, new RegExp("fonte: " + source));
assert.equal(writes[0].path, "/v1/fimathe/plans");
assert.equal(writes[0].body.cr_low, 95);
assert.equal(writes[0].body.expected_active_plan_id, "replacement");
assert.deepEqual(writes[0].body.expected_open_verdict_ids, []);
assert.equal(get("closePlan").hidden, false);
assert.equal(get("closeControls").hidden, true);
get("closeReason").value = "manual";
await get("closePlan").onclick();
assert.equal(get("closeControls").hidden, false);
assert.equal(get("planWarning").textContent, "Fechar plano p2 · manual?");
get("cancelPlan").onclick();
assert.ok(get("planConfirm").hidden && get("closeControls").hidden);
await get("closePlan").onclick();
get("closeReason").value = "tp1";
await get("closeReason").onchange();
assert.equal(get("planConfirm").hidden, false);
assert.equal(get("closeControls").hidden, false);
assert.equal(writes.length, 1);
assert.equal(get("planWarning").textContent, "Fechar plano p2 · tp1?");
{
  const resume = delayNext("verdicts?open_only=true&limit=101&order=desc");
  const confirming = get("confirmPlan").onclick();
  const original = { ...approved, verdict_id: "ver_correct", side: "buy", action: "enter",
    entry: 100, stop: 90, target: 105, target_label: "T1", executed: true, override: false,
    notes: "inicial", fill_price: 101, close_price: 103, plan_id: "p2" };
  app.showDetail(original);
  assert.equal(get("correctOpen").hidden, false);
  get("correctOpen").onclick();
  assert.equal(get("correctForm").hidden, false);
  assert.equal(get("correctFillWrap").hidden, false);
  assert.equal(get("correctKeepFill").checked, true);
  get("correctExecuted").value = "false";
  get("correctExecuted").onchange();
  assert.ok(get("correctFillWrap").hidden && !get("correctKeepFill").checked);
  get("correctExecuted").value = "true";
  get("correctExecuted").onchange();
  assert.ok(!get("correctFillWrap").hidden && get("correctKeepFill").checked);
  get("correctNotes").value = "saída indevida";
  get("correctExecuted").value = "true";
  await get("correctForm").onsubmit({ preventDefault() {} });
  const correction = writes.pop().body;
  assert.deepEqual(correction, { dossier_id: original.dossier_id, side: "buy", answers, gate,
    entry: 100, stop: 90, target: 105, target_label: "T1", override: false,
    executed: true, fill_price: 101, supersedes: "ver_correct", notes: "[Correção de ver_correct] saída indevida\ninicial" });
  assert.match(get("resultStatus").textContent, /Correção registrada · saved .*ver_correct/);
  app.showDetail({ ...original, verdict_id: "ver_discard" });
  get("correctOpen").onclick();
  get("correctKeepFill").checked = false;
  get("correctNotes").value = "descartar entrada";
  await get("correctForm").onsubmit({ preventDefault() {} });
  assert.equal("fill_price" in writes.pop().body, false);
  assert.ok(get("correctFillWrap").hidden && !get("correctKeepFill").checked);
  resume(reply({ verdicts: [] }));
  await confirming;
  assert.equal(writes.length, 1);
  assert.match(get("planStatus").textContent, /posições abertas mudaram/);
  const conflict = delayNext("fimathe/plans/p2/close");
  conflict({ status: 409, json: async () => ({ error: { code: "open_verdicts_changed" } }) });
  await get("confirmPlan").onclick();
  assert.match(get("planStatus").textContent, /posições abertas mudaram/);
  assert.equal(get("planConfirm").hidden, false);
}
await get("confirmPlan").onclick();
assert.deepEqual(writes[1], { path: "/v1/fimathe/plans/p2/close", body: { reason: "tp1", expected_open_verdict_ids: [] } });

// R9-M5: all IDs for the plan must be acknowledged even when the global list is truncated.
openList = Array.from({ length: 101 }, (_, i) => ({ ...approved, action: "enter", executed: true,
  plan_id: "p2", verdict_id: "r9_" + i, side: "buy", entry: 100, stop: 90, target: 110, created_at: to }));
const beforePlanIds = planIdsCalls;
await get("closePlan").onclick();
assert.match(get("planWarning").textContent, /101 operações abertas continuarão pendentes/);
await get("confirmPlan").onclick();
assert.equal(planIdsCalls, beforePlanIds + 2);
assert.deepEqual(writes.pop().body.expected_open_verdict_ids, openList.map(v => v.verdict_id).sort());
assert.equal(get("planConfirm").hidden, true);
openList = undefined;
await app.loadOpenVerdicts();

const submit = () => get("record").onsubmit({ preventDefault() {} });
get("targetLabel").value = "T1";
get("notes").value = "";
snapshot.fimathe.reference_entry = { price: 100 };
snapshot.fimathe.stop_suggestion = { price: 90 };
snapshot.fimathe.targets = [{ label: "T1", price: 110 }];
currentDossier = { ...snapshot, dossier_id: "d2", price: { ...snapshot.price, last_bar_close_utc: to } };
await get("prepare").onclick();
assert.match(persisted.at(-1), /persist=true&plan_id=p2/);
assert.equal(app.activePlan, plan);
assert.equal(get("reviewWarning").hidden, false);
assert.match(get("snapshot").textContent, /last_bar_close_utc/);
assert.equal(get("targetLabel").value, "T1");
const frozen = ["pause", "countdown"].map(id => get(id).textContent);
elapsedMs = 3600000;
timerTick();
assert.deepEqual(["pause", "countdown"].map(id => get(id).textContent), frozen);
elapsedMs = 0;
assert.equal(get("refresh").disabled, true);
for (const [name, value] of Object.entries({
  action: "enter", cr_valid: "yes", closed_beyond_zn: "yes", with_50_context: "yes", late: "no", news_risk: "3",
})) {
  get(name).value = value;
  get(name + "_p").valueAsNumber = .70;
}
await submit();
assert.equal(writes.length, 2);
get("review").checked = true;
const checkPreview = (pattern, disabled = true) => {
  get("record").oninput();
  assert.equal(get("submitRecord").disabled, disabled);
  assert.match(get("gatePreview").textContent, pattern);
};
get("targetLabel").value = "missing";
checkPreview(/Selecione o alvo/);
get("targetLabel").value = "T1";
checkPreview(/Alvo T1 \(110\)/, false);
const engine = currentDossier.fimathe;
for (const [object, key, value, pattern] of [
  [engine.stop_suggestion, "price", 100, /Stop já ultrapassado/],
  [engine.targets[0], "price", 100, /à frente da entrada/],
  [engine, "state", "invalidated", /Gatilho invalidado/],
  [engine, "state", "sell_triggered", /Sem gatilho no lado Compra/],
  [get("late"), "value", "yes", /Com atraso/],
  [engine, "state", "buy_armed", /exige action = pass/],
  [engine.trigger, "occurred", false, /Contradiz fato/],
  [engine.consumed, "late_flag", true, /Contradiz fato/],
]) {
  const old = object[key];
  object[key] = value;
  checkPreview(pattern);
  if (pattern.test("Contradiz fato")) {
    get("override").checked = true;
    checkPreview(pattern);
    get("notes").value = "Revisado";
    checkPreview(/Alvo T1/, false);
    get("notes").value = "";
    get("override").checked = false;
  }
  object[key] = old;
}
get("override").checked = true;
await submit();
assert.equal(writes.length, 2);
get("override").checked = false;
for (const status of [409, 422, 503]) {
  postStatus = status;
  const before = writes.length;
  await submit();
  assert.equal(writes.length, before + 1);
  assert.match(get("recordStatus").textContent, new RegExp(String(status)));
}
postStatus = 201;
for (const action of ["enter", "wait_retest", "pass"]) {
  if (action !== "enter") await get("prepare").onclick();
  get("action").value = action;
  const before = writes.length;
  get("verdicts").open = false;
  const loads = dossierCalls;
  await Promise.all([submit(), submit()]);
  assert.equal(dossierCalls, loads + 1);
  if (action === "enter") {
    assert.equal(get("recordStatus").textContent, "Decisão registrada · saved · confirme a execução abaixo");
    assert.equal(get("verdicts").open, true);
    assert.match(get("selected").textContent, /^saved · enter/);
  }
  assert.equal(writes.length, before + 1);
  const { body, path } = writes.at(-1);
  assert.equal(path, "/v1/verdicts");
  assert.equal(body.dossier_id, "d2");
  assert.deepEqual([body.entry, body.stop, body.target], [100, 90, 110]);
  assert.deepEqual(body.gate.failed_conditions, action === "enter" ? [] : ["action_enter_p"]);
  assert.equal(body.gate.passed, action === "enter");
  assert.equal(get("record").hidden, true);
}
currentDossier = structuredClone(currentDossier);
currentDossier.dossier_id = "new-id-only";
currentDossier.management.alerts = [{ code: "returned_inside_zn", severity: "caution" }];
currentDossier.fimathe.state_detail.events = [{ type: "tp1_reached", time_utc: to }];
currentDossier.data_quality = { warnings: ["bar_gaps_m15"], stale_sources: ["calendar.usd"] };
fixedNow = Date.parse("2026-12-10T21:59:30Z");
currentDossier.asof_utc = new Date(fixedNow).toISOString();
currentDossier.session = { liquidity_session: "ny_late", ny_daily_pause_in_minutes: 0,
  next_daily_pause_utc: "2026-12-10T22:00:00Z" };
currentDossier.fimathe.targets.push({ label: "T2", price: 120 });
await get("prepare").onclick();
assert.equal(get("reviewWarning").hidden, false);
assert.match(get("snapshot").textContent, /Alterações: T2/);
assert.equal(get("targetLabel").value, "T2");
assert.match(get("snapshot").textContent, /management.alerts, state_detail.events, data_quality.warnings, data_quality.stale_sources/);
fixedNow += 60000;
await app.loadOpenVerdicts();
checkStep("opSession", "! Atenção", "gold");
app.countdown();
assert.match(get("pause").textContent, /< 1 min/);
const openBeforeCancel = openCalls;
const loadsBeforeCancel = dossierCalls;
const cancelling = get("cancelRecord").onclick();
assert.equal(get("frozen").hidden, false);
assert.equal(get("frozen").textContent, "Atualizando dados atuais…");
await cancelling;
assert.equal(openCalls, openBeforeCancel + 1);
assert.match(get("pause").textContent, /Em pausa diária/);
assert.equal(get("frozen").textContent, "Dossiê congelado · atualização suspensa");
fixedNow = undefined;
assert.equal(get("frozen").hidden, true);
assert.equal(dossierCalls, loadsBeforeCancel + 1);
assert.equal(get("record").hidden, true);
fixedNow = Date.parse("2026-12-10T23:40:00Z");
currentDossier.asof_utc = new Date(fixedNow).toISOString();
currentDossier.session.next_daily_pause_utc = "2026-12-11T22:00:00Z";
currentDossier.price = { ...currentDossier.price, last_bar_close_utc: "2026-12-10T23:00:00Z" };
await get("prepare").onclick();
fixedNow += 21 * 60000;
assert.equal(app.awaitingReopenBar(), true);
assert.equal(get("record").hidden, false);
delayNext("health")({ status: 500 });
await get("cancelRecord").onclick();
assert.equal(get("journal").hidden, true);
assert.equal(get("prepare").disabled, true);
assert.match(get("error").textContent, /Dados anteriores podem estar desatualizados/);
app.health(live);
get("error").textContent = "";
fixedNow = undefined;
// R6-M3: plan_not_active during freeze requires review & warns in opJournal and gatePreview.
currentDossier = { ...snapshot, dossier_id: "d_inactive",
  fimathe: { ...snapshot.fimathe, reference_entry: { price: 100 }, stop_suggestion: { price: 90 },
    targets: [{ label: "T1", price: 110 }] },
  management: { active: false, status: "inactive", reasons: ["plan_not_active"] } };
await app.loadDossier();
checkStep("opJournal", "! Plano inativo", "gold");
assert.match(get("managementHint").textContent, /Plano encerrado ou substituído/);
await get("prepare").onclick();
assert.equal(get("reviewWarning").hidden, false);
assert.match(get("snapshot").textContent, /plan_not_active/);
assert.match(get("gatePreview").textContent, /plano encerrado\/inativo/);
for (const [name, value] of Object.entries({
  action: "enter", cr_valid: "yes", closed_beyond_zn: "yes", with_50_context: "yes", late: "no", news_risk: "3",
})) {
  get(name).value = value;
  get(name + "_p").valueAsNumber = .70;
}
get("review").checked = false;
get("targetLabel").value = "T1";
get("record").oninput();
assert.equal(get("submitRecord").disabled, true);
get("review").checked = true;
get("record").oninput();
assert.equal(get("submitRecord").disabled, false);
await get("cancelRecord").onclick();
currentDossier = { ...snapshot, dossier_id: "d3", fimathe: { ...snapshot.fimathe,
  state: "waiting", side_resolved: "missing", marking: {}, preferred_target: "missing", stop_suggestion: {} } };
get("manual").onsubmit({ preventDefault() {}, target: get("manual") });
await tick();
await get("prepare").onclick();
assert.match(persisted.at(-1), /persist=true&cr_low=95&cr_high=105&side=buy&cr_mode=manual/);
assert.match(get("snapshot").textContent, /Consulta manual .*sem vínculo ao plano ativo/);
assert.equal(get("sideChoice").hidden, false);
assert.equal(get("passOnly").hidden, false);
get("recordSide").value = "sell";
get("action").value = "wait_retest";
get("record").oninput();
assert.equal(get("submitRecord").disabled, true);
get("action").value = "pass";
get("record").oninput();
assert.equal(get("submitRecord").disabled, false);
assert.match(get("targetHint").textContent, /Ação pass:.*T1/);
assert.match(get("gatePreview").textContent, /state_triggered_same_side · stop_suggestion_present/);
await get("cancelRecord").onclick();
for (const state of ["invalidated", "no_cr", "buy_triggered"]) {
  currentDossier.fimathe.state = state;
  currentDossier.fimathe.state_detail = { invalidated: state === "buy_triggered" };
  await app.loadDossier();
  await get("prepare").onclick();
  assert.equal(get("passOnly").hidden, false);
  get("action").value = "wait_retest";
  get("record").oninput();
  assert.match(get("gatePreview").textContent, /exige action = pass/);
  await get("cancelRecord").onclick();
}
currentDossier = snapshot;
await app.loadDossier();
await get("prepare").onclick();
postStatus = 403;
await submit();
assert.match(get("recordStatus").textContent, /403/);
assert.ok(get("journal").hidden && get("savePlan").hidden && get("closeControls").hidden);
currentDossier = snapshot;
verdictStatus = 403;
await app.loadVerdicts();
assert.equal(get("decision").dataset.tone, "amber");
assert.equal(get("reason").textContent, "Sem permissão para ler vereditos (chave read)");
const calls = verdictCalls;
await app.loadVerdicts();
assert.equal(verdictCalls, calls);


async function probe(sequence, expectedDelays, failure, patch) {
  attempts.length = delays.length = 0;
  responses = [...sequence];
  const previous = get("updated").textContent;
  const result = app.api("probe", patch);
  if (failure) await assert.rejects(result, failure);
  else assert.equal(await result, "ok");
  assert.deepEqual(delays, expectedDelays);
  assert.deepEqual(attempts, Array(sequence.length).fill(patch?.method ?? (patch ? "PATCH" : "GET")));
  assert.equal(get("updated").textContent, previous);
}

await probe([503, 503, 200], [4000, 8000]);
await probe([503, 503, 503], [4000, 8000], /503/);
await probe([502, 504, 200], [4000, 8000]);
await probe([new TypeError("offline"), 200], [4000]);
await probe([Object.assign(new Error(), { name: "TimeoutError" }), 200], [4000]);
await probe([503], [], /503/, { executed: true });
await probe([503], [], /503/, { method: "POST", body: {} });
await probe([new TypeError("offline")], [], /offline/, { method: "POST", body: {} });
await probe([new TypeError("offline")], [], /offline/, { executed: true });
app.showDetail(approved);
assert.equal(get("detail").hidden, false);
assert.ok(rendered);
for (const status of [403, 404, 422, 500]) {
  await probe([status], [], new RegExp(String(status)));
  assert.equal(get("detail").hidden, false);
  assert.ok(rendered);
}
const previousChannel = structuredClone(snapshot);
previousChannel.fimathe.cr = { checks: { high_gt_low: true }, cr_size: 10, cr_size_atr_m15: 2 };
app.channelGuidance(previousChannel);
assert.equal(get("channelBadge").hidden, false);
assert.ok(get("channelTips").children.length);
get("auto").onclick();
await tick();
assert.equal(app.activePlan, plan);
testPlans = false;
fixedNow = Date.parse(to) - 180000;
for (const [header, seconds] of [["0", 1], ["7", 7], ["bad", 60], [new Date(fixedNow + 76000).toUTCString(), 8]]) {
  delayNext("probe")({ status: 429, headers: { get: () => header } });
  await assert.rejects(app.api("probe"), new RegExp("Aguarde " + seconds + " s"));
  fixedNow += seconds * 1000;
}
fixedNow = Date.parse(to) - 2000;
await probe([429], [], /429/);
fixedNow = undefined;
const pendingChart = app.loadBars(source, to);
app.showDetail({ ...approved, side: "buy", entry: 100, stop: 90, close_price: 105 });
assert.ok(get("resultPreview").textContent);
// R8-M2: late /health 200 after 401 does not reactivate UI or trigger queries; key is cleared.
// R9-B1: a transport failure after logout never starts a retry timer.
const lateFailure = Promise.withResolvers();
deferred.set("/v1/late", lateFailure.promise);
const lateRequest = app.api("late");
const lateHealth = delayNext("health");
const pendingRefresh = app.refresh();
responses = [401];
await assert.rejects(app.api("probe"), /401/);
const delaysBeforeFailure = delays.length;
lateFailure.reject(new TypeError("offline"));
await assert.rejects(lateRequest, { status: 401 });
assert.equal(delays.length, delaysBeforeFailure);
assert.equal(get("resultPreview").textContent, "");
assert.equal(app.activePlan, undefined);
assert.equal(get("credentials").hidden, false);
assert.equal(get("journal").hidden, true);
assert.equal(get("detail").hidden, true);
assert.equal(get("filter").disabled, true);
assert.equal(get("edit").disabled, true);
const r8DossierBefore = dossierCalls, r8VerdictBefore = verdictCalls, r8OpenBefore = openCalls;
lateHealth(reply(live));
await pendingRefresh;
assert.equal(dossierCalls, r8DossierBefore);
assert.equal(verdictCalls, r8VerdictBefore);
assert.equal(openCalls, r8OpenBefore);
assert.equal(get("journal").hidden, true);
assert.equal(get("credentials").hidden, false);
assert.equal(get("updated").textContent, "Sem conexão");
attempts.length = 0;
await assert.rejects(app.api("probe"), /Informe uma chave de acesso/);
assert.equal(attempts.length, 0);
await app.refresh();
assert.equal(dossierCalls, r8DossierBefore);
assert.equal(verdictCalls, r8VerdictBefore);
assert.equal(openCalls, r8OpenBefore);
const lateBars = requests.at(-1);
lateBars.send({ ...bars, tf: new URL(lateBars.path, "https://test").searchParams.get("tf") });
await pendingChart;
testPlans = true;
assert.equal(get("credentials").hidden, false);
assert.equal(get("interval").value, "off");
assert.equal(get("detail").hidden, true);
assert.equal(get("json").textContent, "");
assert.ok(get("correctOpen").hidden && get("correctForm").hidden);
assert.equal(get("orphanOpen").hidden, true);
assert.equal(get("orphanOpen").children.length, 0);
assert.equal(get("openActiveTrade").hidden, true);
assert.equal(get("rows").children.length, 0);
assert.equal(get("channelTips").children.length, 0);
assert.equal(get("channelBadge").hidden, true);
assert.equal(get("state").textContent, "—");
assert.equal(rendered, undefined);
assert.equal(drawnSide, undefined);
assert.equal(chartMessage, "Sessão encerrada — informe uma chave válida.");
assert.equal(get("opJournalNote").textContent, "");
assert.equal(get("opSummary").textContent, "Sem dossiê");
assert.equal(get("delayMeter").children.length, 0);
app.renderDossier({ data: snapshot });


for (const [minutes, label] of [[4610, "em 3d 4h"], [1440, "em 1d"], [105, "em 1h 45min"],
  [60, "em 1h"], [42, "em 42 min"], [0, "agora"], [-75, "há 1h 15min"]]) {
  snapshot.management.next_event_minutes = minutes;
  app.countdown();
  assert.equal(get("countdown").textContent, label);
}

fixedNow = Date.parse(to);
app.cards(snapshot);
snapshot.session = { liquidity_session: "london", ny_daily_pause_in_minutes: 0,
  next_daily_pause_utc: new Date(fixedNow + 30000).toISOString() };
app.countdown();
assert.equal(get("pause").textContent, "Pausa às 17:00 NY · < 1 min");
checkStep("opSession", "! Atenção", "gold");
for (const [session, minutes, label, tone] of [
  ["market_closed", 0, "Mercado fechado · reabertura não confirmada", ""],
  ["london", 0, "Em pausa diária · reabre às 18h NY", "gold"],
  ["london", 60, "Pausa às 17:00 NY · em 1h", "gold"],
  ["london", 61, "Pausa às 17:00 NY · em 1h 1min", ""],
]) {
  snapshot.session = { liquidity_session: session, ny_daily_pause_in_minutes: minutes };
  app.countdown();
  assert.equal(get("pause").textContent, label);
  assert.doesNotMatch(get("pause").textContent, /agora/);
  assert.equal(get("pause").className, tone);
  if (minutes > 60) checkStep("opSession", "✓ OK", "positive");
  else checkStep("opSession", "! Atenção", "gold");
}

fixedNow = undefined;
for (const date of ["2026-12-25T17:00Z", "2026-12-25T21:59Z", "2026-12-25T05:00Z"]) {
  assert.equal(app.closedMessage(date), "Mercado fechado · reabertura não confirmada");
}
for (const date of ["2026-12-25T22:00Z", "2026-12-26T18:00Z", "2026-12-27T19:00Z"]) {
  assert.equal(app.closedMessage(date), "Mercado fechado · reabre dom 18h NY");
}
for (const date of [undefined, "invalid"]) assert.equal(app.closedMessage(date), "Mercado fechado");

const expand = get("expandChart");
expand.onclick();
assert.equal(expand.textContent, "Restaurar");
assert.ok(background.every(el => el.inert));
assert.equal(document.activeElement, expand);
document.activeElement = null;
assert.equal(expand.attrs["aria-pressed"], "true");
assert.ok(document.body.classList.contains("chart-expanded"));
listeners.keydown({ key: "Escape" });
assert.equal(expand.textContent, "Expandir");
assert.ok(background.every(el => !el.inert));
assert.equal(document.activeElement, expand);
assert.equal(expand.attrs["aria-pressed"], "false");
assert.ok(!document.body.classList.contains("chart-expanded"));

for (const [risk, tone] of [[1, "positive"], [2, "positive"], [3, "gold"], [4, "negative"], [5, "negative"], ["missing", ""]]) {
  snapshot.calendar.news_risk.score_1_5 = risk;
  app.cards(snapshot);
  assert.deepEqual(get("riskMeter").children.map(el => el.attrs.class),
    Array.from({ length: 5 }, (_, i) => i < risk ? tone : ""));
}
snapshot.volatility = { atr_ratio_20: 1.1, trigger_body_to_atr: 1.4 };
snapshot.flow.adx = { plus_di: 30, minus_di: 10 };
for (const [value, tone] of [[0.5, "weak"], [0.75, "blue"], [1.3, "blue"], [3, "positive"]]) {
  snapshot.volume.rvol_20 = value;
  app.cards(snapshot);
  const [, fill, tick] = get("volumeMeter").children;
  assert.equal(fill.attrs.class, tone);
  assert.equal(Number(fill.attrs.width), Math.min(200, value * 100));
  assert.equal(tick.attrs.x1, "100");
}
assert.equal(Math.round(Number(get("atrMeter").children[3].attrs.cx)), 110);
assert.deepEqual(get("diMeter").children.map(el => el.attrs.width), ["150", "50"]);
assert.equal(get("bodyMeter").children[1].attrs.width, "200");
assert.equal(get("bodyRatio").textContent, "140%");
for (const [plus_di, minus_di, bias, tone] of [
  [30, 10, "Pressão compradora", "positive"], [10, 30, "Pressão vendedora", "negative"],
  [20, 20, "Pressão neutra", ""], [0, 0, "Pressão neutra", ""], ["missing", 10, "", ""],
]) {
  app.cards({ ...snapshot, flow: { adx: { plus_di, minus_di } } });
  assert.equal(get("diBias").textContent, bias);
  assert.equal(get("diBias").className, tone);
}
for (const [adx_14, strength] of [[19.99, "Lateral"], [20, "Moderado"], [30, "Moderado"], [30.01, "Forte"]]) {
  app.cards({ ...snapshot, flow: { adx: { adx_14 } } });
  assert.equal(get("strength").textContent, strength);
}
for (const [body, label, regime, tone] of [
  [0.3262, "32,62%", "Indeciso", "weak"], [0.4, "40%", "Moderado", "blue"],
  [0.6, "60%", "Moderado", "blue"], [0.61, "61%", "Firme", "positive"], ["missing", "—", "", null],
]) {
  app.cards({ ...snapshot, volatility: { trigger_body_to_atr: body } });
  assert.equal(get("bodyRatio").textContent, label);
  assert.equal(get("bodyRegime").textContent, regime);
  const bar = get("bodyMeter").children;
  if (tone) {
    assert.equal(bar[1].attrs.class, tone);
    assert.equal(Number(bar[1].attrs.width), body * 200);
  } else assert.equal(bar.length, 2);
  assert.deepEqual(bar.at(-1).attrs, { class: "tick", x1: "120", x2: "120", y1: "4", y2: "15" });
}
for (const sign of [1, -1]) {
  Object.assign(snapshot.fimathe, {
    side_resolved: sign > 0 ? "buy" : "sell",
    trigger: { bar: { c: 100 } }, reference_entry: { price: 100 + 5 * sign },
    stop_suggestion: { price: 100 - 10 * sign },
    targets: [{ label: "T1", price: 100 + 10 * sign }, { label: "T2", price: 100 + 20 * sign }],
  });
  snapshot.price.last_close_m15 = 100 + 5 * sign;
  app.cards(snapshot);
  assert.equal(get("ruler").children.at(-1).attrs.cx, "110");
  assert.deepEqual(get("ruler").children.map(el => el.textContent).filter(Boolean), ["Stop", "Entrada", "T1", "T2"]);
}
snapshot.management.active = false;
app.cards(snapshot);
assert.equal(get("ruler").children.length, 0);
assert.equal(get("management").textContent, "Sem gatilho ativo");

const list = Array.from({ length: 180 }, (_, i) => {
  const c = 100 + i % 13 - i % 7;
  return { open_utc: new Date(i * 900000).toISOString(), o: c, h: c + 1 + i % 3, l: c - 1 - i % 4, c };
});
const points = indicators(list);
assert.deepEqual(points, indicators(list, { period: 14, method: "sma" }));
assert.equal(points.findIndex(p => p.adx_14 !== undefined), 27);
assert.equal(points.findIndex(p => p.atr_ratio_20 !== undefined), 32);
assert.ok(indicators(list.map(() => ({ h: 1, l: 1, c: 1 }))).every(p => !p.adx_14 && !p.atr_ratio_20));
app.sparkline(points, [{ rvol_20: 0.8 }, {}, { rvol_20: 1.2 }]);
assert.equal(get("volumeSpark").children.length, 2);
app.sparkline(points);
assert.equal(get("volumeSpark").children.length, 0);
assert.equal(get("spark").children[1].attrs.d.split("L").length, 18);
charts.setBars({ source, tf: "M15", bars: list }, undefined, points);
assert.deepEqual([range.from, range.to], [90, 185]);
range = { from: 30, to: 75 };
charts.setBars({ source, tf: "M15", bars: list }, undefined, points);
assert.deepEqual([range.from, range.to], [30, 75]);
assert.equal(get("resetZoom").disabled, false);
get("resetZoom").onclick();
assert.deepEqual([range.from, range.to], [90, 185]);
charts.setBars({ source: "twelvedata", tf: "M15", bars: list }, undefined, points);
assert.deepEqual([range.from, range.to], [90, 185]);
const checkbox = get("levels").children.at(-1).firstChild;
assert.ok(!checkbox.checked);
checkbox.checked = true;
checkbox.onchange();
assert.equal(studies.size, 3);
assert.equal([...studies][0].line.price, 20);
assert.equal([...studies][0].data.length, 153);
assert.ok(get("plot").classList.contains("has-adx"));
checkbox.checked = false;
checkbox.onchange();
assert.equal(studies.size, 0);
assert.equal(panes.length, 2);
const entryLines = () => [...priceLines].filter(handle => handle.line.title === "Entrada registrada");
const levelCount = get("levels").children.length;
const levels = { ...snapshot.fimathe, zn: {} };
charts.theme(false);
charts.setLevels(levels, 100, 99);
assert.equal(entryLines().length, 1);
const firstEntry = entryLines()[0];
assert.deepEqual({ ...firstEntry.line }, { price: 99, color: "#255cb8", lineWidth: 1,
  lineStyle: 0, axisLabelVisible: true, title: "Entrada registrada" });
charts.theme(true);
assert.ok(!priceLines.has(firstEntry));
assert.equal(entryLines().length, 1);
assert.equal(entryLines()[0].line.color, "#86b8ff");
assert.equal(get("levels").children.length, levelCount);
charts.setLevels(levels, 100, undefined);
assert.equal(entryLines().length, 0);
const recorded = () => [...priceLines].map(item => item.line.title).filter(t => /Stop registrado|Alvo reg\./.test(t));
const baseLevels = { ...levels, stop_suggestion: { price: 90 }, targets: [{ label: "T1", price: 110 }] };
charts.setLevels(baseLevels, 100, { entry: 98, stop: 90.004, target: 110, targetLabel: "T1" });
assert.deepEqual(recorded(), []);
charts.setLevels(baseLevels, 100, { entry: 98, stop: 90.006, target: 110.006, targetLabel: "T1" });
charts.theme(true);
assert.deepEqual(recorded(), ["Stop registrado", "Alvo reg. T1"]);
charts.setLevels(undefined);
assert.deepEqual(recorded(), []);
assert.equal(entryLines().length, 0);
assert.equal(chartOptions.at(-1).layout.background.color, "#171a1f");
charts.theme(false);
assert.equal(chartOptions.at(-1).layout.background.color, "#ffffff");
charts.setBars({ source: "twelvedata", tf: "M15", bars: list }, undefined, points);
assert.equal(get("volumeLabel").textContent, "RVOL · 20 (M15) · indisponível no fallback");
charts.setBars({ source: "xm_mt5", tf: "M15", bars: list }, undefined, points);
assert.equal(get("volumeLabel").textContent, "RVOL · 20 (M15) · histórico insuficiente");
charts.setBars({ source: "xm_mt5", tf: "M15", bars: [{ ...list[0], rvol_20: 1.1 }] }, undefined, points);
assert.equal(get("volumeLabel").textContent, "RVOL · 20 (M15)");
charts.setBars({ source: "xm_mt5", tf: "H4", bars: list }, undefined, points);
assert.match(get("volumeLabel").textContent, /\(H4\)/);
assert.equal(get("adxLabel").textContent, "Força · ADX (H4)");
charts.setBars({ source: "twelvedata", tf: "M15", bars: [] });
assert.equal(get("resetZoom").disabled, true);
assert.equal(get("chartSync").hidden, true);
const readOnlyCalls = verdictCalls;
app.health({ price_source: source, price_source_is_fallback: false, market_open: true,
  can_read_verdicts: false, status: "ok", sources: { ["price." + source]: { last_ok_utc: to, stale: false, age_s: 5 } } });
assert.equal(get("filter").disabled, true);
assert.equal(get("history").textContent, "Acesso restrito (chave read)");
assert.equal(get("verdictError").textContent, "Use uma chave verdicts para acessar os vereditos.");
await app.loadVerdicts();
assert.equal(verdictCalls, readOnlyCalls);
snapshot.calendar.news_risk.score_1_5 = 1;
snapshot.management.active = true;
app.decision(undefined);
assert.equal(get("decision").dataset.tone, "amber");
assert.equal(get("reason").textContent, "Sem permissão para ler vereditos (chave read)");
assert.equal(get("adxLabel").hidden, true);

{
  const data = structuredClone(snapshot);
  const f = data.fimathe;
  f.side_resolved = "buy";
  f.cr = {
    checks: { high_gt_low: true }, cr_low: 90, cr_high: 110, cr_size: 20, cr_size_atr_m15: 0.5,
    touches_high: { count: 2, lookback_days: 7 }, touches_low: { count: 3 },
  };
  data.trend = { d1: {}, h4: {}, h1: {} };
  data.price = { last_close_m15: 99 };
  data.data_quality.warnings = ["spread_warn"];
  const tips = get("channelTips"), preview = get("manualPreview");
  const badges = group => group.children.map(b => [b.className, b.textContent]);
  const metrics = () => tips.firstChild.firstChild.children;
  const metricText = metric => [...metric.firstChild.children, ...metric.children.slice(1)].map(el => el.textContent);
  const alerts = () => tips.firstChild.children[1];
  app.channelGuidance(data);
  assert.equal(tips.firstChild.className, "channel-card");
  assert.equal(tips.firstChild.firstChild.className, "channel-metrics");
  assert.deepEqual(metricText(metrics()[0]), ["Tamanho do CR", "! Muito apertado", "US$ 20", "0.5× ATR14 · ruído pode stopar"]);
  assert.deepEqual(badges(alerts()), [["badge gold", "! Spread alto (> 15% do CR)"]]);
  const summary = get("channelBadge");
  assert.equal(summary.hidden, false);
  assert.equal(summary.className, "badge gold");
  assert.equal(summary.textContent, "! CR 0.5× ATR14");
  data.data_quality.warnings = [];
  f.last_close_vs_50 = { confirms_side: true };
  f.cr.cr_size_atr_m15 = 2;
  app.channelGuidance(data);
  assert.deepEqual(metrics().map(metricText), [
    ["Tamanho do CR", "✓ Faixa ideal", "US$ 20", "2× ATR14"],
    ["Toques (7d)", "✓ Testadas", "2 teto · 3 piso", "Bordas respeitadas"],
    ["Linha de 50%", "✓ A favor", "—", ""],
  ]);
  assert.equal(alerts(), undefined);
  assert.equal(summary.textContent, "✓ CR 2× ATR14");
  assert.equal(summary.className, "badge positive");
  for (const provider of ["twelvedata", "oanda_practice"]) {
    app.channelGuidance({ ...data, price_source: provider });
    assert.equal(summary.textContent, "✓ CR 2× ATR14 (fallback)");
    assert.equal(summary.className, "badge muted");
    assert.match(metricText(metrics()[0])[3], /ATR14 \(fallback\)/);
  }
  for (const ratio of [1, 2.5]) {
    f.cr.cr_size_atr_m15 = ratio;
    app.channelGuidance(data);
    assert.match(metricText(metrics()[0])[1], /Faixa ideal/);
  }
  data.price.spread_vs_cr_size_pct = 15.01;
  app.channelGuidance(data);
  assert.equal(summary.textContent, "! Spread alto · 15,01% do CR");
  data.price.spread_vs_cr_size_pct = 15;
  for (const ratio of [0.6, 4]) {
    f.cr.cr_size_atr_m15 = ratio;
    app.channelGuidance(data);
    assert.match(metricText(metrics()[0])[1], /Faixa OK/);
  }
  const wide = structuredClone(data);
  wide.price_source = "oanda_practice";
  wide.price = {};
  Object.assign(wide.fimathe, {
    side_resolved: "sell", slice_50: 3651.69, last_close_vs_50: { confirms_side: true, position: "below_50" },
    cr: { checks: { high_gt_low: true }, cr_low: 3644.29, cr_high: 3659.09, cr_size: 14.8,
      cr_size_atr_m15: 13.82, touches_high: { count: 0 }, touches_low: { count: 1 } },
  });
  formatPrice = charts.price;
  app.renderDossier({ data: wide, label: "Plano ativo" });
  assert.equal(get("opJournalNote").textContent, "Diário · acesso restrito");
  assert.equal(get("plan").textContent, "Plano ativo · Venda · 3.644,29 – 3.659,09 · fonte do plano: oanda_practice");
  assert.deepEqual(metrics().map(metricText), [
    ["Tamanho do CR", "! Muito largo", "US$ 14,80", "13,82× ATR14 (fallback) · stop longo · T2 distante"],
    ["Toques (5d)", "0 teto · 1 piso", "Teto e piso (últimos 5d)"],
    ["Linha de 50%", "✓ A favor", "3.651,69", "Fechamento abaixo"],
  ]);
  assert.equal(tips.firstChild.children.length, 1);
  assert.equal(summary.textContent, "! CR 13,82× ATR14 (fallback)");
  formatPrice = String;
  f.cr.cr_size_atr_m15 = null;
  for (const [side, note] of [["above", "acima"], ["below", "abaixo"], ["at", "na linha"]]) {
    f.last_close_vs_50 = { side, confirms_side: false };
    app.channelGuidance(data);
    assert.equal(metricText(metrics()[2]).at(-1), "Fechamento " + note);
    if (side === "at") assert.equal(metrics()[2].firstChild.children[1].className, "badge muted");
  }
  f.last_close_vs_50 = { position: "at_50" };
  app.channelGuidance(data);
  assert.deepEqual(metricText(metrics()[0]), ["Tamanho do CR", "Sem ATR", "US$ 20", "ATR14 indisponível"]);
  assert.deepEqual(metricText(metrics()[2]), ["Linha de 50%", "Na linha", "—", "Fechamento na linha"]);
  data.price.spread_vs_cr_size_pct = 20;
  f.cr.cr_size_atr_m15 = 5;
  f.cr.touches_high = f.cr.touches_low = { count: 0 };
  f.last_close_vs_50 = { position: "below_50", confirms_side: false };
  f.stop_suggestion = { price: 86 };
  data.price.ask = 130;
  data.price.spread = 4;
  data.volatility.atr14_m15 = 4;
  data.trend.d1 = data.trend.h4 = { bars_available: 200, ema50_gt_ema200: false };
  data.data_quality.warnings = ["gap_through_zn", "compressed_volatility_session", "low_relative_volume_on_breakout",
    "stale_source:calendar.ff", "unknown_code"];
  get("manual").hidden = true;
  app.renderDossier({ data, label: "Plano ativo" });
  assert.equal(get("plan").textContent, "Plano ativo · Compra · 90 – 110");
  assert.equal(alerts().className, "channel-alerts");
  assert.equal(metricText(metrics()[1])[1], "! Conferir bordas");
  assert.equal(metricText(metrics()[2])[1], "! Contra");
  const button = alerts().children.at(-1), more = tips.firstChild.children[2];
  assert.deepEqual(badges(alerts()).slice(0, -1), [
    ["badge gold", "! Spread alto · 20% do CR"],
    ["badge gold", "! Risco atual elevado · US$ 44 (0,01)"],
  ]);
  assert.equal(button.textContent, "+ 4 alertas ▾");
  assert.equal(button.attrs["aria-controls"], more.id);
  assert.equal(button.attrs["aria-expanded"], "false");
  assert.equal(more.hidden, true);
  button.onclick();
  assert.equal(more.hidden, false);
  assert.equal(button.attrs["aria-expanded"], "true");
  assert.equal(button.textContent, "Ocultar alertas ▴");
  assert.deepEqual(badges(more), [
    "Lado contra D1 e H4",
    "Gap pulou a ZN", "Sessão comprimida", "Volume fraco no último M15",
  ].map(text => ["badge gold", "! " + text]));
  button.onclick();
  assert.equal(more.hidden, true);
  app.channelGuidance({ ...data, price: {}, fimathe: { ...f, reference_entry: { price: 130 } } });
  assert.equal(alerts().firstChild.textContent, "! Risco ref. elevado · US$ 44 (0,01)");
  assert.equal(summary.textContent, "! CR 5× ATR14");
  const two = structuredClone(data);
  two.fimathe.cr.cr_size_atr_m15 = 2;
  two.price = {};
  two.fimathe.stop_suggestion = {};
  two.trend = { d1: {}, h4: {}, h1: {} };
  two.data_quality.warnings = two.data_quality.warnings.slice(0, 2);
  app.channelGuidance(two);
  assert.equal(summary.textContent, "! Contra a linha de 50%");
  assert.deepEqual(badges(alerts()), [["badge gold", "! Gap pulou a ZN"], ["badge gold", "! Sessão comprimida"]]);
  two.fimathe.last_close_vs_50 = { position: "above_50" };
  app.channelGuidance(two);
  assert.equal(summary.textContent, "! Conferir bordas");
  assert.equal(metricText(metrics()[2]).at(-1), "Fechamento acima");
  assert.deepEqual(get("warnings").children.map(el => el.title), data.data_quality.warnings);
  assert.deepEqual(get("warnings").children.map(el => el.textContent), [
    "Gap pulou a zona neutra (ZN)", "Sessão com volatilidade comprimida", "Volume relativo baixo no último M15",
    "Fonte desatualizada: calendar.ff", "unknown_code",
  ]);
  get("manual").hidden = false;
  get("cr_low").value = "90";
  get("side").value = "buy";
  for (const high of ["", "0", "-1", "NaN"]) {
    get("cr_high").value = high;
    app.renderManualPreview();
    assert.equal(preview.hidden, true);
    assert.equal(preview.children.length, 0);
  }
  for (const high of ["89", "90"]) {
    get("cr_high").value = high;
    get("manual").oninput();
    assert.equal(preview.hidden, false);
    assert.equal(preview.firstChild.className, "negative");
    assert.equal(preview.firstChild.textContent, "CR superior precisa ser maior que CR inferior.");
  }
  get("cr_high").value = "110";
  get("manual").oninput();
  const values = () => preview.firstChild.children.map(el => el.textContent + el.firstChild.textContent);
  assert.deepEqual(values(), ["Largura US$ 20 (5× ATR14)", "ZN 130", "Stop simulado ≈ 86", "T1 150", "T2 170", "Risco na ZN ≈ US$ 44"]);
  assert.deepEqual(badges(preview.children[1]), [
    "CR US$ 20 · 5× ATR14 · Muito largo", "Spread alto (20% do CR)", "Fechamento contra os 50%",
    "Lado contra D1 e H4", "Stop largo · ~US$ 44 (0,01 lote)",
  ].map(text => ["badge gold", text]));
  assert.equal(preview.children.length, 2);
  assert.match(preview.firstChild.children.at(-1).title, /borda externa da ZN/);
  get("geometry_mode").value = "zn_behind_cr";
  app.renderManualPreview();
  assert.deepEqual(values().slice(1), ["Gatilho 110", "Stop simulado ≈ 66", "T1 130", "T2 150", "Risco no gatilho ≈ US$ 44"]);
  get("geometry_mode").value = "zn_on_breakout_side";
  f.stop_suggestion.price = 86.01;
  data.data_quality.warnings.push("price_source_cloud_fallback_not_xm");
  app.renderManualPreview();
  assert.match(preview.children[1].firstChild.textContent, /ATR14 \(fallback\)/);
  assert.match(preview.children[2].textContent, /buffer alternativo do motor/);
  f.stop_suggestion.buffer_rule = "trigger_bar_spread * 1.0 (confirmado_pelo_usuario)";
  app.renderManualPreview();
  assert.equal(preview.children[2].textContent, "Stop vigente no gráfico: 86.01 (spread congelado no gatilho).");
  const lastClose = data.price.last_close_m15;
  data.price.last_close_m15 = 100;
  const originalCr = f.cr;
  f.cr = { ...originalCr, cr_low: 4100.03, cr_high: 4101.03 };
  get("cr_low").value = "4100.025";
  get("cr_high").value = "4101.03";
  f.trigger = { occurred: true };
  f.stop_suggestion.price = 4099.88;
  app.renderManualPreview();
  assert.match(values()[0], /^Largura US\$ 1 /);
  assert.deepEqual(values().slice(1), ["ZN 4102.03", "Stop simulado ≈ 4099.88", "T1 4103.03",
    "T2 4104.03", "Risco na ZN ≈ US$ 2.15"]);
  f.cr = originalCr;
  f.stop_suggestion.price = 86.01;
  get("cr_low").value = "90.004";
  get("cr_high").value = "110.002";
  f.trigger = { occurred: true };
  app.renderManualPreview();
  assert.equal(values()[2], "Stop simulado ≈ 86.01");
  assert.equal(values()[5], "Risco na ZN ≈ US$ 43.99");
  assert.ok(badges(preview.children[1]).some(([tone, label]) => tone === "badge muted" && label === "Na linha dos 50%"));
  data.price.last_close_m15 = lastClose;
  get("side").value = "sell";
  app.renderManualPreview();
  assert.equal(preview.children.length, 2);
  delete data.price.spread;
  delete data.volatility.atr14_m15;
  app.renderDossier({ data });
  assert.deepEqual(values(), ["Largura US$ 20", "ZN 70", "Stop simulado ≈ 110.01", "T1 50", "T2 30", "Risco na ZN ≈ US$ 40.01"]);
  assert.deepEqual(badges(preview.children[1]).slice(0, 3), [
    ["badge muted", "CR US$ 20 · ATR indisponível"], ["badge positive", "A favor dos 50%"],
    ["badge positive", "Macro a favor (D1/H4)"],
  ]);
  get("edit").onclick();
  assert.equal(preview.hidden, true);
  assert.equal(preview.children.length, 0);
  f.cr.checks.high_gt_low = false;
  app.channelGuidance(data);
  assert.equal(tips.children.length, 0);
  assert.equal(summary.hidden, true);
  assert.equal(summary.textContent, "");
  app.channelGuidance();
  assert.equal(tips.children.length, 0);
}
app.testKey = "test";
app.health(live);
app.testData = {};
app.controls();
assert.ok(get("closePlan").hidden);
app.renderDossier({ data: snapshot, plan: { ...plan, valid_until: to } });
assert.match(get("plan").title, /válido até .* BRT$/);
assert.doesNotMatch(get("plan").textContent, /válido até/);
delayNext("health")({ status: 403 });
await assert.rejects(app.api("health"), { status: 403 });
app.testKey = "test";
delayNext("health")({ status: 403 });
await app.refresh();
assert.match(get("error").textContent, /403 · A leitura requer uma chave read ou verdicts/);
await assert.rejects(app.api("probe"), /Informe uma chave/);
assert.equal(get("journal").hidden, true);
// R11-M1: a primeira lista completa falha e só a lista recente conhece a posição.
app.testKey = "test";
app.health(live);
get("filter").value = "all";
app.testVerdictAccess = true;
verdictStatus = 200;
const partial = structuredClone(snapshot);
partial.price = { bid: 104, ask: 104.5, spread: 0.5, last_close_m15: 100 };
partial.price_source = source;
partial.fimathe.state = "sell_triggered";
partial.fimathe.marking = { plan_id: plan.plan_id };
app.renderDossier({ data: partial, plan });
verdictList = [{ ...approved, verdict_id: "partial_stop", plan_id: "other", price_source: source,
  action: "enter", executed: true, side: "sell", created_at: to, fill_price: 99, entry: 98,
  target: 90, stop: 103, closed_at: "missing", close_price: "missing", manual_result_r: "missing" }];
openList = null;
await Promise.all([app.loadVerdicts(), app.loadOpenVerdicts()]);
for (const failed of [false, true]) {
  if (failed) {
    delayNext("health")({ status: 500 });
    await app.refresh();
    assert.equal(get("market").textContent, "Sem dados");
    assert.match(get("reason").textContent, /Saúde da API indisponível.*Posições abertas desatualizadas/);
    assert.ok(get("journal").hidden && get("prepare").disabled && get("savePlan").hidden);
  }
  assert.equal(get("decision").dataset.tone, "red");
  assert.equal(get("signal").textContent, "Posição aberta · Stop ultrapassado");
  checkStep("opJournal", "! Stop em outra posição", "negative");
  assert.equal(get("management").dataset.tone, "red");
  assert.equal(get("orphanOpen").hidden, false);
  assert.match(get("orphanOpen").firstChild.textContent, /partial_stop.*Stop ultrapassado/);
}
if (process.argv.includes("--indicators")) console.log(JSON.stringify({ list, points }));

const removedBefore = removed.length;
app.cards({ ...snapshot, observation: { filters: {}, h1_direction: "mixed" } });
assert.match(get("doubleH1").textContent, /Sem alinhamento/);
await get("logout").onclick();
assert.equal(get("doubleH1").textContent, "");
assert.equal(get("macroH1").hidden, true);
assert.equal(get("volumeRef").textContent, "");
assert.deepEqual(removed.slice(removedBefore), ["xau.key", "xau.key"]);
assert.equal(destination, "/ui");
