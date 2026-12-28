"""Fronteira entre a interface estática pública e a API autenticada."""

import json
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.foundation.conftest import KEYS
from xau.calc.atr import atr
from xau.calc.flow import adx_state
from xau.calc.types import MISSING, Bar
from xau.calc.volatility import atr_ratio_20

CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "img-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)


def assert_public(content: str) -> None:
    assert "XAU_VERDICTS_KEY" not in content
    assert all(key not in content for key in KEYS.values())


def test_ui_public_and_isolated(client: TestClient) -> None:
    response = client.get("/ui")
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/html; charset=utf-8"
    assert_public(response.text)
    assert "demo" not in response.text.lower()
    head = response.text.split("</head>", 1)[0]
    assert '<link rel="icon" type="image/svg+xml" href="/ui/assets/favicon.svg">' in head
    assert '<link rel="icon" href="/favicon.ico" sizes="any">' in head
    assert '<link rel="apple-touch-icon" href="/ui/assets/apple-touch-icon.png">' in head
    assert "gradient.js" not in response.text
    assert '<script type="module" src="/ui/assets/app.js">' in response.text
    assert "bgCanvas" not in response.text
    assert "reference-band" not in response.text
    for anchor in ("operacao", "indicadores", "diario"):
        assert f'href="#{anchor}"' in response.text
        assert response.text.count(f'id="{anchor}"') == 1
    targets = response.text.split('id="targetLabel"', 1)[1].split("</select>", 1)[0]
    assert re.findall(r"<option>(.*?)</option>", targets) == ["missing", "T1", "T2"]
    warning = response.text.split('id="reviewWarning"', 1)[1].split("</label>", 1)[0]
    assert "O dossiê mudou ao congelar — revise os dados antes de registrar. Confirmo a revisão." in warning
    assert 'src="/ui/assets/lightweight-charts.standalone.production.js"' in response.text
    assert not re.search(r"<style\b|\sstyle\s*=", response.text, re.I)
    assert (
        response.text.index('id="decision"')
        < response.text.index('id="decisionContext"')
        < response.text.index('id="chartCard"')
    )
    assert not re.search(r"\son\w+\s*=|<script(?![^>]*src=)", response.text, re.I)
    context = response.text.split('id="decisionContext"', 1)[1].split("</section>", 1)[0]
    for block in (
        '<span id="opSummary" class="badge muted"></span>',
        '<div id="opStages" aria-hidden="true"></div>',
        '<svg id="delayMeter" viewBox="0 0 200 42" preserveAspectRatio="none" aria-hidden="true"></svg>',
        '<small id="pauseLine"><b id="pause"></b></small>',
        '<div id="costHighlights" class="cost-highlights">',
        "D1 a favor · H4 não contra",
        'id="delayHint"',
        "Fora de NY Late · pausa &gt; 1h",
        'id="costSpread"',
        '<dl id="costs" hidden>',
        'id="quoteToggle"',
        'aria-controls="costs">Detalhes da cotação ▾',
        'id="contextDetailsToggle"',
        'aria-controls="contextGrid">Detalhes ▾',
        "Ref. custo (gate sem R:R mín.) · 0,01 = US$ 1",
    ):
        assert block in context
    assert "opPipeline" not in context
    assert "Pausa estimada" not in context
    criteria = re.findall(r"<li>(.*?)</li>", context, re.S)
    assert len(criteria) == 5
    for card, (heading, status, detail) in zip(
        criteria,
        [
            ("1. Macro D1/H4", "opMacro", "macro"),
            ("2. Sessão &amp; Pausa NY", "opSession", "nySession"),
            ("3. Gatilho &amp; Atraso", "opTrigger", "delayMeter"),
            ("4. Alvo T2 &amp; Custo", "opTarget", "costHighlights"),
            ("5. Gestão &amp; Diário", "opJournal", "opJournalNote"),
        ],
        strict=True,
    ):
        assert context.count(heading) == context.count(f'id="{detail}"') == 1
        assert card.index(f"<h3>{heading}</h3>") < card.index(f'id="{status}"') < card.index(f'id="{detail}"')
    assert context.count("encerrar") == 1
    assert "Sem saída auto em clímax/ZN · encerrar &lt; 17h NY" in criteria[-1]
    assert "Alvo de referência: T2 (offset 0) · T1 mantido para comparação na calibração." in response.text
    cards = response.text.split('<div class="cards">', 1)[1].split('<details id="gate"', 1)[0]
    indicators = cards.split('<section class="panel">')[1:5]
    assert 'id="breakout"' not in response.text and 'id="doubleH1"' in criteria[0]
    for panel, metric in zip(indicators, ("atr", "volume", "adx", "body"), strict=True):
        assert "<small>M15</small>" in panel
        assert f'aria-controls="{metric}Help"' in panel
        assert f'id="{metric}Help" hidden' in panel
    assert '<div class="periods" id="adxPeriods"></div>' in indicators[2]
    assert cards.count('class="periods"') == 1
    assert 'id="strengthComparison"' not in response.text
    assert cards.count('<section class="panel">') == 6
    assert re.findall(r"<h2>(.*?)</h2>", cards) == [
        "Volatilidade · ATR",
        "Volume · RVOL",
        "Direção e força · ADX",
        "Impulso · Corpo/ATR",
        "Notícias e calendário",
        "Permanência",
    ]
    actions = response.text.split('class="line end channel-actions">', 1)[1].split("</div>", 1)[0]
    assert actions.index('id="edit"') < actions.index('id="closePlan" class="ghost-danger" hidden')
    confirm = response.text.split('id="planConfirm" class="line" hidden>', 1)[1].split("</div>", 1)[0]
    assert '<label id="closeControls" hidden>Motivo <select id="closeReason">' in confirm
    assert 'id="confirmPlan" class="primary"' in confirm and 'id="cancelPlan"' in confirm
    assert response.text.count("<details") >= 5
    assert not re.search(r"<details\b[^>]*\bopen\b", response.text, re.I)
    for block in (
        'id="decision" data-tone="neutral"',
        'id="statusBanner" role="status"',
        'id="orphanOpen" class="line orphan-open" role="status" hidden',
        'id="openActiveTrade" class="link-chip" hidden>Abrir veredito',
        '<small id="bodySource"></small>',
        "Desde (BRT, só consulta)",
        'id="resultPreview" role="status"',
        "Preencher saída, fechamento ou resultado encerra o acompanhamento Em operação.",
        'id="source"',
        'id="session"',
        'id="interval"',
        'id="refresh"',
        'id="barTime"',
        'id="timeframes"',
        'id="levels"',
        'id="channelBadge" class="badge muted" hidden',
        'id="chartSync" role="status" hidden',
        'id="resetZoom"',
        'id="expandChart" aria-pressed="false"',
        'id="adxLabel"',
        '<svg id="volumeMeter" viewBox="0 2 200 15"',
        'Faixa do estudo · ≥ 0,80×</span><b id="volumeRef">',
        'id="volumeSpark"',
        '<svg id="spark"',
        '<svg id="atrMeter" viewBox="0 2 200 15"',
        'Faixa do estudo · 0,80× a 1,40×</span><b id="atrRef">',
        'id="atrSlider"',
        'id="atrExample"',
        "volatilidade normal de 0,80× a 1,25×",
        '<svg id="diMeter"',
        '<span class="badge" id="strength">',
        '<small id="diBias">',
        '<strong id="bodyRatio">',
        '<span class="badge" id="bodyRegime">',
        '<svg id="bodyMeter" viewBox="0 2 200 15"',
        "Acima de 60%",
        '<small id="riskReason"></small>',
        'id="correctOpen" class="link-chip" hidden',
        'id="correctForm" class="controls" hidden',
        '<svg id="riskMeter"',
        '<svg id="ruler"',
        'id="channelTips"',
        'id="manual"',
        'id="manualPreview"',
        'id="volumeMeter"',
        'id="rvol"',
        'id="adx"',
        'id="risk"',
        'id="countdown"',
        'id="management"',
        "Permanência",
        "Observacional",
        "Contexto de decisão",
        "Salvar plano ativo",
        "Fechar plano",
        "Preparar registro",
        "Registrar veredito",
        "Limpar chave",
        "Fechamento M15",
        'id="gate"',
        'id="verdicts"',
        'id="weekly"',
        'id="sources"',
    ):
        assert block in response.text
    assert response.headers["content-security-policy"] == CSP
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"


@pytest.mark.parametrize(
    ("path", "mime"),
    [
        ("/ui/assets/favicon.svg", "image/svg+xml; charset=utf-8"),
        ("/ui/assets/favicon.ico", "image/x-icon"),
        ("/ui/assets/apple-touch-icon.png", "image/png"),
        ("/favicon.ico", "image/x-icon"),
    ],
)
def test_public_icons(client: TestClient, path: str, mime: str) -> None:
    response = client.get(path)
    assert response.status_code == 200
    assert response.headers["content-type"] == mime
    assert response.content
    assert_public(response.content.decode("latin-1"))
    etag = response.headers["etag"]
    cached = client.get(path, headers={"If-None-Match": etag})
    assert cached.status_code == 304 and not cached.content
    for result in (response, cached):
        assert result.headers["etag"] == etag
        assert result.headers["cache-control"] == "public, max-age=86400"
        assert result.headers["content-security-policy"] == CSP
        assert result.headers["x-content-type-options"] == "nosniff"
        assert result.headers["x-frame-options"] == "DENY"
        assert result.headers["referrer-policy"] == "no-referrer"
        assert result.headers["cross-origin-resource-policy"] == "same-origin"


@pytest.mark.parametrize(
    ("filename", "mime"),
    [
        ("app.css", "text/css"),
        ("app.js", "application/javascript"),
        ("chart.js", "application/javascript"),
        ("lightweight-charts.standalone.production.js", "application/javascript"),
        ("lightweight-charts.LICENSE.txt", "text/plain"),
        ("lightweight-charts.NOTICE.txt", "text/plain"),
    ],
)
def test_ui_assets(client: TestClient, filename: str, mime: str) -> None:
    response = client.get(f"/ui/assets/{filename}")
    assert response.status_code == 200
    assert response.headers["content-type"] == f"{mime}; charset=utf-8"
    assert response.content
    assert response.headers["content-security-policy"] == CSP
    if filename in {"app.js", "chart.js"}:
        assert not re.search(
            r"""innerHTML|outerHTML|insertAdjacentHTML|\.style\s*\.|setAttribute\s*\(\s*["']style["']""",
            response.text,
            re.I,
        )
        assert not re.search(r"[?&](?:x-api-key|api_key|key)=", response.text, re.I)
    if filename == "app.js":
        assert "demo" not in response.text.lower()
        assert " confirmada" not in response.text and "window.confirm" not in response.text
        for token in (
            "channelGuidance",
            "Em operação · ",
            "findOpenVerdict",
            "verdicts?open_only=true&limit=101&order=desc",
            "openForPlan",
            "renderPermanence",
            "tp1_reached",
            "tp2_reached",
            "Base: entrada registrada",
            "Decisão anterior",
            "Selecione o alvo (T1 ou T2)",
            "Contradiz fato do motor",
            "Simulação mecânica",
            "Executadas",
            "registeredEntry",
            "Apenas novas entradas",
            "PnL atual · 0,01",
            "PnL M15 · 0,01",
            "Risco orig. · 0,01",
            "Alvo real",
            "Até stop · spread",
            "channel-metrics",
            "Tamanho do CR",
            "Linha de 50%",
            "channel-alerts",
            "Ocultar alertas",
            "sideLabel",
            "renderManualPreview",
            "warningLabel",
            "Muito apertado",
            "Muito largo",
            "Faixa ideal",
            "cr_size_outside_soft_bounds",
            "Gatilho M15 · gate aprovado",
            "trigger_close_consumed_pct",
            "ny_daily_pause_in_minutes",
            "America/New_York",
            "Gatilho M15 detectado",
            "Sem veredito para este dossiê",
            "Sem permissão para ler vereditos (chave read)",
            "Erro ao consultar vereditos",
            "XM Live",
            "Nuvem Fallback",
            "can_read_verdicts",
            "price_source_is_fallback",
            "liquidity_session",
            "sessionStorage",
            "localStorage",
            '"X-API-Key": key',
            'persist: "false"',
            "enter_by_volume_regime",
            "enter_by_volatility_regime",
            "flow.vwap.value",
            'display("red"',
            'display("amber"',
            'display("green"',
        ):
            assert token in response.text
    if filename == "chart.js":
        for token in (
            "attributionLogo: false",
            'title: "Entrada registrada"',
            'title: "Stop registrado"',
            'title: "Alvo reg. "',
            "VWAP M15 · dia UTC",
            "candles.removePriceLine(line)",
            "HistogramSeries",
            'title: "RVOL 1,0×", axisLabelVisible: true',
            "rvol_20",
            "VWAP",
            "spread_points",
        ):
            assert token in response.text
    assert_public(response.text)


@pytest.mark.parametrize(
    "path",
    [
        "absent.js",
        ".env",
        "../../.env",
        "..%2Findex.html",
        "%2e%2e%2frouter.py",
        "..%5Crouter.py",
        "%2Fetc%2Fpasswd",
        "app.js%00",
        "app.js:stream",
    ],
)
def test_ui_rejects_unknown_assets(client: TestClient, path: str) -> None:
    assert client.get(f"/ui/assets/{path}").status_code in {400, 404}


def test_ui_does_not_open_api(app: FastAPI, client: TestClient) -> None:
    paths = app.openapi()["paths"]
    assert "/ui" not in paths
    assert "/favicon.ico" not in paths
    assert "/v1/health" in paths
    for template, operations in paths.items():
        if not template.startswith("/v1/"):
            continue
        path = re.sub(r"\{[^}]+\}", "example", template)
        for method in operations.keys() & {"get", "post", "patch", "put", "delete"}:
            response = client.request(method.upper(), path)
            assert response.status_code == 401, (method, path)
            assert response.json()["error"]["code"] == "unauthorized"


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js not available")
def test_dashboard_behaviour() -> None:
    result = subprocess.run(
        ["node", str(Path(__file__).with_name("dashboard.mjs")), "--indicators"],
        check=True,
        timeout=15,
        stdout=subprocess.PIPE,
    )
    data = json.loads(result.stdout)
    bars = [
        Bar(datetime.fromisoformat(b["open_utc"]), b["o"], b["h"], b["l"], b["c"]) for b in data["list"]
    ]
    values = atr(bars)
    for i, point in enumerate(data["points"], 1):
        expected = adx_state(bars[:i])
        for field in ("adx_14", "plus_di", "minus_di"):
            assert point.get(field, MISSING) == expected[field]
        assert point.get("atr_ratio_20", MISSING) == atr_ratio_20(values[:i])


@pytest.mark.parametrize(
    "name", ["", "app.css", "app.js", "chart.js", "lightweight-charts.standalone.production.js"]
)
def test_ui_conditional_cache(client: TestClient, name: str) -> None:
    path = f"/ui/assets/{name}" if name else "/ui"
    policy = "public, max-age=86400" if name.startswith("lightweight") else "no-cache"
    first = client.get(path)
    assert first.headers["cache-control"] == policy
    etag = first.headers["etag"]
    cached = client.get(path, headers={"If-None-Match": etag})
    assert cached.status_code == 304 and not cached.content
    assert cached.headers["cache-control"] == policy and cached.headers["etag"] == etag
    assert client.get(path, headers={"If-None-Match": '"different"'}).status_code == 200
    assert client.get("/v1/health").headers["cache-control"] == "no-store"
