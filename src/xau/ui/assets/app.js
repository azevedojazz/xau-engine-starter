import { brt, indicators, price, resetZoom, setBars, setLevels, theme } from "./chart.js";

const $ = id => document.getElementById(id);
const samePrice = (a, b) => Number.isFinite(a) && Number.isFinite(b) && Math.round(a * 100) === Math.round(b * 100);
const known = value => value != null && value !== "missing";
const show = value => known(value) ? String(value) : "—";
function sideLabel(side) {
  return side === "buy" ? "Compra" : side === "sell" ? "Venda" : show(side);
}
function pct(value) {
  if (!Number.isFinite(value)) return "—";
  const safe = Math.round(value * 100) / 100 === 0 ? 0 : value;
  return safe.toLocaleString("pt-BR", { maximumFractionDigits: 2 }) + "%";
}
const rate = value => Number.isFinite(value) ? pct(value * 100) : "—";
const localInput = iso => known(iso) ? new Date(Date.parse(iso) - 10800000).toISOString().slice(0, 19) : "";
const field = (form, name) => $(form).elements.namedItem(name);

function node(tag, text, tone = "") {
  const el = document.createElement(tag);
  el.textContent = text;
  el.className = tone;
  return el;
}

function row(...values) {
  const tr = document.createElement("tr");
  for (const value of values) {
    const cell = document.createElement("td");
    cell.append(value instanceof Node ? value : show(value));
    tr.append(cell);
  }
  return tr;
}

function fact(label, value, tone = "") {
  const group = document.createElement("div");
  group.append(node("dt", label), node("dd", show(value), tone));
  return group;
}

function toggle(button, target, open) {
  $(button).setAttribute("aria-expanded", String(open));
  $(target).hidden = !open;
}

function disclosure(button, collapsed, expanded, showContent) {
  function update(open) {
    button.setAttribute("aria-expanded", String(open));
    button.textContent = open ? expanded : collapsed;
    showContent(open);
  }
  update(false);
  button.addEventListener("click", () => update(button.getAttribute("aria-expanded") !== "true"));
}

disclosure($("quoteToggle"), "Detalhes da cotação ▾", "Ocultar cotação ▴", open => {
  $("costs").hidden = !open;
});
disclosure($("contextDetailsToggle"), "Detalhes ▾", "Ocultar ▴", open => {
  $("decisionContext").classList.toggle("details-open", open);
});
for (const id of ["volume", "atr", "adx", "body"]) {
  const info = $(id + "Info");
  const icon = svg("svg", "info-icon", { viewBox: "0 0 20 20", "aria-hidden": "true" });
  icon.append(svg("circle", "", { cx: 10, cy: 10, r: 8 }),
    svg("path", "", { d: "M10 9v5 M10 6v.2" }));
  info.append(icon);
  info.onclick = () => toggle(id + "Info", id + "Help", info.getAttribute("aria-expanded") !== "true");
}

// Mantém a navegação por âncoras, inclusive ao abrir o Diário por um link direto.
const sections = ["operacao", "indicadores", "diario"];
function openJournal() {
  $("verdicts").open = true;
}
$("journalLink").onclick = openJournal;
function followHash() {
  if (location.hash === "#diario") openJournal();
}
followHash();
window.addEventListener("hashchange", followHash);

let currentSection = "operacao";
function highlightSection() {
  const edge = document.querySelector("header").getBoundingClientRect().bottom + 28;
  const atEnd = window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 2;
  const active = atEnd && $("indicadores").getBoundingClientRect().top < edge - 40 ? "diario"
    : sections.findLast(id => $(id).getBoundingClientRect().top <= edge) ?? "operacao";
  if (active === currentSection) return;
  document.querySelector(`nav a[href="#${currentSection}"]`).removeAttribute("aria-current");
  document.querySelector(`nav a[href="#${active}"]`).setAttribute("aria-current", "location");
  currentSection = active;
}
window.addEventListener("scroll", highlightSection, { passive: true });
window.addEventListener("resize", highlightSection);
window.addEventListener("pageshow", highlightSection);
if ("ResizeObserver" in window) new ResizeObserver(highlightSection).observe(document.body);

const storageKey = "xau.key";
let key = sessionStorage.getItem(storageKey) || localStorage.getItem(storageKey);
let tf = "M15";
let manual;
let dossier;
let verdicts = [];
let timer;
let barRetries = 0;
let retryAt = 0;

const retryDelays = [4000, 8000];
let waiting = 0;
let previousUpdate;

async function waitForRetry(delay) {
  const updated = $("updated");
  const waking = "Acordando servidor…";
  if (waiting === 0) previousUpdate = updated.textContent;
  waiting++;
  $("statusBanner").textContent = updated.textContent = waking;
  try {
    await new Promise(resolve => setTimeout(resolve, delay));
  } finally {
    waiting--;
    if (!waiting) $("statusBanner").textContent = "";
    if (waiting === 0 && updated.textContent === waking) updated.textContent = previousUpdate;
  }
}

async function api(path, options) {
  const { method = "GET", body } = typeof options === "string" ? { method: options }
    : options && !("method" in options || "body" in options) ? { method: "PATCH", body: options } : options ?? {};
  if (!key) throw new Error("Informe uma chave de acesso.");
  const generation = sessionGeneration;
  const headers = { "X-API-Key": key };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  let response;
  for (let attempt = 0; ; attempt++) {
    if (Date.now() < retryAt) throw new Error("429 · Aguarde o limite de requisições liberar.");
    const canRetry = method === "GET" && attempt < retryDelays.length;
    try {
      response = await fetch("/v1/" + path, {
        headers, mode: "same-origin", redirect: "error", cache: "no-store",
        method, body: JSON.stringify(body),
        signal: AbortSignal.timeout(20000),
      });
      if (generation !== sessionGeneration) throw Object.assign(new Error("Sessão encerrada."), { status: 401 });
      if (!canRetry || ![502, 503, 504].includes(response.status)) break;
    } catch (error) {
      if (generation !== sessionGeneration || !key) throw Object.assign(new Error("Sessão encerrada."), { status: 401 });
      if (!canRetry || !(error instanceof TypeError || error.name === "TimeoutError")) throw error;
    }
    await waitForRetry(retryDelays[attempt]);
    if (generation !== sessionGeneration || !key) throw Object.assign(new Error("Sessão encerrada."), { status: 401 });
  }
  if (response.ok) return path.endsWith(".md") ? response.text() : response.json();
  const status = response.status;
  if (status === 401 || (status === 403 && path === "health")) {
    toggle("access", "credentials", true);
    clearTimeout(timer);
    $("interval").value = "off";
    clearSession();
  }
  if (status === 429) {
    const retry = response.headers.get("Retry-After")?.trim() ?? "";
    const delay = /^\d+$/.test(retry) ? Number(retry)
      : /[a-z]/i.test(retry) ? Math.ceil((Date.parse(retry) - Date.now()) / 1000) : NaN;
    const seconds = Number.isFinite(delay * 1000) ? Math.max(1, delay) : 60;
    retryAt = Date.now() + seconds * 1000;
    throw new Error(`429 · Muitas consultas. Aguarde ${seconds} s.`);
  }
  if (status === 401) {
    throw Object.assign(new Error("401 · Chave inválida ou expirada. Informe outra chave."), { status });
  }
  if (status === 403 && (path.startsWith("verdicts") || method !== "GET")) {
    verdictAccessDenied = true;
    if (recording) finishRecord(false);
    else controls();
    checks();
    $("filter").disabled = true;
  }
  if (status === 409) {
    const payload = await response.json().catch(() => ({}));
    const code = payload?.error?.code;
    throw Object.assign(new Error("409 · Conflito. Confira o registro existente antes de continuar."), { status, code });
  }
  if (status === 403) throw Object.assign(new Error(method !== "GET" || path.startsWith("verdicts")
    ? "403 · Use uma chave verdicts para acessar os vereditos."
    : "403 · A leitura requer uma chave read ou verdicts."), { status });
  if (status === 422) {
    const body = await response.json();
    throw new Error("422 · Revise os campos. " + body.error.message);
  }
  throw new Error(`${status} · Não foi possível consultar ${path.split("?")[0]}.`);
}

function clearSession() {
  // Descarta também respostas de consultas iniciadas com a chave anterior.
  requests.clear();
  sessionGeneration++;
  key = "";
  $("filter").disabled = true;
  verdictSeq = openSnapshotSeq = verdictMutationSeq = 0;
  retriedStaleRows.clear();
  retriedStaleDetails.clear();
  retriedStaleOpenSync.clear();
  pendingUnexecute.clear();
  openTruncated = false;
  selectedOpenId = undefined;
  verdictCache.clear();
  supersededVerdicts.clear();
  closedVerdictIds.clear();
  observedCrossings.clear();
  frozenAtMs = undefined;
  verdicts = [];
  recent = [];
  openVerdicts = [];
  openLoaded = false;
  $("orphanOpen").hidden = true;
  openLookupFailed = false;
  reloading = false;
  barRetries = 0;
  activePlan = undefined;
  connected = false;
  pendingPlan = manual = undefined;
  if (recording) finishRecord(false);
  closeDetail();
  $("manual").reset();
  toggle("edit", "manual", false);
  for (const id of ["rows", "manualPreview", "news", "events"]) $(id).replaceChildren();
  for (const id of ["history", "selected", "summary", "json", "snapshot", "planWarning",
    "recordStatus", "resultStatus", "planStatus", "gatePreview"]) $(id).textContent = "";
  for (const name of patchFields) {
    const input = field("result", name);
    input.value = input.dataset.initial = "";
  }
  health();
  weekly();
  renderDossier({ emptyMessage: "Sessão encerrada — informe uma chave válida." });
}

function message(error) {
  if (error instanceof TypeError || error.name === "TimeoutError") return "Falha de conexão com a API. Tente atualizar.";
  return error.message;
}

// Trocas rápidas de filtro, período ou canal não podem restaurar uma resposta anterior.
const requests = new Map();
async function load(name, fetchData, render, fail) {
  const request = Symbol();
  requests.set(name, request);
  try {
    const data = await fetchData();
    if (requests.get(name) === request) await render(data);
  } catch (error) {
    if (requests.get(name) === request) fail(message(error));
  }
}

let healthData;
let activePlan;
let chartLoaded = false;
let fallback = false;
let recent = [];
let openVerdicts = [];
let sessionGeneration = 0;
let verdictSeq = 0, openSnapshotSeq = 0, verdictMutationSeq = 0;
const retriedStaleRows = new Set();
const retriedStaleDetails = new Set();
const retriedStaleOpenSync = new Set();
let openTruncated = false, selectedOpenId;
const realResultFields = ["fill_price", "close_price", "closed_at", "manual_result_r"];
const hasRealResult = v => realResultFields.some(name => known(v?.[name]));
const verdictCache = new Map();
const pendingUnexecute = new Map();
const supersededVerdicts = new Map();
const closedVerdictIds = new Set();
const observedCrossings = new Map();
let openLoaded = false;
let openLookupFailed = false;
let verdictAccessDenied = false;
let verdictLookupFailed = false;
let sourceLabel = "Fonte —";
let sourceAgeS;
let sourceStart;
let chartPending = 0;

function ageText(seconds) {
  const s = Math.max(0, Math.floor(seconds));
  if (s < 60) return `há ${s}s`;
  if (s < 3600) return `há ${Math.floor(s / 60)}min`;
  if (s < 86400) return `há ${Math.floor(s / 3600)}h`;
  return `há ${Math.floor(s / 86400)}d`;
}

function renderSourceAge() {
  if (!Number.isFinite(sourceAgeS)) {
    $("source").textContent = sourceLabel;
    return;
  }
  const elapsed = Math.max(0, Math.floor((Date.now() - sourceStart) / 1000));
  $("source").textContent = `${sourceLabel} · ${ageText(sourceAgeS + elapsed)}`;
}

function setChartBusy(delta) {
  chartPending = Math.max(0, chartPending + delta);
  $("chartSync").hidden = chartPending === 0;
}

function health(data) {
  healthData = data;
  const source = data?.price_source;
  fallback = data?.price_source_is_fallback === true || ["oanda_practice", "twelvedata"].includes(source);
  const xm = data?.price_source_is_fallback === false && ["xm_mt5", "mt5_push"].includes(source);
  const status = s => !known(s?.last_ok_utc) ? "missing" : s.stale ? "stale" : "ok";
  const priceStatus = data?.sources?.["price." + (xm ? "xm_mt5" : source)];
  const state = status(priceStatus);
  const xmLabels = { ok: "XM Live", stale: "XM Desatualizado", missing: "XM Sem dados" };
  const label = fallback ? "Nuvem Fallback" : xm ? xmLabels[state] : show(source);
  sourceLabel = label;
  sourceAgeS = Number.isFinite(priceStatus?.age_s) ? priceStatus.age_s : undefined;
  sourceStart = Date.now();
  renderSourceAge();
  $("source").title = show(source);
  $("source").dataset.tone = fallback ? "amber" : xm ? { ok: "green", stale: "amber", missing: "neutral" }[state] : "neutral";
  if (data?.can_read_verdicts === false) {
    verdictAccessDenied = true;
    recent = [];
    verdicts = [];
    $("filter").disabled = true;
    $("rows").replaceChildren();
    $("history").textContent = "Acesso restrito (chave read)";
    $("verdictError").textContent = "Use uma chave verdicts para acessar os vereditos.";
  }
  controls();
  $("health").replaceChildren(...Object.entries(data?.sources ?? {}).map(([name, s]) => {
    const state = status(s);
    return row(name, s.age_s, brt(s.last_ok_utc),
      node("span", state, { ok: "positive", stale: "gold", missing: "muted" }[state]));
  }));
  $("updated").textContent = data ? "API · " + brt(data.time_utc) + " BRT" : "Sem conexão";
  $("market").textContent = !data ? "Sem dados" : data.market_open ? "Mercado aberto" : "Mercado fechado";
  $("broker").textContent = label;
  $("push").textContent = show(source) + " · " + state;
  $("engine").textContent = data ? data.status + " · v" + data.version : "Sem conexão";
}

const sessions = { asia: "Ásia", london: "Londres", ny_overlap: "NY Overlap", ny_late: "NY Late", market_closed: "Fechado" };
const volumes = { low: "Fraco", normal: "Normal", high: "Forte" };
const volatility = { compressed: "Comprimida", normal: "Normal", expanding: "Expandindo" };
const reasons = {
  returned_inside_zn: "Retorno à ZN", volume_climax_against: "Pico de volume contra",
  volatility_expanding_against: "Expansão contra", upcoming_high_impact_event: "Evento próximo",
  volume_drying_up: "Volume fraco", volatility_losing_strength: "Perda de força",
  new_headlines_since_entry: "Novas manchetes", t1_progress_70_pct: "T1 ≥ 70%",
  no_exit_or_protection_signal: "Sem sinal de saída",
};

function managementView(m) {
  const alerts = Array.isArray(m?.alerts) ? m.alerts : (m?.reasons ?? [])
    .filter(code => code !== "no_exit_or_protection_signal")
    .map(code => {
      let severity = "caution";
      if (code === "volatility_expanding_against") severity = "high";
      else if (code === "upcoming_high_impact_event" && Number.isFinite(m?.next_event_minutes)
        && m.next_event_minutes <= 15) severity = "high";
      else if (code === "volume_climax_against") severity = "info";
      return { code, severity };
    });
  const high = alerts.find(a => a.severity === "high");
  const caution = alerts.find(a => a.severity === "caution");
  const tone = high ? "red" : caution ? "amber" : "green";
  const title = high ? "Alerta de gestão" : caution ? "Atenção"
    : alerts.length ? "Acompanhar · " + (reasons[alerts[0].code] ?? alerts[0].code) : "Gatilho ativo · Acompanhar";
  const code = (high ?? caution ?? alerts[0])?.code;
  return { alerts, tone, title, reason: reasons[code] ?? code };
}

const nyClock = new Intl.DateTimeFormat("pt-BR", {
  timeZone: "America/New_York", hour: "2-digit", minute: "2-digit",
});

const criteria = ["opMacro", "opSession", "opTrigger", "opTarget", "opJournal"];

function step(id, text, tone = "muted") {
  const status = $(id);
  if (status.textContent !== text) status.textContent = text;
  status.className = tone;
}

function renderProgress(data, openVerdict) {
  const tones = criteria.map(id => $(id).className);
  const met = ["opMacro", "opSession", "opTrigger", "opJournal"].filter(id => $(id).className === "positive").length;
  const cost = $("opTarget").textContent;
  const suffix = cost === "Sem cotação" ? " · sem cotação" : /^[✓!] T2 /.test(cost) ? " · " + cost.slice(2) : "";
  $("opStages").replaceChildren(...tones.map(tone => node("span", "", tone)));
  const closed = (data ? marketPauseState(data) : clockPauseState()).kind === "closed";
  $("opSummary").textContent = !data
    ? (knownOpen()
      ? (closed ? "Posição aberta · Fechado" : "Posição aberta · Sem dossiê") : "Sem dossiê")
    : openVerdict ? "Em operação · " + (closed ? "Fechado" : openVerdict.verdict_id)
    : closed ? "Mercado fechado" : met + " de 4 critérios" + suffix;
}

let frozenAtMs;

function currentClockMs() {
  return recording && Number.isFinite(frozenAtMs) ? frozenAtMs : Date.now();
}

const nyCalendar = new Intl.DateTimeFormat("en-US", {
  timeZone: "America/New_York", weekday: "short", year: "numeric", month: "numeric", day: "numeric",
  hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});

function nyWall(ms) {
  const parts = Object.fromEntries(nyCalendar.formatToParts(ms).map(p => [p.type, p.value]));
  return { year: +parts.year, month: +parts.month, day: +parts.day, weekday: parts.weekday,
    hour: parts.hour % 24, minute: +parts.minute };
}

function isNyWeekendClosed(ms) {
  const { weekday, hour } = nyWall(ms);
  return weekday === "Sat" || (weekday === "Fri" && hour >= 17) || (weekday === "Sun" && hour < 18);
}

function isNyMarketOpen(ms) {
  const { weekday, hour } = nyWall(ms);
  return !isNyWeekendClosed(ms) && !(hour === 17 && ["Mon", "Tue", "Wed", "Thu"].includes(weekday));
}

function nyWallToUtcMs(year, month, day, hour, minute) {
  const desired = Date.UTC(year, month - 1, day, hour, minute);
  let ms = desired;
  for (let i = 0; i < 2; i++) {
    const wall = nyWall(ms);
    ms += desired - Date.UTC(wall.year, wall.month - 1, wall.day, wall.hour, wall.minute);
  }
  return ms;
}

function latestReopenMs(ms) {
  const { year, month, day } = nyWall(ms);
  for (let i = 0; i < 7; i++) {
    const candidate = nyWallToUtcMs(year, month, day - i, 18, 0);
    if (candidate <= ms && !isNyWeekendClosed(candidate)) return candidate;
  }
  return NaN;
}

function marketPauseState(data) {
  const unknown = { kind: "unknown", remaining: NaN, remainingMs: NaN };
  if (!data) return unknown;
  const session = data.session;
  const nowMs = currentClockMs();
  const asofMs = Date.parse(data.asof_utc);
  const nextPauseMs = Date.parse(session?.next_daily_pause_utc);
  const rawPauseMin = session?.ny_daily_pause_in_minutes;
  const absolute = Number.isFinite(nextPauseMs);
  const closed = { kind: "closed", remaining: 0, remainingMs: 0, refMs: absolute ? nowMs : asofMs };
  const stale = staleReopenState(nowMs, data);
  if (stale) return stale;
  if (absolute) {
    if (isNyWeekendClosed(nowMs)) return closed;
    if (!isNyMarketOpen(nowMs)) return { kind: "in_pause", remaining: 0, remainingMs: 0 };
  }
  if (session?.liquidity_session === "market_closed") return closed;
  if (!absolute && rawPauseMin === 0) {
    if (Number.isFinite(asofMs) && isNyWeekendClosed(asofMs)) return closed;
    return { kind: "in_pause", remaining: 0, remainingMs: 0 };
  }
  const elapsed = Number.isFinite(eventStart) ? Math.floor((nowMs - eventStart) / 60000) : 0;
  const remainingMs = Number.isFinite(nextPauseMs) ? nextPauseMs - nowMs : NaN;
  const remaining = Number.isFinite(remainingMs) ? Math.ceil(remainingMs / 60000)
    : Number.isFinite(rawPauseMin) ? rawPauseMin - elapsed : NaN;
  if (!Number.isFinite(remaining)) return unknown;
  if (remaining <= 0) return { kind: "in_pause", remaining: 0, remainingMs: 0 };
  const kind = remainingMs < 60000 ? "imminent" : remaining <= 15 ? "closing_soon"
    : remaining <= 60 ? "prep_close" : "open";
  return { kind, remaining, remainingMs };
}

function staleReopenState(nowMs, data) {
  if (!isNyMarketOpen(nowMs)) return;
  const reopen = latestReopenMs(nowMs);
  if (![data?.asof_utc, healthData?.time_utc].some(time => Date.parse(time) < reopen)) return;
  const wall = wallClockPause(nowMs);
  return { ...wall, kind: wall.kind === "open" ? "reopen_stale" : wall.kind, staleReopen: true };
}

function clockPauseState() {
  const nowMs = currentClockMs();
  const stale = staleReopenState(nowMs);
  if (stale) return stale;
  if (healthData?.market_open === false && isNyMarketOpen(nowMs))
    return { kind: "closed", remaining: 0, remainingMs: 0, refMs: nowMs };
  return wallClockPause(nowMs);
}

function wallClockPause(nowMs) {
  if (isNyWeekendClosed(nowMs))
    return { kind: "closed", remaining: 0, remainingMs: 0, refMs: nowMs };
  if (!isNyMarketOpen(nowMs)) return { kind: "in_pause", remaining: 0, remainingMs: 0 };
  const wall = nyWall(nowMs);
  let dayOffset = wall.hour >= 17 ? 1 : 0;
  let nextPauseMs = nyWallToUtcMs(wall.year, wall.month, wall.day + dayOffset, 17, 0);
  while (nextPauseMs <= nowMs || ["Sat", "Sun"].includes(nyWall(nextPauseMs).weekday)) {
    dayOffset++;
    nextPauseMs = nyWallToUtcMs(wall.year, wall.month, wall.day + dayOffset, 17, 0);
  }
  const remainingMs = nextPauseMs - nowMs;
  const remaining = Math.ceil(remainingMs / 60000);
  const kind = remainingMs < 60000 ? "imminent" : remaining <= 15 ? "closing_soon"
    : remaining <= 60 ? "prep_close" : "open";
  return { kind, remaining, remainingMs };
}

function sessionStep(data, openVerdict) {
  const hasAnyOpen = Boolean(openVerdict || knownOpen());
  const { kind } = data ? marketPauseState(data) : (hasAnyOpen ? clockPauseState() : { kind: "unknown" });
  if (hasAnyOpen && kind === "closed") step("opSession", "! Fechado", "negative");
  else if (kind === "reopen_stale") step("opSession", "! Atualizar", "gold");
  else if (hasAnyOpen && kind === "in_pause") step("opSession", "! Em pausa", "negative");
  else if (hasAnyOpen && ["closing_soon", "imminent"].includes(kind)) step("opSession", "! Encerrar < 17h", "negative");
  else if (data?.session?.liquidity_session === "ny_late" || !["open", "unknown"].includes(kind))
    step("opSession", "! Atenção", "gold");
  else if (kind === "open") step("opSession", "✓ OK", "positive");
  else step("opSession", "—");
}

function operationalPipeline(data, [daily, h4], lateLimit, hasQuote, openVerdict) {
  const f = data?.fimathe, e = data?.execution;
  const warming = data?.trend?.d1?.bars_available < 300 || data?.trend?.h4?.bars_available < 300;
  if (!known(f?.side_resolved)) step("opMacro", "Sem lado resolvido");
  else if ([daily, h4].includes("Sem histórico")) step("opMacro", "Sem histórico");
  else if (daily !== "Alinhado" || h4 === "Contra") step("opMacro", "! Atenção", "gold");
  else if (warming) step("opMacro", "Alinhado (aquec.)");
  else step("opMacro", "✓ OK", "positive");
  $("macroHint").textContent = warming ? "EMA200 · requer 300 barras" : "D1 a favor · H4 não contra";

  sessionStep(data, openVerdict);

  const invalid = f?.state === "invalidated" || f?.state_detail?.invalidated === true;
  const active = !invalid && f?.trigger?.occurred === true;
  const consumed = f?.consumed?.trigger_close_consumed_pct;
  if (invalid) step("opTrigger", "✕ Invalidado", "negative");
  else if (openVerdict) step("opTrigger", "Posição aberta", "muted");
  else if (!active) step("opTrigger", "Aguardando");
  else if (!Number.isFinite(consumed)) step("opTrigger", "—");
  else if (consumed > lateLimit) step("opTrigger", "! Atrasado", "gold");
  else if (f.consumed.late_flag === true) step("opTrigger", "! Atrasado (extremo)", "gold");
  else step("opTrigger", "✓ OK", "positive");

  const pos = openVerdict ? positionMetrics(data, openVerdict) : undefined;
  if (pos) renderPositionCosts(data, pos);
  else if (!hasQuote) step("opTarget", "Sem cotação");
  else if (!Number.isFinite(e?.estimated_r_t2)) step("opTarget", "T2 indisponível");
  else if (e.estimated_r_t2 < 1) step("opTarget", "! T2 < 1R", "gold");
  else step("opTarget", "✓ T2 ≥ 1R", "positive");

  const mv = managementView(data?.management);
  const { others, pastStop, pastId } = stopContext(data, openVerdict);
  let hint = "";
  if (!data) step("opJournal", "—");
  else if (invalid) {
    step("opJournal", "✕ Invalidado", "negative");
    hint = openVerdict ? "Conferir posição aberta e registrar resultado no Diário" : "Registrar pass no Diário";
  } else if (pos?.stopBreached) {
    step("opJournal", "! Stop ultrapassado", "negative");
    hint = "Conferir posição e registrar fechamento no Diário" + estimateNote(pos);
  } else if (others.breached.length) {
    step("opJournal", "! Stop em outra posição", "negative");
    hint = "Conferir " + others.breached[0].v.verdict_id + " · Stops ultrapassados: " + others.breached.length;
  } else if (mv.tone === "red") {
    step("opJournal", "! Alerta alto", "negative");
    hint = "Revisar posição";
  } else if (pos?.targetReached) {
    step("opJournal", "! Alvo atingido", "gold");
    hint = "Alvo " + pos.targetTag + " atingido · conferir saída no Diário" + estimateNote(pos) +
      (mv.tone === "amber" && mv.reason ? " (" + mv.reason + ")" : "");
  } else if (pastStop) {
    step("opJournal", "! Stop observado", "gold");
    hint = pastStopText(pastId, pastStop) +
      (data.management?.reasons?.includes("plan_not_active") ? " (plano inativo)" : "");
  } else if (data.management?.reasons?.includes("plan_not_active")) {
    step("opJournal", "! Plano inativo", "gold");
    hint = "Plano encerrado ou substituído — conferir antes de registrar";
  } else if (mv.tone === "amber") {
    step("opJournal", "! Atenção", "gold");
    hint = mv.reason ?? "";
  } else if (others.unmonitored.length) {
    step("opJournal", "! Stop não monitorado", "gold");
    hint = "Conferir stop de " + others.unmonitored[0].verdict_id;
  } else {
    if (mv.tone === "green" && mv.alerts.length) step("opJournal", "Acompanhar · info", "positive");
    else if (active) step("opJournal", "✓ Gestão limpa", "positive");
    else step("opJournal", "Aguardando");
    hint = mv.alerts.length ? mv.reason ?? "" : !active ? "Sem gatilho · aguardar ou pass" : "";
  }
  $("managementHint").textContent = hint;
  renderProgress(data, openVerdict);
}

function registeredEntry(v) {
  if (!v) return undefined;
  if (Number.isFinite(v.fill_price)) return v.fill_price;
  return Number.isFinite(v.entry) ? v.entry : undefined;
}

function knownOpen() {
  return !verdictAccessDenied && openVerdicts.length > 0;
}

function findOpenVerdict() {
  if (verdictAccessDenied || manual || !dossier || !activePlan) return undefined;
  if (known(activePlan.status) && activePlan.status !== "active") return undefined;
  if (dossier.management?.reasons?.includes("plan_not_active")) return undefined;
  const planId = dossier.fimathe?.marking?.plan_id;
  if (!known(planId) || planId !== activePlan.plan_id) return undefined;
  return openForPlan(planId);
}

function openForPlan(planId) {
  const positions = positionsForPlan(planId).filter(v => sourceCompatible(dossier, v));
  return positions.find(v => v.verdict_id === selectedOpenId) ?? positions[0];
}

function supersededList(v) {
  return [...new Set([...(supersededVerdicts.get(v.verdict_id) ?? []), ...(v.superseded_by ?? [])])];
}

function superseded(v) {
  return supersededList(v).length > 0;
}

function isOpenExecution(v) {
  return !closedVerdictIds.has(v.verdict_id) && v.action === "enter" && v.executed === true && !superseded(v) &&
    !known(v.closed_at) && !known(v.close_price) && !known(v.manual_result_r);
}

function positionsForPlan(planId) {
  if (verdictAccessDenied || !known(planId)) return [];
  return (openLoaded ? openVerdicts : recent).filter(v =>
    known(v.plan_id) && v.plan_id === planId && isOpenExecution(v));
}

function isIrreversiblyClosed(v) {
  return Boolean(v?.superseded_by?.length || known(v?.closed_at) || known(v?.close_price) || known(v?.manual_result_r));
}

function recordSuperseded(oldId, newId) {
  if (!known(oldId) || !known(newId)) return;
  const list = supersededVerdicts.get(oldId) ?? [];
  if (!list.includes(newId)) supersededVerdicts.set(oldId, [...list, newId]);
  closedVerdictIds.add(oldId);
  pendingUnexecute.delete(oldId);
  observedCrossings.delete(oldId);
  openVerdicts = openVerdicts.filter(v => v.verdict_id !== oldId);
  const prev = verdictCache.get(oldId);
  if (prev) {
    const data = { ...prev.data, superseded_by: supersededList(prev.data) };
    verdictCache.set(oldId, { data, seq: prev.seq });
  }
  if (selected?.verdict_id === oldId) syncSelectedDetail();
}

function mergeMonotonic(v) {
  const id = v.verdict_id;
  if (v.superseded_by?.length) {
    const existing = supersededVerdicts.get(id) ?? [];
    supersededVerdicts.set(id, [...new Set([...existing, ...v.superseded_by])]);
  }
  const merged = { ...v, superseded_by: supersededList(v) };
  if (hasRealResult(merged)) merged.executed = true;
  if (merged.executed === false && !hasRealResult(merged)) observedCrossings.delete(id);
  if (hasRealResult(merged) || isIrreversiblyClosed(merged)) pendingUnexecute.delete(id);
  if (isIrreversiblyClosed(merged)) {
    closedVerdictIds.add(id);
    observedCrossings.delete(id);
  }
  return merged;
}

function canonicalVerdict(v) {
  if (!v) return v;
  const data = verdictCache.get(v.verdict_id)?.data ?? v;
  const canon = { ...data, superseded_by: supersededList(data) };
  if (hasRealResult(canon)) canon.executed = true;
  return canon;
}

function acceptVerdict(v, seq, { force = false, fromOpenQuery = false } = {}) {
  const id = v.verdict_id;
  if (known(v.supersedes)) recordSuperseded(v.supersedes, id);
  if (force || fromOpenQuery) pendingUnexecute.delete(id);
  const prev = verdictCache.get(id);
  if (prev && !force) {
    const older = seq < prev.seq;
    const merged = { ...(older ? prev.data : v) };
    const other = older ? v : prev.data;
    let regressed = false, executedConflict = false;
    for (const field of realResultFields) {
      if (!known(merged[field]) && known(other[field])) {
        merged[field] = other[field];
        if (!older) regressed = true;
      }
    }
    merged.superseded_by = [...(prev.data.superseded_by ?? []), ...(v.superseded_by ?? [])];
    if (hasRealResult(merged)) {
      if (!older && v.executed === false) regressed = true;
      merged.executed = true;
    } else if (prev.data.executed === true && v.executed === false) {
      const inOpen = openVerdicts.some(o => o.verdict_id === id);
      const keepExecuted = !fromOpenQuery && (older || !openLoaded || openTruncated || inOpen);
      if (keepExecuted) {
        executedConflict = true;
        merged.executed = true;
        if (!older) pendingUnexecute.set(id, Math.max(pendingUnexecute.get(id) ?? 0, seq));
      } else {
        pendingUnexecute.delete(id);
      }
    }
    const data = mergeMonotonic(merged);
    verdictCache.set(id, { data, seq: Math.max(prev.seq, seq) });
    return { data, regressed, executedConflict };
  }
  const data = mergeMonotonic(v);
  verdictCache.set(id, { data, seq });
  return { data, regressed: false, executedConflict: false };
}

function reconcileVerdicts(list, { fromOpenQuery = false, seq = verdictSeq, authoritativeSingle = false } = {}) {
  const page = fromOpenQuery ? list.slice(0, 100) : list;
  const byId = new Map(openVerdicts.map(v => [v.verdict_id, v]));
  let staleConflict = false, needsOpenRefresh = false;
  const stale = fromOpenQuery && (seq < openSnapshotSeq || seq < verdictMutationSeq);
  if (fromOpenQuery) byId.clear();
  const canonical = page.map(v => {
    const id = v.verdict_id, prev = verdictCache.get(id);
    const { data: canon, regressed, executedConflict } = acceptVerdict(v, seq, {
      force: authoritativeSingle, fromOpenQuery,
    });
    if (fromOpenQuery || authoritativeSingle) {
      if (isOpenExecution(canon)) byId.set(id, canon);
      else byId.delete(id);
      if (fromOpenQuery && (regressed || (prev && prev.seq > seq))) needsOpenRefresh = true;
    } else {
      if (isIrreversiblyClosed(canon) || superseded(canon)) byId.delete(id);
      else if (isOpenExecution(canon)) {
        if (!openLoaded || byId.has(id)) byId.set(id, canon);
        else if (seq > openSnapshotSeq && seq > verdictMutationSeq) needsOpenRefresh = true;
      }
      if (regressed || (v.executed === false && !isIrreversiblyClosed(canon) &&
          (byId.has(id) || executedConflict))) {
        needsOpenRefresh = true;
      }
    }
    return canon;
  });
  if (stale) {
    syncSelectedDetail();
    return { stale: true, staleConflict: false };
  }
  if (fromOpenQuery) {
    openSnapshotSeq = seq;
    openLoaded = true;
    openTruncated = list.length > 100;
    staleConflict = page.some(v => closedVerdictIds.has(v.verdict_id));
    openLookupFailed = staleConflict;
    for (const { verdict_id: id } of openVerdicts) {
      const entry = verdictCache.get(id);
      if (entry && entry.seq > seq && isOpenExecution(entry.data)) {
        byId.set(id, entry.data);
        needsOpenRefresh = true;
      }
    }
    if (!openTruncated) {
      for (const [id, unexecSeq] of [...pendingUnexecute.entries()]) {
        if (seq < unexecSeq || byId.has(id)) continue;
        pendingUnexecute.delete(id);
        const entry = verdictCache.get(id);
        if (entry && !hasRealResult(entry.data) && !isIrreversiblyClosed(entry.data)) {
          verdictCache.set(id, {
            data: mergeMonotonic({ ...entry.data, executed: false }),
            seq: Math.max(entry.seq, seq),
          });
        }
      }
    }
  }
  openVerdicts = [...byId.values()].filter(v => isOpenExecution(v)).sort((a, b) =>
    Date.parse(b.created_at) - Date.parse(a.created_at) || b.verdict_id.localeCompare(a.verdict_id));
  syncSelectedDetail();
  return { stale: false, staleConflict, needsOpenRefresh, canonical };
}

function reconcilePartial(list, seq, allowOpenRefresh = true) {
  const { canonical, needsOpenRefresh } = reconcileVerdicts(list, { seq });
  if (allowOpenRefresh && needsOpenRefresh) loadOpenVerdicts(false);
  return canonical;
}

function savedVerdict(saved, oldId) {
  verdictMutationSeq = ++verdictSeq;
  retriedStaleRows.clear();
  retriedStaleDetails.clear();
  retriedStaleOpenSync.clear();
  for (const name of ["openVerdicts", "verdicts", "recent"]) requests.delete(name);
  if (oldId) recordSuperseded(oldId, saved.verdict_id);
  if (selectedOpenId === oldId) selectedOpenId = saved.verdict_id;
  reconcileVerdicts([saved], { authoritativeSingle: true });
  recent = recent.map(v => v.verdict_id === saved.verdict_id ? saved : v);
  if (!openLoaded && isOpenExecution(saved) && !recent.some(v => v.verdict_id === saved.verdict_id))
    recent.unshift(saved);
  syncSelectedDetail();
  checks();
}

function triggerCloseIso(f) {
  const close = new Date(Date.parse(f?.trigger?.bar_open_utc) + 15 * 60000);
  return Number.isFinite(close.getTime()) ? close.toISOString() : undefined;
}

function journalNote(linked, openVerdict) {
  if (!dossier) return "";
  if (verdictAccessDenied) return "Diário · acesso restrito";
  if (openVerdict) return "Em operação · " + openVerdict.verdict_id;
  if (verdictLookupFailed) return "Diário indisponível";
  if (!linked && activePlan) {
    const since = Date.parse(triggerCloseIso(dossier.fimathe) || activePlan.created_at);
    const prev = recent.find(v => v.plan_id === activePlan.plan_id && !superseded(v) && Date.parse(v.created_at) >= since);
    if (prev) return "Decisão anterior · " + prev.action + " (" + prev.verdict_id + ")";
  }
  return linked ? "Veredito registrado" : "Sem registro no Diário";
}

function renderDelay(c, limit, openVerdict) {
  const values = [c?.trigger_close_consumed_pct, c?.expansion1_consumed_pct, c?.current_expansion1_consumed_pct];
  const meter = $("delayMeter");
  meter.replaceChildren();
  $("delayHint").textContent = (openVerdict ? "Apenas novas entradas" : "Expansão 1") + " · limite ≤ " + pct(limit);
  if (!values.some(Number.isFinite)) {
    $("delay").textContent = dossier?.fimathe?.trigger_level?.rule === "cr_edge"
      ? "Aparece quando uma vela M15 fechar além do CR."
      : "Aparece quando uma vela M15 fechar além da ZN.";
    return;
  }
  const list = node("dl", "");
  const labels = [
    ["Fechamento", "Fechamento do gatilho"],
    ["Máximo", "Inclui a vela do gatilho"],
    ["Último M15", "Último fechamento M15"],
  ];
  const scale = Math.max(100, limit, ...values.filter(Number.isFinite));
  values.forEach((value, i) => {
    const tone = !Number.isFinite(value) ? "muted" : value <= limit ? "positive" : "gold";
    const [label, title] = labels[i];
    const reading = fact(label, (tone === "gold" ? "! " : "") + pct(value), tone);
    reading.title = title;
    list.append(reading);
    const y = 4 + i * 14;
    meter.append(rect("track", 0, 200, 6, y));
    if (Number.isFinite(value)) meter.append(rect(tone, 0, 200 * clamp(value / scale), 6, y));
  });
  const x = 200 * clamp(limit / scale);
  meter.append(svg("line", "threshold", { x1: x, x2: x, y1: 0, y2: 42 }));
  $("delay").replaceChildren(list);
}

function macroAlignment(data, side) {
  return ["d1", "h4"].map(tf => {
    const t = data?.trend?.[tf], up = t?.ema50_gt_ema200;
    if (typeof up !== "boolean" || !(t.bars_available >= 200)) return "Sem histórico";
    if (!known(side) || (Number.isFinite(t.ema50) && t.ema50 === t.ema200)) return "Neutro";
    return (side === "buy") === up ? "Alinhado" : "Contra";
  });
}

function lotStopRisk(data) {
  const f = data?.fimathe, side = f?.side_resolved, p = data?.price;
  const stopPrice = f?.stop_suggestion?.price;
  const liveEntry = side === "buy" ? p?.ask : side === "sell" ? p?.bid : undefined;
  const hasLiveEntry = Number.isFinite(liveEntry);
  const refEntry = hasLiveEntry ? liveEntry : f?.reference_entry?.price;
  const dir = side === "buy" ? 1 : side === "sell" ? -1 : 0;
  const lotRisk = dir && Number.isFinite(refEntry) && Number.isFinite(stopPrice) ? dir * (refEntry - stopPrice) : NaN;
  return { lotRisk, hasLiveEntry };
}

function renderEntryCosts(data) {
  const p = data?.price, e = data?.execution;
  const { lotRisk, hasLiveEntry } = lotStopRisk(data);
  const lotRiskText = Number.isFinite(lotRisk) && lotRisk > 0 ? "US$ " + price(lotRisk) : "—";
  const lotRiskRow = fact(hasLiveEntry ? "Risco agora · 0,01" : "Risco ref. · 0,01", lotRiskText);
  lotRiskRow.title = hasLiveEntry
    ? "Ask/Bid atual até o stop sugerido pelo motor (0,01 lote = US$ 1 por US$ 1 na XM GOLD)"
    : "Entrada de referência até o stop sugerido pelo motor (sem cotação ao vivo · XM GOLD)";
  const highlights = node("dl", "");
  const estimated = fact("R estimado", "T1 " + price(e?.estimated_r_t1) + " · T2 " + price(e?.estimated_r_t2));
  estimated.title = "Referência de custo na cotação atual · gate não exige R:R mínimo";
  highlights.append(estimated, lotRiskRow);
  $("costHighlights").replaceChildren(highlights);
  const ratios = [];
  if (Number.isFinite(p?.spread_vs_cr_size_pct)) ratios.push(pct(p.spread_vs_cr_size_pct) + " CR");
  if (Number.isFinite(e?.spread_to_risk_pct)) ratios.push(pct(e.spread_to_risk_pct) + " 1R");
  const spread = price(p?.spread) + (ratios.length ? " (" + ratios.join(" · ") + ")" : "");
  $("costSpread").replaceChildren(fact("Spread atual", spread));
}

function targetTag(label) {
  return ["T1", "T2"].includes(label) ? label : "Alvo";
}

function positionMetrics(data, openVerdict, { ownStopOnly = false } = {}) {
  if (!openVerdict) return undefined;
  const hasQuote = Number.isFinite(data?.price?.bid) && Number.isFinite(data?.price?.ask);
  const p = data?.price;
  const { side, target, target_label } = openVerdict;
  const dir = side === "buy" ? 1 : side === "sell" ? -1 : 0;
  const entry = registeredEntry(openVerdict);
  const stop = Number.isFinite(openVerdict.stop) ? openVerdict.stop
    : ownStopOnly ? undefined : data?.fimathe?.stop_suggestion?.price;
  const rawOrigRisk = dir && Number.isFinite(entry) && Number.isFinite(stop) ? dir * (entry - stop) : NaN;
  const origRisk = rawOrigRisk > 0 ? rawOrigRisk : NaN;
  const createdMs = Date.parse(openVerdict.created_at);
  const asofMs = Date.parse(data?.asof_utc);
  const time = Date.parse(p?.quote_time_utc);
  const quoteMs = Number.isFinite(time) ? time : Number.isFinite(asofMs) && Number.isFinite(p?.quote_age_s)
    ? asofMs - p.quote_age_s * 1000 : NaN;
  const quotePreEntry = hasQuote && quoteMs < createdMs;
  const m15PreEntry = Date.parse(p?.last_bar_close_utc) < createdMs;
  const usedLiveMark = hasQuote && !quotePreEntry;
  const useBar = !usedLiveMark && Number.isFinite(p?.last_close_m15) && !m15PreEntry;
  const markPreEntry = !usedLiveMark && !useBar && (quotePreEntry || m15PreEntry);
  const markPrice = usedLiveMark ? (side === "buy" ? p.bid : p.ask) : useBar ? p.last_close_m15 : NaN;
  const markTimeIso = !usedLiveMark ? p?.last_bar_close_utc : known(p?.quote_time_utc) ? p.quote_time_utc
    : Number.isFinite(quoteMs) ? new Date(quoteMs).toISOString() : data?.asof_utc;
  const clean = v => Number.isFinite(v) && Math.abs(v) < 0.005 ? 0 : v;
  const pnlUsd = dir && Number.isFinite(entry) && Number.isFinite(markPrice) ? clean(dir * (markPrice - entry)) : NaN;
  const pnlR = Number.isFinite(pnlUsd) && Number.isFinite(origRisk) ? clean(pnlUsd / origRisk) : NaN;
  const distStop = Number.isFinite(markPrice) && Number.isFinite(stop) && dir ? dir * (markPrice - stop) : NaN;
  const distTarget = Number.isFinite(markPrice) && Number.isFinite(target) && dir ? dir * (target - markPrice) : NaN;
  const targetR = Number.isFinite(origRisk) && Number.isFinite(target) ? clean(dir * (target - entry) / origRisk) : NaN;
  return { side, dir, entry, stop, origRisk, markPrice, markTimeIso, usedLiveMark, markPreEntry, pnlUsd, pnlR, distStop,
    stopBreached: Number.isFinite(distStop) && distStop <= 0, target, targetTag: targetTag(target_label),
    targetR, distTarget, targetReached: Number.isFinite(distTarget) && distTarget <= 0 };
}

function sourceCompatible(data, v) {
  if (!data || !v) return false;
  if (known(v.price_source)) return v.price_source === data.price_source;
  const planId = data.fimathe?.marking?.plan_id;
  if (known(v.plan_id) && known(planId) && v.plan_id === planId) return true;
  return (!healthData || (known(data.price_source) && data.price_source === healthData.price_source)) && !usesFallback(data);
}

function recordCrossing(id, pos) {
  if (!pos || pos.markPreEntry || !Number.isFinite(pos.markPrice) || (!pos.stopBreached && !pos.targetReached)) return;
  const mem = observedCrossings.get(id) ?? {};
  const mark = { price: pos.markPrice, timeIso: pos.markTimeIso, estimated: !pos.usedLiveMark };
  if (pos.stopBreached && (!mem.stop || (mem.stop.estimated && pos.usedLiveMark))) mem.stop = mark;
  if (pos.targetReached && (!mem.target || (mem.target.estimated && pos.usedLiveMark))) mem.target = { ...mark, label: pos.targetTag };
  observedCrossings.set(id, mem);
}

function otherPositionsState(data, excludeId) {
  const breached = [], pastStops = [], unmonitored = [];
  if (verdictAccessDenied) return { breached, pastStops, unmonitored };
  for (const v of openVerdicts) {
    if (v.verdict_id === excludeId) continue;
    if (known(v.price_source) && known(data?.price_source) && v.price_source !== data.price_source)
      unmonitored.push(v);
    const past = observedCrossings.get(v.verdict_id)?.stop;
    if (!sourceCompatible(data, v)) {
      if (past) pastStops.push({ v, mem: past });
      continue;
    }
    const pos = positionMetrics(data, v, { ownStopOnly: true });
    recordCrossing(v.verdict_id, pos);
    if (pos.stopBreached) breached.push({ v, pos });
    else if (past) pastStops.push({ v, mem: past });
  }
  return { breached, pastStops, unmonitored };
}

function stopContext(data, openVerdict) {
  const others = otherPositionsState(data, openVerdict?.verdict_id);
  const ownPastStop = observedCrossings.get(openVerdict?.verdict_id)?.stop;
  const pastStop = ownPastStop ?? others.pastStops[0]?.mem;
  const pastId = ownPastStop ? openVerdict.verdict_id : others.pastStops[0]?.v.verdict_id;
  return { others, pastStop, pastId };
}

function orphanOpenState(data, positions) {
  const { breached, pastStops } = positions;
  const planId = data?.fimathe?.marking?.plan_id;
  const inactivePlan = Boolean(data?.management?.reasons?.includes("plan_not_active") ||
    (known(activePlan?.status) && activePlan.status !== "active"));
  const samePlan = openVerdicts.length === 1 && known(planId) && openVerdicts[0].plan_id === planId;
  const notice = openVerdicts.length === 1
    ? (!samePlan ? "Posição aberta fora deste plano" : inactivePlan
      ? "Posição aberta em plano inativo" : "Posição aberta neste plano") + " (" + openVerdicts[0].verdict_id + ")"
    : openVerdicts.length + " posições abertas no Diário";
  return { breached, pastStops, notice };
}

function registeredLevels(data, openVerdict) {
  const pos = positionMetrics(data, openVerdict);
  return pos && { entry: pos.entry, stop: pos.stop, target: pos.target, targetLabel: pos.targetTag };
}

const waitingForMark = "Aguardando cotação ou M15 após a entrada";
const estimateNote = pos => pos.usedLiveMark ? "" : " (estimativa M15)";

function renderPositionCosts(data, pos) {
  const p = data?.price;
  const { side, origRisk, usedLiveMark, pnlUsd, pnlR, distStop, target, targetTag: tag, targetR, distTarget } = pos;
  if (Number.isFinite(pnlR)) {
    const sign = pnlR > 0 ? "+" : pnlR < 0 ? "-" : "";
    const tone = pnlR > 0 ? "positive" : pnlR <= -1 ? "negative" : pnlR < 0 ? "gold" : "muted";
    step("opTarget", sign + price(Math.abs(pnlR)) + "R", tone);
  } else step("opTarget", "Posição aberta", "muted");

  const amount = Number.isFinite(pnlUsd)
    ? (pnlUsd > 0 ? "+US$ " : pnlUsd < 0 ? "-US$ " : "US$ ") + price(Math.abs(pnlUsd)) : "—";
  const pnl = fact(usedLiveMark ? "PnL atual · 0,01" : "PnL M15 · 0,01", amount,
    pnlUsd > 0 ? "positive" : pnlUsd < 0 ? "negative" : "");
  pnl.title = usedLiveMark
    ? "Saída atual (" + (side === "buy" ? "Bid" : "Ask") + ") vs entrada registrada · 0,01 lote = US$ 1/US$ 1 (XM GOLD)"
    : "Último fechamento M15 vs entrada registrada (sem cotação ao vivo)";
  const risk = fact("Risco orig. · 0,01", Number.isFinite(origRisk) ? "US$ " + price(origRisk) : "—");
  risk.title = "Entrada registrada até o stop do veredito (1R original em 0,01 lote na XM GOLD)";
  const highlights = node("dl", "");
  highlights.append(pnl, risk);
  $("costHighlights").replaceChildren(highlights);

  let targetText = "—";
  if (Number.isFinite(target)) {
    const head = tag + (Number.isFinite(targetR) ? " " + price(targetR) + "R" : "");
    const tail = Number.isFinite(distTarget) ? (distTarget > 0 ? "falta " + price(distTarget) : "atingido") : "";
    targetText = [head, tail].filter(Boolean).join(" · ");
  }
  const stopText = Number.isFinite(distStop) ? (distStop > 0 ? price(distStop) : "atingido") : "—";
  if (pos.markPreEntry) return $("costSpread").replaceChildren(node("small", waitingForMark, "gold"));
  $("costSpread").replaceChildren(fact("Alvo real", targetText), fact("Até stop · spread", stopText + " · " + price(p?.spread)));
}

function decisionContext(data, openVerdict = findOpenVerdict()) {
  const f = data?.fimathe, side = f?.side_resolved;
  const c = f?.consumed, s = data?.session, p = data?.price;
  const alignment = macroAlignment(data, side);
  $("macro").replaceChildren();
  for (const [index, tf] of ["d1", "h4"].entries()) {
    const t = data?.trend?.[tf], n = t?.bars_available;
    const up = t?.ema50_gt_ema200;
    const label = alignment[index];
    const list = node("dl", "");
    const warming = n >= 200 && n < 300;
    const tone = label === "Contra" ? "gold" : label === "Alinhado" && !warming ? "positive" : "muted";
    const direction = ["Contra", "Alinhado"].includes(label) ? (up ? " · Alta" : " · Baixa") : "";
    const suffix = warming && direction ? " (aquec.)" : "";
    list.append(fact(tf.toUpperCase(), label + direction + suffix, "badge " + tone));
    const note = n < 200 ? " · requer 200" : "";
    const time = known(t?.last_bar_close_utc) ? " · " + brt(t.last_bar_close_utc) + " BRT" : "";
    $("macro").append(list, node("small", show(n) + " barras" + time + note));
  }
  const lateLimit = Number.isFinite(c?.late_threshold_pct) ? c.late_threshold_pct : 50;
  const hasQuote = Number.isFinite(p?.bid) && Number.isFinite(p?.ask);
  operationalPipeline(data, alignment, lateLimit, hasQuote, openVerdict);
  renderDelay(c, lateLimit, openVerdict);
  const session = s?.liquidity_session;
  const sessionTone = !sessions[session] || session === "market_closed" ? "muted" : session === "ny_late" ? "gold" : "positive";
  $("nySession").replaceChildren(fact("Sessão", sessions[session], "badge " + sessionTone),
    fact("Hora NY", Number.isFinite(Date.parse(data?.asof_utc)) ? nyClock.format(new Date(data.asof_utc)) + " NY" : "—"));
  $("costFoot").textContent = openVerdict ? "Só spread · 0,01 lote = US$ 1/US$ 1"
    : "Ref. custo (gate sem R:R mín.) · 0,01 = US$ 1";
  if (!openVerdict) renderEntryCosts(data);
  const minimum = fact("Mín. vela gatilho", price(p?.trigger_bar_min_spread));
  minimum.title = "Menor spread registrado na vela M15 do gatilho";
  $("costs").replaceChildren(
    fact("Bid / Ask", hasQuote ? price(p.bid) + " / " + price(p.ask) : "Aguarda XM Live"),
    fact("Idade da cotação", Number.isFinite(p?.quote_age_s) ? p.quote_age_s + " s" : "—"),
    minimum);
}

function pastStopText(id, stop) {
  return "Stop observado anteriormente em " + price(stop.price) +
    (stop.estimated ? " (estimativa M15)" : "") + " (" + id + ") — conferir posição";
}

function decision(linked, openVerdict) {
  const state = dossier ? marketPauseState(dossier) : clockPauseState();
  const positions = otherPositionsState(dossier, healthData ? openVerdict?.verdict_id : undefined);
  const sourceWarnings = positions.unmonitored.map(v =>
    "Stop não monitorado (" + v.verdict_id + ": fonte " + v.price_source + " ≠ " + dossier.price_source + ")");
  const display = (tone, title, reason = "") => {
    if (sourceWarnings.length) {
      if (tone !== "red") tone = "amber";
      reason = [reason, ...sourceWarnings].filter(Boolean).join(" · ");
    }
    if (state.staleReopen)
      reason = [reason, "Sessão reaberta às 18h NY — atualizar dados"].filter(Boolean).join(" · ");
    $("decision").dataset.tone = tone;
    $("signal").textContent = title;
    $("reason").textContent = reason;
  };
  if (!healthData || !dossier) {
    if (knownOpen()) {
      const { kind, remaining } = state;
      const openNote = openVerdicts.length === 1
        ? "Conferir operação aberta " + openVerdicts[0].verdict_id + " (" + sideLabel(openVerdicts[0].side) + ")"
        : "Conferir " + openVerdicts.length + " operações abertas no Diário";
      const parts = [openNote, !dossier ? "Dossiê indisponível" : "Saúde da API indisponível",
        openLookupFailed && "Posições abertas desatualizadas",
        openTruncated && "Lista de posições abertas parcial (100+)"];
      const { breached } = positions;
      for (const v of openVerdicts) {
        const stop = observedCrossings.get(v.verdict_id)?.stop;
        if (stop && !breached.some(item => item.v === v)) parts.push(pastStopText(v.verdict_id, stop));
      }
      let urgent;
      if (["closed", "in_pause", "closing_soon", "imminent"].includes(kind)) {
        const title = kind === "closed" ? "Mercado fechado" : kind === "in_pause" ? "Em pausa diária" : "Pausa 17h NY";
        const detail = kind === "closed" ? closedMessage(state.refMs ?? dossier?.asof_utc)
          : kind === "in_pause" ? "Em pausa diária (17h–18h NY)"
            : "Pausa 17h NY em " + (kind === "imminent" ? "< 1 min" : remaining + " min") + " — encerrar antes da pausa";
        urgent = title;
        parts.push(detail);
      }
      if (kind === "prep_close") parts.push("Pausa 17h NY em " + remaining + " min — preparar encerramento");
      if (breached.length) {
        for (const { v, pos } of breached) parts.push(v.verdict_id + " · Stop " + price(pos.stop) + estimateNote(pos));
        return display("red", "Posição aberta · Stop ultrapassado", parts.filter(Boolean).join(" · "));
      }
      if (urgent) return display("red", "Posição aberta · " + urgent, parts.filter(Boolean).join(" · "));
      return display("amber", "Posição aberta · Sem dossiê", parts.filter(Boolean).join(" · "));
    }
    return display("neutral", key ? "Sem dados atuais" : "Sem conexão");
  }
  const { fimathe: f, management: m, calendar, volume } = dossier;
  const risk = calendar.news_risk.score_1_5;
  const minutes = calendar.next_high_impact?.minutes_until;
  const invalidated = f.state === "invalidated" || f.state_detail.invalidated === true;
  const view = managementView(m);
  const { kind, remaining } = state;
  const hasOrphanOpen = !openVerdict && knownOpen();
  const orphan = hasOrphanOpen ? orphanOpenState(dossier, positions) : undefined;
  const pauseUrgent = ["closed", "in_pause", "closing_soon", "imminent"].includes(kind);
  if (hasOrphanOpen && (orphan.breached.length || pauseUrgent)) {
    const pauseDetail = kind === "closed" ? closedMessage(state.refMs ?? dossier.asof_utc)
      : kind === "in_pause" ? "Em pausa diária (17h–18h NY)"
        : "Pausa 17h NY em " + (kind === "imminent" ? "< 1 min" : remaining + " min") + " — encerrar antes da pausa";
    if (orphan.breached.length) {
      const { v, pos } = orphan.breached[0];
      const parts = [
        "Stop registrado ultrapassado — conferir posição" + estimateNote(pos),
        v.verdict_id + " (" + sideLabel(v.side) + ")",
        Number.isFinite(pos.entry) && "Entrada " + price(pos.entry),
        Number.isFinite(pos.stop) && "Stop " + price(pos.stop),
        orphan.breached.length > 1 ? "+ " + (orphan.breached.length - 1) + " outro(s) stop(s)"
          : openVerdicts.length > 1 ? openVerdicts.length + " posições abertas no Diário" : "",
        pauseUrgent && pauseDetail,
        dossier.management?.reasons?.includes("plan_not_active") && "Plano inativo",
        openTruncated && "Lista de posições abertas parcial (100+)",
      ].filter(Boolean);
      return display("red", "Posição aberta · Stop ultrapassado", parts.join(" · "));
    }
    const title = kind === "closed" ? "Mercado fechado" : kind === "in_pause" ? "Em pausa diária" : "Pausa 17h NY";
    const operation = openVerdicts.length === 1
      ? "Conferir operação aberta " + openVerdicts[0].verdict_id + " (" + sideLabel(openVerdicts[0].side) + ")"
      : "Conferir " + openVerdicts.length + " operações abertas no Diário";
    const partial = openTruncated ? " · Lista de posições abertas parcial (100+)" : "";
    return display("red", "Posição aberta · " + title, operation + " · " + pauseDetail + partial);
  }
  if (!openVerdict) {
    const appendOrphan = base => {
      if (!hasOrphanOpen) return base;
      const past = orphan.pastStops.map(({ v, mem }) => pastStopText(v.verdict_id, mem));
      return [base, ...past, orphan.notice].filter(Boolean).join(" · ");
    };
    if (invalidated) return display("red", "Gatilho invalidado", appendOrphan(""));
    if (linked?.gate.passed === false) return display("red", "Gate reprovado", appendOrphan("Confira as condições do veredito"));
    if (risk >= 4) return display("red", "Alto risco de notícia", appendOrphan(risk + " de 5"));
    if (view.tone === "red") return display("red", view.title, appendOrphan(view.reason));
  }
  const triggered = ["buy_triggered", "sell_triggered"].includes(f.state);
  const side = f.state.startsWith("buy_") ? "Compra" : f.state.startsWith("sell_") ? "Venda" : "";
  const { stale_sources, warnings } = dossier.data_quality;
  const healthClosed = healthData.market_open === false &&
    !(state.staleReopen && Date.parse(healthData.time_utc) < latestReopenMs(currentClockMs()));
  const dossierFallback = usesFallback(dossier);
  const caution = [
    !openVerdict && kind === "in_pause" && "Em pausa diária (17h–18h NY)",
    state.staleReopen && !openVerdict && !hasOrphanOpen && "Dados desatualizados",
    openTruncated && !verdictAccessDenied && "Lista de posições abertas parcial (100+)",
    openLookupFailed && !verdictAccessDenied && "Posições abertas desatualizadas",
    awaitingReopenBar() && "Aguardando 1º M15 da reabertura",
    ...(orphan ? orphan.pastStops.map(({ v, mem }) => pastStopText(v.verdict_id, mem)) : []),
    orphan?.notice,
    hasOrphanOpen && kind === "prep_close" && ("Pausa 17h NY em " + remaining + " min — preparar encerramento"),
    !openVerdict && f.consumed.late_flag === true && "Entrada atrasada",
    (calendar.source?.stale === true || stale_sources.some(s => s.startsWith("calendar."))) && "Calendário desatualizado",
    (healthData.status === "degraded" || stale_sources.some(s => s.startsWith("price."))) && "Preço desatualizado",
    warnings.includes("m15_bars_missing") && "Sem velas M15",
    dossier.price_source !== healthData.price_source && "Fonte em transição",
    !openVerdict && volume.volume_regime === "low" && "Volume fraco",
    (risk === 3 || (minutes >= 0 && minutes <= 60)) && "Notícia próxima",
    view.tone === "amber" && (view.reason || view.title),
    warnings.includes("quote_missing_or_stale") && "Sem cotação",
    warnings.includes("bar_gaps_m15") && "Lacunas M15",
    (healthClosed || kind === "closed") && !(openVerdict && kind === "closed") && "Mercado fechado",
    dossierFallback && "Nuvem Fallback",
  ].filter(Boolean);
  if (openVerdict) {
    const pos = positionMetrics(dossier, openVerdict);
    const id = openVerdict.verdict_id;
    recordCrossing(id, pos);
    const mem = observedCrossings.get(id) ?? {};
    if (!pos.stopBreached && mem.stop)
      caution.push("Stop observado anteriormente em " + price(mem.stop.price) +
        (mem.stop.estimated ? " (estimativa M15)" : "") + " — conferir posição");
    else if (!pos.stopBreached && !pos.targetReached && mem.target)
      caution.push("Alvo observado anteriormente em " + price(mem.target.price) +
        (mem.target.estimated ? " (estimativa M15)" : "") + " — conferir posição");
    if (pos.markPreEntry) caution.push(waitingForMark);
    if (!pos.stopBreached && pos.targetReached) {
      const label = pos.targetTag === "Alvo" ? "Alvo" : "Alvo " + pos.targetTag;
      caution.push(label + " atingido — conferir posição" + estimateNote(pos));
    }
    const critical = [
      pos.stopBreached && "Stop registrado ultrapassado — conferir posição" + estimateNote(pos),
      invalidated && "Gatilho invalidado",
      risk >= 4 && "Alto risco de notícia (" + risk + " de 5)",
      view.tone === "red" && (view.reason || view.title),
    ].filter(Boolean);
    const others = positions;
    if (others.breached.length) {
      const { v, pos: other } = others.breached[0];
      critical.push("Stop registrado ultrapassado em " + v.verdict_id + " (" + sideLabel(v.side) +
        ") · Stop " + price(other.stop) + estimateNote(other) +
        (others.breached.length > 1 ? " + " + (others.breached.length - 1) + " outro(s) stop(s)" : ""));
    } else if (others.pastStops.length) {
      const { v, mem } = others.pastStops[0];
      caution.push("Stop observado anteriormente em outra posição: " + v.verdict_id + " · " +
        price(mem.price) + (mem.estimated ? " (estimativa M15)" : ""));
    }
    if (kind === "closed") critical.push("Mercado fechado — conferir posição aberta");
    else if (kind === "in_pause") critical.push("Em pausa diária (17h–18h NY) — conferir posição aberta");
    else if (kind === "closing_soon" || kind === "imminent") {
      const time = kind === "imminent" ? "< 1 min" : remaining + " min";
      critical.push("Pausa 17h NY em " + time + " — encerrar antes da pausa");
    } else if (kind === "prep_close") caution.push("Pausa 17h NY em " + remaining + " min — preparar encerramento");
    const { verdict_id } = openVerdict;
    const { side, target, stop, entry } = pos;
    const facts = [
      known(verdict_id) && verdict_id,
      Number.isFinite(entry) && "Entrada " + price(entry),
      Number.isFinite(target) && pos.targetTag + " " + price(target),
      Number.isFinite(stop) && "Stop " + price(stop),
    ].filter(Boolean);
    const tone = critical.length ? "red" : caution.length ? "amber" : "green";
    return display(tone, "Em operação · " + sideLabel(side), [...critical, ...caution, ...facts].join(" · "));
  }
  const blocked = dossierFallback || sourceWarnings.length || healthData.market_open === false || caution.length > 0;
  if (triggered && blocked) return display("amber", side + " · Atenção", caution.join(" · "));
  if (triggered && m.active && view.tone === "green" && Number.isFinite(risk)
      && ["normal", "high"].includes(volume.volume_regime)) {
    if (linked?.gate.passed === true) return display("green", "Gatilho M15 · gate aprovado", side + " · Gate aprovado · Modo observacional");
    const subtitle = verdictAccessDenied ? "Sem permissão para ler vereditos (chave read)"
      : verdictLookupFailed ? "Erro ao consultar vereditos" : "Sem veredito para este dossiê";
    return display("amber", "Gatilho M15 detectado", subtitle);
  }
  if (triggered) return display("amber", side + " · Atenção", "Fluxo não confirmado");
  if (f.state === "no_cr" && !blocked) return display("neutral", "Sem canal", "Consulte um canal manual");
  display("amber", "Aguardando gatilho", [side, ...caution].filter(Boolean).join(" · "));
}

function duration(minutes) {
  if (!Number.isFinite(minutes)) return "";
  if (!minutes) return "agora";
  const n = Math.abs(minutes);
  const days = Math.floor(n / 1440), hours = Math.floor(n / 60) % 24, mins = n % 60;
  const text = days ? days + "d" + (hours ? " " + hours + "h" : "")
    : hours ? hours + "h" + (mins ? " " + mins + "min" : "") : mins + " min";
  return (minutes > 0 ? "em " : "há ") + text;
}

let eventStart;
function closedMessage(asof) {
  const timestamp = typeof asof === "number" ? asof : Date.parse(asof);
  if (!Number.isFinite(timestamp)) return "Mercado fechado";
  const weekend = isNyWeekendClosed(timestamp);
  return weekend ? "Mercado fechado · reabre dom 18h NY" : ["Mercado fechado · reabertura não", "confirmada"].join(" ");
}

function awaitingReopenBar() {
  if (healthData?.market_open !== true || !dossier) return false;
  const nowMs = currentClockMs();
  if (dossier.price?.last_bar_close_utc === "missing") return true;
  const lastCloseMs = Date.parse(dossier.price?.last_bar_close_utc);
  if (!Number.isFinite(lastCloseMs)) return false;
  const asofMs = Date.parse(dossier.asof_utc);
  const refMs = !Number.isFinite(Date.parse(dossier.session?.next_daily_pause_utc)) &&
    Number.isFinite(asofMs) && Math.abs(nowMs - asofMs) > 2 * 86400000 ? asofMs : nowMs;
  return isNyMarketOpen(refMs) && lastCloseMs < latestReopenMs(refMs) + 15 * 60000;
}

let previousRemaining, previousKind;
function countdown() {
  const minutes = dossier?.calendar.next_high_impact?.minutes_until;
  const initial = Number.isFinite(minutes) ? minutes : dossier?.management.next_event_minutes;
  const elapsed = Math.floor((currentClockMs() - eventStart) / 60000);
  const openVerdict = findOpenVerdict();
  const hasAnyOpen = Boolean(openVerdict || knownOpen());
  const state = dossier ? marketPauseState(dossier)
    : hasAnyOpen || healthData ? clockPauseState() : marketPauseState(dossier);
  const { kind, remaining, refMs } = state;
  $("market").textContent = kind === "closed" ? "Mercado fechado"
    : kind === "in_pause" ? "Em pausa diária"
    : state.staleReopen && healthData?.market_open === false
      ? ["closing_soon", "imminent", "prep_close"].includes(kind) ? "Dados desatualizados" : "Reabertura pendente de atualização"
    : !healthData ? "Sem dados" : healthData.market_open ? "Mercado aberto" : "Mercado fechado";
  const previousTone = $("opSession").className;
  const previousText = $("opSession").textContent;
  sessionStep(dossier, openVerdict);
  const changed = $("opSession").className !== previousTone || $("opSession").textContent !== previousText;
  if (changed) renderProgress(dossier, openVerdict);
  if (!recording && (changed || kind !== previousKind || !Object.is(previousRemaining, remaining))) {
    decision(linkedVerdict(), openVerdict);
  }
  previousRemaining = remaining;
  previousKind = kind;
  $("pause").textContent = kind === "closed" ? closedMessage(refMs ?? dossier?.asof_utc)
    : kind === "unknown" ? "—" : kind === "in_pause" ? "Em pausa diária · reabre às 18h NY"
    : kind === "reopen_stale" ? "Sessão reaberta às 18h NY · atualizar dados"
    : kind === "imminent" ? "Pausa às 17:00 NY · < 1 min"
    : "Pausa às 17:00 NY · " + duration(remaining);
  $("pause").className = ["closed", "unknown", "open"].includes(kind) ? "" : "gold";
  $("countdown").textContent = Number.isFinite(initial) ? duration(initial - elapsed) : "";
}
setInterval(() => { if (!recording) countdown(); renderSourceAge(); }, 5000);

function svg(tag, tone, attrs) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  el.setAttribute("class", tone);
  for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, value);
  return el;
}

const rect = (tone, x, width, height, y = 0) => svg("rect", tone, { x, y, width, height, rx: 2 });
const clamp = value => Math.min(1, Math.max(0, value));

function tickMeter(id, value, tone, tick) {
  const meter = $(id);
  meter.replaceChildren(rect("", 0, 200, 5, 7));
  if (Number.isFinite(value)) meter.append(rect(tone, 0, clamp(value) * 200, 5, 7));
  meter.append(svg("line", "tick", { x1: tick, x2: tick, y1: 4, y2: 15 }));
}

function pressureBar(meter, plus, minus) {
  meter.replaceChildren(rect("", 0, 200, 5));
  if (!Number.isFinite(plus) || !Number.isFinite(minus) || plus + minus <= 0) return;
  const split = 200 * plus / (plus + minus);
  meter.replaceChildren(rect("positive", 0, split, 5), rect("negative", split, 200 - split, 5));
}

function atrSegments(y) {
  return [rect("weak", 0, 79, 5, y), rect("blue", 80, 44, 5, y), rect("gold", 125, 75, 5, y)];
}

function meters(rvol, ratio, adx, body) {
  const volumeTone = rvol < 0.75 ? "weak" : rvol > 1.30 ? "positive" : "blue";
  tickMeter("volumeMeter", Number.isFinite(rvol) ? rvol / 2 : undefined, volumeTone, 100);

  $("atrMeter").replaceChildren(...atrSegments(7));
  if (Number.isFinite(ratio)) $("atrMeter").append(svg("circle", "marker", {
    cx: Math.max(5, Math.min(195, ratio * 100)), cy: 9.5, r: 4,
  }));

  const plus = adx?.plus_di, minus = adx?.minus_di;
  $("plusDi").textContent = "+DI " + price(plus);
  $("minusDi").textContent = "−DI " + price(minus);
  pressureBar($("diMeter"), plus, minus);
  const hasDi = Number.isFinite(plus) && Number.isFinite(minus);
  $("diBias").textContent = !hasDi ? "" : plus > minus ? "Pressão compradora"
    : minus > plus ? "Pressão vendedora" : "Pressão neutra";
  $("diBias").className = !hasDi || plus === minus ? "" : plus > minus ? "positive" : "negative";

  const bodyTone = body < 0.4 ? "weak" : body > 0.6 ? "positive" : "blue";
  $("bodyRatio").textContent = rate(body);
  $("bodyRegime").textContent = Number.isFinite(body)
    ? { weak: "Indeciso", blue: "Moderado", positive: "Firme" }[bodyTone] : "";
  tickMeter("bodyMeter", body, bodyTone, 120);
}

function sparkline(points, bars = []) {
  const history = bars.slice(-16);
  const peak = Math.max(1, ...history.map(b => b.rvol_20).filter(Number.isFinite));
  $("volumeSpark").replaceChildren();
  history.forEach(({ rvol_20: value }, i) => {
    if (!Number.isFinite(value)) return;
    const height = 26 * value / peak;
    $("volumeSpark").append(rect("blue", 6 * i + 1, 4, height, 27 - height));
  });

  const values = points.slice(-18).map(p => p.atr_ratio_20).filter(Number.isFinite);
  $("spark").replaceChildren();
  if (values.length < 2) return;
  const low = Math.min(0.98, ...values), high = Math.max(1.02, ...values);
  const y = value => 3 + 22 * (high - value) / (high - low);
  const path = values.map((value, i) => (i ? "L" : "M") + (2 + 92 * i / (values.length - 1)) + " " + y(value));
  $("spark").replaceChildren(svg("line", "", { x1: 0, x2: 96, y1: y(1), y2: y(1) }),
    svg("path", "", { d: path.join(" ") }));
}

function ruler(data, openVerdict, hits, pos = positionMetrics(data, openVerdict)) {
  const el = $("ruler"), m = data?.management;
  el.replaceChildren();
  el.removeAttribute("aria-label");
  $("distances").textContent = m ? "A régua aparece com o gatilho M15." : "";
  if (!data || (!m?.active && !openVerdict)) return;
  const f = data.fimathe, p = data.price;
  const trigger = f.trigger?.bar?.c;
  const entry = pos?.entry ?? (Number.isFinite(trigger) ? trigger : f.reference_entry?.price);
  const stop = pos?.stop ?? f.stop_suggestion.price;
  const sign = pos?.dir ?? (f.side_resolved === "sell" ? -1 : 1);
  const usedLiveMark = pos?.usedLiveMark;
  const close = pos ? pos.markPrice : p.last_close_m15;
  const targets = [];
  function addTarget(label, price, registered) {
    if (!Number.isFinite(price) || sign * (price - entry) <= 0) return;
    const i = targets.findIndex(t => samePrice(t.price, price));
    if (i < 0) targets.push({ label, price, registered });
    else if (registered) targets[i] = { label, price, registered };
  }
  const base = openVerdict ? "Base: entrada registrada (" + (usedLiveMark ? "saída atual" : "fech. M15") + ")"
    : "Plano M15 (último fech.)";
  $("distances").textContent = base + ["T1", "T2"].map((label, i) => {
    const planTarget = f.targets.find(t => t.label === label)?.price;
    const registered = pos?.targetTag === label && Number.isFinite(pos.target);
    const target = registered ? pos.target : planTarget;
    if (!Number.isFinite(target)) return "";
    addTarget(label, target, registered);
    const distance = pos ? sign * (target - close) : m[i ? "distance_to_t2_usd" : "distance_to_t1_usd"];
    const touched = hits[i] ? " (tocado)" : "";
    if (registered && !samePrice(target, planTarget)) {
      return " · Alvo reg. " + label + " " + price(target) + " · plano " + label + " " + price(planTarget) + touched;
    }
    return " · " + label + " " + price(distance) + touched + (registered ? " (alvo)" : "");
  }).join("");
  if (openVerdict && pos?.targetTag === "Alvo" && Number.isFinite(pos.target)) {
    $("distances").textContent += " · Alvo reg. " + price(pos.target);
    addTarget("Alvo", pos.target, true);
  }
  targets.sort((a, b) => sign * (a.price - b.price));
  const prices = [stop, entry, ...targets.map(t => t.price)];
  if (!targets.length || ![...prices, close].every(Number.isFinite) ||
      prices.some((p, i) => i && sign * (p - prices[i - 1]) <= 0)) {
    $("distances").textContent += " · Régua indisponível.";
    return;
  }
  // Intervalos iguais para manter os rótulos legíveis, interpolação de preço em cada trecho.
  const levels = ["Stop", "Entrada", ...targets.map(t => t.label)];
  el.setAttribute("aria-label", levels.map((label, i) => label + " " + price(prices[i])).join(", ") +
    (usedLiveMark ? ", saída atual " : ", fechamento ") + price(close));
  el.append(rect("", 20, 180, 4, 10));
  const spacing = 180 / (prices.length - 1);
  let x = 20;
  prices.forEach((p, i) => {
    const cx = 20 + spacing * i;
    if (i) x += spacing * clamp((close - prices[i - 1]) / (p - prices[i - 1]));
    const text = svg("text", "", { x: cx, y: 36 });
    text.textContent = levels[i];
    el.append(svg("circle", i === 0 ? "negative" : i === 1 ? "weak" : "positive", { cx, cy: 12, r: 4 }), text);
  });
  el.append(svg("circle", "marker", { cx: x, cy: 12, r: 7 }));
}

function newsReasonLabel(reason) {
  if (!known(reason) || /^no matching /i.test(reason)) return "";
  if (reason === "calendar snapshot unavailable at asof") return "Calendário indisponível neste instante";
  if (reason === "calendar source is stale") return "Fonte do calendário desatualizada";
  const match = /^(High|Medium) ([A-Z]{3}) (within|ahead in|behind in) /.exec(reason);
  if (!match) return reason;
  const impact = match[1] === "High" ? "alto" : "médio";
  const timing = { within: "na janela de risco", "ahead in": "próximo", "behind in": "recente" };
  return match[2] + " · evento de impacto " + impact + " " + timing[match[3]];
}

// Preserve the four frozen decimals around experimental cutoffs.
const observationFormat = new Intl.NumberFormat("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 4 });
const observationNumber = value => Number.isFinite(value) ? observationFormat.format(value) : "—";
const ratioText = value => Number.isFinite(value) ? observationNumber(value) + "×" : "—";

const biasLabel = dir => dir === "buy" ? "Alta" : dir === "sell" ? "Baixa" : "—";

function h1Reading(o) {
  const dir = o?.h1_direction;
  const time = known(o?.h1_close_utc) ? " · fechamento " + brt(o.h1_close_utc) + "\u00a0BRT" : "";
  if (o?.strength?.h1?.status === "stale") return "Vela desatualizada" + time;
  if (dir === "mixed") return "Sem alinhamento · misto ou empate" + time;
  if (!["buy", "sell"].includes(dir)) return "Indisponível" + time;
  const agree = o.filters?.h1;
  const side = (dir === "buy") === agree ? "compra" : "venda";
  const alignment = typeof agree === "boolean" ? (agree ? " · a favor da " : " · contra a ") + side : "";
  return biasLabel(dir) + alignment + time;
}

const adxLabel = value => !Number.isFinite(value) ? "" : value < 20 ? "Lateral" : value > 30 ? "Forte" : "Moderado";
function adxPeriods(readings) {
  const box = $("adxPeriods");
  box.replaceChildren();
  $("diReadings").replaceChildren();
  if (!readings) return;
  const sides = new Set();
  for (const tf of ["m15", "h1", "h4"]) {
    const r = readings[tf];
    const valid = r?.status === "ok" && known(r.close_utc) &&
      [r.adx, r.plus_di, r.minus_di].every(Number.isFinite);
    if (valid && ["buy", "sell"].includes(r.direction)) sides.add(r.direction);
    if (tf === "m15") continue;
    const time = known(r?.close_utc) ? brt(r.close_utc) + " BRT" : "";
    const line = node("div", "", "period-line");
    line.append(node("b", tf.toUpperCase()));
    if (valid) {
      const bias = r.direction === "buy" ? "Compradora" : r.direction === "sell" ? "Vendedora" : "Neutra";
      const tone = r.direction === "buy" ? "positive" : r.direction === "sell" ? "negative" : "";
      const bar = svg("svg", "pressure-bar", { viewBox: "0 0 200 6", "aria-hidden": "true", preserveAspectRatio: "none" });
      pressureBar(bar, r.plus_di, r.minus_di);
      line.append(node("b", price(r.adx)), bar, node("span", bias, tone));
      $("diReadings").append(node("div", tf.toUpperCase() + " · " + time + " · " + adxLabel(r.adx)),
        node("div", "+DI " + price(r.plus_di) + " · −DI " + price(r.minus_di)));
    } else {
      line.append(node("span", r?.status === "stale" ? "Vela desatualizada" : "Sem dados", "period-note"));
      if (time) line.append(node("small", time));
    }
    box.append(line);
  }
  if (sides.size > 1) box.append(node("small", "Pressões divergentes", "gold"));
}

function strengthPanel(readings) {
  const panel = node("div", "", "strength-panel");
  const table = node("table", "");
  const header = node("tr", "");
  for (const label of ["Período", "ADX 14", "+DI", "−DI", "Pressão"]) header.append(node("th", label));
  table.append(header);
  const sides = new Set();
  for (const tf of ["m15", "h1", "h4"]) {
    const r = readings[tf];
    const tr = node("tr", "");
    const label = node("th", tf.toUpperCase());
    label.setAttribute("scope", "row");
    if (known(r?.close_utc)) label.append(node("small", brt(r.close_utc)));
    tr.append(label);
    if (r?.status !== "ok") {
      const note = node("td", r?.status === "stale" ? "Vela desatualizada" : "Sem dados", "muted");
      note.setAttribute("colspan", "4");
      tr.append(note);
    } else {
      const adx = node("td", price(r.adx));
      adx.append(node("small", adxLabel(r.adx)));
      const direction = r.direction;
      if (direction === "buy" || direction === "sell") sides.add(direction);
      const bias = direction === "buy" ? "Compra" : direction === "sell" ? "Venda" : "Neutra";
      tr.append(adx, node("td", price(r.plus_di)), node("td", price(r.minus_di)),
        node("td", bias, direction === "buy" ? "positive" : direction === "sell" ? "negative" : "muted"));
    }
    table.append(tr);
  }
  panel.append(node("h3", "Força por período · execução M15"), table,
    node("small", (sides.size > 1 ? "Pressões divergentes. " : "") +
      "Fechamentos em BRT. O ADX mede força e os DIs indicam direção. Sem veto de entrada."));
  return panel;
}

function renderFrozenFacts(o) {
  const box = $("frozenFacts");
  box.replaceChildren();
  if (!o?.filters) return;
  const source = o.body_source === "trigger" ? "gatilho" : o.body_source === "last" ? "última vela" : "origem indisponível";
  const label = flag => flag === true ? "na referência" : flag === false ? "fora" : "indisponível";
  const alert = o.rvol_alert === true ? " · acima de 1,80× (alerta sem veto)" : "";
  box.append(
    node("small", "Dossiê congelado · " + brt(o.asof_utc) + " BRT", "muted"),
    node("div", "ATR " + ratioText(o.atr) + " " + label(o.filters.atr) +
      " · RVOL " + ratioText(o.rvol) + " " + label(o.filters.rvol) + alert),
    node("div", (o.strength ? "" : "ADX " + price(o.adx) + " · ") + "Corpo/ATR " + rate(o.body_atr) + " (" + source + ")"),
    node("div", "Médias · D1 " + biasLabel(o.d1) + " · H4 " + biasLabel(o.h4) + " · H1 " + h1Reading(o)),
  );
  if (o.strength) box.append(strengthPanel(o.strength));
}

function experimentalReference(id, flag) {
  const el = $(id);
  el.textContent = flag === true ? "Dentro" : flag === false ? "Fora" : flag == null ? "" : "Sem dados";
  el.classList.toggle("gold", flag === false);
  el.classList.toggle("positive", flag === true);
}

// A simulação escreve somente na saída local. Os cartões usam os campos do dossiê.
function showAtrExample() {
  const value = Number($("atrSlider").value);
  const regime = value < 0.8 ? "compressed" : value > 1.25 ? "expanding" : "normal";
  const status = value >= 0.8 && value <= 1.4 ? "Dentro" : "Fora";
  const x = value * 100;
  $("atrSimValue").textContent = ratioText(value);
  $("atrSimRegime").textContent = volatility[regime];
  $("atrSimStatus").textContent = status === "Dentro" ? "✓ Dentro" : "× Fora";
  $("atrSimStatus").className = status === "Dentro" ? "positive" : "gold";
  $("atrSlider").setAttribute("aria-valuetext", ratioText(value) + ", " + volatility[regime] + ", " + status + " da faixa do estudo");
  $("atrSimMeter").replaceChildren(
    ...atrSegments(6), rect("", 0, 200, 4, 21), rect("positive", 80, 60, 4, 21),
    svg("line", "tick", { x1: x, x2: x, y1: 8.5, y2: 26 }),
    svg("circle", "marker", { cx: x, cy: 8.5, r: 5 }),
    svg("circle", "marker", { cx: x, cy: 23, r: 3.5 }),
  );
  for (const preset of $("atrPresets").children) {
    preset.setAttribute("aria-pressed", String(Number(preset.dataset.ratio) === value));
  }
}
$("atrSlider").oninput = showAtrExample;
$("atrPresets").onclick = event => {
  if (!event.target.dataset.ratio) return;
  $("atrSlider").value = event.target.dataset.ratio;
  showAtrExample();
};
showAtrExample();

function cards(data) {
  const o = data?.observation;
  adxPeriods(o?.strength);
  $("macroH1").hidden = !o?.filters;
  $("volumeAlert").textContent = o?.rvol_alert === true ? "Volume acima de 1,80×" : "";
  $("doubleH1").textContent = o?.filters ? h1Reading(o) : "";
  experimentalReference("volumeRef", o?.filters?.rvol);
  experimentalReference("atrRef", o?.filters?.atr);
  const v = data?.volume;
  const staleM15 = o?.strength?.m15?.status === "stale";
  const a = staleM15 ? undefined : data?.flow?.adx;
  const vol = data?.volatility;
  const f = data?.fimathe;
  const triggerClose = triggerCloseIso(f);
  const triggerBody = o ? o.body_source === "trigger" : f?.trigger?.occurred === true && triggerClose;
  $("bodySource").textContent = !data ? "" : triggerBody
    ? "Vela do gatilho M15" + (triggerClose ? " · " + brt(triggerClose) : "")
    : o && o.body_source !== "last" ? "Origem indisponível" : "Última vela M15";
  $("bodySource").hidden = $("bodySource").textContent === "Última vela M15";
  $("session").textContent = sessions[data?.session.liquidity_session] ?? "Sessão —";
  const rvol = o ? o.rvol : v?.rvol_20;
  const atr = o ? o.atr : vol?.atr_ratio_20;
  $("rvol").textContent = ratioText(rvol);
  $("volumeRegime").textContent = Number.isFinite(rvol) ? volumes[v?.volume_regime] ?? "" : "";
  meters(rvol, atr, a, vol?.trigger_body_to_atr);
  sparkline([]);
  $("atr").textContent = ratioText(atr);
  $("volatility").textContent = Number.isFinite(atr) ? volatility[vol?.volatility_regime] ?? "" : "";
  const adx = a?.adx_14;
  $("adx").textContent = price(adx);
  $("strength").textContent = staleM15 ? "Vela desatualizada" : adxLabel(adx);
  const risk = data?.calendar.news_risk.score_1_5;
  const tone = !Number.isFinite(risk) ? "neutral" : risk >= 4 ? "red" : risk === 3 ? "amber" : "green";
  $("risk").dataset.tone = tone;
  $("riskMeter").replaceChildren(...Array.from({ length: 5 }, (_, i) =>
    rect(i < risk ? { green: "positive", amber: "gold", red: "negative" }[tone] : "", i * 41, 36, 10)));
  $("score").textContent = show(risk) + " / 5";
  $("riskLabel").textContent = { neutral: "Sem dados", red: "Alto", amber: "Moderado", green: "Baixo" }[tone];
  const newsReasons = data?.calendar.news_risk.reasons;
  const reasons = Array.isArray(newsReasons) ? newsReasons.map(newsReasonLabel).filter(Boolean) : [];
  if (risk === "missing") reasons.unshift("Calendário indisponível neste instante");
  $("riskReason").textContent = [...new Set(reasons)].join(" · ");
  const title = data?.calendar.next_high_impact?.title;
  $("event").textContent = known(title) ? "Próximo USD: " + title : "—";
  eventStart = currentClockMs();
  countdown();
  renderPermanence(data, findOpenVerdict());
}

function renderPermanence(data, openVerdict) {
  const m = data?.management;
  const { others, pastStop } = stopContext(data, openVerdict);
  const view = managementView(m);
  const pos = openVerdict ? positionMetrics(data, openVerdict) : undefined;
  const invalid = data?.fimathe?.state === "invalidated" || data?.fimathe?.state_detail?.invalidated === true;
  if (pos?.stopBreached) {
    $("management").textContent = "Stop ultrapassado · Conferir" + estimateNote(pos);
    $("management").dataset.tone = "red";
  } else if (others.breached.length) {
    $("management").textContent = "Stop ultrapassado em " + others.breached[0].v.verdict_id + " · Conferir";
    $("management").dataset.tone = "red";
  } else if (invalid && openVerdict) {
    $("management").textContent = "Plano invalidado · Conferir posição";
    $("management").dataset.tone = "red";
  } else if (!pastStop && others.unmonitored.length && view.tone !== "red") {
    $("management").textContent = "Stop não monitorado · Conferir";
    $("management").dataset.tone = "amber";
  } else if (pos?.targetReached && view.tone !== "red") {
    $("management").textContent = "Alvo " + pos.targetTag + " atingido · Conferir" + estimateNote(pos);
    $("management").dataset.tone = "amber";
  } else if (pastStop && view.tone !== "red") {
    $("management").textContent = "Stop observado · Conferir";
    $("management").dataset.tone = "amber";
  } else {
    $("management").textContent = m?.active ? view.title : m ? "Sem gatilho ativo" : "—";
    $("management").dataset.tone = m?.active ? view.tone : "neutral";
  }
  $("reasons").replaceChildren(...(m?.active ? view.alerts : []).map(({ code, severity }) =>
    node("span", reasons[code] ?? code, "badge " + ({ high: "negative", caution: "gold", info: "muted" }[severity] ?? ""))));
  const events = Array.isArray(data?.fimathe?.state_detail?.events) ? data.fimathe.state_detail.events : [];
  const hits = ["tp1_reached", "tp2_reached"].map(type => events.find(ev => ev.type === type));
  hits.forEach((hit, i) => {
    if (hit) $("reasons").append(tipBadge("T" + (i + 1) + " tocado · " + brt(hit.time_utc), "positive",
      "Toque observado nas velas M15 do plano (não confirma fechamento manual)"));
  });
  ruler(data, openVerdict, hits, pos);
}

function atrOptions(vol) {
  const period = Number.isInteger(vol?.atr_period) && vol.atr_period > 0 ? vol.atr_period : undefined;
  const method = ["sma", "rma"].includes(vol?.atr_method) ? vol.atr_method : undefined;
  return { period, method };
}

async function queryBars(source, to, period, options = atrOptions(dossier?.volatility)) {
  const params = new URLSearchParams({ tf: period, limit: "180", source, to });
  const data = await api("bars/xauusd?" + params);
  if (data.source !== source || Date.parse(data.to_utc) !== Date.parse(to) || data.tf !== period) {
    throw new Error("Velas incompatíveis com o dossiê.");
  }
  return { data, points: indicators(data.bars, options) };
}

function clearChart(error) {
  chartLoaded = false;
  setBars({ bars: [], tf }, error);
  setLevels(undefined, undefined, undefined);
}

function drawBars({ data, points }) {
  setBars(data, undefined, points);
  chartLoaded = true;
  setLevels(dossier.fimathe, dossier.flow.vwap.value, registeredLevels(dossier, findOpenVerdict()));
  if (tf === "M15") sparkline(points, data.bars);
}

function loadBars(source, to) {
  return load("bars", async () => {
    setChartBusy(1);
    try {
      return await queryBars(source, to, tf);
    } finally {
      setChartBusy(-1);
    }
  }, drawBars, clearChart);
}

async function queryDossier() {
  const params = new URLSearchParams({ persist: "false" });
  let label = "Sem plano ativo";
  let plan;
  if (manual) {
    for (const [name, value] of Object.entries(manual)) params.set(name, value);
    label = "Manual";
  } else {
    ({ plan } = await api("fimathe/plans/active"));
    if (known(plan)) {
      params.set("plan_id", plan.plan_id);
      label = "Plano ativo";
    }
  }
  return { data: await api("dossier/xauusd?" + params), label, params, plan: !manual && known(plan) ? plan : undefined };
}

const warningLabels = {
  cr_size_outside_soft_bounds: "CR fora da faixa recomendada (0,6–4,0× ATR M15)",
  spread_warn: "Spread acima de 15% do tamanho do CR",
  stop_buffer_fallback: "Buffer de stop em fallback (spread ausente)",
  gap_through_zn: "Gap pulou a zona neutra (ZN)",
  returned_inside_cr_after_trigger: "Preço voltou para dentro do CR após o gatilho",
  returned_inside_zn_after_trigger: "Preço voltou para dentro da ZN após o gatilho",
  late_atr: "Entrada atrasada pela métrica auxiliar de ATR",
  low_relative_volume_on_breakout: "Volume relativo baixo no último M15",
  compressed_volatility_session: "Sessão com volatilidade comprimida",
  opening_channel_incomplete: "Canal de abertura incompleto",
  plan_source_unpinned: "Plano ativo sem fonte de preço fixada",
  price_source_cloud_fallback_not_xm: "Usando fallback em nuvem (não é feed XM)",
  quote_missing_or_stale: "Cotação ausente ou desatualizada",
  bar_gaps_m15: "Há lacunas nas velas M15 nas últimas 24 h",
  m15_bars_missing: "Sem velas M15 disponíveis",
};

function warningLabel(code) {
  if (code.startsWith("stale_source:")) return "Fonte desatualizada: " + code.slice("stale_source:".length);
  return Object.hasOwn(warningLabels, code) ? warningLabels[code] : code;
}

function tipBadge(text, tone, title = "") {
  const badge = node("span", text, "badge " + tone);
  if (title) badge.title = title;
  return badge;
}

function usesFallback(data) {
  return (data?.price_source === healthData?.price_source && fallback) || ["oanda_practice", "twelvedata"].includes(data?.price_source)
    || data?.data_quality?.warnings?.includes("price_source_cloud_fallback_not_xm");
}

function atrLabel(ratio, isFallback) {
  return price(ratio) + "× ATR14" + (isFallback ? " (fallback)" : "");
}

function atrBadge(ratio, isFallback, width) {
  const compact = width === undefined;
  const size = compact ? "" : "CR US$ " + price(width);
  if (!Number.isFinite(ratio)) return tipBadge(compact ? "Sem ATR" : size + " · ATR indisponível", "muted");
  const prefix = compact ? (ratio < 0.6 || ratio > 4 ? "! " : "✓ ")
    : size + " · " + atrLabel(ratio, isFallback) + " · ";
  if (ratio < 0.6) return tipBadge(prefix + "Muito apertado", "gold",
    "Abaixo de 0,6× ATR M15 — ruído normal pode acionar o stop facilmente");
  if (ratio > 4) return tipBadge(prefix + "Muito largo", "gold",
    "Acima de 4,0× ATR M15 — stop de 2 canais fica longo e T2 mais distante");
  if (ratio >= 1 && ratio <= 2.5) return tipBadge(prefix + "Faixa ideal", "positive",
    "Zona equilibrada (1,0× a 2,5× ATR M15)");
  return tipBadge(prefix + "Faixa OK", "positive", "Dentro da faixa aceita pelo motor (0,6× a 4,0× ATR M15)");
}

function againstMacro([daily, h4]) {
  if (daily === "Contra") return h4 === "Contra" ? "Lado contra D1 e H4" : "Lado contra D1";
  return h4 === "Contra" ? "Lado contra H4" : "";
}

function channelMetric(label, badge, value, note) {
  const metric = node("div", "", "channel-metric");
  const head = node("div", "", "channel-metric-head");
  head.append(node("span", label, "channel-metric-label"));
  if (badge) head.append(badge);
  metric.append(head, node("strong", value), node("small", note));
  return metric;
}

function channelGuidance(data) {
  const tips = $("channelTips"), f = data?.fimathe, cr = f?.cr;
  const summary = $("channelBadge");
  tips.replaceChildren();
  summary.hidden = true;
  summary.textContent = "";
  if (cr?.checks?.high_gt_low !== true) return;

  const card = node("div", "", "channel-card"), metrics = node("div", "", "channel-metrics");
  tips.append(card);
  card.append(metrics);

  const isFallback = usesFallback(data), ratio = cr.cr_size_atr_m15;
  const hasRatio = Number.isFinite(ratio);
  const atr = hasRatio ? atrLabel(ratio, isFallback) : "ATR14 indisponível";
  const sizeAlert = hasRatio && (ratio < 0.6 || ratio > 4);
  const note = !sizeAlert ? "" : ratio < 0.6 ? " · ruído pode stopar" : " · stop longo · T2 distante";
  metrics.append(channelMetric("Tamanho do CR", atrBadge(ratio, isFallback), "US$ " + price(cr.cr_size), atr + note));

  const hi = cr.touches_high?.count, lo = cr.touches_low?.count;
  const days = cr.touches_high?.lookback_days ?? cr.touches_low?.lookback_days ?? 5;
  const counted = Number.isFinite(hi) && Number.isFinite(lo);
  const untouched = hi === 0 && lo === 0, tested = counted && hi >= 2 && lo >= 2;
  metrics.append(channelMetric(`Toques (${days}d)`,
    untouched ? tipBadge("! Conferir bordas", "gold") : tested ? tipBadge("✓ Testadas", "positive") : null,
    counted ? `${hi} teto · ${lo} piso` : "—",
    untouched ? "Sem toques recentes no topo e piso" : tested ? "Bordas respeitadas" : `Teto e piso (últimos ${days}d)`));

  const confirms = f.last_close_vs_50?.confirms_side;
  const side50 = f.last_close_vs_50?.side ?? f.last_close_vs_50?.position;
  const atLine = ["at", "at_50"].includes(side50);
  metrics.append(channelMetric("Linha de 50%",
    atLine ? tipBadge("Na linha", "muted") : confirms === true ? tipBadge("✓ A favor", "positive") : confirms === false ? tipBadge("! Contra", "gold") : null,
    Number.isFinite(f.slice_50) ? price(f.slice_50) : "—",
    ["above", "above_50"].includes(side50) ? "Fechamento acima" : ["below", "below_50"].includes(side50) ? "Fechamento abaixo"
      : atLine ? "Fechamento na linha" : ""));

  const warnings = data.data_quality?.warnings ?? [], spreadPct = data.price?.spread_vs_cr_size_pct;
  const spread = warnings.includes("spread_warn") || (Number.isFinite(spreadPct) && spreadPct > 15)
    ? Number.isFinite(spreadPct) ? "Spread alto · " + pct(spreadPct) + " do CR" : "Spread alto (> 15% do CR)" : "";
  const { lotRisk, hasLiveEntry } = lotStopRisk(data);
  const risk = Number.isFinite(lotRisk) && lotRisk > 35
    ? `Risco ${hasLiveEntry ? "atual" : "ref."} elevado · US$ ${price(lotRisk)} (0,01)` : "";
  const against = againstMacro(macroAlignment(data, f.side_resolved));
  const extraAlerts = [spread, risk, against].filter(Boolean);
  for (const [code, label] of [
    ["gap_through_zn", "Gap pulou a ZN"],
    ["compressed_volatility_session", "Sessão comprimida"],
    ["low_relative_volume_on_breakout", "Volume fraco no último M15"],
  ]) {
    if (warnings.includes(code)) extraAlerts.push(label);
  }

  const priority = (sizeAlert && "CR " + atr) || spread || (!atLine && confirms === false && "Contra a linha de 50%")
    || risk || against || (untouched && "Conferir bordas") || extraAlerts[0];
  summary.hidden = false;
  summary.className = "badge " + (priority ? "gold" : isFallback || !hasRatio ? "muted" : "positive");
  summary.textContent = priority ? "! " + priority : hasRatio ? "✓ CR " + atr : "CR · ATR indisponível";

  if (!extraAlerts.length) return;
  const alerts = node("div", "", "channel-alerts");
  const badges = extraAlerts.map(label => tipBadge("! " + label, "gold"));
  alerts.append(...badges.slice(0, 2));
  card.append(alerts);
  const hidden = badges.slice(2);
  if (!hidden.length) return;
  const more = node("div", "", "channel-tip-badges channel-extra-badges");
  more.id = "channelExtra";
  more.append(...hidden);
  const button = node("button", "", "link-chip");
  button.type = "button";
  button.setAttribute("aria-controls", more.id);
  disclosure(button, `+ ${hidden.length} alertas ▾`, "Ocultar alertas ▴", open => { more.hidden = !open; });
  alerts.append(button);
  card.append(more);
}

// Arredonda preços positivos em centavos antes de converter para ponto flutuante.
function snapTicks(raw) {
  const match = /^\+?(\d*)(?:\.(\d*))?(?:e([+-]?\d+))?$/i.exec(raw);
  if (!match || !(match[1] || match[2])) return NaN;
  const digits = match[1] + (match[2] ?? "");
  const cut = match[1].length + Number(match[3] ?? 0) + 2;
  if (cut < 0) return 0;
  if (cut > digits.length + 16) return NaN;
  const ticks = Number(digits.slice(0, cut).padEnd(cut, "0")) + (digits[cut] >= "5" ? 1 : 0);
  return Number.isSafeInteger(ticks) ? ticks : NaN;
}

function renderManualPreview() {
  const preview = $("manualPreview");
  const lowTicks = snapTicks(field("manual", "cr_low")?.value);
  const highTicks = snapTicks(field("manual", "cr_high")?.value);
  const low = lowTicks / 100, high = highTicks / 100;
  const side = field("manual", "side")?.value;
  preview.replaceChildren();
  preview.hidden = !Number.isFinite(low) || !Number.isFinite(high) || low <= 0 || high <= 0;
  if (preview.hidden) return;
  if (high <= low) {
    preview.append(node("small", "CR superior precisa ser maior que CR inferior.", "negative"));
    return;
  }
  const widthTicks = highTicks - lowTicks, dir = side === "buy" ? 1 : -1;
  const width = widthTicks / 100, mid = (highTicks + lowTicks) / 200;
  const spread = dossier?.price?.spread, buffer = Number.isFinite(spread) ? spread : 0.01;
  const mode = field("manual", "geometry_mode")?.value || "zn_on_breakout_side";
  const behind = mode !== "zn_on_breakout_side";
  const edgeTicks = (dir > 0 ? highTicks : lowTicks) + (behind ? 0 : dir * widthTicks);
  const edge = edgeTicks / 100;
  const t1 = (edgeTicks + dir * widthTicks) / 100, t2 = (edgeTicks + dir * 2 * widthTicks) / 100;
  const f = dossier?.fimathe, cr = f?.cr, currentStop = f?.stop_suggestion?.price;
  const matches = samePrice(low, cr?.cr_low) && samePrice(high, cr?.cr_high) &&
    side === f.side_resolved && mode === (f.geometry_mode || "zn_on_breakout_side") && Number.isFinite(currentStop);
  const frozen = matches && f.trigger?.occurred === true;
  const stopTicks = frozen ? snapTicks(String(currentStop))
    : edgeTicks - dir * (2 * widthTicks + snapTicks(String(buffer)));
  const stop = stopTicks / 100;
  const risk = Math.abs(edgeTicks - stopTicks) / 100;
  const isFallback = usesFallback(dossier);
  const atr = dossier?.volatility?.atr14_m15;
  const ratio = Number.isFinite(atr) && atr > 0 ? width / atr : NaN;
  const spreadPct = Number.isFinite(spread) ? spread / width * 100 : NaN;
  const grid = node("div", "", "manual-preview-grid");
  const anchor = behind ? "do gatilho do CR" : "da borda externa da ZN";
  for (const [label, value, title] of [
    ["Largura", "US$ " + price(width) + (Number.isFinite(ratio) ? ` (${atrLabel(ratio, isFallback)})` : "")],
    [behind ? "Gatilho" : "ZN", price(edge)], ["Stop simulado ≈", price(stop)],
    ["T1", price(t1)], ["T2", price(t2)],
    [behind ? "Risco no gatilho ≈" : "Risco na ZN ≈", "US$ " + price(risk),
      frozen ? `Distância ${anchor} ao stop vigente` : `Estimativa a partir ${anchor}: 2 × largura do CR + buffer de spread atual`],
  ]) {
    const item = node("span", label + " ");
    if (title) item.title = title;
    item.append(node("b", value));
    grid.append(item);
  }
  const badges = node("div", "", "channel-tip-badges");
  badges.append(atrBadge(ratio, isFallback, width));
  if (Number.isFinite(spreadPct) && spreadPct > 15) badges.append(tipBadge(`Spread alto (${pct(spreadPct)} do CR)`, "gold"));
  const close = dossier?.price?.last_close_m15;
  if (samePrice(close, mid)) badges.append(tipBadge("Na linha dos 50%", "muted"));
  else if (Number.isFinite(close)) badges.append(dir * (close - mid) > 0
    ? tipBadge("A favor dos 50%", "positive") : tipBadge("Fechamento contra os 50%", "gold"));
  const alignment = macroAlignment(dossier, side), against = againstMacro(alignment);
  if (against) badges.append(tipBadge(against, "gold"));
  else if (alignment[0] === "Alinhado") badges.append(tipBadge(`Macro a favor (${alignment[1] === "Alinhado" ? "D1/H4" : "D1"})`, "positive"));
  if (risk > 35) badges.append(tipBadge(`Stop largo · ~US$ ${price(risk)} (0,01 lote)`, "gold"));
  preview.append(grid, badges);
  if (matches && !samePrice(currentStop, stop)) {
    const rule = f.stop_suggestion?.buffer_rule;
    const bufferLabel = rule?.startsWith("trigger_bar_spread") ? "spread congelado no gatilho"
      : rule?.startsWith("spread") ? "spread da cotação"
      : rule?.startsWith("buffer_fallback") ? "buffer fallback (US$ 0,01)" : rule || "buffer alternativo do motor";
    preview.append(node("small", `Stop vigente no gráfico: ${price(currentStop)} (${bufferLabel}).`, "channel-tip-note"));
  }
}

function renderDossier({ data, label, params, plan, emptyMessage } = {}) {
  displayedQuery = { label, params, plan };
  activePlan = data && !manual && known(plan) ? plan : undefined;
  requests.delete("bars");
  if (!data) clearChart(emptyMessage ?? "Sem dossiê para exibir as velas.");
  dossier = data;
  const f = data?.fimathe;
  const cr = f?.cr;
  const direction = sideLabel(f?.side_resolved);
  $("plan").textContent = cr?.checks.high_gt_low
    ? `${label} · ${direction}${f.geometry_mode ? (f.geometry_mode === "zn_on_breakout_side" ? " · Reversão" : " · Tendência") : ""} · ${price(cr.cr_low)} – ${price(cr.cr_high)}` : show(label);
  if (healthData?.price_source && data?.price_source && data.price_source !== healthData.price_source)
    $("plan").textContent += " · fonte do plano: " + data.price_source;
  $("plan").title = show(f?.marking?.plan_id);
  if (known(activePlan?.valid_until)) $("plan").title += " · válido até " + brt(activePlan.valid_until) + " BRT";
  $("dossierError").textContent = "";
  $("close").textContent = price(data?.price.last_close_m15);
  $("barTime").textContent = "Fechamento M15 · " + brt(data?.price.last_bar_close_utc) + " BRT";
  $("state").textContent = show(f?.state);
  $("state").className = f?.state === "invalidated" ? "negative" : "";
  $("closes").textContent = show(f?.armed.closes_in_zn);
  $("peak").textContent = pct(f?.consumed.expansion1_consumed_pct);
  $("current").textContent = pct(f?.consumed.current_expansion1_consumed_pct);
  const warnings = data?.data_quality.warnings || [];
  $("warnings").replaceChildren(...warnings.map(w => {
    const el = node("div", warningLabel(w));
    el.title = w;
    return el;
  }));
  $("trend").replaceChildren(...["D1", "H4", "H1"].map(period => {
    const state = data?.trend[period.toLowerCase()].state;
    return fact(period, state, state === "up" ? "positive" : state === "down" ? "negative" : "");
  }));
  const alignment = cr?.checks.h1_alignment;
  const risk = data?.calendar.news_risk.score_1_5;
  const ref = f?.reference_entry;
  const rr = label => price(f?.targets.find(t => t.label === label)?.rr_from_ref);
  const { period, method } = atrOptions(data?.volatility);
  const atrTitle = period && method ? `ATR(${period}) ${method.toUpperCase()}` : "ATR";
  $("context").replaceChildren(
    fact("Alinhamento H1", alignment, alignment === "against" ? "negative" : alignment === "aligned" ? "positive" : ""),
    fact(atrTitle, price(data?.volatility?.atr14_m15)),
    fact("Entrada de referência", price(ref?.price)),
    fact("Base", ref?.basis, ref?.basis === "last_close_m15_fallback" ? "gold" : ""),
    fact("R:R · T1 / T2", rr("T1") + " / " + rr("T2")),
    fact("Risco de notícia", show(risk) + " / 5", risk > 3 ? "negative" : ""),
  );
  controls();
  decisionContext(data);
  cards(data);
  checks();
  channelGuidance(data);
  if (!$("manual").hidden) renderManualPreview();
}

function loadDossier() {
  if (recording) return;
  $("prepare").disabled = true;
  return load("dossier", async () => {
    setChartBusy(1);
    try {
      const result = await queryDossier();
      const { price_source, asof_utc } = result.data;
      const period = tf;
      const options = atrOptions(result.data.volatility);
      try {
        const primary = queryBars(price_source, asof_utc, period, options);
        const aux = period === "M15" ? Promise.resolve(undefined)
          : queryBars(price_source, asof_utc, "M15", options).catch(() => undefined);
        const [chart, m15] = await Promise.all([primary, aux]);
        return { result, chart, m15 };
      } catch (error) {
        return { result, barsError: message(error) };
      }
    } finally {
      setChartBusy(-1);
    }
  }, ({ result, chart, m15, barsError }) => {
    requests.delete("dossier");
    renderDossier(result);
    if (!chart) return clearChart(barsError);
    drawBars(chart);
    if (m15) sparkline(m15.points, m15.data.bars);
  }, error => {
    requests.delete("dossier");
    renderDossier();
    $("dossierError").textContent = error;
  });
}

// Sem correspondência exata, somente fatos do motor. Os limites seguem config/gate.yaml v2.
function linkedVerdict() {
  return verdictAccessDenied ? undefined : recent.find(v => v.dossier_id === dossier?.dossier_id &&
    v.gate.version === "gate.fimathe.v2" && !superseded(v));
}

function checks() {
  const f = dossier?.fimathe;
  const linked = linkedVerdict();
  const openVerdict = findOpenVerdict();
  const openTrade = id => {
    $("verdicts").open = true;
    openDetail(id);
  };
  $("openActiveTrade").hidden = !openVerdict;
  $("openActiveTrade").onclick = openVerdict ? () => openTrade(openVerdict.verdict_id) : null;
  const otherOpen = knownOpen() ? openVerdicts.filter(v =>
    v.verdict_id !== openVerdict?.verdict_id && isOpenExecution(v)) : [];
  $("orphanOpen").hidden = !knownOpen() || (!otherOpen.length && !openTruncated);
  $("orphanOpen").replaceChildren(...otherOpen.map(v => {
    const displayedPlanId = f?.marking?.plan_id;
    const isSamePlan = known(displayedPlanId) && known(v.plan_id) && v.plan_id === displayedPlanId;
    const compatible = !dossier || sourceCompatible(dossier, v);
    const inactive = dossier?.management?.reasons?.includes("plan_not_active") ||
      (known(activePlan?.status) && activePlan.status !== "active");
    const title = !isSamePlan ? "Operação aberta fora deste plano" : openVerdict
      ? "Outra posição aberta neste plano" : "Operação aberta neste plano" + (inactive ? " (inativo)" : "");
    const plan = isSamePlan ? "" : known(v.plan_id) ? " · plano " + v.plan_id : " · sem plano / manual";
    const button = node("button", title + " · " + v.verdict_id + " (" + sideLabel(v.side) + plan + ")", "link-chip");
    button.type = "button";
    if (!compatible) button.textContent += " · fonte " + v.price_source + " ≠ " + dossier.price_source + " · stop não monitorado";
    else if (dossier && positionMetrics(dossier, v, { ownStopOnly: true }).stopBreached)
      button.textContent += " · ! Stop ultrapassado";
    if (openVerdict && isSamePlan && compatible) {
      const group = node("div", "", "position-links");
      button.textContent += " — acompanhar";
      button.onclick = () => { selectedOpenId = v.verdict_id; checks(); };
      const journal = node("button", "Diário", "link-chip");
      journal.type = "button";
      journal.onclick = () => openTrade(v.verdict_id);
      group.append(button, journal);
      return group;
    }
    button.onclick = () => openTrade(v.verdict_id);
    return button;
  }));
  if (openTruncated && !verdictAccessDenied)
    $("orphanOpen").prepend(node("small", "Lista de abertas limitada a 100 — confira o Diário", "gold"));
  if (dossier) {
    decisionContext(dossier, openVerdict);
    if (!recording && dossier) countdown();
    renderPermanence(dossier, openVerdict);
  } else {
    sessionStep(undefined, openVerdict);
    renderProgress(undefined, openVerdict);
  }
  $("opJournalNote").textContent = journalNote(linked, openVerdict);
  if (chartLoaded && dossier) setLevels(dossier.fimathe, dossier.flow.vwap.value, registeredLevels(dossier, openVerdict));
  if (verdicts.length) renderVerdictRows();
  syncSelectedDetail();
  decision(linked, openVerdict);
  const conditions = gateConditions(f, linked?.answers, linked?.side ?? f?.side_resolved);
  renderConditions(conditions, linked);
}

function requiresPass(f) {
  return ["buy_armed", "sell_armed", "waiting", "no_cr", "invalidated"].includes(f.state) ||
    f.state_detail?.invalidated === true;
}

function gateConditions(f, answers, side) {
  const risk = dossier?.calendar.news_risk.score_1_5;
  const late = f?.consumed.late_flag;
  const triggered = f && f.state === side + "_triggered" && f.state_detail.invalidated !== true;
  return [
    ["action_enter_p", "Ação enter · p ≥ 70%", answers && answers.action.answer === "enter" && answers.action.p >= 0.70],
    ["cr_valid", "CR válido", answers ? answers.cr_valid.answer === "yes" : f?.cr.checks.high_gt_low],
    ["closed_beyond_zn", "Fechamento além do gatilho", answers ? answers.closed_beyond_zn.answer === "yes" : f?.trigger.occurred],
    ["with_50_context", "Contexto de 50%", answers ? answers.with_50_context.answer === "yes" : f?.last_close_vs_50.confirms_side],
    ["late_no", "Sem atraso", answers ? answers.late.answer === "no" : known(late) ? !late : undefined],
    ["news_risk_max", "Risco de notícia ≤ 3", answers ? answers.news_risk.score <= 3 : Number.isFinite(risk) ? risk <= 3 : undefined],
    ["state_triggered_same_side", "Gatilho no mesmo lado", triggered],
    ["stop_suggestion_present", "Stop sugerido", f && Number.isFinite(f.stop_suggestion.price)],
  ];
}

function renderConditions(conditions, linked) {
  $("origin").textContent = linked ? linked.verdict_id : "Fatos do dossiê M15";
  $("checks").replaceChildren(...conditions.map(([code, label, value]) => {
    const li = node("li", label, "line");
    li.title = code;
    const status = value === true ? "Sim" : value === false ? "Não" : "Pendente";
    li.append(node("span", status, "end " + (value === true ? "positive" : value === false ? "" : "muted")));
    return li;
  }));
}

function renderList(id, items, empty, describe, warning) {
  $(id).replaceChildren(...items.map(item => {
    const [title, subtitle] = describe(item);
    const li = node("li", title);
    li.append(node("small", subtitle));
    return li;
  }));
  if (warning) $(id).prepend(node("li", warning, "gold"));
  else if (!items.length) $(id).append(node("li", empty, "muted"));
}

function weekRange(week) {
  const [year, number] = week.split("-W").map(Number);
  const jan4 = new Date(Date.UTC(year, 0, 4));
  const monday = jan4.getTime() + ((number - 1) * 7 - (jan4.getUTCDay() + 6) % 7) * 86400000;
  const day = offset => new Date(monday + offset * 86400000).toLocaleDateString("pt-BR",
    { day: "2-digit", month: "2-digit", timeZone: "UTC" });
  return day(0) + "–" + day(6) + " UTC";
}

function renderFilters(comparison) {
  const box = $("filterSummary");
  box.replaceChildren();
  if (!comparison) return;
  box.append(node("h3", "Filtros experimentais · entradas registradas"),
    node("small", "Simulação mecânica por fonte · sem pass ou espera. Base elegível de cada filtro. " +
      "Excluídas valem 0 R por oportunidade. Desconhecidas ficam fora. Mínimo de " + comparison.minimum + " mantidas. " +
      "DI compara a pressão com o lado da entrada, sem corte de ADX."));
  const labels = { atr: "ATR", rvol: "RVOL", atr_rvol: "ATR + RVOL", h1: "H1 duplo",
    di_m15: "DI M15", di_h1: "DI H1", di_h4: "DI H4", di_h1_h4: "DI H1 + H4" };
  const sources = Object.entries(comparison.by_source ?? {});
  if (!sources.length) box.append(node("small", "Sem entradas avaliáveis."));
  for (const [source, groups] of sources) {
    const grid = node("div", "", "filter-grid");
    box.append(node("h3", source), grid);
    for (const [key, g] of Object.entries(groups)) {
      const item = node("article", "");
      item.append(node("b", labels[key] + (g.status === "ok" ? "" : " · Inconclusiva")),
        node("small", g.n_eligible + " elegíveis · " + g.n_kept + " mantidas · " +
          g.n_excluded + " excluídas · " + g.n_unknown + " desconhecidas"),
        node("small", "R médio da base " + observationNumber(g.base_avg_r) + " · R/entrada " +
          observationNumber(g.avg_r_per_entry) + " · R/oportunidade " + observationNumber(g.avg_r_per_opportunity)));
      grid.append(item);
    }
  }
}

function weekly(data) {
  renderFilters(data?.enter_filters);
  $("download").disabled = !data;
  $("period").textContent = data ? " · " + data.week : "";
  $("reportError").textContent = "";
  $("week").textContent = data ? `${data.week} · ${weekRange(data.week)} · Horizonte ${data.horizon_h} h · ${data.totals.verdicts} vereditos` : "—";
  if (data) $("week").textContent += " · enter " + show(data.totals.enter) + " · wait_retest " +
    show(data.totals.wait_retest) + " · pass " + show(data.totals.pass);
  if (data?.excluded) $("week").textContent += " · pendentes " + show(data.excluded.pending) +
    " · indisponíveis " + show(data.excluded.unavailable);
  $("buckets").replaceChildren();
  $("pairSummary").replaceChildren();
  const paired = data?.manual_vs_mechanical, opp = data?.opportunity_summary;
  if (paired && opp) {
    $("pairSummary").append(node("strong", "Simulação mecânica · " + opp.n_opportunities + " oportunidades · média "
      + price(opp.avg_r_per_opportunity) + " R (pass/espera = 0 R) · " + opp.status));
    for (const [label, group] of Object.entries({ Total: paired, ...paired.by_target_label })) {
      $("pairSummary").append(node("small", "Executadas · " + label + " · " + group.n_paired + "/" + group.n_executed
        + " pares · manual " + price(group.avg_manual_r) + " R · mecânico " + price(group.avg_mechanical_r_paired)
        + " R · diferença " + price(group.avg_delta_r) + " R · " + group.status));
    }
  }
  if (!data) return;
  for (const warning of data.warnings ?? []) $("pairSummary").append(node("small", warning, "gold"));
  const groups = [
    ...(data.enter_all ? [["enter", data.enter_all]] : []),
    ...data.enter_by_probability.map(group => [group.bucket, group]),
    ...Object.entries(data.enter_by_target_label),
    ["pass + wait_retest", data.passes],
    ...Object.entries(data.enter_by_liquidity_session ?? {}).map(([k, g]) => [sessions[k], g]),
    ...Object.entries(data.enter_by_htf_alignment ?? {}).map(([k, g]) => [({
      aligned_d1_h4: "D1 e H4 alinhados", d1_aligned_h4_against: "D1 alinhado · H4 contra",
      d1_against: "D1 contra", unknown: "Macro sem histórico",
    })[k], g]),
    ...Object.entries(data.enter_by_volume_regime).map(([k, g]) => ["Volume · " + volumes[k], g]),
    ...Object.entries(data.enter_by_volatility_regime).map(([k, g]) => ["Volatilidade · " + volatility[k], g]),
  ];
  for (const [name, g] of groups) {
    const sample = (key, value) => rate(value) + (known(g[key]) && g[key] !== g.n ? " · " + key + "=" + g[key] : "");
    const inconclusive = ["T1", "T2"].filter(t => g["status_" + t.toLowerCase()] === "inconclusive");
    const status = g.status === "inconclusive" ? "Inconclusiva" : "OK";
    const label = inconclusive.length ? status + " (" + inconclusive.join("/") + " inconcl.)" : status;
    const tr = row(name, g.n, sample("n_t1", g.green_rate), sample("n_t2", g.green_t2_rate), price(g.avg_r), label);
    tr.children[5].title = "n=" + show(g.n) + " · n_t1=" + show(g.n_t1) + " · n_t2=" + show(g.n_t2);
    $("buckets").append(tr);
  }
}

$("download").onclick = async () => {
  const generation = sessionGeneration;
  try {
    const md = await api("calibration/weekly.md");
    if (generation !== sessionGeneration) return;
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([md], { type: "text/markdown;charset=utf-8" }));
    a.download = "calibracao-semanal.md";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    $("reportError").textContent = "";
  } catch (error) {
    if (generation !== sessionGeneration) return;
    $("reportError").textContent = message(error);
  }
};

function isStaleOpenRow(v) {
  return openLoaded && !openTruncated && isOpenExecution(v) &&
    !openVerdicts.some(o => o.verdict_id === v.verdict_id);
}

function renderVerdictRows() {
  const rows = verdicts.map(canonicalVerdict);
  const staleIds = [];
  $("rows").replaceChildren(...rows.map(v => {
    const link = node("button", v.verdict_id, "link");
    link.title = v.verdict_id;
    link.onclick = () => openDetail(v.verdict_id);
    const stale = isStaleOpenRow(v);
    if (stale) staleIds.push(v.verdict_id);
    const action = v.action === "wait_retest" ? "Aguardar reteste" : v.action === "pass" ? "Passar"
      : v.action !== "enter" ? v.action : superseded(v) ? "Substituída"
      : !v.executed ? "Pendente" : known(v.closed_at) || known(v.close_price) || known(v.manual_result_r)
        ? "Fechada" : stale ? "Atualizando…" : "Aberta";
    const entry = row(link, brt(v.created_at), sideLabel(v.side), action, rate(v.answers.action.p),
      superseded(v) ? "Substituído" : v.gate.passed ? "Aprovado" : "Reprovado", price(v.manual_result_r));
    if (Number.isFinite(v.manual_result_r)) {
      entry.children[6].className = "has-result" + (v.manual_result_r === 0 ? "" : v.manual_result_r > 0 ? " positive" : " negative");
    }
    return entry;
  }));
  if (!rows.length) {
    const empty = row("Nenhum veredito nesta seleção.");
    empty.firstChild.colSpan = 7;
    $("rows").append(empty);
  }
  const unretried = staleIds.filter(id => !retriedStaleRows.has(id));
  if (unretried.length) {
    for (const id of unretried) retriedStaleRows.add(id);
    return loadVerdicts(false);
  }
}

function renderVerdicts(data, seq, retry = true) {
  verdicts = reconcilePartial(data.verdicts, seq, retry);
  if ($("filter").value === "all") {
    recent = verdicts.filter(v => !isStaleOpenRow(v));
    verdictLookupFailed = false;
  } else {
    recent = recent.map(old => old.superseded_by.length ? old :
      verdicts.find(v => v.verdict_id === old.verdict_id) ?? old).filter(v => !isStaleOpenRow(v));
  }
  $("verdictError").textContent = "";
  $("history").textContent = `${verdicts.length} na lista`;
  const pendingRetry = renderVerdictRows();
  checks();
  return pendingRetry;
}

function verdictFailure() {
  recent = [];
  verdictLookupFailed = true;
  checks();
}

function loadRecentVerdicts() {
  const seq = ++verdictSeq;
  return load("recent", () => api("verdicts?limit=20&order=desc"),
    data => {
      recent = reconcilePartial(data.verdicts, seq).filter(v => !isStaleOpenRow(v));
      verdictLookupFailed = false;
      checks();
    }, verdictFailure);
}

function loadOpenVerdicts(retry = true) {
  if (!key || verdictAccessDenied) return;
  const seq = ++verdictSeq;
  return load("openVerdicts", () => api("verdicts?open_only=true&limit=101&order=desc"),
    data => {
      const { stale, staleConflict, needsOpenRefresh } = reconcileVerdicts(data.verdicts, { fromOpenQuery: true, seq });
      checks();
      if ((stale || staleConflict || needsOpenRefresh) && retry) return loadOpenVerdicts(false);
    },
    () => { openLookupFailed = true; checks(); });
}

function loadVerdicts(retry = true) {
  if (retry) retriedStaleRows.clear();
  if (!key || verdictAccessDenied) return;
  const filter = $("filter").value;
  if (filter === "all") requests.delete("recent");
  const query = filter === "all" ? "" : "&action=" + encodeURIComponent(filter);
  const seq = ++verdictSeq;
  return load("verdicts", () => api("verdicts?limit=20&order=desc" + query), data => renderVerdicts(data, seq, retry), error => {
    verdicts = [];
    requests.delete("recent");
    verdictFailure();
    $("rows").replaceChildren();
    $("history").textContent = "Lista indisponível";
    $("verdictError").textContent = error;
  });
}

let selected;
const patchFields = ["executed", "fill_price", "close_price", "closed_at", "manual_result_r"];
function valueOf(v, name) {
  if (!known(v[name])) return "";
  return name === "closed_at" ? localInput(v[name]) : String(v[name]);
}

function updateResultPreview() {
  const preview = $("resultPreview");
  preview.textContent = "";
  preview.className = "";
  if (!selected) return;
  const fill = field("result", "fill_price");
  const exit = field("result", "close_price");
  const fillPrice = fill.value !== "" && Number.isFinite(fill.valueAsNumber) ? fill.valueAsNumber : selected.fill_price;
  const entry = Number.isFinite(fillPrice) ? fillPrice : selected.entry;
  const stop = Number.isFinite(selected.stop) ? selected.stop : undefined;
  const close = exit.value !== "" && Number.isFinite(exit.valueAsNumber) ? exit.valueAsNumber : undefined;
  const dir = selected.side === "buy" ? 1 : selected.side === "sell" ? -1 : 0;
  if (!dir || !Number.isFinite(entry) || !Number.isFinite(stop) || !Number.isFinite(close)) return;
  const risk = dir * (entry - stop);
  if (risk <= 0) return;
  const clean = v => Math.abs(v) < 0.005 ? 0 : v;
  const usd = clean(dir * (close - entry));
  const r = clean(usd / risk);
  const signedR = (r > 0 ? "+" : r < 0 ? "-" : "") + price(Math.abs(r)) + "R";
  const signedUsd = (usd > 0 ? "+US$ " : usd < 0 ? "-US$ " : "US$ ") + price(Math.abs(usd));
  preview.textContent = "R calculado pela saída: " + signedR + " (" + signedUsd + " em 0,01 lote)";
  preview.textContent += Number.isFinite(fillPrice) ? " · base: entrada real" : " · base: entrada de referência";
  const manualR = field("result", "manual_result_r");
  if (manualR.value !== "" && Number.isFinite(manualR.valueAsNumber) && Math.abs(manualR.valueAsNumber - r) >= 0.1 - 1e-12)
    preview.textContent += " · difere do R manual";
  preview.className = r > 0 ? "positive" : r < 0 ? "negative" : "";
}

$("result").oninput = updateResultPreview;

function resetCorrection() {
  $("correctForm").hidden = true;
  $("correctForm").reset();
  delete $("correctExecuted").dataset.initial;
  delete $("correctExecuted").dataset.needsReview;
  syncCorrectFill();
}

function showDetail(v) {
  selected = v;
  renderFrozenFacts(v.observation);
  $("detail").hidden = false;
  $("selected").textContent = v.verdict_id + " · " + v.action + " · " + show(v.side);
  $("summary").textContent = `Entrada ${price(v.entry)} · Stop ${price(v.stop)} · Alvo ${price(v.target)} · ` +
    (v.gate.passed ? "Gate aprovado" : "Falhas · " + v.gate.failed_conditions.join(", "));
  $("json").textContent = JSON.stringify(v, null, 2);
  for (const name of patchFields) {
    const input = field("result", name);
    input.value = valueOf(v, name);
    input.dataset.initial = input.value;
  }
  updateResultPreview();
  const locked = superseded(v);
  $("correctOpen").hidden = !canWrite() || locked;
  resetCorrection();
  $("correctExecWrap").hidden = v.action !== "enter";
  $("result").inert = locked;
  $("result").querySelector("button").disabled = locked;
  $("resultStatus").textContent = locked ? "Veredito substituído por " + supersededList(v).join(", ") + " — edição desativada." : "";
}

function closeDetail() {
  requests.delete("detail");
  requests.delete("detailSync");
  $("detail").hidden = true;
  $("correctOpen").hidden = true;
  resetCorrection();
  delete $("result").dataset.stale;
  selected = undefined;
  renderFrozenFacts();
  updateResultPreview();
}

function openDetail(id, retry = true) {
  if (retry) {
    retriedStaleDetails.clear();
    retriedStaleOpenSync.clear();
  }
  closeDetail();
  $("verdictError").textContent = "Carregando detalhe…";
  const seq = ++verdictSeq;
  return load("detail", () => api("verdicts/" + encodeURIComponent(id)), v => {
    $("verdictError").textContent = "";
    const prev = verdictCache.get(id);
    const contradicted = (closedVerdictIds.has(id) && !isIrreversiblyClosed(v)) ||
      (supersededVerdicts.has(id) && !v.superseded_by?.length) || Boolean(prev && seq < prev.seq);
    const [display] = reconcilePartial([v], seq);
    checks();
    if (retry && (seq < verdictMutationSeq || contradicted)) return openDetail(id, false);
    showDetail(display);
    if (contradicted) $("resultStatus").textContent += " Detalhe desatualizado — recarregue o Diário.";
    if (isStaleOpenRow(display)) syncSelectedDetail();
    $("detail").scrollIntoView({ block: "nearest" });
  }, error => { $("verdictError").textContent = error; });
}

function refreshSelectedDetail(id) {
  retriedStaleDetails.add(id);
  const seq = ++verdictSeq;
  return load("detailSync", () => api("verdicts/" + encodeURIComponent(id)), async v => {
    reconcilePartial([v], seq, false);
    const stillStale = () => selected?.verdict_id === id && isStaleOpenRow(canonicalVerdict(selected));
    if (stillStale()) {
      if (!retriedStaleOpenSync.has(id)) {
        retriedStaleOpenSync.add(id);
        await loadOpenVerdicts(false);
      }
      if (stillStale())
        $("resultStatus").textContent = "Divergência persistente entre detalhe e posições abertas — recarregue o Diário antes de salvar.";
    }
    checks();
  }, error => {
    if (selected?.verdict_id === id && isStaleOpenRow(selected))
      $("resultStatus").textContent = "Não foi possível sincronizar o detalhe (" + error + ") — recarregue o Diário antes de salvar.";
  });
}

function syncSelectedDetail() {
  if (!selected || $("detail").hidden) return;
  const canon = canonicalVerdict(selected);
  const stale = isStaleOpenRow(canon);
  const wasStale = $("result").dataset.stale === "true";
  if (stale) {
    $("result").dataset.stale = "true";
    $("result").querySelector("button").disabled = true;
    $("correctOpen").hidden = true;
    if (!wasStale || !retriedStaleDetails.has(canon.verdict_id))
      $("resultStatus").textContent = "Registro divergente das posições abertas — sincronizando detalhe…";
    if (!retriedStaleDetails.has(canon.verdict_id)) refreshSelectedDetail(canon.verdict_id);
  } else if (wasStale) {
    delete $("result").dataset.stale;
    $("resultStatus").textContent = "Detalhe sincronizado — revise antes de salvar.";
  }
  if (stale === wasStale && JSON.stringify(canon) === JSON.stringify(selected)) return;
  const prevFill = selected.fill_price;
  selected = canon;
  renderFrozenFacts(canon.observation);
  $("summary").textContent = `Entrada ${price(canon.entry)} · Stop ${price(canon.stop)} · Alvo ${price(canon.target)} · ` +
    (canon.gate.passed ? "Gate aprovado" : "Falhas · " + canon.gate.failed_conditions.join(", "));
  $("json").textContent = JSON.stringify(canon, null, 2);
  let externalEdit = false;
  for (const name of patchFields) {
    const input = field("result", name);
    const next = valueOf(canon, name);
    if (input.value === input.dataset.initial) {
      input.value = input.dataset.initial = next;
    } else if (next !== input.dataset.initial) {
      input.dataset.initial = next;
      externalEdit = true;
    }
  }
  updateResultPreview();
  const locked = superseded(canon);
  $("result").inert = locked;
  $("result").querySelector("button").disabled = locked || stale;
  if (locked) {
    $("correctOpen").hidden = true;
    resetCorrection();
    $("resultStatus").textContent = "Veredito substituído por " + supersededList(canon).join(", ") + " — edição desativada.";
    return;
  }
  $("correctOpen").hidden = !canWrite() || stale;
  const exec = $("correctExecuted");
  const nextExec = String(canon.executed === true);
  if (!$("correctForm").hidden && nextExec !== exec.dataset.initial) {
    if (exec.value === exec.dataset.initial) {
      exec.value = nextExec;
      syncCorrectFill(true);
    } else exec.dataset.needsReview = "true";
    exec.dataset.initial = nextExec;
    if (!stale) $("resultStatus").textContent = "Execução atualizada externamente — revise antes de confirmar.";
  } else if (!stale && !$("correctForm").hidden && !samePrice(prevFill, canon.fill_price) && Number.isFinite(canon.fill_price)) {
    syncCorrectFill(true);
    $("resultStatus").textContent = "Entrada real atualizada para " + price(canon.fill_price) + " — revise antes de confirmar.";
  } else if (!stale && externalEdit) {
    $("resultStatus").textContent = "Registro atualizado externamente — revise antes de salvar.";
  }
}

$("dismiss").onclick = closeDetail;
$("filter").onchange = () => {
  closeDetail();
  if (verdictAccessDenied) return;
  retriedStaleRows.clear();
  retriedStaleDetails.clear();
  recent = [];
  verdictLookupFailed = false;
  checks();
  loadVerdicts();
  loadOpenVerdicts();
  if ($("filter").value !== "all") loadRecentVerdicts();
};
$("result").onsubmit = async event => {
  event.preventDefault();
  if (!canWrite()) return;
  const original = selected;
  if (!original || superseded(original)) return;
  const patch = {};
  for (const name of patchFields) {
    const input = field("result", name);
    const value = input.value;
    if (value === "" || value === input.dataset.initial) continue;
    if (name === "executed") patch.executed = value === "true";
    else if (name === "closed_at") patch.closed_at = value + "-03:00";
    else patch[name] = input.valueAsNumber;
  }
  const finalExecuted = patch.executed ?? original.executed;
  const hasRealData = ["fill_price", "close_price", "closed_at", "manual_result_r"].some(name =>
    known(patch[name] ?? original[name]));
  if (hasRealData && finalExecuted !== true) {
    $("resultStatus").textContent = "Marque Executado = Sim para manter preços ou resultado.";
    return;
  }
  if (isStaleOpenRow(original)) return;
  if (!Object.keys(patch).length) {
    $("resultStatus").textContent = "Preencha um campo com o novo resultado.";
    return;
  }
  const button = $("result").querySelector("button");
  button.disabled = true;
  $("resultStatus").textContent = "Salvando…";
  const generation = sessionGeneration;
  try {
    const saved = await api("verdicts/" + encodeURIComponent(original.verdict_id), patch);
    if (generation !== sessionGeneration) return;
    savedVerdict(saved);
    if (selected?.verdict_id === original.verdict_id) {
      showDetail(saved);
      if (!$("result").inert) $("resultStatus").textContent = "Resultado salvo.";
    }
    await Promise.all([loadVerdicts(), loadOpenVerdicts(), $("filter").value !== "all" && loadRecentVerdicts(),
      $("weekly").open && loadWeekly()]);
  } catch (error) {
    if (generation === sessionGeneration && selected?.verdict_id === original.verdict_id)
      $("resultStatus").textContent = message(error);
  } finally {
    button.disabled = $("result").inert || Boolean(selected && isStaleOpenRow(selected));
  }
};

function syncCorrectFill(preserveChoice = false) {
  const keep = !$("correctForm").hidden && selected?.action === "enter" &&
    Number.isFinite(selected.fill_price) && $("correctExecuted").value === "true";
  const wasVisible = !$("correctFillWrap").hidden;
  $("correctFillWrap").hidden = !keep;
  $("correctFillValue").textContent = keep ? price(selected.fill_price) : "";
  if (!keep) $("correctKeepFill").checked = false;
  else if (!preserveChoice || !wasVisible) $("correctKeepFill").checked = true;
}

$("correctExecuted").onchange = () => syncCorrectFill();
$("correctOpen").onclick = () => {
  if (!canWrite() || !selected) return;
  const v = canonicalVerdict(selected);
  syncSelectedDetail();
  if (superseded(v) || isStaleOpenRow(v)) return;
  $("correctForm").hidden = false;
  $("correctExecuted").value = String(v.executed === true);
  $("correctExecuted").dataset.initial = $("correctExecuted").value;
  delete $("correctExecuted").dataset.needsReview;
  syncCorrectFill();
  $("correctNotes").focus();
};
$("cancelCorrect").onclick = () => {
  resetCorrection();
};
$("correctForm").onsubmit = async event => {
  event.preventDefault();
  if (!canWrite() || !selected || $("submitCorrect").disabled) return;
  const v = canonicalVerdict(selected);
  const exec = $("correctExecuted");
  const review = exec.dataset.needsReview === "true" || String(v.executed === true) !== exec.dataset.initial;
  const prevFillHidden = $("correctFillWrap").hidden;
  const prevFillText = $("correctFillValue").textContent;
  if (JSON.stringify(v) !== JSON.stringify(selected)) syncSelectedDetail();
  if (superseded(v) || isStaleOpenRow(v)) return;
  if (review) {
    exec.dataset.initial = String(v.executed === true);
    delete exec.dataset.needsReview;
    syncCorrectFill(true);
    $("resultStatus").textContent = "Execução atualizada externamente — revise antes de confirmar.";
    return;
  }
  if (v.action === "enter" && $("correctExecuted").value === "true" &&
      Number.isFinite(v.fill_price) && (prevFillHidden || prevFillText !== price(v.fill_price))) {
    syncCorrectFill(true);
    $("resultStatus").textContent = "Entrada real atualizada para " + price(v.fill_price) + " — revise antes de confirmar.";
    return;
  }
  const reason = $("correctNotes").value.trim();
  if (!reason) return;
  const { dossier_id, side, answers, gate, target_label, override, entry, stop, target } = v;
  const prefix = "[Correção de " + v.verdict_id + "] " + reason;
  const body = { dossier_id, side, answers, gate, target_label, override, entry, stop, target,
    supersedes: v.verdict_id, executed: v.action === "enter" && $("correctExecuted").value === "true",
    notes: (prefix + (v.notes ? "\n" + v.notes : "")).slice(0, 4000) };
  if (body.executed && Number.isFinite(v.fill_price) && $("correctKeepFill").checked)
    body.fill_price = v.fill_price;
  $("submitCorrect").disabled = true;
  const generation = sessionGeneration;
  try {
    const saved = await api("verdicts", { method: "POST", body });
    if (generation !== sessionGeneration) return;
    savedVerdict({ ...body, action: v.action, plan_id: v.plan_id, price_source: v.price_source, ...saved }, v.verdict_id);
    await Promise.all([loadVerdicts(), loadOpenVerdicts(), $("weekly").open && loadWeekly(),
      selected?.verdict_id === v.verdict_id && openDetail(saved.verdict_id)]);
    if (generation === sessionGeneration && selected?.verdict_id === saved.verdict_id && !superseded(selected)) {
      const warning = isStaleOpenRow(selected) ? " " + $("resultStatus").textContent : "";
      $("resultStatus").textContent = "Correção registrada · " + saved.verdict_id +
        " (substituiu " + v.verdict_id + ") — confira o estado abaixo." + warning;
    }
  } catch (error) {
    if (generation === sessionGeneration && selected?.verdict_id === v.verdict_id)
      $("resultStatus").textContent = message(error);
  } finally {
    $("submitCorrect").disabled = false;
  }
};

let reloading = false;
let recording = false, sending = false, planBusy = false;
let pendingPlan, displayedQuery;
const canWrite = () => Boolean(key && healthData && !verdictAccessDenied);
function controls() {
  const allowed = canWrite();
  $("correctOpen").hidden = !allowed || !selected || superseded(selected) || isStaleOpenRow(selected);
  if (!allowed && !$("correctForm").hidden) resetCorrection();
  $("journal").hidden = $("result").hidden = !allowed;
  $("savePlan").hidden = !allowed || recording;
  const canClose = allowed && !recording && known(dossier?.fimathe?.marking?.plan_id)
    && !dossier?.management?.reasons?.includes("plan_not_active");
  $("closePlan").hidden = !canClose;
  $("closeControls").hidden = !canClose || !pendingPlan?.id;
  $("planConfirm").hidden = !allowed || !pendingPlan || recording;
  $("prepare").disabled = !allowed || !dossier || recording || reloading || planBusy || requests.has("dossier");
  $("prepare").hidden = recording;
  $("manual").inert = recording || planBusy;
  $("edit").disabled = !key || recording || planBusy;
  $("closePlan").disabled = $("cancelPlan").disabled = planBusy;
  $("confirmPlan").disabled = planBusy || !pendingPlan?.openIds;
  $("frozen").hidden = !recording && !reloading;
  $("frozen").textContent = reloading ? "Atualizando dados atuais…" : "Dossiê congelado · atualização suspensa";
  $("interval").disabled = recording || reloading;
  $("refresh").disabled = recording || reloading || refreshing;
}

function openIds(planId) {
  return positionsForPlan(planId).map(v => v.verdict_id).sort();
}

async function planOpenIds(target) {
  if (!target) return openIds(target);
  const data = await api("fimathe/plans/" + encodeURIComponent(target) + "/open-verdicts");
  return data.verdict_ids.sort();
}

async function showPlan(action) {
  const generation = sessionGeneration;
  pendingPlan = action;
  controls();
  if (!action) return;
  $("planWarning").textContent = "Consultando posições abertas…";
  $("confirmPlan").disabled = true;
  try {
    const ids = await planOpenIds(action.id ?? action.previous);
    if (generation !== sessionGeneration || action !== pendingPlan) return;
    action.openIds = ids;
  } catch (error) {
    if (generation !== sessionGeneration || action !== pendingPlan) return;
    showPlan();
    $("planStatus").textContent = "Posições abertas desatualizadas. " + message(error);
    return;
  }
  controls();
  $("planWarning").textContent = action.id ? "Fechar plano " + action.id + " · " + action.body.reason + "?"
    : "Salvar " + sideLabel(action.body.side) + (action.body.geometry_mode === "zn_on_breakout_side" ? " · Reversão" : " · Tendência")
      + " · CR " + action.body.cr_low + " – " + action.body.cr_high
      + " a partir de agora? " + (action.previous ? "Substituirá " + action.previous : "Sem plano a substituir.");
  if (action.openIds.length) $("planWarning").textContent += " Atenção: " +
    (action.openIds.length === 1 ? "operação aberta " + action.openIds[0] + " continuará pendente"
      : action.openIds.length > 5 ? action.openIds.length + " operações abertas continuarão pendentes"
      : "operações abertas " + action.openIds.join(", ") + " continuarão pendentes") +
    " no Diário até você registrar o fechamento.";
  if (!action.id && dossier?.fimathe?.trigger?.occurred === true)
    $("planWarning").textContent += " Canal consultado já tem gatilho; o plano salvo começa agora (pode voltar para waiting).";
  if (!action.id && fallback && healthData?.price_source)
    $("planWarning").textContent += " Atenção: plano será fixado na fonte fallback (" + healthData.price_source + ").";
  const { opposite } = action;
  if (opposite) $("planWarning").textContent += " Atenção: plano ativo do lado oposto (" +
    sideLabel(opposite.side) + " · " + opposite.plan_id + ") continuará ativo em segundo plano.";
}

async function activePlans(side) {
  const { plans } = await api("fimathe/plans");
  const serverNow = Date.parse(healthData?.time_utc ?? dossier?.asof_utc) + (Date.now() - sourceStart);
  const active = plans.filter(p => p.status === "active" &&
    (!known(p.valid_until) || Date.parse(p.valid_until) > serverNow));
  return { previous: active.find(p => p.side === side)?.plan_id, opposite: active.find(p => p.side !== side) };
}

$("savePlan").onclick = async () => {
  if (!canWrite() || recording || planBusy || !$("manual").reportValidity()) return;
  const { cr_low, cr_high, side, geometry_mode } = Object.fromEntries(new FormData($("manual")));
  if (+cr_low >= +cr_high) {
    $("planStatus").textContent = "O CR superior precisa ser maior que o inferior.";
    return;
  }
  planBusy = true;
  showPlan();
  $("planStatus").textContent = "";
  const generation = sessionGeneration;
  try {
    const plans = await activePlans(side);
    if (generation !== sessionGeneration) return;
    await showPlan({ ...plans, body: { cr_mode: "manual", cr_low: +cr_low, cr_high: +cr_high, side, geometry_mode } });
  } catch (error) {
    if (generation !== sessionGeneration) return;
    $("planStatus").textContent = message(error);
  } finally {
    planBusy = false;
    controls();
  }
};
$("manual").oninput = () => { showPlan(); renderManualPreview(); };
$("closeReason").onchange = () => {
  if (pendingPlan?.id) return showPlan({ id: pendingPlan.id, body: { reason: $("closeReason").value } });
};
$("cancelPlan").onclick = () => showPlan();
$("closePlan").onclick = () => {
  const id = dossier?.fimathe.marking.plan_id;
  if (canWrite() && !recording && !planBusy && known(id)) {
    $("planStatus").textContent = "";
    return showPlan({ id, body: { reason: $("closeReason").value } });
  }
};
$("confirmPlan").onclick = async () => {
  if (!canWrite() || !pendingPlan?.openIds || recording || planBusy) return;
  const action = pendingPlan;
  const { id, body, previous } = action;
  const generation = sessionGeneration;
  async function reviewOpen(refresh = true) {
    if (generation !== sessionGeneration) return;
    const next = { ...action, openIds: undefined };
    await showPlan(next);
    if (generation !== sessionGeneration || next !== pendingPlan) return;
    $("planStatus").textContent = "As posições abertas mudaram. Revise e confirme novamente.";
    if (refresh) return loadOpenVerdicts(false);
  }
  async function reviewChange(current) {
    if (generation !== sessionGeneration) return;
    const next = { ...current, body };
    await showPlan(next);
    if (generation !== sessionGeneration || next !== pendingPlan) return;
    $("planStatus").textContent = "O plano ativo mudou. Revise e confirme novamente.";
  }
  planBusy = true;
  controls();
  try {
    if (!id) {
      const current = await activePlans(body.side);
      if (generation !== sessionGeneration) return;
      if (action !== pendingPlan) return;
      if (current.previous !== previous || current.opposite?.plan_id !== action.opposite?.plan_id)
        return reviewChange(current);
    }
    try {
      const startMutationSeq = verdictMutationSeq;
      const startSeq = ++verdictSeq;
      const latest = await api("verdicts?open_only=true&limit=101&order=desc");
      if (generation !== sessionGeneration || !canWrite() || action !== pendingPlan) return;
      if (verdictMutationSeq !== startMutationSeq || startSeq < openSnapshotSeq) return reviewOpen();
      const result = reconcileVerdicts(latest.verdicts, { fromOpenQuery: true, seq: startSeq });
      checks();
      const ids = await planOpenIds(id ?? previous);
      if (generation !== sessionGeneration || !canWrite() || action !== pendingPlan) return;
      if (verdictMutationSeq !== startMutationSeq || startSeq < openSnapshotSeq ||
          result.stale || result.staleConflict || result.needsOpenRefresh || openLookupFailed ||
          JSON.stringify(ids) !== JSON.stringify(action.openIds))
        return reviewOpen(result.stale || result.staleConflict || result.needsOpenRefresh || openLookupFailed);
    } catch (error) {
      if (generation !== sessionGeneration || action !== pendingPlan) return;
      openLookupFailed = true;
      checks();
      $("planStatus").textContent = "Posições abertas desatualizadas. " + message(error);
      return;
    }
    showPlan();
    const path = "fimathe/plans" + (id ? "/" + encodeURIComponent(id) + "/close" : "");
    let saved;
    try {
      const payload = { ...body, expected_open_verdict_ids: action.openIds };
      if (!id) payload.expected_active_plan_id = previous ?? "";
      saved = await api(path, { method: "POST", body: payload });
    } catch (error) {
      if (generation !== sessionGeneration) return;
      if (error.status === 409 && error.code === "open_verdicts_changed") return reviewOpen();
      if (!id && error.status === 409) return reviewChange(await activePlans(body.side));
      throw error;
    }
    if (generation !== sessionGeneration) return;
    $("planStatus").textContent = (id ? "Plano fechado · " : "Plano salvo · ") + saved.plan_id +
      (known(saved.price_source) ? " · fonte: " + saved.price_source : "");
    manual = undefined;
    toggle("edit", "manual", false);
    await Promise.all([loadDossier(), loadOpenVerdicts()]);
  } catch (error) {
    if (generation !== sessionGeneration) return;
    $("planStatus").textContent = message(error);
  } finally {
    planBusy = false;
    controls();
  }
};

const questions = {
  cr_valid: "CR válido", closed_beyond_zn: "Fechou além do gatilho", with_50_context: "Contexto de 50%",
  late: "Atraso", news_risk: "Risco de notícia", action: "Ação",
};
for (const [name, text] of Object.entries(questions)) {
  const group = node("div", ""), label = node("label", text), prob = node("label", "p (0–1)");
  const select = node("select", ""), input = node("input", "");
  select.name = name;
  const choices = name === "action" ? ["enter", "wait_retest", "pass"]
    : name === "news_risk" ? ["1", "2", "3", "4", "5"] : ["yes", "no"];
  for (const value of ["", ...choices]) {
    const option = node("option", ({ yes: "Sim", no: "Não" })[value] ?? (value || "—"));
    option.value = value;
    select.append(option);
  }
  Object.assign(input, { name: name + "_p", type: "number", min: "0", max: "1", step: "0.01" });
  input.setAttribute("aria-label", "Probabilidade · " + text);
  input.required = select.required = true;
  label.append(select);
  prob.append(input);
  group.append(label, prob);
  $("answers").append(group);
}

function referenceEntry(data) {
  const ref = data.fimathe.reference_entry?.price;
  return Number.isFinite(ref) ? ref : data.price.last_close_m15;
}

function eligibleTarget(data, side, target) {
  const entry = referenceEntry(data);
  const dir = side === "buy" ? 1 : side === "sell" ? -1 : 0;
  return Number.isFinite(entry) && Number.isFinite(target) && dir * (target - entry) > 0;
}

function verdictBody() {
  const f = dossier.fimathe;
  const answers = {};
  for (const name of Object.keys(questions)) {
    const answer = field("record", name).value;
    const p = field("record", name + "_p").valueAsNumber;
    answers[name] = name === "news_risk" ? { score: answer ? Number(answer) : NaN, p } : { answer, p };
  }
  const side = known(f.side_resolved) ? f.side_resolved : $("recordSide").value;
  const failed_conditions = gateConditions(f, answers, side).filter(([, , ok]) => !ok).map(([code]) => code);
  const gate = { version: "gate.fimathe.v2", passed: !failed_conditions.length, failed_conditions, applied_by: "trader" };
  const target_label = $("targetLabel").value;
  const target = f.targets.find(t => t.label === target_label)?.price;
  return {
    dossier_id: dossier.dossier_id, side, answers, gate, target_label, override: $("override").checked,
    notes: $("notes").value.trim(), entry: referenceEntry(dossier) ?? "missing",
    stop: f.stop_suggestion?.price ?? "missing", target: target ?? "missing",
  };
}

function previewGate() {
  const { gate, answers, override, notes, side, target, target_label: targetLabel } = verdictBody();
  const f = dossier.fimathe, action = answers.action.answer;
  const invalidated = f.state === "invalidated" || f.state_detail?.invalidated === true;
  const pref = f.preferred_target === "T2" ? "T2" : "T1";
  const entry = referenceEntry(dossier), stop = f.stop_suggestion?.price;
  const dir = side === "buy" ? 1 : side === "sell" ? -1 : 0;
  $("targetHint").textContent = ["pass", "wait_retest"].includes(action)
    ? "Ação " + action + ": a calibração hipotética usa o alvo preferencial do dossiê (" + pref + ")."
    : "Alvo de referência: T2 (offset 0) · T1 mantido para comparação na calibração.";
  const contradicts = (answers.closed_beyond_zn.answer === "yes" && f.trigger?.occurred === false) ||
    (answers.late.answer === "no" && f.consumed?.late_flag === true);
  const blocked = [
    action === "enter" && dir && Number.isFinite(entry) && Number.isFinite(stop) && dir * (entry - stop) <= 0 &&
      "Stop já ultrapassado pela entrada atual (risco ≤ 0) — não é possível registrar enter.",
    action === "enter" && invalidated && "Gatilho invalidado — o servidor não aceita enter.",
    action === "enter" && f.state !== side + "_triggered" && "Sem gatilho no lado " + sideLabel(side) + " — o servidor não aceita enter.",
    action === "enter" && answers.late.answer === "yes" && "Com atraso = Sim, o servidor aceita apenas wait_retest ou pass.",
    action && requiresPass(f) && action !== "pass" && "Sem gatilho — o servidor exige action = pass.",
    contradicts && !(override && notes) && "Contradiz fato do motor — marque Override e preencha a justificativa.",
    action === "enter" && (!["T1", "T2"].includes(targetLabel) || !eligibleTarget(dossier, side, target)) &&
      "Selecione o alvo (T1 ou T2) à frente da entrada para registrar enter.",
  ].filter(Boolean);
  const complete = side && Object.values(answers).every(a =>
    (a.answer || Number.isFinite(a.score)) && a.p >= 0 && a.p <= 1);
  const review = !$("reviewWarning").hidden && !$("review").checked;
  $("notes").required = override;
  const result = !complete ? "Preencha as respostas e probabilidades."
    : gate.passed ? "Aprovado" : "Reprovado · " + gate.failed_conditions.join(" · ");
  $("gatePreview").textContent = gate.version + " · " + (blocked.join(" ") || result) +
    (action === "enter" && Number.isFinite(target) ? " · Alvo " + targetLabel + " (" + price(target) + ")" : "") +
    (dossier.management?.reasons?.includes("plan_not_active") ? " · Atenção: plano encerrado/inativo" : "");
  $("gatePreview").className = blocked.length || (complete && !gate.passed) ||
    dossier.management?.reasons?.includes("plan_not_active") ? "gold" : "";
  $("submitRecord").disabled = sending || !complete || blocked.length > 0 || review || (override && !notes);
}
$("record").oninput = previewGate;

async function finishRecord(reload = false) {
  const generation = sessionGeneration;
  recording = false;
  frozenAtMs = undefined;
  reloading = reload;
  $("record").hidden = true;
  $("record").reset();
  controls();
  try {
    if (reload) {
      await Promise.all([
        load("health", () => api("health"), health, error => {
          if (generation !== sessionGeneration) return;
          health();
          $("error").textContent = error + " Dados anteriores podem estar desatualizados.";
          checks();
        }),
        loadDossier(), verdictAccessDenied ? Promise.resolve() : loadOpenVerdicts(),
      ]);
      if (generation !== sessionGeneration) return;
      checks();
    }
  } finally {
    reloading = false;
    controls();
    if (generation === sessionGeneration) schedule();
  }
}
$("cancelRecord").onclick = () => {
  if (sending) return;
  $("recordStatus").textContent = "";
  return finishRecord(true);
};

function materialFacts(data) {
  const f = data.fimathe;
  return {
    plan_id: f.marking?.plan_id, invalidated: f.state_detail?.invalidated,
    "trigger.occurred": f.trigger?.occurred, "trigger.bar_open_utc": f.trigger?.bar_open_utc,
    T1: f.targets.find(t => t.label === "T1")?.price, T2: f.targets.find(t => t.label === "T2")?.price,
    bid: data.price.bid, ask: data.price.ask, spread: data.price.spread,
    state: f.state, side_resolved: f.side_resolved, price_source: data.price_source,
    last_bar_close_utc: data.price.last_bar_close_utc, "reference_entry.price": f.reference_entry?.price,
    "stop_suggestion.price": f.stop_suggestion?.price, late_flag: f.consumed?.late_flag,
    "management.active": data.management?.active,
    "management.reasons": JSON.stringify([...(data.management?.reasons ?? [])].sort()),
    "management.alerts": JSON.stringify((data.management?.alerts ?? []).map(a => [a.code, a.severity]).sort()),
    "state_detail.events": JSON.stringify((f.state_detail?.events ?? [])
      .filter(e => ["tp1_reached", "tp2_reached"].includes(e.type)).map(e => [e.type, e.time_utc]).sort()),
    "data_quality.warnings": JSON.stringify([...(data.data_quality?.warnings ?? [])].sort()),
    "data_quality.stale_sources": JSON.stringify([...(data.data_quality?.stale_sources ?? [])].sort()),
    "news_risk.score_1_5": data.calendar?.news_risk?.score_1_5,
  };
}

$("prepare").onclick = async () => {
  if (!canWrite() || recording || reloading || planBusy || !dossier || requests.has("dossier")) return;
  const previous = materialFacts(dossier);
  recording = true;
  frozenAtMs = Date.now();
  clearTimeout(timer);
  showPlan();
  $("recordStatus").textContent = "Persistindo o dossiê…";
  const generation = sessionGeneration;
  try {
    const params = new URLSearchParams(displayedQuery.params);
    params.set("persist", "true");
    const data = await api("dossier/xauusd?" + params);
    if (generation !== sessionGeneration) return;
    if (!canWrite() || !recording) return finishRecord(false);
    renderDossier({ ...displayedQuery, data });
    loadBars(data.price_source, data.asof_utc);
    const f = data.fimathe;
    const levels = ["T1", "T2"].map(label => label + " " + price(f.targets.find(t => t.label === label)?.price));
    $("record").reset();
    $("targetLabel").value = ["T2", "T1"].find(label =>
      eligibleTarget(data, f.side_resolved, f.targets.find(t => t.label === label)?.price)) ?? "missing";
    const facts = materialFacts(data);
    const changed = Object.keys(facts).filter(name => facts[name] !== previous[name]);
    $("snapshot").textContent = [data.dossier_id, show(f.side_resolved), f.state,
      "Entrada " + price(referenceEntry(data)), "Stop " + price(f.stop_suggestion?.price), ...levels].join(" · ");
    $("sideChoice").hidden = known(f.side_resolved);
    $("recordSide").required = !known(f.side_resolved);
    $("passOnly").hidden = !requiresPass(f);
    if (manual) $("snapshot").textContent += " · Consulta manual (sem vínculo ao plano ativo — salve o plano se quiser acompanhar Em operação)";
    const planInactive = data.management?.reasons?.includes("plan_not_active") === true;
    $("reviewWarning").hidden = !changed.length && !planInactive;
    if (changed.length) $("snapshot").textContent += " · Alterações: " + changed.join(", ");
    if (planInactive) $("snapshot").textContent += " · Plano encerrado/inativo (plan_not_active)";
    $("review").required = !$("reviewWarning").hidden;
    $("record").hidden = false;
    $("recordStatus").textContent = "";
    previewGate();
  } catch (error) {
    if (generation !== sessionGeneration) return;
    $("recordStatus").textContent = message(error);
    finishRecord(false);
  }
};
$("record").onsubmit = async event => {
  event.preventDefault();
  if (!canWrite() || !recording || sending || $("record").hidden) return;
  previewGate();
  if ($("submitRecord").disabled || !$("record").reportValidity()) return;
  sending = $("submitRecord").disabled = $("cancelRecord").disabled = true;
  $("recordStatus").textContent = "Registrando…";
  const generation = sessionGeneration;
  try {
    const body = verdictBody();
    const saved = await api("verdicts", { method: "POST", body });
    if (generation !== sessionGeneration) return;
    savedVerdict({ ...body, action: body.answers.action.answer, price_source: dossier?.price_source, ...saved });
    if (body.answers.action.answer === "enter") {
      $("recordStatus").textContent = "Decisão registrada · " + saved.verdict_id + " · confirme a execução abaixo";
      $("verdicts").open = true;
      openDetail(saved.verdict_id);
    } else $("recordStatus").textContent = "Veredito registrado · " + saved.verdict_id;
    await Promise.all([finishRecord(true), loadVerdicts(),
      $("filter").value !== "all" && loadRecentVerdicts(), loadWeekly()]);
  } catch (error) {
    if (generation !== sessionGeneration) return;
    $("recordStatus").textContent = message(error);
    if (verdictAccessDenied) finishRecord(false);
  } finally {
    sending = $("cancelRecord").disabled = false;
    if (generation === sessionGeneration && recording) previewGate();
  }
};

function schedule(retryBar = false) {
  clearTimeout(timer);
  const mode = $("interval").value;
  if (!key || recording || reloading || mode === "off") return;
  const quarter = 15 * 60000;
  const delay = mode === "30" ? 30000 : retryBar ? 20000 : quarter - Date.now() % quarter + 5000;
  timer = setTimeout(() => refresh(false), Math.max(delay, retryAt - Date.now()));
}

function loadWeekly() {
  return load("weekly", () => api("calibration/weekly"), weekly,
    error => { weekly(); $("reportError").textContent = error; });
}

$("weekly").ontoggle = () => {
  if (key && $("weekly").open) loadWeekly();
};

let connected = false, refreshing = false;
async function refresh(manualRefresh = true) {
  if (!key || recording || reloading || refreshing) return;
  const generation = sessionGeneration;
  const closeMode = $("interval").value === "close";
  retriedStaleRows.clear();
  retriedStaleDetails.clear();
  retriedStaleOpenSync.clear();
  if (manualRefresh) barRetries = 0;
  refreshing = true;
  clearTimeout(timer);
  $("refresh").disabled = true;
  $("updated").textContent = "Atualizando…";
  $("error").textContent = "";
  try {
    const data = await api("health");
    if (generation !== sessionGeneration) return;
    health(data);
    if (recording) return;
    const includeWeekly = manualRefresh || !connected;
    connected = true;
    await Promise.all([
      loadDossier(), loadVerdicts(), loadOpenVerdicts(),
      !verdictAccessDenied && $("filter").value !== "all" && loadRecentVerdicts(),
      includeWeekly && loadWeekly(),
      load("news", () => api("news/gold?hours=24&limit=10"),
        data => renderList("news", data.items, "Nenhuma manchete nas últimas 24 h.",
          n => [n.title, [brt(n.published_utc) + " BRT", n.source, ...n.tags].join(" · ")],
          data.source_status?.rss !== "ok" && "Fonte RSS indisponível ou desatualizada."),
        error => { $("news").replaceChildren(node("li", error, "negative")); }),
      load("events", () => api("calendar/next?hours=48"),
        data => renderList("events", data.events, "Nenhum evento no período.",
          e => [e.title, brt(e.time_utc) + " · " + e.currency],
          data.source?.stale === true && "Calendário indisponível ou desatualizado."),
        error => { $("events").replaceChildren(node("li", error, "negative")); }),
    ]);
  } catch (error) {
    if (error.status === 401 || error.status === 403) $("error").textContent = message(error);
    if (generation !== sessionGeneration) return;
    health();
    countdown();
    decision();
    $("error").textContent = message(error) + " Dados anteriores podem estar desatualizados.";
  } finally {
    refreshing = false;
    controls();
    if (generation !== sessionGeneration) return;
    const lastClose = Date.parse(dossier?.price?.last_bar_close_utc);
    const behind = !Number.isFinite(lastClose) || lastClose < Math.floor(Date.now() / 900000) * 900000;
    const retry = !manualRefresh && closeMode && $("interval").value === "close" && !recording &&
      healthData?.market_open === true && behind && barRetries < 3;
    barRetries = retry ? barRetries + 1 : 0;
    schedule(retry);
  }
}

function expandChart(open) {
  $("chartCard").classList.toggle("is-expanded", open);
  document.body.classList.toggle("chart-expanded", open);
  $("expandChart").setAttribute("aria-pressed", String(open));
  $("expandChart").textContent = open ? "Restaurar" : "Expandir";
  for (const element of document.querySelectorAll("header, main > :not(#chartCard), footer")) {
    element.inert = open;
  }
  $("expandChart").focus();
}
$("resetZoom").onclick = resetZoom;
$("expandChart").onclick = () => expandChart(!$("chartCard").classList.contains("is-expanded"));
window.addEventListener("keydown", event => {
  if (event.key === "Escape" && $("chartCard").classList.contains("is-expanded")) expandChart(false);
});

$("refresh").onclick = () => refresh();
$("interval").onchange = () => { barRetries = 0; schedule(); };
$("timeframes").onclick = event => {
  if (event.target.tagName !== "BUTTON" || tf === event.target.textContent) return;
  tf = event.target.textContent;
  for (const button of $("timeframes").children) button.setAttribute("aria-pressed", String(button === event.target));
  requests.delete("bars");
  clearChart(key ? "Carregando velas…" : "Conecte a API para ver as velas fechadas.");
  if (key && requests.has("dossier")) loadDossier();
  else if (key && dossier) loadBars(dossier.price_source, dossier.asof_utc);
};

$("edit").onclick = () => {
  const opening = $("manual").hidden;
  toggle("edit", "manual", opening);
  if (opening && !manual && dossier?.fimathe.cr.checks.high_gt_low) {
    const f = dossier.fimathe;
    const mode = field("manual", "geometry_mode");
    if (mode) mode.value = activePlan
      ? (f.geometry_mode || "zn_on_breakout_side")
      : "zn_behind_cr";
    field("manual", "cr_low").value = f.cr.cr_low;
    field("manual", "cr_high").value = f.cr.cr_high;
    field("manual", "side").value = known(f.side_resolved) ? f.side_resolved : "buy";
  }
  if (opening) renderManualPreview();
  else {
    $("manualPreview").hidden = true;
    $("manualPreview").replaceChildren();
  }
};
$("manual").onsubmit = event => {
  event.preventDefault();
  if (recording || planBusy) return;
  showPlan();
  const values = Object.fromEntries(new FormData(event.target));
  if (Number(values.cr_low) >= Number(values.cr_high)) {
    $("dossierError").textContent = "O CR superior precisa ser maior que o inferior.";
    return;
  }
  if (values.cr_since) values.cr_since += "-03:00";
  else delete values.cr_since;
  manual = { ...values, cr_mode: "manual" };
  loadDossier();
};
$("auto").onclick = () => {
  if (recording || planBusy) return;
  showPlan();
  manual = undefined;
  $("manual").reset();
  toggle("edit", "manual", false);
  renderManualPreview();
  loadDossier();
};

async function configureLogout() {
  const response = await fetch("/ui/session");
  if (response.ok) $("logout").hidden = (await response.json()).gate_enabled !== true;
}

$("logout").onclick = async () => {
  try {
    const response = await fetch("/ui/logout", {
      method: "POST", referrerPolicy: "same-origin", headers: { "X-Requested-With": "xau-ui" },
    });
    if (!response.ok) throw new Error();
    sessionStorage.removeItem(storageKey);
    localStorage.removeItem(storageKey);
    clearSession();
    location.replace("/ui");
  } catch {
    $("error").textContent = "Não foi possível sair. Tente novamente.";
  }
};
configureLogout().catch(() => { $("error").textContent = "Não foi possível verificar a sessão."; });

$("access").onclick = () => {
  toggle("access", "credentials", $("credentials").hidden);
  if (!$("credentials").hidden) $("secret").focus();
};

function changeKey(value) {
  sessionStorage.removeItem(storageKey);
  localStorage.removeItem(storageKey);
  if (value) {
    const store = $("store").value === "local" ? localStorage : sessionStorage;
    store.setItem(storageKey, value);
  }
  $("secret").value = "";
  location.reload();
}

$("credentials").onsubmit = event => {
  event.preventDefault();
  changeKey($("secret").value.trim());
};
$("clear").onclick = () => changeKey("");
window.addEventListener("storage", event => {
  if (event.key === storageKey && !sessionStorage.getItem(storageKey)) location.reload();
});

$("theme").onclick = () => {
  theme(document.documentElement.dataset.theme !== "dark");
  localStorage.setItem("xau.theme", document.documentElement.dataset.theme);
};
theme((localStorage.getItem("xau.theme") ?? (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light")) === "dark");
toggle("access", "credentials", !key);
$("store").value = localStorage.getItem(storageKey) ? "local" : "session";
$("edit").disabled = $("filter").disabled = !key;
health();
renderDossier();
if (key) refresh();
