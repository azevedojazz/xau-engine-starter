import { brt, indicators, price, resetZoom, setBars, setLevels, theme } from "./chart.js";

const $ = id => document.getElementById(id);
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

const storageKey = "xau.key";
const key = sessionStorage.getItem(storageKey) || localStorage.getItem(storageKey);
let tf = "M15";
let manual;
let dossier;
let verdicts = [];
let timer;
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
      if (!canRetry || ![502, 503, 504].includes(response.status)) break;
    } catch (error) {
      if (!canRetry || !(error instanceof TypeError || error.name === "TimeoutError")) throw error;
    }
    await waitForRetry(retryDelays[attempt]);
  }
  if (response.ok) return path.endsWith(".md") ? response.text() : response.json();
  const status = response.status;
  if (status === 401 || (status === 403 && path === "health")) {
    toggle("access", "credentials", true);
    clearTimeout(timer);
    $("interval").value = "off";
  }
  if (status === 429) {
    const seconds = Number(response.headers.get("Retry-After")) || 60;
    retryAt = Date.now() + seconds * 1000;
    throw new Error(`429 · Muitas consultas. Aguarde ${seconds} s.`);
  }
  if (status === 401) {
    clearSession();
    throw new Error("401 · Chave inválida ou expirada. Informe outra chave.");
  }
  if (status === 403 && (path.startsWith("verdicts") || method !== "GET")) {
    verdictAccessDenied = true;
    if (recording) finishRecord();
    else controls();
    checks();
    $("filter").disabled = true;
  }
  if (status === 409) {
    throw Object.assign(new Error("409 · Conflito. Confira o registro existente antes de continuar."), { status });
  }
  if (status === 403) throw new Error(method !== "GET" || path.startsWith("verdicts")
    ? "403 · Use uma chave verdicts para acessar os vereditos."
    : "403 · A leitura requer uma chave read ou verdicts.");
  if (status === 422) {
    const body = await response.json();
    throw new Error("422 · Revise os campos. " + body.error.message);
  }
  throw new Error(`${status} · Não foi possível consultar ${path.split("?")[0]}.`);
}

function clearSession() {
  // Descarta também respostas de consultas iniciadas com a chave anterior.
  requests.clear();
  verdicts = [];
  recent = [];
  activePlan = undefined;
  connected = false;
  pendingPlan = manual = undefined;
  if (recording) finishRecord();
  closeDetail();
  $("manual").reset();
  toggle("edit", "manual", false);
  for (const id of ["rows", "manualPreview", "news", "events"]) $(id).replaceChildren();
  for (const id of ["history", "selected", "summary", "json", "snapshot"]) $(id).textContent = "";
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
  const priceStatus = data?.sources?.["price." + source];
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
const multiple = value => Number.isFinite(value) ? price(value) + "x" : "—";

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
  const title = high ? "Alerta de gestão" : caution ? "Atenção" : "Gatilho ativo · Acompanhar";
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

function renderProgress(data) {
  const tones = criteria.map(id => $(id).className);
  const met = tones.filter(tone => tone === "positive").length;
  $("opStages").replaceChildren(...tones.map(tone => node("span", "", tone)));
  $("opSummary").textContent = !data ? "Sem dossiê"
    : data.session?.liquidity_session === "market_closed" ? "Mercado fechado" : met + " de 5 critérios";
}

function sessionStep(session, pause) {
  if (session === "market_closed" || session === "ny_late" || (Number.isFinite(pause) && pause <= 60)) {
    step("opSession", "! Atenção", "gold");
  } else if (!Number.isFinite(pause) || !sessions[session]) step("opSession", "—");
  else step("opSession", "✓ OK", "positive");
}

function operationalPipeline(data, [daily, h4], lateLimit, hasQuote) {
  const f = data?.fimathe, s = data?.session, e = data?.execution;
  const warming = data?.trend?.d1?.bars_available < 300 || data?.trend?.h4?.bars_available < 300;
  if (!known(f?.side_resolved)) step("opMacro", "Sem lado resolvido");
  else if ([daily, h4].includes("Sem histórico")) step("opMacro", "Sem histórico");
  else if (daily !== "Alinhado" || h4 === "Contra") step("opMacro", "! Atenção", "gold");
  else if (warming) step("opMacro", "Alinhado (aquec.)");
  else step("opMacro", "✓ OK", "positive");
  $("macroHint").textContent = warming ? "EMA200 · requer 300 barras" : "D1 a favor · H4 não contra";

  sessionStep(s?.liquidity_session, s?.ny_daily_pause_in_minutes);

  const invalid = f?.state === "invalidated" || f?.state_detail?.invalidated === true;
  const active = !invalid && f?.trigger?.occurred === true;
  const consumed = f?.consumed?.trigger_close_consumed_pct;
  if (invalid) step("opTrigger", "✕ Invalidado", "negative");
  else if (!active) step("opTrigger", "Aguardando");
  else if (!Number.isFinite(consumed)) step("opTrigger", "—");
  else if (consumed > lateLimit) step("opTrigger", "! Atrasado", "gold");
  else if (f.consumed.late_flag === true) step("opTrigger", "! Atrasado (extremo)", "gold");
  else step("opTrigger", "✓ OK", "positive");

  if (!hasQuote) step("opTarget", "Sem cotação");
  else if (!Number.isFinite(e?.estimated_r_t2)) step("opTarget", "T2 indisponível");
  else if (e.estimated_r_t2 < 1) step("opTarget", "! T2 < 1R", "gold");
  else step("opTarget", "✓ T2 ≥ 1R", "positive");

  const mv = managementView(data?.management);
  if (!data) step("opJournal", "—");
  else if (invalid) step("opJournal", "✕ Invalidado", "negative");
  else if (mv.tone === "red") step("opJournal", "! Alerta alto", "negative");
  else if (mv.tone === "amber") step("opJournal", "! Atenção", "gold");
  else if (active) step("opJournal", "✓ Gestão limpa", "positive");
  else step("opJournal", "Aguardando");
  $("managementHint").textContent = invalid ? "Registrar pass no Diário"
    : mv.tone === "red" ? "Revisar posição" : mv.tone === "amber" ? mv.reason ?? ""
    : data && !active ? "Sem gatilho · aguardar ou pass" : "";
  renderProgress(data);
}

function registeredEntry(v) {
  if (!v) return undefined;
  if (Number.isFinite(v.fill_price)) return v.fill_price;
  return Number.isFinite(v.entry) ? v.entry : undefined;
}

function findOpenVerdict() {
  if (verdictAccessDenied || manual || !dossier || !activePlan) return undefined;
  if (known(activePlan.status) && activePlan.status !== "active") return undefined;
  if (dossier.management?.reasons?.includes("plan_not_active")) return undefined;
  const planId = dossier.fimathe?.marking?.plan_id;
  if (!known(planId) || planId !== activePlan.plan_id) return undefined;
  const start = Date.parse(activePlan.created_at);
  if (!Number.isFinite(start)) return undefined;
  return recent.find(v => {
    const created = Date.parse(v.created_at);
    return v.action === "enter" && v.executed === true && !v.superseded_by?.length &&
      !verdicts.some(row => row.verdict_id === v.verdict_id && row.superseded_by?.length) &&
      !known(v.closed_at) && !known(v.close_price) && !known(v.manual_result_r) &&
      v.side === activePlan.side && Number.isFinite(created) && created >= start;
  });
}

function journalNote(linked, openVerdict) {
  if (!dossier) return "";
  if (verdictAccessDenied) return "Diário · acesso restrito";
  if (verdictLookupFailed) return "Diário indisponível";
  if (openVerdict) return "Em operação · " + openVerdict.verdict_id;
  return linked ? "Veredito registrado" : "Sem registro no Diário";
}

function renderDelay(c, limit) {
  const values = [c?.trigger_close_consumed_pct, c?.expansion1_consumed_pct, c?.current_expansion1_consumed_pct];
  const meter = $("delayMeter");
  meter.replaceChildren();
  $("delayHint").textContent = "Expansão 1 · limite ≤ " + pct(limit);
  if (!values.some(Number.isFinite)) {
    $("delay").textContent = "Aparece quando uma vela M15 fechar além da ZN.";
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

function decisionContext(data) {
  const f = data?.fimathe, side = f?.side_resolved;
  const c = f?.consumed, s = data?.session, p = data?.price, e = data?.execution;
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
  operationalPipeline(data, alignment, lateLimit, hasQuote);
  renderDelay(c, lateLimit);
  const session = s?.liquidity_session;
  const sessionTone = !sessions[session] || session === "market_closed" ? "muted" : session === "ny_late" ? "gold" : "positive";
  $("nySession").replaceChildren(fact("Sessão", sessions[session], "badge " + sessionTone),
    fact("Hora NY", Number.isFinite(Date.parse(data?.asof_utc)) ? nyClock.format(new Date(data.asof_utc)) + " NY" : "—"));
  const { lotRisk, hasLiveEntry } = lotStopRisk(data);
  const lotRiskText = Number.isFinite(lotRisk) && lotRisk > 0 ? "US$ " + price(lotRisk) : "—";
  const lotRiskRow = fact(hasLiveEntry ? "Risco agora · 0,01" : "Risco ref. · 0,01", lotRiskText);
  lotRiskRow.title = hasLiveEntry
    ? "Ask/Bid atual até o stop sugerido pelo motor (0,01 lote = US$ 1 por US$ 1 na XM GOLD)"
    : "Entrada de referência até o stop sugerido pelo motor (sem cotação ao vivo · XM GOLD)";
  const highlights = node("dl", "");
  const estimated = fact("R estimado", "T1 " + price(e?.estimated_r_t1) + " · T2 " + price(e?.estimated_r_t2));
  estimated.title = "Alvo de referência T2 · offset 0";
  highlights.append(estimated, lotRiskRow);
  $("costHighlights").replaceChildren(highlights);
  const ratios = [];
  if (Number.isFinite(p?.spread_vs_cr_size_pct)) ratios.push(pct(p.spread_vs_cr_size_pct) + " CR");
  if (Number.isFinite(e?.spread_to_risk_pct)) ratios.push(pct(e.spread_to_risk_pct) + " 1R");
  const spread = price(p?.spread) + (ratios.length ? " (" + ratios.join(" · ") + ")" : "");
  const minimum = fact("Mín. vela gatilho", price(p?.trigger_bar_min_spread));
  minimum.title = "Menor spread registrado na vela M15 do gatilho";
  $("costSpread").replaceChildren(fact("Spread atual", spread));
  $("costs").replaceChildren(
    fact("Bid / Ask", hasQuote ? price(p.bid) + " / " + price(p.ask) : "Aguarda XM Live"),
    fact("Idade da cotação", Number.isFinite(p?.quote_age_s) ? p.quote_age_s + " s" : "—"),
    minimum);
}

function decision(linked, openVerdict) {
  const display = (tone, title, reason = "") => {
    $("decision").dataset.tone = tone;
    $("signal").textContent = title;
    $("reason").textContent = reason;
  };
  if (!healthData || !dossier) return display("neutral", key ? "Sem dados atuais" : "Sem conexão");
  const { fimathe: f, management: m, calendar, volume } = dossier;
  const risk = calendar.news_risk.score_1_5;
  const minutes = calendar.next_high_impact?.minutes_until;
  const invalidated = f.state === "invalidated" || f.state_detail.invalidated === true;
  const view = managementView(m);
  if (!openVerdict) {
    if (invalidated) return display("red", "Gatilho invalidado");
    if (linked?.gate.passed === false) return display("red", "Gate reprovado", "Confira as condições do veredito");
    if (risk >= 4) return display("red", "Alto risco de notícia", risk + " de 5");
    if (view.tone === "red") return display("red", view.title, view.reason);
  }
  const triggered = ["buy_triggered", "sell_triggered"].includes(f.state);
  const side = f.state.startsWith("buy_") ? "Compra" : f.state.startsWith("sell_") ? "Venda" : "";
  const { stale_sources, warnings } = dossier.data_quality;
  const caution = [
    !openVerdict && f.consumed.late_flag === true && "Entrada atrasada",
    (calendar.source?.stale === true || stale_sources.some(s => s.startsWith("calendar."))) && "Calendário desatualizado",
    (healthData.status === "degraded" || stale_sources.some(s => s.startsWith("price."))) && "Preço desatualizado",
    warnings.includes("m15_bars_missing") && "Sem velas M15",
    dossier.price_source !== healthData.price_source && "Fonte em transição",
    !openVerdict && volume.volume_regime === "low" && "Volume fraco",
    (risk === 3 || (minutes >= 0 && minutes <= 60)) && "Notícia próxima",
    view.tone === "amber" && (view.reason || view.title),
    openVerdict && fallback && "Nuvem Fallback",
  ].filter(Boolean);
  if (openVerdict) {
    const critical = [
      invalidated && "Gatilho invalidado",
      risk >= 4 && "Alto risco de notícia (" + risk + " de 5)",
      view.tone === "red" && (view.reason || view.title),
    ].filter(Boolean);
    const { verdict_id, side, target, target_label, stop } = openVerdict;
    const entry = registeredEntry(openVerdict);
    const facts = [
      known(verdict_id) && verdict_id,
      Number.isFinite(entry) && "Entrada " + price(entry),
      Number.isFinite(target) && (known(target_label) ? target_label : "Alvo") + " " + price(target),
      Number.isFinite(stop) && "Stop " + price(stop),
    ].filter(Boolean);
    const tone = critical.length ? "red" : caution.length ? "amber" : "green";
    return display(tone, "Em operação · " + sideLabel(side), [...critical, ...caution, ...facts].join(" · "));
  }
  const blocked = fallback || healthData.market_open === false || caution.length > 0;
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
const nyWeek = new Intl.DateTimeFormat("en-US", {
  timeZone: "America/New_York", weekday: "short", hour: "2-digit", hour12: false,
});

function closedMessage(asof) {
  const timestamp = Date.parse(asof);
  if (!Number.isFinite(timestamp)) return "Mercado fechado";
  const parts = Object.fromEntries(nyWeek.formatToParts(timestamp).map(p => [p.type, p.value]));
  const weekend = ["Sat", "Sun"].includes(parts.weekday) || (parts.weekday === "Fri" && Number(parts.hour) % 24 >= 17);
  return weekend ? "Mercado fechado · reabre dom 18h NY" : ["Mercado fechado · reabertura não", "confirmada"].join(" ");
}

function countdown() {
  const minutes = dossier?.management.next_event_minutes;
  const initial = Number.isFinite(minutes) ? minutes : dossier?.calendar.next_high_impact?.minutes_until;
  const elapsed = Math.floor((Date.now() - eventStart) / 60000);
  const pause = dossier?.session.ny_daily_pause_in_minutes;
  const remaining = Number.isFinite(pause) ? pause - elapsed : NaN;
  const session = dossier?.session.liquidity_session;
  const closed = session === "market_closed";
  const previousTone = $("opSession").className;
  sessionStep(session, remaining);
  if ($("opSession").className !== previousTone) renderProgress(dossier);
  $("pause").textContent = closed ? closedMessage(dossier?.asof_utc)
    : !Number.isFinite(remaining) ? "—" : remaining <= 0 ? "Em pausa diária · reabre às 18h NY"
    : "Pausa às 17:00 NY · " + duration(remaining);
  $("pause").className = !closed && remaining <= 60 ? "gold" : "";
  $("countdown").textContent = Number.isFinite(initial) ? duration(initial - elapsed) : "";
}
setInterval(() => { countdown(); renderSourceAge(); }, 5000);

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
  meter.replaceChildren(rect("", 0, 200, 10, 6));
  if (Number.isFinite(value)) meter.append(rect(tone, 0, clamp(value) * 200, 10, 6));
  meter.append(svg("line", "tick", { x1: tick, x2: tick, y1: 1, y2: 21 }));
}

function meters(rvol, ratio, adx, body) {
  const volumeTone = rvol < 0.75 ? "weak" : rvol > 1.30 ? "positive" : "blue";
  tickMeter("volumeMeter", Number.isFinite(rvol) ? rvol / 2 : undefined, volumeTone, 100);

  $("atrMeter").replaceChildren(rect("weak", 0, 79, 6, 4), rect("blue", 80, 44, 6, 4), rect("gold", 125, 75, 6, 4));
  if (Number.isFinite(ratio)) $("atrMeter").append(svg("circle", "marker", {
    cx: Math.max(6, Math.min(194, ratio * 100)), cy: 7, r: 5,
  }));

  const plus = adx?.plus_di, minus = adx?.minus_di;
  $("plusDi").textContent = "+DI " + price(plus);
  $("minusDi").textContent = "−DI " + price(minus);
  $("diMeter").replaceChildren(rect("", 0, 200, 6));
  const hasDi = Number.isFinite(plus) && Number.isFinite(minus);
  $("diBias").textContent = !hasDi ? "" : plus > minus ? "Pressão compradora"
    : minus > plus ? "Pressão vendedora" : "Equilíbrio direcional";
  $("diBias").className = !hasDi || plus === minus ? "" : plus > minus ? "positive" : "negative";
  if (hasDi && plus + minus > 0) {
    const split = 200 * plus / (plus + minus);
    $("diMeter").replaceChildren(rect("positive", 0, split, 6), rect("negative", split, 200 - split, 6));
  }

  const bodyTone = body < 0.4 ? "weak" : body > 0.6 ? "positive" : "blue";
  $("bodyRatio").textContent = rate(body);
  $("bodyRegime").textContent = Number.isFinite(body)
    ? { weak: "Indeciso", blue: "Moderado", positive: "Firme" }[bodyTone] : "";
  tickMeter("bodyMeter", body, bodyTone, 120);
}

function sparkline(points) {
  const values = points.slice(-18).map(p => p.atr_ratio_20).filter(Number.isFinite);
  $("spark").replaceChildren();
  if (values.length < 2) return;
  const low = Math.min(0.98, ...values), high = Math.max(1.02, ...values);
  const y = value => 3 + 22 * (high - value) / (high - low);
  const path = values.map((value, i) => (i ? "L" : "M") + (2 + 92 * i / (values.length - 1)) + " " + y(value));
  $("spark").replaceChildren(svg("line", "", { x1: 0, x2: 96, y1: y(1), y2: y(1) }),
    svg("path", "", { d: path.join(" ") }));
}

function ruler(data) {
  const el = $("ruler");
  el.replaceChildren();
  if (!data?.management.active) return;
  const f = data.fimathe, close = data.price.last_close_m15;
  const trigger = f.trigger?.bar?.c;
  const entry = Number.isFinite(trigger) ? trigger : f.reference_entry?.price;
  const prices = [f.stop_suggestion.price, entry,
    ...["T1", "T2"].map(label => f.targets.find(t => t.label === label)?.price)];
  const sign = f.side_resolved === "sell" ? -1 : 1;
  if (![...prices, close].every(Number.isFinite) ||
      prices.some((p, i) => i && sign * (p - prices[i - 1]) <= 0)) {
    $("distances").textContent = "Sem níveis válidos para posicionar o fechamento na régua.";
    return;
  }
  // Intervalos iguais para manter os rótulos legíveis, interpolação de preço em cada trecho.
  const labels = ["Stop", "Entrada", "T1", "T2"];
  el.setAttribute("aria-label", labels.map((label, i) => label + " " + price(prices[i])).join(", ") +
    ", fechamento " + price(close));
  el.append(rect("", 20, 180, 4, 10));
  let x = 20;
  prices.forEach((p, i) => {
    const cx = 20 + 60 * i;
    if (i) x += 60 * clamp((close - prices[i - 1]) / (p - prices[i - 1]));
    const text = svg("text", "", { x: cx, y: 36 });
    text.textContent = labels[i];
    el.append(svg("circle", ["negative", "weak", "positive", "positive"][i], { cx, cy: 12, r: 4 }), text);
  });
  el.append(svg("circle", "marker", { cx: x, cy: 12, r: 7 }));
}

function cards(data) {
  const v = data?.volume;
  const a = data?.flow.adx;
  const vol = data?.volatility;
  const m = data?.management;
  $("session").textContent = sessions[data?.session.liquidity_session] ?? "Sessão —";
  $("rvol").textContent = multiple(v?.rvol_20);
  $("volumeRegime").textContent = volumes[v?.volume_regime] ?? "";
  meters(v?.rvol_20, vol?.atr_ratio_20, a, vol?.trigger_body_to_atr);
  sparkline([]);
  $("atr").textContent = "ATR " + multiple(vol?.atr_ratio_20);
  $("volatility").textContent = volatility[vol?.volatility_regime] ?? "";
  const adx = a?.adx_14;
  $("adx").textContent = "ADX " + price(adx);
  $("strength").textContent = !Number.isFinite(adx) ? "" : adx < 20 ? "Lateral" : adx > 30 ? "Forte" : "Moderado";
  const risk = data?.calendar.news_risk.score_1_5;
  const tone = !Number.isFinite(risk) ? "neutral" : risk >= 4 ? "red" : risk === 3 ? "amber" : "green";
  $("risk").dataset.tone = tone;
  $("riskMeter").replaceChildren(...Array.from({ length: 5 }, (_, i) =>
    rect(i < risk ? { green: "positive", amber: "gold", red: "negative" }[tone] : "", i * 41, 36, 10)));
  $("score").textContent = show(risk) + " / 5";
  $("riskLabel").textContent = { neutral: "Sem dados", red: "Alto", amber: "Moderado", green: "Baixo" }[tone];
  $("event").textContent = show(data?.calendar.next_high_impact?.title);
  eventStart = Date.now();
  countdown();
  const view = managementView(m);
  $("management").textContent = m?.active ? view.title : m ? "Sem gatilho ativo" : "—";
  $("management").dataset.tone = m?.active ? view.tone : "neutral";
  $("reasons").replaceChildren(...(m?.active ? view.alerts : []).map(({ code, severity }) =>
    node("span", reasons[code] ?? code, "badge " + ({ high: "negative", caution: "gold", info: "muted" }[severity] ?? ""))));
  $("distances").textContent = m?.active ? "Distância (USD) · T1 " + price(m.distance_to_t1_usd) + " · T2 " + price(m.distance_to_t2_usd)
    : m ? "A régua aparece com o gatilho M15." : "";
  ruler(data);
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
  setLevels(dossier.fimathe, dossier.flow.vwap.value, registeredEntry(findOpenVerdict()));
  if (tf === "M15") sparkline(points);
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
  returned_inside_zn_after_trigger: "Preço voltou para dentro da ZN após o gatilho",
  late_atr: "Entrada atrasada pela métrica auxiliar de ATR",
  low_relative_volume_on_breakout: "Volume relativo baixo no rompimento",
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
  return fallback || ["oanda_practice", "twelvedata"].includes(data?.price_source)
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
  const position = f.last_close_vs_50?.position;
  metrics.append(channelMetric("Linha de 50%",
    confirms === true ? tipBadge("✓ A favor", "positive") : confirms === false ? tipBadge("! Contra", "gold") : null,
    Number.isFinite(f.slice_50) ? price(f.slice_50) : "—",
    position === "above_50" ? "Fechamento acima" : position === "below_50" ? "Fechamento abaixo"
      : position === "at_50" ? "Fechamento em cima" : ""));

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
    ["low_relative_volume_on_breakout", "Volume fraco no rompimento"],
  ]) {
    if (warnings.includes(code)) extraAlerts.push(label);
  }

  const priority = (sizeAlert && "CR " + atr) || spread || (confirms === false && "Contra a linha de 50%")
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

function renderManualPreview() {
  const preview = $("manualPreview");
  const low = Number(field("manual", "cr_low")?.value), high = Number(field("manual", "cr_high")?.value);
  const side = field("manual", "side")?.value;
  preview.replaceChildren();
  preview.hidden = !Number.isFinite(low) || !Number.isFinite(high) || low <= 0 || high <= 0;
  if (preview.hidden) return;
  if (high <= low) {
    preview.append(node("small", "CR superior precisa ser maior que CR inferior.", "negative"));
    return;
  }
  const width = high - low, mid = (high + low) / 2, dir = side === "buy" ? 1 : -1;
  const spread = dossier?.price?.spread, buffer = Number.isFinite(spread) ? spread : 0.01;
  const edge = (dir > 0 ? high : low) + dir * width;
  const stop = (dir > 0 ? low : high) - dir * buffer, risk = 2 * width + buffer;
  const isFallback = usesFallback(dossier);
  const atr = dossier?.volatility?.atr14_m15;
  const ratio = Number.isFinite(atr) && atr > 0 ? width / atr : NaN;
  const spreadPct = Number.isFinite(spread) ? spread / width * 100 : NaN;
  const grid = node("div", "", "manual-preview-grid");
  for (const [label, value, title] of [
    ["Largura", "US$ " + price(width) + (Number.isFinite(ratio) ? ` (${atrLabel(ratio, isFallback)})` : "")],
    ["ZN", price(edge)], ["Stop simulado ≈", price(stop)],
    ["T1", price(edge + dir * width)], ["T2", price(edge + dir * 2 * width)],
    ["Risco na ZN ≈", "US$ " + price(risk),
      "Estimativa na borda externa da ZN: 2 × largura do CR + buffer de spread atual"],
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
  if (Number.isFinite(close) && close !== mid) badges.append(dir * (close - mid) > 0
    ? tipBadge("A favor dos 50%", "positive") : tipBadge("Fechamento contra os 50%", "gold"));
  const alignment = macroAlignment(dossier, side), against = againstMacro(alignment);
  if (against) badges.append(tipBadge(against, "gold"));
  else if (alignment[0] === "Alinhado") badges.append(tipBadge(`Macro a favor (${alignment[1] === "Alinhado" ? "D1/H4" : "D1"})`, "positive"));
  if (risk > 35) badges.append(tipBadge(`Stop largo · ~US$ ${price(risk)} (0,01 lote)`, "gold"));
  preview.append(grid, badges);
  const f = dossier?.fimathe, cr = f?.cr, currentStop = f?.stop_suggestion?.price;
  if (cr?.checks?.high_gt_low && Math.abs(low - cr.cr_low) < 1e-6 && Math.abs(high - cr.cr_high) < 1e-6
    && side === f.side_resolved && Number.isFinite(currentStop) && Math.abs(currentStop - stop) >= 0.01 - 1e-9) {
    preview.append(node("small", `Stop vigente no gráfico: ${price(currentStop)} (spread congelado no gatilho).`, "channel-tip-note"));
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
    ? `${label} · ${direction} · ${price(cr.cr_low)} – ${price(cr.cr_high)}` : show(label);
  $("plan").title = show(f?.marking.plan_id);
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
    if (m15) sparkline(m15.points);
  }, error => {
    requests.delete("dossier");
    renderDossier();
    $("dossierError").textContent = error;
  });
}

// Sem correspondência exata, somente fatos do motor. Os limites seguem config/gate.yaml v2.
function checks() {
  const f = dossier?.fimathe;
  const linked = verdictAccessDenied ? undefined : recent.find(v => v.dossier_id === dossier?.dossier_id &&
    v.gate.version === "gate.fimathe.v2" && !v.superseded_by.length &&
    !verdicts.some(row => row.verdict_id === v.verdict_id && row.superseded_by.length));
  const openVerdict = findOpenVerdict();
  $("opJournalNote").textContent = journalNote(linked, openVerdict);
  if (chartLoaded && dossier) setLevels(dossier.fimathe, dossier.flow.vwap.value, registeredEntry(openVerdict));
  decision(linked, openVerdict);
  const conditions = gateConditions(f, linked?.answers, linked?.side ?? f?.side_resolved);
  renderConditions(conditions, linked);
}

function gateConditions(f, answers, side) {
  const risk = dossier?.calendar.news_risk.score_1_5;
  const late = f?.consumed.late_flag;
  const triggered = f && f.state === side + "_triggered" && f.state_detail.invalidated !== true;
  return [
    ["action_enter_p", "Ação enter · p ≥ 70%", answers && answers.action.answer === "enter" && answers.action.p >= 0.70],
    ["cr_valid", "CR válido", answers ? answers.cr_valid.answer === "yes" : f?.cr.checks.high_gt_low],
    ["closed_beyond_zn", "Fechamento além da ZN", answers ? answers.closed_beyond_zn.answer === "yes" : f?.trigger.occurred],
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

function renderList(id, items, empty, describe) {
  $(id).replaceChildren(...items.map(item => {
    const [title, subtitle] = describe(item);
    const li = node("li", title);
    li.append(node("small", subtitle));
    return li;
  }));
  if (!items.length) $(id).append(node("li", empty, "muted"));
}

function weekly(data) {
  $("download").disabled = !data;
  $("period").textContent = data ? " · " + data.week : "";
  $("reportError").textContent = "";
  $("week").textContent = data ? `${data.week} · Horizonte ${data.horizon_h} h · ${data.totals.verdicts} vereditos` : "—";
  $("buckets").replaceChildren();
  $("pairSummary").replaceChildren();
  const paired = data?.manual_vs_mechanical, opp = data?.opportunity_summary;
  if (paired && opp) {
    $("pairSummary").append(node("strong", opp.n_opportunities + " oportunidades · média "
      + price(opp.avg_r_per_opportunity) + " R (pass/espera = 0 R) · " + opp.status));
    for (const [label, group] of Object.entries({ Total: paired, ...paired.by_target_label })) {
      $("pairSummary").append(node("small", label + " · " + group.n_paired + "/" + group.n_executed
        + " pares · manual " + price(group.avg_manual_r) + " R · mecânico " + price(group.avg_mechanical_r_paired)
        + " R · diferença " + price(group.avg_delta_r) + " R · " + group.status));
    }
  }
  if (!data) return;
  const groups = [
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
    $("buckets").append(row(name, g.n, rate(g.green_rate), rate(g.green_t2_rate), price(g.avg_r),
      g.status === "inconclusive" ? "Inconclusiva" : "OK"));
  }
}

$("download").onclick = async () => {
  try {
    const md = await api("calibration/weekly.md");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([md], { type: "text/markdown;charset=utf-8" }));
    a.download = "calibracao-semanal.md";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    $("reportError").textContent = "";
  } catch (error) {
    $("reportError").textContent = message(error);
  }
};

function renderVerdicts(data) {
  verdicts = data.verdicts;
  if ($("filter").value === "all") {
    recent = verdicts;
    verdictLookupFailed = false;
  } else {
    recent = recent.map(old => old.superseded_by.length ? old :
      verdicts.find(v => v.verdict_id === old.verdict_id) ?? old);
  }
  $("verdictError").textContent = "";
  $("history").textContent = `${verdicts.length} na lista`;
  $("rows").replaceChildren(...verdicts.map(v => {
    const link = node("button", v.verdict_id, "link");
    link.onclick = () => openDetail(v.verdict_id);
    return row(link, brt(v.created_at), v.side, v.action, rate(v.answers.action.p),
      v.superseded_by.length ? "Substituído" : v.gate.passed ? "Aprovado" : "Reprovado", price(v.manual_result_r));
  }));
  if (!verdicts.length) {
    const empty = row("Nenhum veredito nesta seleção.");
    empty.firstChild.colSpan = 7;
    $("rows").append(empty);
  }
  checks();
}

function verdictFailure() {
  recent = [];
  verdictLookupFailed = true;
  checks();
}

function loadRecentVerdicts() {
  return load("recent", () => api("verdicts?limit=20&order=desc"),
    data => { recent = data.verdicts; verdictLookupFailed = false; checks(); }, verdictFailure);
}

function loadVerdicts() {
  if (verdictAccessDenied) return;
  const filter = $("filter").value;
  if (filter === "all") requests.delete("recent");
  const query = filter === "all" ? "" : "&action=" + encodeURIComponent(filter);
  return load("verdicts", () => api("verdicts?limit=20&order=desc" + query), renderVerdicts, error => {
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

function showDetail(v) {
  selected = v;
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
  $("resultStatus").textContent = "";
}

function closeDetail() {
  requests.delete("detail");
  $("detail").hidden = true;
  selected = undefined;
}

function openDetail(id) {
  closeDetail();
  $("verdictError").textContent = "Carregando detalhe…";
  load("detail", () => api("verdicts/" + encodeURIComponent(id)), v => {
    $("verdictError").textContent = "";
    showDetail(v);
    $("detail").scrollIntoView({ block: "nearest" });
  }, error => { $("verdictError").textContent = error; });
}

$("dismiss").onclick = closeDetail;
$("filter").onchange = () => {
  closeDetail();
  if (verdictAccessDenied) return;
  recent = [];
  verdictLookupFailed = false;
  checks();
  loadVerdicts();
  if ($("filter").value !== "all") loadRecentVerdicts();
};
$("result").onsubmit = async event => {
  event.preventDefault();
  if (verdictAccessDenied) return;
  const original = selected;
  const patch = {};
  for (const name of patchFields) {
    const input = field("result", name);
    const value = input.value;
    if (value === "" || value === input.dataset.initial) continue;
    if (name === "executed") patch.executed = value === "true";
    else if (name === "closed_at") patch.closed_at = value + "-03:00";
    else patch[name] = input.valueAsNumber;
  }
  if (!Object.keys(patch).length) {
    $("resultStatus").textContent = "Preencha um campo com o novo resultado.";
    return;
  }
  const button = $("result").querySelector("button");
  button.disabled = true;
  $("resultStatus").textContent = "Salvando…";
  try {
    const saved = await api("verdicts/" + encodeURIComponent(original.verdict_id), patch);
    if (selected === original) {
      showDetail(saved);
      $("resultStatus").textContent = "Resultado salvo.";
    }
    await Promise.all([loadVerdicts(), $("filter").value !== "all" && loadRecentVerdicts()]);
  } catch (error) {
    if (selected === original) $("resultStatus").textContent = message(error);
  } finally {
    button.disabled = false;
  }
};

let recording = false, sending = false, planBusy = false;
let pendingPlan, displayedQuery;
const canWrite = () => Boolean(key && healthData && !verdictAccessDenied);
function controls() {
  const allowed = canWrite();
  $("journal").hidden = $("result").hidden = !allowed;
  $("savePlan").hidden = !allowed || recording;
  const canClose = allowed && !recording && known(dossier?.fimathe.marking.plan_id)
    && !dossier.management.reasons.includes("plan_not_active");
  $("closePlan").hidden = !canClose;
  $("closeControls").hidden = !canClose || !pendingPlan?.id;
  $("planConfirm").hidden = !allowed || !pendingPlan || recording;
  $("prepare").disabled = !allowed || !dossier || recording || planBusy || requests.has("dossier");
  $("prepare").hidden = recording;
  $("manual").inert = recording || planBusy;
  $("edit").disabled = !key || recording || planBusy;
  $("closePlan").disabled = $("confirmPlan").disabled = $("cancelPlan").disabled = planBusy;
  $("frozen").hidden = !recording;
  $("interval").disabled = recording;
  $("refresh").disabled = recording || refreshing;
}

function showPlan(action) {
  pendingPlan = action;
  controls();
  if (!action) return;
  $("planWarning").textContent = action.id ? "Fechar plano " + action.id + " · " + action.body.reason + "?"
    : "Salvar " + sideLabel(action.body.side) + " · CR " + action.body.cr_low + " – " + action.body.cr_high
      + " a partir de agora? " + (action.previous ? "Substituirá " + action.previous : "Sem plano a substituir.");
}

async function previousPlan(side) {
  const { plans } = await api("fimathe/plans");
  const serverNow = Date.parse(healthData?.time_utc ?? dossier?.asof_utc) + (Date.now() - sourceStart);
  return plans.find(p => p.side === side && p.status === "active" &&
    (!known(p.valid_until) || Date.parse(p.valid_until) > serverNow))?.plan_id;
}

$("savePlan").onclick = async () => {
  if (!canWrite() || recording || planBusy || !$("manual").reportValidity()) return;
  const { cr_low, cr_high, side } = Object.fromEntries(new FormData($("manual")));
  if (+cr_low >= +cr_high) {
    $("planStatus").textContent = "O CR superior precisa ser maior que o inferior.";
    return;
  }
  planBusy = true;
  showPlan();
  $("planStatus").textContent = "";
  try {
    const previous = await previousPlan(side);
    showPlan({ previous, body: { cr_mode: "manual", cr_low: +cr_low, cr_high: +cr_high, side } });
  } catch (error) {
    $("planStatus").textContent = message(error);
  } finally {
    planBusy = false;
    controls();
  }
};
$("manual").oninput = () => { showPlan(); renderManualPreview(); };
$("closeReason").onchange = () => {
  if (pendingPlan?.id) showPlan({ id: pendingPlan.id, body: { reason: $("closeReason").value } });
};
$("cancelPlan").onclick = () => showPlan();
$("closePlan").onclick = () => {
  const id = dossier?.fimathe.marking.plan_id;
  if (canWrite() && !recording && !planBusy && known(id)) {
    $("planStatus").textContent = "";
    showPlan({ id, body: { reason: $("closeReason").value } });
  }
};
$("confirmPlan").onclick = async () => {
  if (!canWrite() || !pendingPlan || recording || planBusy) return;
  const { id, body, previous } = pendingPlan;
  function reviewChange(current) {
    showPlan({ previous: current, body });
    $("planStatus").textContent = "O plano ativo mudou. Revise e confirme novamente.";
  }
  planBusy = true;
  controls();
  try {
    if (!id) {
      const current = await previousPlan(body.side);
      if (current !== previous) return reviewChange(current);
    }
    showPlan();
    const path = "fimathe/plans" + (id ? "/" + encodeURIComponent(id) + "/close" : "");
    let saved;
    try {
      saved = await api(path, { method: "POST", body: id ? body : { ...body, expected_active_plan_id: previous ?? "" } });
    } catch (error) {
      if (!id && error.status === 409) return reviewChange(await previousPlan(body.side));
      throw error;
    }
    $("planStatus").textContent = (id ? "Plano fechado · " : "Plano salvo · ") + saved.plan_id;
    manual = undefined;
    toggle("edit", "manual", false);
    await loadDossier();
  } catch (error) {
    $("planStatus").textContent = message(error);
  } finally {
    planBusy = false;
    controls();
  }
};

const questions = {
  cr_valid: "CR válido", closed_beyond_zn: "Fechou além da ZN", with_50_context: "Contexto de 50%",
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
    notes: $("notes").value.trim(), entry: f.reference_entry?.price ?? "missing",
    stop: f.stop_suggestion?.price ?? "missing", target: target ?? "missing",
  };
}

function previewGate() {
  const { gate, answers, override, notes, side } = verdictBody();
  const complete = side && Object.values(answers).every(a =>
    (a.answer || Number.isFinite(a.score)) && a.p >= 0 && a.p <= 1);
  const needsPass = !$("passOnly").hidden && answers.action.answer !== "pass";
  const review = !$("reviewWarning").hidden && !$("review").checked;
  $("notes").required = override;
  $("gatePreview").textContent = gate.version + " · " + (!complete ? "Preencha as respostas e probabilidades."
    : gate.passed ? "Aprovado" : "Reprovado · " + gate.failed_conditions.join(" · "));
  $("gatePreview").className = complete && !gate.passed ? "gold" : "";
  $("submitRecord").disabled = sending || !complete || needsPass || review || (override && !notes);
}
$("record").oninput = previewGate;

function finishRecord() {
  recording = false;
  $("record").hidden = true;
  $("record").reset();
  controls();
  schedule();
}
$("cancelRecord").onclick = () => {
  if (sending) return;
  $("recordStatus").textContent = "";
  finishRecord();
};
$("prepare").onclick = async () => {
  if (!canWrite() || recording || planBusy || !dossier || requests.has("dossier")) return;
  const previous = dossier.dossier_id;
  recording = true;
  clearTimeout(timer);
  showPlan();
  $("recordStatus").textContent = "Persistindo o dossiê…";
  try {
    const params = new URLSearchParams(displayedQuery.params);
    params.set("persist", "true");
    const data = await api("dossier/xauusd?" + params);
    if (!canWrite() || !recording) return finishRecord();
    renderDossier({ ...displayedQuery, data });
    loadBars(data.price_source, data.asof_utc);
    const f = data.fimathe;
    const levels = ["T1", "T2"].map(label => label + " " + price(f.targets.find(t => t.label === label)?.price));
    $("record").reset();
    $("snapshot").textContent = [data.dossier_id, show(f.side_resolved), f.state,
      "Entrada " + price(f.reference_entry?.price), "Stop " + price(f.stop_suggestion?.price), ...levels].join(" · ");
    $("sideChoice").hidden = known(f.side_resolved);
    $("recordSide").required = !known(f.side_resolved);
    $("passOnly").hidden = !["buy_armed", "sell_armed", "waiting"].includes(f.state);
    $("reviewWarning").hidden = previous === data.dossier_id;
    $("review").required = !$("reviewWarning").hidden;
    $("record").hidden = false;
    $("recordStatus").textContent = "";
    previewGate();
  } catch (error) {
    $("recordStatus").textContent = message(error);
    finishRecord();
  }
};
$("record").onsubmit = async event => {
  event.preventDefault();
  if (!canWrite() || !recording || sending || $("record").hidden) return;
  previewGate();
  if ($("submitRecord").disabled || !$("record").reportValidity()) return;
  sending = $("submitRecord").disabled = $("cancelRecord").disabled = true;
  $("recordStatus").textContent = "Registrando…";
  try {
    const saved = await api("verdicts", { method: "POST", body: verdictBody() });
    $("recordStatus").textContent = "Veredito registrado · " + saved.verdict_id;
    finishRecord();
    await Promise.all([loadVerdicts(), $("filter").value !== "all" && loadRecentVerdicts(), loadWeekly()]);
  } catch (error) {
    $("recordStatus").textContent = message(error);
    if (verdictAccessDenied) finishRecord();
  } finally {
    sending = $("cancelRecord").disabled = false;
    if (recording) previewGate();
  }
};

function schedule() {
  clearTimeout(timer);
  const mode = $("interval").value;
  if (!key || recording || mode === "off") return;
  const quarter = 15 * 60000;
  const delay = mode === "30" ? 30000 : quarter - Date.now() % quarter + 5000;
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
  if (!key || recording || refreshing) return;
  refreshing = true;
  clearTimeout(timer);
  $("refresh").disabled = true;
  $("updated").textContent = "Atualizando…";
  $("error").textContent = "";
  try {
    health(await api("health"));
    if (recording) return;
    const includeWeekly = manualRefresh || !connected;
    connected = true;
    await Promise.all([
      loadDossier(), loadVerdicts(),
      !verdictAccessDenied && $("filter").value !== "all" && loadRecentVerdicts(),
      includeWeekly && loadWeekly(),
      load("news", () => api("news/gold?hours=24&limit=10"),
        data => renderList("news", data.items, data.source_status.rss === "ok"
          ? "Nenhuma manchete nas últimas 24 h." : "Fonte RSS indisponível ou desatualizada.",
          n => [n.title, [brt(n.published_utc) + " BRT", n.source, ...n.tags].join(" · ")]),
        error => { $("news").replaceChildren(node("li", error, "negative")); }),
      load("events", () => api("calendar/next?hours=48"),
        data => renderList("events", data.events, data.source.stale
          ? "Calendário indisponível ou desatualizado." : "Nenhum evento no período.",
          e => [e.title, brt(e.time_utc) + " · " + e.currency]),
        error => { $("events").replaceChildren(node("li", error, "negative")); }),
    ]);
  } catch (error) {
    health();
    decision();
    $("error").textContent = message(error) + " Dados anteriores podem estar desatualizados.";
  } finally {
    refreshing = false;
    controls();
    schedule();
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
$("interval").onchange = schedule;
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
