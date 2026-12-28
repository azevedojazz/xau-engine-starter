const $ = id => document.getElementById(id);
const samePrice = (a, b) => Number.isFinite(a) && Number.isFinite(b) && Math.round(a * 100) === Math.round(b * 100);
const PALETTES = {
  light: {
    panel: "#ffffff", muted: "#546379", line: "#dce2e9",
    accent: "#1662b5", positive: "#087454", negative: "#b83242",
    gold: "#935907", zone: "#3771b3", vwap: "#8756ae",
    up: "#09826f", down: "#cd4751", quiet: "#d4dbe5", normal: "#8b9cb2",
  },
  dark: {
    panel: "#0e1420", muted: "#a4b4c8", line: "#243044",
    accent: "#73b6ff", positive: "#55dcb1", negative: "#ff8994",
    gold: "#f2bd67", zone: "#7faeff", vwap: "#c99af7",
    up: "#33c3a6", down: "#ef6875", quiet: "#39485c", normal: "#7188a3",
  },
};
const color = name => {
  const mode = document.documentElement.dataset.theme === "dark" ? "dark" : "light";
  return PALETTES[mode][name] ?? getComputedStyle(document.documentElement).getPropertyValue("--" + name).trim();
};
const number = new Intl.NumberFormat("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
export const price = value => Number.isFinite(value) ? number.format(value) : "—";

// Lightweight Charts posiciona as viradas de dia à meia-noite UTC.
// Deslocar a série inteira mantém essas marcas e o cursor na mesma escala BRT.
const chartSeconds = iso => Date.parse(iso) / 1000 - 3 * 3600;
const clock = new Intl.DateTimeFormat("pt-BR", {
  timeZone: "UTC", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit",
});
export const brt = iso => Number.isFinite(chartSeconds(iso)) ? chartTime(chartSeconds(iso)) : "—";
const chartTime = t => clock.format(t * 1000);
const { createChart, CandlestickSeries, HistogramSeries, LineSeries, LineStyle, TickMarkType } = LightweightCharts;
const chart = createChart($("chart"), {
  autoSize: true,
  layout: { attributionLogo: false, panes: { enableResize: false }, fontFamily: "system-ui, sans-serif" },
  localization: { locale: "pt-BR", timeFormatter: chartTime, priceFormatter: price },
  timeScale: {
    rightOffset: 6, timeVisible: true, secondsVisible: false, borderVisible: false,
    tickMarkFormatter(t, type) {
      const stamp = chartTime(t);
      return type >= TickMarkType.Time ? stamp.slice(-5) : stamp.slice(0, 5);
    },
  },
  rightPriceScale: { borderVisible: false, scaleMargins: { top: 0.08, bottom: 0.08 } },
  handleScroll: { vertTouchDrag: false },
});

const candles = chart.addSeries(CandlestickSeries, { borderVisible: false });
const volume = chart.addSeries(HistogramSeries, {
  priceLineVisible: false, lastValueVisible: false,
  priceFormat: { type: "custom", minMove: 0.01, formatter: value => price(value) + "x" },
  autoscaleInfoProvider(original) {
    const info = original();
    if (info?.priceRange) info.priceRange.maxValue = Math.max(1.2, info.priceRange.maxValue);
    return info;
  },
}, 1);
chart.panes()[0].setStretchFactor(4);
volume.priceScale().applyOptions({ scaleMargins: { top: 0.16, bottom: 0 } });
const average = volume.createPriceLine({
  price: 1, lineStyle: LineStyle.Dashed, lineWidth: 1, title: "RVOL 1,0×", axisLabelVisible: true,
});
let bars = new Map();
let latest;
let timeframe;
let priceSource;
let levels = [];
let lines = [];

// Mantém a mesma janela e inicialização de calc/atr.py, volatility.py e flow.py.
export function indicators(list, options = {}) {
  const { period = 14, method = "sma" } = options;
  const ranges = [], atr = [];
  let sum = 0, tr = 0, plus = 0, minus = 0, adx = 0;
  return list.map((bar, i) => {
    const point = { time: chartSeconds(bar.open_utc) };
    const prev = list[i - 1];
    const range = prev ? Math.max(bar.h, prev.c) - Math.min(bar.l, prev.c) : bar.h - bar.l;
    ranges.push(range);
    sum += range - (ranges[i - period] ?? 0);
    if (i >= period - 1) {
      const value = method === "rma" && atr.length
        ? (atr.at(-1) * (period - 1) + range) / period : sum / period;
      atr.push(value);
    }
    if (atr.length >= 20) {
      const mean = atr.slice(-20).reduce((a, b) => a + b, 0) / 20;
      if (mean > 0) point.atr_ratio_20 = Number((atr.at(-1) / mean).toFixed(4));
    }
    if (!prev) return point;
    const up = bar.h - prev.h, down = prev.l - bar.l;
    if (i > 14) {
      tr -= tr / 14;
      plus -= plus / 14;
      minus -= minus / 14;
    }
    tr += range;
    if (up > Math.max(down, 0)) plus += up;
    if (down > Math.max(up, 0)) minus += down;
    if (i < 14) return point;
    const dx = plus + minus ? 100 * Math.abs(plus - minus) / (plus + minus) : 0;
    adx += i < 28 ? dx / 14 : (dx - adx) / 14;
    if (i >= 27 && tr) {
      point.adx_14 = Number(adx.toFixed(2));
      point.plus_di = Number((100 * plus / tr).toFixed(2));
      point.minus_di = Number((100 * minus / tr).toFixed(2));
    }
    return point;
  });
}

const adxToggle = document.createElement("input");
adxToggle.type = "checkbox";
const adxLegend = document.createElement("label");
adxLegend.className = "gold";
adxLegend.append(adxToggle, "ADX");
const studies = [];
let history = [];
let threshold;

function drawAdx() {
  $("adxLabel").hidden = !studies.length || !bars.size;
  for (const { series, field, tone } of studies) {
    series.applyOptions({ color: color(tone) });
    series.setData(history.filter(p => Number.isFinite(p[field])).map(p => ({ time: p.time, value: p[field] })));
  }
  threshold?.applyOptions({ color: color("muted") });
}

adxToggle.onchange = () => {
  $("plot").classList.toggle("has-adx", adxToggle.checked);
  if (adxToggle.checked) {
    for (const [field, tone] of [["adx_14", "gold"], ["plus_di", "positive"], ["minus_di", "negative"]]) {
      const series = chart.addSeries(LineSeries, {
        lineWidth: field === "adx_14" ? 2 : 1, priceLineVisible: false, lastValueVisible: false,
        autoscaleInfoProvider(original) {
          const info = original();
          if (info?.priceRange) {
            info.priceRange.minValue = Math.min(20, info.priceRange.minValue);
            info.priceRange.maxValue = Math.max(20, info.priceRange.maxValue);
          }
          return info;
        },
      }, 2);
      studies.push({ series, field, tone });
    }
    threshold = studies[0].series.createPriceLine({
      price: 20, title: "ADX 20", lineStyle: LineStyle.Dashed, lineWidth: 1,
    });
  } else {
    threshold = undefined;
    for (const { series } of studies.splice(0)) chart.removeSeries(series);
    if (chart.panes().length > 2) chart.removePane(2);
  }
  drawAdx();
};

function drawVolume() {
  const [weak, normal, strong] = ["quiet", "normal", "accent"].map(color);
  let hasVolume = false;
  volume.setData(Array.from(bars, ([time, bar]) => {
    const value = bar.rvol_20;
    if (!Number.isFinite(value)) return { time };
    hasVolume = true;
    return { time, value, color: value < 0.75 ? weak : value > 1.30 ? strong : normal };
  }));
  const isCloudFallback = priceSource === "twelvedata" || priceSource === "oanda_practice";
  $("adxLabel").textContent = "Força · ADX (" + timeframe + ")";
  $("volumeLabel").textContent = "RVOL · 20 (" + timeframe + ")" +
    (hasVolume ? "" : isCloudFallback ? " · indisponível no fallback" : " · histórico insuficiente");
  average.applyOptions({ color: color("muted") });
}

function showCandle(bar) {
  $("ohlc").replaceChildren();
  if (!bar) return;
  for (const [label, value] of [
    ["", brt(bar.open_utc)], ["A", price(bar.o)], ["Máx", price(bar.h)],
    ["Mín", price(bar.l)], ["F", price(bar.c)],
    ["RVOL", Number.isFinite(bar.rvol_20) ? price(bar.rvol_20) + "×" : "—"],
    ["Spread", Number.isFinite(bar.spread_points) ? bar.spread_points + " pt" : "—"],
  ]) {
    const span = document.createElement("span");
    const b = document.createElement("b");
    b.textContent = value;
    span.append(label + " ", b);
    $("ohlc").append(span);
  }
}

chart.subscribeCrosshairMove(event => showCandle(bars.get(event.time) ?? latest));

export function hasBars(tf, source) {
  return Boolean(source) && bars.size > 0 && priceSource === source && timeframe === tf;
}

const defaultRange = count => ({ from: Math.max(0, count - 90), to: count + 5 });

export function resetZoom() {
  if (bars.size) chart.timeScale().setVisibleLogicalRange(defaultRange(bars.size));
}

export function setBars(data, message = "Sem velas fechadas neste período.", points = []) {
  const list = data.bars;
  const range = hasBars(data.tf, data.source) ? chart.timeScale().getVisibleLogicalRange() : null;
  priceSource = data.source;
  timeframe = data.tf;
  bars = new Map(list.map(bar => [chartSeconds(bar.open_utc), bar]));
  history = points;
  latest = list.at(-1);
  candles.setData(Array.from(bars, ([time, bar]) => ({
    time, open: bar.o, high: bar.h, low: bar.l, close: bar.c,
  })));
  drawVolume();
  drawAdx();
  $("volumeLabel").hidden = !list.length;
  $("resetZoom").disabled = !list.length;
  $("emptyChart").hidden = list.length > 0;
  $("emptyChart").textContent = message;
  showCandle(latest);
  if (list.length) chart.timeScale().setVisibleLogicalRange(range ?? defaultRange(list.length));
}

// A primitiva usa a escala das velas também no zoom e no redimensionamento.
const bands = {
  zOrder: () => "bottom",
  renderer: () => ({
    draw(target) {
      target.useMediaCoordinateSpace(({ context, mediaSize }) => {
        context.save();
        context.globalAlpha = 0.09;
        for (const { prices, ink } of levels) {
          if (prices.length !== 2) continue;
          const [a, b] = prices.map(p => candles.priceToCoordinate(p));
          if (a === null || b === null) continue;
          context.fillStyle = ink;
          context.fillRect(0, a, mediaSize.width, b - a);
        }
        context.restore();
      });
    },
  }),
};
candles.attachPrimitive({
  paneViews: () => [bands],
  autoscaleInfo() {
    const prices = levels.flatMap(level => level.prices);
    if (!prices.length) return null;
    return { priceRange: { minValue: Math.min(...prices), maxValue: Math.max(...prices) } };
  },
});

const overlays = [
  ["CR", "gold", f => [f.cr.cr_low, f.cr.cr_high]],
  ["50%", "muted", f => [f.slice_50]],
  ["ZN", "zone", f => [f.zn.zn_inner_edge, f.zn.zn_outer_edge]],
  ["Stop", "negative", f => [f.stop_suggestion.price]],
  ["VWAP", "vwap", (_, value) => [value]],
  ...["T1", "T2"].map(label => [label, "positive", f => [f.targets.find(t => t.label === label)?.price]]),
].map(([name, tone, read]) => {
  const input = document.createElement("input");
  input.type = "checkbox";
  input.checked = true;
  input.addEventListener("change", drawLevels);
  const label = document.createElement("label");
  label.className = tone;
  label.append(input, name);
  $("levels").append(label);
  return { input, name, tone, read, prices: [] };
});

$("levels").append(adxLegend);

function drawLevels() {
  for (const line of lines) candles.removePriceLine(line);
  lines = [];
  levels = overlays.filter(o => o.input.checked && !o.input.disabled)
    .map(o => ({ ...o, ink: color(o.tone) }));
  const edges = new Set();
  for (const { name, prices, ink } of levels) {
    for (const p of prices) {
      // A ZN pode começar exatamente na borda do CR.
      if (prices.length === 2 && edges.has(p)) continue;
      if (prices.length === 2) edges.add(p);
      lines.push(candles.createPriceLine({
        price: p, color: ink, lineWidth: 1, axisLabelVisible: true,
        title: prices.length === 2 ? "" : name,
        lineStyle: prices.length === 2 ? LineStyle.Solid : name === "VWAP" ? LineStyle.Dotted : LineStyle.Dashed,
      }));
    }
  }
}

let registeredLines = [];
let registeredLevels = [];

function drawRegistered() {
  for (const line of registeredLines) candles.removePriceLine(line);
  registeredLines = registeredLevels.map(({ price, title, tone, lineStyle }) => candles.createPriceLine({
    price, title, color: color(tone), lineStyle, lineWidth: 1, axisLabelVisible: true,
  }));
}

export function setLevels(f, vwap, registered) {
  const { entry, stop, target, targetLabel } = typeof registered === "number" ? { entry: registered } : registered ?? {};
  registeredLevels = [];
  if (f && Number.isFinite(entry)) registeredLevels.push({
    price: entry, title: "Entrada registrada", tone: "accent", lineStyle: LineStyle.Solid,
  });
  if (f && Number.isFinite(stop) && !samePrice(stop, f.stop_suggestion?.price)) registeredLevels.push({
    price: stop, title: "Stop registrado", tone: "negative", lineStyle: LineStyle.Dashed,
  });
  if (f && Number.isFinite(target) && !f.targets.some(t =>
    t.label === targetLabel && samePrice(t.price, target))) registeredLevels.push({
    price: target, title: "Alvo reg. " + (targetLabel || "Alvo"), tone: "positive", lineStyle: LineStyle.Dashed,
  });
  for (const overlay of overlays) {
    const prices = f ? overlay.read(f, vwap) : [];
    overlay.prices = prices;
    overlay.input.disabled = !prices.length || !prices.every(Number.isFinite);
    overlay.input.parentNode.title = overlay.name === "VWAP" ? "VWAP M15 · dia UTC"
      : overlay.input.disabled ? "Sem nível no dossiê" : prices.map(price).join(" – ");
  }
  drawLevels();
  drawRegistered();
}

export function theme(dark) {
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  $("theme").textContent = dark ? "Tema claro" : "Tema escuro";
  chart.applyOptions({
    layout: { background: { color: color("panel") }, textColor: color("muted") },
    grid: { vertLines: { visible: false }, horzLines: { color: color("line") } },
  });
  drawVolume();
  drawAdx();
  candles.applyOptions({
    upColor: color("up"), wickUpColor: color("up"),
    downColor: color("down"), wickDownColor: color("down"),
  });
  drawLevels();
  drawRegistered();
}
