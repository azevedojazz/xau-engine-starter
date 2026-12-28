// DOM mínimo para exercitar o módulo real com respostas HTTP controladas.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";

class Element {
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
  querySelector() { return {}; }
}
const elements = new Map();
function get(id) {
  if (!elements.has(id)) elements.set(id, new Element());
  return elements.get(id);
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
let verdictCalls = 0;
let verdictList = [];
let resets = 0;
let rendered;
let drawnSide, chartMessage, drawnPoints, drawnEntry;
const plan = { plan_id: "p2", status: "active", side: "sell", created_at: to };
let currentDossier = snapshot;
let filteredResponse;
const patches = [];
const writes = [], persisted = [];
let postStatus = 201;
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
const charts = runInNewContext(chartCode.replaceAll("export ", "") + "\n({ indicators, setBars, setLevels, resetZoom, theme, price })", {
  document, LightweightCharts: { createChart: (_, options) => { assert.equal(options.layout.panes.enableResize, false); return chart; }, LineStyle: { Solid: 0 }, LineSeries: "Line" },
  getComputedStyle: () => ({ getPropertyValue: name => name }),
});
const { indicators } = charts;
const code = readFileSync(new URL("../../src/xau/ui/assets/app.js", import.meta.url), "utf8");
assert.doesNotMatch(code, /demo/i);
assert.doesNotMatch(readFileSync(new URL("../../src/xau/ui/index.html", import.meta.url), "utf8"), /demo/i);
let formatPrice = String;
let elapsedMs = 0;
const app = runInNewContext(code.replace(/^import .*;/, "") +
  "\n({ get activePlan() { return activePlan; }, pct, closedMessage, channelGuidance, renderManualPreview, renderDossier, decisionContext, configureLogout, api, health, decision, loadVerdicts, loadDossier, showDetail, loadBars, cards, duration, sparkline, countdown, renderSourceAge })", {
  location: { replace(path) { destination = path; } },
  Date: class extends Date { static now() { return Date.now() + elapsedMs; } },
  document, indicators, resetZoom: charts.resetZoom,
  Node: Element, sessionStorage: storage, localStorage: storage, window: { addEventListener(name, fn) { listeners[name] = fn; } },
  FormData: class {
    *[Symbol.iterator]() { yield* [["cr_low", "95"], ["cr_high", "105"], ["side", "buy"]]; }
  },
  URLSearchParams, AbortSignal, clearTimeout, setInterval() {}, theme() {}, brt: String, price: value => formatPrice(value),
  setLevels(f, vwap, entry) { drawnSide = f?.side_resolved; drawnEntry = entry; }, setBars(data, message, points) {
    chartMessage = message;
    drawnPoints = points;
    if (data.bars.length) { drawn.push(data); rendered = data; }
    else { resets++; rendered = undefined; }
  },
  TypeError,
  setTimeout(resolve, delay) {
    assert.equal(get("updated").textContent, "Acordando servidor…");
    assert.equal(get("statusBanner").textContent, "Acordando servidor…");
    assert.equal(get("error").textContent, "");
    delays.push(delay);
    resolve();
  },
  fetch(path, options) {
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
    if (path === "/v1/health") return new Promise(() => {});
    if (options.method === "POST") {
      writes.push({ path, body: JSON.parse(options.body) });
      if (path === "/v1/fimathe/plans" && postStatus === 409) buyPlan = "replacement";
      return postStatus === 201 ? { ...reply({ verdict_id: "saved", plan_id: "p2" }), status: 201 }
        : { status: postStatus, json: () => ({ error: { message: "regra" } }) };
    }
    if (path === "/v1/calibration/weekly") return { status: 500 };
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
      if (path === "/v1/verdicts/ver_trade") {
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
assert.equal(get("opSummary").textContent, "4 de 5 critérios");
const dailyBadge = get("macro").firstChild.firstChild.children[1];
assert.equal(dailyBadge.className, "badge muted");
assert.equal(dailyBadge.textContent, "Alinhado · Alta (aquec.)");
pipeline.trend.d1.bars_available = 300;
app.decisionContext(pipeline);
checkStep("opMacro", "Alinhado (aquec.)", "muted");
pipeline.trend.h4.bars_available = 300;
app.decisionContext(pipeline);
checkStep("opTarget", "✓ T2 ≥ 1R", "positive");
assert.equal(get("opSummary").textContent, "5 de 5 critérios");
app.renderDossier({ data: pipeline });
elapsedMs = 60000;
app.countdown();
checkStep("opSession", "! Atenção", "gold");
assert.equal(get("pause").className, "gold");
assert.equal(get("opSummary").textContent, "4 de 5 critérios");
elapsedMs = 0;
app.renderDossier();
pipeline.execution.estimated_r_t2 = 0.99;
app.decisionContext(pipeline);
checkStep("opTarget", "! T2 < 1R", "gold");
assert.match(get("costHighlights").firstChild.firstChild.children[1].textContent, /T2 0.99$/);
assert.equal(get("opSummary").textContent, "4 de 5 critérios");
pipeline.execution.estimated_r_t2 = 1.25;
app.decisionContext(pipeline);
for (const id of ["opMacro", "opSession", "opTrigger"]) checkStep(id, "✓ OK", "positive");
checkStep("opTarget", "✓ T2 ≥ 1R", "positive");
assert.equal(get("opSummary").textContent, "5 de 5 critérios");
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
await get("logout").onclick();
assert.deepEqual(removed, ["xau.key", "xau.key"]);
assert.equal(destination, "/ui");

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
const approved = { dossier_id: "d1", verdict_id: "v1", gate, answers, superseded_by: [] };
for (const change of [{ dossier_id: "d2" }, { superseded_by: ["v2"] }]) {
  verdictList = [{ ...approved, ...change }];
  await app.loadVerdicts();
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
  await app.loadVerdicts();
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
  assert.equal(get("reason").textContent, "");
}
for (const state of ["no_cr", "armed"]) {
  snapshot.fimathe.state = state;
  app.decision();
  assert.equal(get("signal").textContent, "Aguardando gatilho");
  assert.equal(get("reason").textContent, "");
}
snapshot.fimathe.state = "buy_triggered";
app.health(live);
app.decision(approved);
assert.equal(get("decision").dataset.tone, "green");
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
const verdict = { verdict_id: "v1", gate, closed_at: "2026-12-10T20:41:00.123Z" };
Object.defineProperty(get("closed_at"), "value", {
  set(value) { this.normalized = value.replace(/:00$/, ""); },
  get() { return this.normalized; },
});
get("filter").value = "all";
app.showDetail(verdict);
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
{
  const trade = structuredClone(snapshot);
  currentDossier = trade;
  const f = trade.fimathe;
  Object.assign(f, { state: "sell_triggered", side_resolved: "sell", marking: { plan_id: plan.plan_id } });
  f.consumed.late_flag = true;
  const open = { ...approved, dossier_id: "previous", verdict_id: "ver_trade", action: "enter",
    executed: true, side: "sell", created_at: to, fill_price: 99, entry: 98, target_label: "T1",
    target: 90, stop: 110, closed_at: "missing", close_price: "missing", manual_result_r: "missing" };
  const beforeEntry = (reason = "Entrada atrasada") => {
    assert.equal(get("signal").textContent, "Venda · Atenção");
    assert.equal(get("reason").textContent, reason);
    assert.equal(drawnEntry, undefined);
  };
  verdictList = [];
  await app.loadVerdicts();
  await app.loadDossier();
  beforeEntry();
  for (const change of [{ action: "pass" }, { side: "buy" }, { created_at: "missing" },
    { created_at: "2026-12-10T20:41:06Z" }, { superseded_by: ["v2"] }, { executed: false }]) {
    verdictList = [{ ...open, ...change }];
    await app.loadVerdicts();
    beforeEntry();
  }
  app.showDetail(verdictList[0]);
  get("executed").value = "true";
  await get("result").onsubmit({ preventDefault() {} });
  assert.equal(get("signal").textContent, "Em operação · Venda");
  assert.equal(get("opJournalNote").textContent, "Em operação · ver_trade");
  assert.equal(get("origin").textContent, "Fatos do dossiê M15");
  assert.equal(get("checks").children.find(li => li.title === "late_no").children.at(-1).textContent, "Não");
  assert.equal(drawnEntry, 99);
  const facts = "ver_trade · Entrada 99 · T1 90 · Stop 110";
  trade.volume.volume_regime = "low";
  await app.loadDossier();
  assert.equal(get("decision").dataset.tone, "green");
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
    await app.loadVerdicts();
    assert.equal(get("decision").dataset.tone, tone);
    assert.equal(get("reason").textContent, warning + " · " + facts);
    object[key] = old;
  }
  trade.volume.volume_regime = "normal";
  for (const [object, key, value] of [[plan, "status", "closed"], [plan, "created_at", "missing"],
    [f.marking, "plan_id", "other"], [trade.management, "reasons", ["plan_not_active"]]]) {
    const old = object[key];
    object[key] = value;
    await app.loadVerdicts();
    beforeEntry(key === "reasons" ? "Entrada atrasada · plan_not_active" : undefined);
    object[key] = old;
  }
  plan.side = "buy";
  verdictList = [{ ...open, side: "buy", fill_price: "missing", target_label: "missing", stop: "missing" }, approved];
  await app.loadVerdicts();
  assert.equal(get("signal").textContent, "Em operação · Compra");
  assert.equal(get("reason").textContent, "ver_trade · Entrada 98 · Alvo 90");
  assert.equal(get("origin").textContent, approved.verdict_id);
  assert.equal(drawnEntry, 98);
  plan.side = "sell";
  get("filter").value = "enter";
  filteredResponse = reply({ verdicts: [{ ...open, superseded_by: ["v2"] }] });
  verdictList = [open];
  get("filter").onchange();
  await tick();
  beforeEntry();
  get("filter").value = "all";
  for (const [name, value] of [["closed_at", "2026-12-10T18:15"], ["close_price", 101], ["manual_result_r", 0]]) {
    verdictList = [open];
    await app.loadVerdicts();
    assert.equal(drawnEntry, 99);
    app.showDetail(open);
    get(name).value = String(value);
    get(name).valueAsNumber = value;
    await get("result").onsubmit({ preventDefault() {} });
    assert.ok(Object.hasOwn(patches.at(-1), name));
    beforeEntry();
  }
  verdictList = [open];
  await app.loadVerdicts();
  get("manual").onsubmit({ preventDefault() {}, target: get("manual") });
  await tick();
  beforeEntry();
  assert.equal(app.activePlan, undefined);
  currentDossier = snapshot;
  verdictList = [approved];
  get("auto").onclick();
  await tick();
  await app.loadVerdicts();
}
await get("savePlan").onclick();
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
assert.equal(writes[0].path, "/v1/fimathe/plans");
assert.equal(writes[0].body.cr_low, 95);
assert.equal(writes[0].body.expected_active_plan_id, "replacement");
assert.equal(get("closePlan").hidden, false);
assert.equal(get("closeControls").hidden, true);
get("closeReason").value = "manual";
get("closePlan").onclick();
assert.equal(get("closeControls").hidden, false);
assert.equal(get("planWarning").textContent, "Fechar plano p2 · manual?");
get("cancelPlan").onclick();
assert.ok(get("planConfirm").hidden && get("closeControls").hidden);
get("closePlan").onclick();
get("closeReason").value = "tp1";
get("closeReason").onchange();
assert.equal(get("planConfirm").hidden, false);
assert.equal(get("closeControls").hidden, false);
assert.equal(writes.length, 1);
assert.equal(get("planWarning").textContent, "Fechar plano p2 · tp1?");
await get("confirmPlan").onclick();
assert.deepEqual(writes[1], { path: "/v1/fimathe/plans/p2/close", body: { reason: "tp1" } });

const submit = () => get("record").onsubmit({ preventDefault() {} });
get("targetLabel").value = "T1";
get("notes").value = "";
snapshot.fimathe.reference_entry = { price: 100 };
snapshot.fimathe.stop_suggestion = { price: 90 };
snapshot.fimathe.targets = [{ label: "T1", price: 110 }];
currentDossier = { ...snapshot, dossier_id: "d2" };
await get("prepare").onclick();
assert.match(persisted.at(-1), /persist=true&plan_id=p2/);
assert.equal(app.activePlan, plan);
assert.equal(get("reviewWarning").hidden, false);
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
  await Promise.all([submit(), submit()]);
  assert.equal(writes.length, before + 1);
  const { body, path } = writes.at(-1);
  assert.equal(path, "/v1/verdicts");
  assert.equal(body.dossier_id, "d2");
  assert.deepEqual([body.entry, body.stop, body.target], [100, 90, 110]);
  assert.deepEqual(body.gate.failed_conditions, action === "enter" ? [] : ["action_enter_p"]);
  assert.equal(body.gate.passed, action === "enter");
  assert.equal(get("record").hidden, true);
}
await get("prepare").onclick();
get("cancelRecord").onclick();
assert.equal(get("record").hidden, true);
currentDossier = { ...snapshot, dossier_id: "d3", fimathe: { ...snapshot.fimathe,
  state: "waiting", side_resolved: "missing", marking: {}, stop_suggestion: {} } };
get("manual").onsubmit({ preventDefault() {}, target: get("manual") });
await tick();
await get("prepare").onclick();
assert.match(persisted.at(-1), /persist=true&cr_low=95&cr_high=105&side=buy&cr_mode=manual/);
assert.equal(get("sideChoice").hidden, false);
assert.equal(get("passOnly").hidden, false);
get("recordSide").value = "sell";
get("action").value = "wait_retest";
get("record").oninput();
assert.equal(get("submitRecord").disabled, true);
get("action").value = "pass";
get("record").oninput();
assert.equal(get("submitRecord").disabled, false);
assert.match(get("gatePreview").textContent, /state_triggered_same_side · stop_suggestion_present/);
get("cancelRecord").onclick();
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
const pendingChart = app.loadBars(source, to);
responses = [401];
await assert.rejects(app.api("probe"), /401/);
assert.equal(app.activePlan, undefined);
const lateBars = requests.at(-1);
lateBars.send({ ...bars, tf: new URL(lateBars.path, "https://test").searchParams.get("tf") });
await pendingChart;
testPlans = true;
assert.equal(get("credentials").hidden, false);
assert.equal(get("interval").value, "off");
assert.equal(get("detail").hidden, true);
assert.equal(get("json").textContent, "");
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
await probe([429], [], /429/);


for (const [minutes, label] of [[4610, "em 3d 4h"], [1440, "em 1d"], [105, "em 1h 45min"],
  [60, "em 1h"], [42, "em 42 min"], [0, "agora"], [-75, "há 1h 15min"]]) {
  snapshot.management.next_event_minutes = minutes;
  app.countdown();
  assert.equal(get("countdown").textContent, label);
}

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
  [20, 20, "Equilíbrio direcional", ""], [0, 0, "Equilíbrio direcional", ""], ["missing", 10, "", ""],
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
  assert.deepEqual(bar.at(-1).attrs, { class: "tick", x1: "120", x2: "120", y1: "1", y2: "21" });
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
app.sparkline(points);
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
assert.deepEqual({ ...firstEntry.line }, { price: 99, color: "#1662b5", lineWidth: 1,
  lineStyle: 0, axisLabelVisible: true, title: "Entrada registrada" });
charts.theme(true);
assert.ok(!priceLines.has(firstEntry));
assert.equal(entryLines().length, 1);
assert.equal(entryLines()[0].line.color, "#73b6ff");
assert.equal(get("levels").children.length, levelCount);
charts.setLevels(levels, 100, undefined);
assert.equal(entryLines().length, 0);
charts.setLevels(levels, 100, 98);
charts.setLevels(undefined);
assert.equal(entryLines().length, 0);
assert.equal(chartOptions.at(-1).layout.background.color, "#0e1420");
charts.theme(false);
assert.equal(chartOptions.at(-1).layout.background.color, "#ffffff");
charts.setBars({ source: "twelvedata", tf: "M15", bars: list }, undefined, points);
assert.equal(get("volumeLabel").textContent, "RVOL · 20 · indisponível no fallback");
charts.setBars({ source: "xm_mt5", tf: "M15", bars: list }, undefined, points);
assert.equal(get("volumeLabel").textContent, "RVOL · 20 · histórico insuficiente");
charts.setBars({ source: "xm_mt5", tf: "M15", bars: [{ ...list[0], rvol_20: 1.1 }] }, undefined, points);
assert.equal(get("volumeLabel").textContent, "RVOL · 20");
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
  assert.equal(get("plan").textContent, "Plano ativo · Venda · 3.644,29 – 3.659,09");
  assert.deepEqual(metrics().map(metricText), [
    ["Tamanho do CR", "! Muito largo", "US$ 14,80", "13,82× ATR14 (fallback) · stop longo · T2 distante"],
    ["Toques (5d)", "0 teto · 1 piso", "Teto e piso (últimos 5d)"],
    ["Linha de 50%", "✓ A favor", "3.651,69", "Fechamento abaixo"],
  ]);
  assert.equal(tips.firstChild.children.length, 1);
  assert.equal(summary.textContent, "! CR 13,82× ATR14 (fallback)");
  formatPrice = String;
  f.cr.cr_size_atr_m15 = null;
  f.last_close_vs_50 = { position: "at_50" };
  app.channelGuidance(data);
  assert.deepEqual(metricText(metrics()[0]), ["Tamanho do CR", "Sem ATR", "US$ 20", "ATR14 indisponível"]);
  assert.deepEqual(metricText(metrics()[2]), ["Linha de 50%", "—", "Fechamento em cima"]);
  data.price.spread_vs_cr_size_pct = 20;
  f.cr.cr_size_atr_m15 = 5;
  f.cr.touches_high = f.cr.touches_low = { count: 0 };
  f.last_close_vs_50.confirms_side = false;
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
    "Gap pulou a ZN", "Sessão comprimida", "Volume fraco no rompimento",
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
    "Gap pulou a zona neutra (ZN)", "Sessão com volatilidade comprimida", "Volume relativo baixo no rompimento",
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
  f.stop_suggestion.price = 86.01;
  data.data_quality.warnings.push("price_source_cloud_fallback_not_xm");
  app.renderManualPreview();
  assert.match(preview.children[1].firstChild.textContent, /ATR14 \(fallback\)/);
  assert.equal(preview.children[2].textContent, "Stop vigente no gráfico: 86.01 (spread congelado no gatilho).");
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
if (process.argv.includes("--indicators")) console.log(JSON.stringify({ list, points }));
