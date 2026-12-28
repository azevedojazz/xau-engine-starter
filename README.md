# XAU Engine

API de dossiê **só de fatos** para análise de ouro (XAU/USD, símbolo `GOLD` na XM) com a técnica Fimathe no modo do Vision.

O motor coleta preço/calendário/notícias, calcula fatos determinísticos (canal de referência, zona neutra, gatilho, stop/alvos sugeridos, ATR, tendência) e serve JSON para um juiz externo. Todo veredito pode ser registrado.

**O que este sistema nunca faz:** enviar ordens, guardar credenciais de corretora, dar recomendação de compra/venda, aprender limiares sozinho, ou rodar LLM no caminho do dossiê. Só fatos — dúvida vira `"missing"`, nunca chute.

Especificação: [`docs/brief.md`](docs/brief.md) · dossiê/planos: [`docs/dossier.md`](docs/dossier.md) · deploy grátis: [`docs/deploy-free.md`](docs/deploy-free.md) · guias visuais: [`docs/guia-visual-xau-engine.html`](docs/guia-visual-xau-engine.html) e [`docs/guia-marcacao-canais-fimathe.html`](docs/guia-marcacao-canais-fimathe.html).

> Infraestrutura de apoio à decisão, **não** é recomendação de investimento. Comece em **conta demo**.

## Início rápido

Requer Python 3.12 e [`uv`](https://docs.astral.sh/uv/).

```bash
uv sync --python 3.12
cp .env.example .env
# Edite .env: DATABASE_URL e, na 1ª execução, API_KEYS_BOOTSTRAP
# Formato: read:CHAVE1,ingest:CHAVE2,verdicts:CHAVE3,admin:CHAVE4
# Gere chaves: python -c "import secrets; print(secrets.token_urlsafe(32))"
mkdir -p data
uv run alembic upgrade head
uv run python -m xau
```

Depois que as chaves forem criadas no banco (hash + salt), **remova `API_KEYS_BOOTSTRAP` do `.env`**.

Gates locais:

```bash
uv run pytest
uv run ruff check .
uv run mypy
```

No Windows sem `make`, rode os mesmos comandos do [`Makefile`](Makefile) diretamente (`uv run pytest`, `uv run ruff check .`, etc.). Com `make` disponível: `make check`, `make run`, `make migrate`, `make smoke`, `make backup`.

## Docker / Compose

Há `Dockerfile` e `docker-compose.yml` (API em `127.0.0.1:8000`, volume `./data`, config só leitura). **Não testado nesta máquina.**

```bash
# prepare .env e ./data no host
docker compose up -d --build
```

Exponha na internet só atrás de proxy TLS (Caddy / Cloudflare Tunnel). A aplicação escuta em localhost no compose.

Deploy em nuvem (URL fixa HTTPS + PostgreSQL): gratuito em [`docs/deploy-free.md`](docs/deploy-free.md) (`render.yaml` + Supabase/Neon).

## Preço híbrido e sincronização

O motor prioriza XM (`MT5_SOURCE=xm_mt5` no cliente, padrão legado `mt5_push`). Em nuvem, use a URL HTTPS fixa `.cloud.run` em `XAU_API_URL`. Quando a XM fica desatualizada, o motor procura M15 fechado na OANDA (`OANDA_API_TOKEN`, `OANDA_ACCOUNT_ID`, `OANDA_ENV=practice`) e depois na Twelve Data (`TWELVEDATA_API_KEY`). O identificador da OANDA permanece `oanda_practice` também em live. Consulte `price_source` na saúde, nas barras e no dossiê. Para inspecionar outra série, use `/v1/bars/xauusd?source=xm_mt5`.

Em scale-to-zero, defina `SCHEDULER_ENABLED=false` e chame `POST /v1/internal/sync` com `X-API-Key` de ingestão. Sem corpo, atualiza preço, calendário e notícias. Exemplo para forçar só preço mesmo com XM ativa ou em cooldown: `{"components":["price"],"force":true}`. A trava por componente continua valendo. Os intervalos padrão são 120 s, 360 min e 5 min, respectivamente. Dossiês sem `asof` também tentam atualizar as fontes em dev/prod (`LAZY_SYNC_ENABLED=false` desativa). Replay explícito usa apenas o banco.

O calendário usa `FF_REFRESH_MINUTES=240` (coleta pelo scheduler a cada 4 h, validade de 12 h) e `SYNC_CALENDAR_COOLDOWN_MINUTES=360` (6 h entre tentativas sob demanda). Falhas transitórias mantêm o último snapshot válido até expirar. Um payload inválido do coletor marca a fonte como desatualizada imediatamente.

O workflow `sync-calendar.yml` baixa o JSON do Forex Factory a cada 6 h e chama `POST /v1/ingest/calendar`. Configure os secrets `XAU_API_URL` (HTTPS) e `XAU_INGEST_KEY`. Sem eles, a execução agendada é ignorada e a manual falha. O endpoint aceita o array original ou `{"events": [...]}` e devolve `accepted`, `snapshot_id`, `source` e `fetched_utc`. Um envio inválido retorna 422 e preserva o snapshot anterior.

## Push MT5 (Windows, demo)

O pacote `MetaTrader5` só roda no Windows. Script: [`scripts/mt5_push.py`](scripts/mt5_push.py).

- Conta **demo** (`ALLOW_REAL_ACCOUNT=false` por padrão — recusa conta real).
- Env do script (a API **não** lê estas): `XAU_API_URL`, `XAU_INGEST_KEY` (escopo `ingest`), opcionalmente `MT5_LOGIN` / `MT5_PASSWORD` / `MT5_SERVER=XMGlobal-MT5 10`.
- Use [.env.mt5.example](.env.mt5.example) como modelo e guarde o arquivo local fora do repositório, por exemplo em `$HOME/.env.mt5`. Remova as variáveis exclusivas do cliente do `.env` da API, que o Compose repassa ao container.
- O script lê o ambiente do processo. Com o terminal aberto e o pacote instalado, execute no PowerShell `uv run --env-file "$HOME/.env.mt5" python scripts/mt5_push.py`.
- O cliente mede o offset por ciclo. Uma divergência de uma hora exige avanço do tick. Sem confirmação, usa o último offset validado ou a zona configurada.
- Nenhuma chamada de envio de ordem existe no código (teste estático).

## Painel local

Com a API iniciada, abra [GET /ui](http://127.0.0.1:8000/ui). O HTML é público. Os dados
exigem uma chave `read` ou `verdicts` no cabeçalho `X-API-Key`. Só `verdicts` permite
salvar e fechar planos, registrar decisões e atualizar resultados reais. A chave fica na sessão da aba por padrão.
Escolha **Este navegador** apenas em um dispositivo privado, pois o armazenamento local
persiste entre sessões. Use **Chave da API → Limpar chave** para removê-la.

O gráfico aceita M15, H1, H4 e D1. O dossiê e os níveis continuam em M15, com horários em BRT
(UTC−03:00). A pipeline operacional observacional do painel resume cinco passos de conferência manual
(macro, sessão e pausa NY, gatilho e atraso, T2 e custo, gestão e diário).
O painel consulta o plano ativo ou um canal manual com `persist=false`.
Sem veredito correspondente, o checklist mostra os fatos disponíveis do dossiê e deixa
pendentes as condições sem dados. Em **Vereditos → Preparar registro**, a tela congela
e persiste o dossiê. Revise os níveis, responda às seis perguntas e confira a prévia do gate.
Cancelar retoma as consultas sem gravar um veredito. O modo é observacional e não envia ordens.

**Contexto de decisão** reúne EMA50/200 D1 e H4, consumo da expansão, pausa estimada
das 17h de Nova York e custos da cotação. A calibração semanal compara resultados manuais
e mecânicos pareados, sessões, alinhamento macro e média por oportunidade.

Os arquivos são servidos pela própria API, sem build Node ou CDN. O bundle standalone
de [TradingView Lightweight Charts™ 5.4.0](https://github.com/tradingview/lightweight-charts/tree/v5.4.0)
está em `src/xau/ui/assets/` com [licença Apache 2.0](src/xau/ui/assets/lightweight-charts.LICENSE.txt)
e [atribuição](src/xau/ui/assets/lightweight-charts.NOTICE.txt).

## Endpoints

As rotas `/v1/*` exigem `X-API-Key` e devolvem `application/json; charset=utf-8`, exceto o relatório Markdown. Campo sem dado = `"missing"` (nunca `null`). Timestamps UTC terminam em `Z` e campos `*_brt` em `-03:00`.

| Método | Caminho | Escopo | O que devolve |
|---|---|---|---|
| `GET` | `/v1/health` | `read` | `status` (`ok` / `degraded`), `time_utc`, `version`, `market_open`, fontes e `stale` |
| `GET` | `/v1/bars/xauusd` | `read` | Barras fechadas (`tf`, `limit`, `to`) + lacunas |
| `POST` | `/v1/ingest/bars` | `ingest` | Ingestão idempotente de OHLC (horário do servidor + offset medido) |
| `POST` | `/v1/ingest/calendar` | `ingest` | Snapshot do calendário Forex Factory |
| `POST` | `/v1/ingest/quote` | `ingest` | Bid/ask recentes para spread / buffer do stop |
| `GET` | `/v1/calendar/next` | `read` | Próximos eventos FF (`currency`, `impact`, `hours`, `asof`) |
| `GET` | `/v1/news/gold` | `read` | Headlines RSS na janela (`hours`, `limit`, `tags`, `asof`) |
| `GET` | `/v1/dossier/xauusd` | `read` | Dossiê completo de fatos (CR manual / plano / opening_channel; `asof`, `persist`) |
| `GET` | `/v1/fimathe/channel` | `read` | Só o bloco Fimathe (mesmos params do dossiê) |
| `POST` | `/v1/fimathe/plans` | `verdicts` | Cria plano de canal (anterior do mesmo lado → `superseded`) |
| `GET` | `/v1/fimathe/plans/active` | `read` | Plano ativo ou `{"plan":"missing"}` |
| `GET` | `/v1/fimathe/plans` | `read` | Lista (`from` / `to`) |
| `GET` | `/v1/fimathe/plans/{id}` | `read` | Plano por id |
| `POST` | `/v1/fimathe/plans/{id}/close` | `verdicts` | Fecha plano (`tp1` / `tp2` / `stop` / `manual` / `new_week`) |
| `POST` | `/v1/verdicts` | `verdicts` | Registra veredito + checagem de coerência com `gate.fimathe.v2` |
| `GET` | `/v1/verdicts` | `verdicts` | Lista (`from` / `to` / `action` / `limit`) |
| `GET` | `/v1/verdicts/{id}` | `verdicts` | Veredito individual e correções em `superseded_by` |
| `PATCH` | `/v1/verdicts/{id}` | `verdicts` | Campos de resultado (append-only em answers/gate) |
| `GET` | `/v1/calibration/weekly` | `read` | Calibração em JSON por semana ISO (`week`, `horizon_h`) |
| `GET` | `/v1/calibration/weekly.md` | `read` | Tabela Markdown da mesma consulta |

Erros: `{"error":{"code":"...","message":"..."}}`. Sem chave → `401`; escopo insuficiente → `403`; rate limit → `429` + `Retry-After`; corpo > limite → `413`.

### Calibração semanal

`GET /v1/calibration/weekly?week=2026-W50&horizon_h=24` usa a semana ISO de criação em UTC. Os padrões são a semana anterior e 24 horas corridas (mínimo 1). Correções substituem o original mesmo em semanas diferentes. Os totais incluem decisões com horizonte em aberto ou sem barras ou níveis utilizáveis. Essas decisões aparecem em `excluded` e ficam fora das taxas e médias.

O cálculo usa o dossiê salvo e as M15 disponíveis que abriram a partir da decisão e fecharam até o fim do horizonte. O stop vence empates na mesma barra. T1 e T2 são avaliados separadamente contra o stop. Para R vale o alvo escolhido, com saída no último fechamento elegível se nem o alvo nem o stop forem tocados. MFE e MAE medem excursões positivas em unidades do ATR M15 do dossiê durante todo o horizonte.

`passes` reúne `pass` e `wait_retest` com entrada hipotética no fechamento do gatilho ou, sem ele, na borda externa da ZN. Usa o stop e os alvos do dossiê. As faixas de `answers.action.p` começam em 0,70, 0,80 e 0,90. A verificação de taxas estritamente crescentes exige `CALIB_MIN_SAMPLE` em cada faixa.

## Parâmetros Fimathe (`config/fimathe.yaml`)

Tabela gerada por `uv run python scripts/gen_param_table.py` (cole de novo ao mudar o YAML):

| Parâmetro | Padrão | Status | Fonte |
|---|---|---|---|
| `zn_side_mode` | zn_on_breakout_side | confirmado_pelo_usuario | Vision (2026-12-10), brief 0.3.1 |
| `entry_trigger` | close_beyond_zn_outer_edge | confirmado_pelo_usuario | Vision (2026-12-10), brief 0.3 |
| `entry_trigger_alt` | close_beyond_cr_edge (enabled=false) | decisao_de_projeto | Geometria anterior, brief 6.2.1 e fimathe-engine §4.1 |
| `cr_tf` | M15 | confirmado_pelo_usuario | Vision (2026-12-10), brief 0.3 |
| `min_rr` | missing | removido_confirmado_pelo_usuario | Vision (2026-12-10), brief 6.2.2 |
| `cr_mode` | manual | confirmado_pelo_usuario | Vision (2026-12-26), Fase 0 (marcação manual top-down) |
| `manual_cr_lookback_hours` | 24 | decisao_de_projeto | Janela de gatilho para CR manual sem plano ou início explícito |
| `cr_price_basis` | manual: manual, opening_channel: wick | decisao_de_projeto | Marcelo Ferreira (pavio ou corpo), padrão no brief 6.2.1 |
| `cr_candles` | 4 | confirmado | Marcelo Ferreira (Canal de Abertura), brief 6.2.1 |
| `cr_start` | missing | lacuna | Horário escolhido pelo trader, brief 6.2.4 |
| `zn_size` | 1.0 | confirmado | Multiplicador do CR, Marcelo Ferreira e fimathe-engine, brief 6.2.1 |
| `stop_rule` | beyond_cr_far_edge | confirmado_pelo_usuario | Vision (2026-12-26), Fase 0 |
| `stop_buffer` | 1.0 | confirmado_pelo_usuario | Vision (2026-12-26), Fase 0 (1x spread congelado no gatilho) |
| `buffer_fallback` | 0.01 | decisao_de_projeto | Fallback em USD quando o spread está ausente |
| `targets_origin` | zn_outer_edge | confirmado_pelo_usuario | Vision (2026-12-26), Fase 0 |
| `targets` | 1, 2 | confirmado | Takes de um e dois níveis, Marcelo Ferreira, brief 6.2.1 |
| `preferred_target` | T1 | confirmado_pelo_usuario | Vision (2026-12-26), Fase 0 (busca T1 mantendo T1 e T2 marcados) |
| `take_offset` | 0.0 | lacuna | Vision encurta alvo (deixar pro santo); distância exata em USD pendente |
| `slices` | 25, 50, 75 | confirmado | Indicador MQL5 de Thiago Pereira Pinho, 50% em Marcelo Ferreira |
| `slice_50_filter` | informational | lacuna | Marcelo Ferreira (linha de 50%), aplicação no brief 6.2.1 |
| `slicing_mode` | off | confirmado_pelo_usuario | Vision (2026-12-26), Fase 0 (fatiamento manual top-down) |
| `slicing_threshold_usd` | missing | lacuna | Limiar em USD por validar com o Vision, brief 0.3.3 |
| `late_threshold_pct` | 50 | confirmado_pelo_usuario | Vision (2026-12-26), Fase 0 |
| `late_flag_atr` | 1.0 | decisao_de_projeto | Métrica auxiliar, brief 6.2.1 |
| `cr_size_soft_bounds` | 0.6, 4.0 | decisao_de_projeto | Faixa em ATR M15, brief 6.2.1 |
| `invalidate_on_back_inside_zn` | false | confirmado_pelo_usuario | Vision (2026-12-26), Fase 0 (aguarda se fechar de volta na ZN) |
| `reversal_after_stop` | missing | lacuna | Marcelo Ferreira e fimathe-engine, regra pendente para v2 |
| `pcm` | off | lacuna | Marcelo Ferreira e fimathe-engine, vela de início pendente para v2 |
| `spread_warn_pct` | 15 | decisao_de_projeto | brief 6.2.5 |
| `touch_tolerance_atr` | 0.15 | decisao_de_projeto | brief 6.2.5 |
| `touch_lookback_days` | 5 | decisao_de_projeto | Exemplo do brief 6.2 |
| `point` | 0.01 | confirmado | XMGlobal-MT5 10 GOLD demo (2026-12-26), Fase 0 |
| `digits` | 2 | confirmado | XMGlobal-MT5 10 GOLD demo (2026-12-26), Fase 0 |

### Legenda de status

| Status | Significado |
|---|---|
| `confirmado` | Aparece em fonte primária e/ou em fontes consistentes |
| `confirmado_pelo_usuario` | Regra do Vision (10/12/2026): default do motor, **não** é “regra oficial do Marcelo” |
| `decisao_de_projeto` | Escolha de implementação para ser determinístico; configurável |
| `lacuna` | Fontes divergem/vagas; parâmetro desligado ou `"missing"` até Fase 0 |
| `removido_confirmado_pelo_usuario` | Removido a pedido do Vision (ex.: R:R mínimo do gate) |

**Regra:** parâmetros com status `decisao_de_projeto` ou `lacuna` **nunca** são apresentados como “regra oficial da Fimathe” (nem no JSON, nem aqui).

## Gate `gate.fimathe.v2`

Arquivo: [`config/gate.yaml`](config/gate.yaml). O servidor **não recalcula** o gate: só valida formato e coerência com o dossiê. **Sem R:R mínimo** (confirmado pelo usuário). Mudança **somente pelo dono, por escrito** (nova `version` + entrada em `change_log`).

## Replay / `asof` e anti look-ahead

- A consulta dinâmica com `asof` (ISO com fuso) usa a versão atual de cada barra fechada até aquele instante.
- Só entram barras com fechamento ≤ `asof` e dados com `first_seen_at` ≤ `asof`.
- Barra em formação nunca conta. Gatilho = **fechamento**, nunca pavio.
- Notícias só contam se `published_at` **e** `first_seen_at` ≤ `asof`.
- Dossiês persistidos são o registro da resposta original (barras podem ser corrigidas; cotações podadas após 7 dias) — use `dossiers.payload_json` para consultar o registro imutável original.

## Segurança

- Chaves armazenadas com hash (PBKDF2-SHA256 + salt); escopos `read`, `verdicts` (inclui `read`), `ingest`, `admin` (inclui todos). `ingest` **não** lê.
- Rate limit por chave; CORS fechado; TLS no proxy; nunca coloque chaves em URL, chat, log ou resposta.
- Credenciais MT5 ficam só no Windows do Vision.

## Operação

| Tarefa | Comando |
|---|---|
| Backup SQLite (retenção 14 dias) | `make backup` ou `bash scripts/backup.sh [data/xau.db]` |
| Smoke dos GETs de leitura | `XAU_READ_KEY=… XAU_VERDICTS_KEY=… make smoke` (ou `bash scripts/smoke.sh`) |
| Migrar schema | `make migrate` |

No MVP, a ingestão poda cotações após 7 dias e o script de backup mantém 14 dias por padrão. A retenção automática de notícias e snapshots de calendário fica para depois da Fase 0. Fonte de preço `stale` em horário de mercado → `/v1/health` com `status: "degraded"` e aviso em log.

## Decisões de projeto registradas

- Horário de mercado = sessão de metais de Nova York (dom 18:00 → sex 17:00 ET, pausa diária 17:00–18:00 ET); feriados não modelados.
- Escopo `verdicts` implica `read`; `admin` implica todos; `ingest` não lê.
- CR manual sem plano usa `cr_since` ou, por padrão, as 24 h anteriores ao último fechamento M15 até `asof` (`manual_cr_lookback_hours`).
- Planos vencem no próximo fechamento semanal (sexta-feira 17:00 Nova York) por padrão.
- Stop/alvos/reteste a partir da barra **após** o gatilho; barra que toca stop e alvo = stop primeiro.
- Quando a barra do gatilho traz `spread_points`, o buffer do stop congela nesse valor (`trigger_bar_spread`). Sem spread em `asof` e sem spread na barra do gatilho, fallback = US$ 0,01.
- Fatiamento (desligado por padrão) mantém a metade do lado do rompimento (`lacuna`).
- `daily_pause_in_minutes` = minutos até a pausa diária real do ouro na XM (`00:00`→`01:00` horário do servidor, fim de semana sáb `00:00`→seg `01:00`, validada em 30 dias de M15 na Fase 0).
- Sem snapshot de calendário / sem notícia coletada em `asof` → blocos `"missing"` (nunca “risco 1” nem “0 headlines”).
- Notícia só conta se `published_at` e `first_seen_at` ≤ `asof`.
- Dossiês persistidos são o registro da resposta original (barras podem ser corrigidas; cotações podadas após 7 dias).
