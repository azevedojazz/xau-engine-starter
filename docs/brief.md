# BRIEF — "XAU Engine": API de dossiê de fatos para análise de ouro (XAU/USD) com a técnica FIMATHE

> Cole este documento inteiro no agente de código. Ele é autocontido. Idioma do código: inglês (nomes, campos JSON, commits). Comentários e README: pt-BR.
> Plano completo, pesquisa de fontes e armadilhas: `plano.md` (mesma pasta). Quando este brief marcar algo como **[A VALIDAR]** ou **LACUNA**, resolva na Fase 0 antes de codar o módulo afetado. **Versão 3 do brief (Fimathe no modo do Vision — gatilho além da ZN; ver 0.3).**

## 0. Contexto e objetivo

O usuário (Vision) opera ouro (XAU/USD; símbolo **`GOLD`** na XM) no **M15** com a técnica **FIMATHE**, de Marcelo Ferreira (canal de referência, zona neutra, linha de 50%, expansões/takes). **Primeiro uso: conta DEMO** no MT5 da XM — servidor **`XMGlobal-MT5 10`**, conta **Hedge**, símbolo **`GOLD`** — com **push das barras via pacote Python `MetaTrader5` no Windows dele** (o pacote só roda em Windows).

Um assistente de IA (o "Trader") age como **juiz**: recebe um **dossiê só com fatos**, responde perguntas fechadas com probabilidade, e um **gate fixo em código** decide. Todo veredito é registrado e, aos domingos, há calibração.

Você vai construir a **API/motor** que:
1. coleta e guarda dados (preço, calendário econômico, notícias, macro);
2. calcula fatos determinísticos: **módulo Fimathe** (canal de referência, zona neutra, fatiamento, expansões, gatilho por fechamento, stop e alvos sugeridos, estado) e métricas auxiliares (ATR, tendência H1/H4);
3. serve um **dossiê JSON** (campo sem dado = `"missing"`, nunca chutar);
4. registra **vereditos** e calcula **calibração semanal**.

**Fora de escopo (nunca implementar):** enviar ordens, guardar credenciais de corretora, dar recomendação de compra/venda, aprender/otimizar limiares automaticamente, qualquer LLM dentro do motor (MVP). O motor só entrega fatos.

### 0.1 Como ler a Fimathe neste projeto (importante)

A Fimathe **não tem uma especificação oficial completa e pública**. O que existe são aulas em vídeo (descrições, legendas automáticas), conteúdo de terceiros e um repositório educacional não oficial. Por isso, **cada regra e cada parâmetro deste brief carrega um status**:

- **CONFIRMADO PELO USUÁRIO (10/12/2026)** = o Vision respondeu como ele opera (ver 0.3). É a **regra do usuário**: vira o default do motor e do juiz e **não é lacuna**, mas também não é apresentada como "regra oficial do Marcelo".
- **CONFIRMADO** = aparece em fonte primária (vídeo/descrição do próprio Marcelo Ferreira) **e/ou** em mais de uma fonte consistente. Mesmo assim, as legendas automáticas do YouTube são ruidosas: valide com o Vision.
- **DECISÃO DE PROJETO** = escolha de implementação necessária para ser determinístico; **não** é regra oficial. Fica em `config/fimathe.yaml`, sempre configurável.
- **LACUNA** = fontes divergem, são vagas ou não cobrem. Implementar como parâmetro desligado/configurável, devolver `"missing"` quando a regra decidiria algo, e resolver na **Fase 0 com o Vision** (prints do gráfico dele).

**Nunca** apresente uma regra de DECISÃO DE PROJETO ou LACUNA como "regra oficial da Fimathe" (nem no código, nem no JSON, nem no README). O JSON do dossiê carrega `rules_version` e o status de cada parâmetro usado.

### 0.2 Mapa de conceitos (visão geral; regras exatas na seção 0.3 e em 6.2.1)

- **Canal de Referência (CR)**: faixa entre um **suporte (L)** e uma **resistência (H)** onde o preço está operando. `cr_size = H − L` ("amplitude"). Os dois lados devem estar ancorados em suporte/resistência (reação do preço); pode ser marcado por **pavio ou por corpo**; não existe tamanho fixo em pontos (o próprio Marcelo diz que evita "regra de tamanho fixo"; evitar canal muito estreito e muito largo). **O Vision marca o CR no M15 — confirmado pelo usuário em 10/12/2026.**
- **Zona Neutra (ZN)**: faixa com a **mesma altura do CR**, colada ao CR. **No modo do Vision (padrão), a ZN fica do lado do rompimento**: compra → ZN em `[H, H + cr_size]` (acima do CR); venda → ZN em `[L − cr_size, L]` (abaixo do CR). É a região "onde não se opera": o preço pode atravessá-la, mas só o **fechamento além da borda externa** dela vale como entrada. "Caixinha" = CR + ZN (2 × `cr_size`).
- **Gatilho (entrada)** — **confirmado pelo usuário em 10/12/2026**: entra **só quando um candle de M15 fecha além da borda externa da ZN** (compra: `close > H + cr_size`; venda: `close < L − cr_size`). Pavio não conta; barra em formação não conta.
- **Stop**: além da **borda externa da caixinha**, no lado oposto ao rompimento (compra: abaixo de `L`; venda: acima de `H`), mais um buffer. Em distância, é "dois níveis" (2 × `cr_size`) a partir da **borda externa da ZN** onde a entrada acontece.
- **Linha de 50%** do CR (`(L+H)/2`) = filtro direcional ("oscilador de tendência"): preço acima dos 50% = força compradora; abaixo = força vendedora. Há também o 50% da ZN e o 50% da caixinha (50% "dos dois canais").
- **Fatiamento**: linhas em 25/50/75% do CR (indicador do MQL5). Em canal muito grande, "fatiar" = dividir o canal ao meio e operar com a metade.
- **Expansões / takes**: projeções de **mesmo tamanho do CR** a partir da **borda externa da ZN** (entrada), na direção do rompimento: T1 = "take de 1 nível", T2 = "take de 2 níveis". O motor lista as expansões e **nunca escolhe** o alvo oficial.
- **Canal de Abertura (CA) — opcional**: o CR seria definido pelas **4 primeiras velas** a partir de um horário escolhido pelo trader. **Não é o uso atual do Vision** (ele marca o CR manualmente no M15). O **PCM** encadeia operações: após take ou stop, marca-se um novo canal de 4 velas (v2, lacuna).

### 0.3 Regras confirmadas pelo usuário (Vision) em 10/12/2026 — viram o default

Estas três respostas do Vision são **a regra do usuário** e não são lacunas. Nas tabelas deste brief e do `plano.md`, o status delas é **"CONFIRMADO PELO USUÁRIO (10/12/2026)"**. Elas **não** são apresentadas como "regra oficial do Marcelo Ferreira"; são como o Vision opera.

| # | Pergunta | Resposta do Vision | Efeito no motor |
|---|---|---|---|
| 1 | Onde você entra na Fimathe? | **"Entro só quando fecha além da zona neutra"** | Gatilho padrão = fechamento de candle M15 além da **borda externa da ZN** (ZN do lado do rompimento). O gatilho antigo (fechamento além da borda do CR no lado oposto à ZN) vira **modo alternativo desligado** (`entry_trigger=close_beyond_cr_edge`, `enabled=false`). |
| 2 | Em qual tempo gráfico você marca o canal de referência? | **"Marco o canal no M15"** | `cr_tf = M15`, **sai das lacunas**. O canal de abertura de 4 velas fica **opcional** (não é o uso atual). |
| 3 | Pode tirar o risco/retorno mínimo de 1,5 do filtro? | **"Pode tirar o R:R mínimo do filtro"** | Gate **sem** R:R mínimo. O R:R continua sendo calculado e registrado; a **calibração mede taxa de acerto e expectância em R**. |

#### 0.3.1 Geometria do modo do Vision (padrão) — "ZN do lado do rompimento"

Grade de níveis espaçada por `cr_size`, vista de baixo para cima:

```
                 ▲  sentido da COMPRA
   H + 3·size  ──────  T2  (take de 2 níveis)
   H + 2·size  ──────  T1  (take de 1 nível)
   H + 1·size  ══════  BORDA EXTERNA DA ZN = nível do GATILHO (compra: close > este nível) = referência da entrada
   H           ──────  borda superior do CR / borda interna da ZN   ┐
                  │    ZN (zona neutra) — "não se opera"            │  compra: ZN = [H, H+size]
   L           ──────  borda inferior do CR (stop da compra: L − buffer) ┘   CR = [L, H]
   L − 1·size  ══════  BORDA EXTERNA DA ZN = nível do GATILHO (venda: close < este nível)     venda: ZN = [L−size, L]
   L − 2·size  ──────  T1 (venda)
   L − 3·size  ──────  T2 (venda)
                 ▼  sentido da VENDA
```

Fórmulas (compra; venda é o espelho trocando os sinais e L↔H):

| Item | Compra | Venda |
|---|---|---|
| ZN | `[H, H + size]` | `[L − size, L]` |
| Borda externa da ZN (nível do gatilho) | `zn_outer = H + size` | `zn_outer = L − size` |
| Gatilho | candle M15 **fechado** com `close > H + size` | candle M15 **fechado** com `close < L − size` |
| Stop sugerido (padrão) | `L − buffer` | `H + buffer` |
| T1 | `(H + size) + 1·size = H + 2·size` | `(L − size) − 1·size = L − 2·size` |
| T2 | `(H + size) + 2·size = H + 3·size` | `(L − size) − 2·size = L − 3·size` |
| % da 1ª expansão consumida | `(extreme − (H+size)) / size × 100` | `((L−size) − extreme) / size × 100` |

**Onde ficam o stop e os alvos e por quê (fontes):**
- **Stop "fora da caixinha"**: Marcelo (*Explicando o método Fimathe em 7 min*, legenda automática) diz que o stop fica "fora do nível da zona neutra", "stop fora da caixinha", "sempre dois níveis acima/abaixo"; e no vídeo *fatiar ou não fatiar*: "o stop mais protegido é o fora da caixinha… qualquer stop dentro da caixinha você tá num risco muito grande". A "caixinha" = CR + ZN. **No modo do Vision a ZN fica do lado do rompimento**, então o lado protetor (oposto) é a **borda externa do CR**: compra → abaixo de `L`; venda → acima de `H`. Distância da borda de entrada (borda externa da ZN) até essa borda = **2 × `cr_size`** ("dois níveis"). O blog tradersautomatizados (terceiro) também escreve "stop posicionado dois níveis abaixo da entrada (fora da Zona Neutra)". → Posição = **compatível com as fontes**; o **buffer** e o **nível exato** (L exato vs. L − buffer) seguem **decisão de projeto** e devem ser validados com print.
- **Alvos / expansões a partir da borda da ZN**: no vídeo *fatiar ou não*, depois que "o primeiro ciclo foi para cima" e o preço "rompeu o primeiro ciclo", Marcelo diz que pode "buscar o take de um nível" (leitura: o "primeiro ciclo" é o canal adjacente ao de abertura, do lado do rompimento — é a mesma posição da ZN no modo do Vision; **interpretação, não confirmação**). No vídeo *Como decidir entre take de 1 ou 2 níveis* (legenda ruidosa) ele "mede o canal de referência e projeta a zona neutra", com entrada "matematicamente calculada". O indicador gratuito do MQL5 tem o botão "Rompeu ZN", que "gera canais de take após o rompimento da zona neutra". → Padrão: **expansões medidas a partir da borda externa da ZN**, T1 e T2 = 1 e 2 × `cr_size` além dela. Status: **decisão de projeto, apoiada por fontes** (validar com print).
- **Divergência com o repositório fimathe-engine**: lá a ZN da compra fica **abaixo** do CR e a da venda **acima** (`REGRAS_OPERACIONAIS` §3.1), e a entrada de venda é o fechamento abaixo do L do canal (§4.1). Essa é a geometria do **modo alternativo** (`zn_side_mode=opposite_to_breakout`, desligado). Não vale como regra do Vision.

#### 0.3.2 Estados (modo do Vision)

Para o lado resolvido (compra; venda é espelho):
- `no_cr`: sem CR válido.
- `waiting`: último fechamento **dentro do CR** (ou lado indefinido).
- `buy_armed`: último fechamento **fora do CR e ainda dentro da ZN**, isto é `H < close ≤ H + size` (o preço entrou na ZN pelo lado do rompimento, mas **não** fechou além da borda externa). Venda: `L − size ≤ close < L` → `sell_armed`.
- `buy_triggered`: alguma barra M15 fechada desde o início do plano tem `close > H + size` **e** não houve invalidação depois. Venda: `close < L − size`.
- `invalidated`: ver 6.2.3.

#### 0.3.3 Pontos que o Vision ainda precisa validar com print (Fase 0, Parte A)

Nenhum destes bloqueia o desenvolvimento: cada um tem default marcado como **decisão de projeto**.
1. **Stop:** o padrão é a borda externa do CR oposta (compra: `L`; venda: `H`) menos/mais buffer. Ele usa isso, ou o stop dentro do CR / dentro da ZN / em outro nível?
2. **Buffer do stop:** quanto (US$)? Padrão = 1× spread.
3. **Alvos T1/T2:** as expansões são medidas a partir da **borda externa da ZN** (padrão) ou de outro ponto (borda do CR, preço de entrada real)? Ele usa T1, T2 ou os dois? "Deixar pro santo" (quanto antes do nível)?
4. **Armado:** quando o candle fecha fora do CR mas ainda dentro da ZN, o Vision trata como "armado/aguardando" (padrão) ou já considera entrada?
5. **Invalidação após o gatilho:** fechar de volta dentro da ZN invalida (padrão `true`) ou só fechar de volta dentro do CR?
6. **X% da 1ª expansão** para "atrasado" (padrão 50%).
7. **Pavio ou corpo** nas bordas do CR.
8. **Quando o plano vence** (fim do dia? nova semana?) e o que ele faz após take/stop (PCM, virada de mão, nada).
9. **Fatiamento:** a partir de quantos dólares ele "fatia" o canal e qual metade usa? (1 "ponto" do ouro na XM = US$ 0,01? conferir `symbol_info("GOLD").point`.)

As perguntas que o juiz responderá (para você entender que fatos expor): *CR válido? um candle de M15 fechou além da borda externa da ZN? a favor da linha de 50% e do contexto H1/H4? atrasado (já consumiu mais de X% da 1ª expansão a partir da borda externa da ZN)? risco de notícia 1–5? ação: entrar / aguardar reteste / passar.* (**Sem pergunta de R:R mínimo** — confirmado pelo usuário em 10/12/2026.)

## 1. Stack e requisitos não funcionais

- Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2 (ou SQLModel), Alembic, **SQLite em modo WAL** (Postgres só na v2), pandas+numpy, httpx, tenacity, feedparser, APScheduler (1 processo), uvicorn.
- Gerenciador `uv`; lint `ruff`; tipos `mypy --strict` nos módulos de cálculo; testes `pytest`, `hypothesis`, `respx`, `time-machine`.
- Docker + `docker-compose.yml` (serviço `api`, volume `./data`).
- **Todo timestamp interno em UTC com timezone** (`datetime` aware). JSON de saída em ISO-8601 com `Z`. Campos de exibição `*_brt` (America/Sao_Paulo via `zoneinfo`) são **só informativos**.
- Latência: `/v1/dossier` p95 < 500 ms com cache quente (sem chamadas externas no caminho da requisição; dados vêm do banco).
- Idempotência em toda ingestão (reenviar o mesmo lote não duplica).
- Sem dependência de serviço pago no MVP. Custo alvo: US$ 0/mês + hospedagem.

## 2. Estrutura de pastas sugerida

```
xau-engine/
  pyproject.toml  README.md  docker-compose.yml  Dockerfile  .env.example
  alembic/
  config/
    fimathe.yaml           # parâmetros da Fimathe: valor, fonte, status (confirmado|decisao_de_projeto|lacuna)
    gate.yaml              # gate do juiz (versionado; só o dono muda, por escrito)
    event_risk.yaml        # parâmetros do score de risco de evento (versionado)
    symbols.yaml           # mapa de símbolos: XAUUSD -> GOLD, XAU/USD, XAU_USD
    keywords.yaml          # marcadores de notícia (fed, cpi, nfp, yields, war...)
  src/xau/
    main.py  settings.py  auth.py  db.py  models.py  schemas.py
    collectors/  ff_calendar.py rss_news.py av_news.py fred.py cftc.py  (twelvedata.py oanda.py: v2)
    ingest/      bars.py  mt5_client_example.py
    calc/        atr.py trend.py sessions.py event_risk.py macro.py
                 fimathe/  channel.py zone.py slices.py expansions.py trigger.py state.py opening_channel.py pcm.py(v2)
    services/    dossier.py verdicts.py outcomes.py calibration.py fimathe_plans.py
    api/         v1_dossier.py v1_fimathe.py v1_calendar.py v1_news.py v1_macro.py v1_bars.py v1_verdicts.py v1_calibration.py v1_health.py
    scheduler.py  timeutil.py
  tests/  (unit/ contract/ property/ fixtures/ fimathe_cases/)
  scripts/ smoke.sh  backup.sh  mt5_push.py
```

O módulo `calc/fimathe/` deve ser **puro** (funções sem I/O, entrada = listas/DataFrames de barras fechadas + parâmetros; saída = dataclasses/Pydantic), para ser testável com candles sintéticos.

## 3. Variáveis de ambiente (`.env.example`)

| Variável | Obrigatória | Exemplo / padrão | Descrição |
|---|---|---|---|
| `APP_ENV` | não | `prod` | `dev`/`prod` |
| `DATABASE_URL` | sim | `sqlite:///./data/xau.db` | WAL ligado no startup |
| `API_KEYS_BOOTSTRAP` | sim (1ª execução) | `read:CHAVE1,ingest:CHAVE2,admin:CHAVE3` | Só para criar as chaves iniciais; no banco ficam **hash SHA-256 + salt**; remover do env depois |
| `RATE_LIMIT_PER_MIN` | não | `120` | Por chave |
| `SYMBOL_CANONICAL` | não | `XAUUSD` | |
| `BROKER_SYMBOL` | não | `GOLD` | Símbolo da XM |
| `PRICE_SOURCE_PRIMARY` | não | `mt5_push` | `mt5_push` \| `twelvedata` \| `oanda` |
| `BROKER_SERVER_TZ` | não | `Europe/Athens` | **[A VALIDAR]** (servidor `XMGlobal-MT5 10`) Fuso IANA de referência do servidor XM (GMT+2/+3 com DST). O motor ainda **mede** o offset real em cada lote |
| `ATR_PERIOD` | não | `14` | |
| `ATR_METHOD` | não | `sma` | `sma` (estilo MT5) ou `rma` (Wilder/TradingView) **[A VALIDAR com o gráfico do Vision]** |
| `FIMATHE_CONFIG` | não | `config/fimathe.yaml` | Parâmetros da Fimathe com valor/fonte/status (seção 6.2.1). Valores de ambiente abaixo só sobrescrevem o YAML |
| `FIMATHE_CR_TF` | não | `M15` | **Confirmado pelo usuário (10/12/2026)**: o Vision marca o CR no M15 |
| `FIMATHE_CR_CANDLES` | não | `4` | Nº de velas do modo `opening_channel` |
| `FIMATHE_CR_PRICE_BASIS` | não | `wick` | `wick` \| `body` (no modo manual vale o preço informado) |
| `FIMATHE_ZN_SIDE_MODE` | não | `zn_on_breakout_side` | ZN do lado do rompimento (**confirmado pelo usuário 10/12/2026**). Alternativa: `opposite_to_breakout` (modo antigo, desligado) |
| `FIMATHE_ENTRY_TRIGGER` | não | `close_beyond_zn_outer_edge` | **Confirmado pelo usuário (10/12/2026)**: fechamento M15 além da borda externa da ZN. Alternativa desligada: `close_beyond_cr_edge` |
| `FIMATHE_STOP_RULE` | não | `beyond_cr_far_edge` | Alternativas: `inside_cr_edge`, `zn_mid`, `manual` (DECISÃO DE PROJETO) |
| `FIMATHE_TARGETS_ORIGIN` | não | `zn_outer_edge` | Origem das expansões T1/T2. Alternativas: `cr_edge`, `reference_entry` (DECISÃO DE PROJETO) |
| `FIMATHE_STOP_BUFFER_SPREAD_MULT` | não | `1.0` | Buffer do stop = `spread × mult` (DECISÃO DE PROJETO; validar com print) |
| `FIMATHE_LATE_THRESHOLD_PCT` | não | `50` | % da 1ª expansão consumida para `late_flag` (DECISÃO DE PROJETO) |
| `FIMATHE_INVALIDATE_ON_BACK_INSIDE_ZN` | não | `true` | Fechar de volta dentro da ZN após o gatilho invalida (DECISÃO DE PROJETO; validar com print) |
| `FIMATHE_SLICING_THRESHOLD_USD` | não | *(vazio = desligado)* | "Fatiar" canal grande (**LACUNA**) |
| `SPREAD_WARN_PCT` | não | `15` | Aviso se `spread / cr_size` passar disso |
| `LATE_FLAG_ATR` | não | `1.0` | Métrica **auxiliar** de atraso, em ATR(14) M15 |
| `TOUCH_TOLERANCE_ATR` | não | `0.15` | Tolerância de "toque" das bordas do CR (apoio ao `cr_valid`) |
| `MT5_LOGIN`, `MT5_PASSWORD`, `MT5_SERVER` | só no Windows | `MT5_SERVER=XMGlobal-MT5 10` | Usadas **apenas** pelo `mt5_push.py`; nunca vão para a API nem para logs |
| `ALLOW_REAL_ACCOUNT` | não | `false` | O script de push recusa conta que não seja demo enquanto for `false` |
| `OUTCOME_HORIZONS_H` | não | `4,24` | Horizontes do rotulador |
| `CALIB_MIN_SAMPLE` | não | `30` | Abaixo disso a faixa vira `inconclusive` |
| `FF_CALENDAR_URL` | não | `https://nfs.faireconomy.media/ff_calendar_thisweek.json` | Feed não oficial |
| `FF_REFRESH_MINUTES` | não | `60` | Mínimo 30 (respeitar o feed) |
| `RSS_FEEDS` | não | `https://www.fxstreet.com/rss/news,https://www.investing.com/rss/news_95.rss,https://www.federalreserve.gov/feeds/press_all.xml` | Lista separada por vírgula |
| `ALPHAVANTAGE_API_KEY` | não | — | 25 req/dia no grátis; ausente → campo `missing` |
| `FRED_API_KEY` | não | — | Chave grátis de 32 caracteres |
| `FRED_SERIES` | não | `DFII10,DGS10,DGS2,T10YIE,DTWEXBGS,VIXCLS` | |
| `CFTC_GOLD_CODE` | não | `088691` | Dataset `72hh-3qpy` |
| `TWELVEDATA_API_KEY` | não | — | v2/fallback |
| `OANDA_TOKEN`, `OANDA_ENV` | não | — | v2/fallback (`practice`) |
| `TV_WEBHOOK_SECRET` | não | — | v2: segredo do webhook do TradingView |
| `LOG_LEVEL` | não | `INFO` | JSON estruturado; **nunca** logar chaves |

## 4. Autenticação e segurança

- Header `X-API-Key: <chave>`. Chaves armazenadas com hash; cada chave tem `scope` ∈ {`read`, `verdicts`, `ingest`, `admin`}, `label`, `created_at`, `expires_at`, `last_used_at`.
- Escopos: `read` → GET de dados; `verdicts` → POST/GET/PATCH de vereditos; `ingest` → POST `/v1/ingest/*`; `admin` → gerir chaves. O Trader terá `read`+`verdicts`. O script do MT5 terá só `ingest`.
- 401 sem corpo detalhado; 403 se escopo insuficiente; 429 com `Retry-After`.
- Rodar atrás de TLS (Caddy/Cloudflare Tunnel). Aplicação escuta em `127.0.0.1` por padrão no compose; proxy expõe.
- CORS fechado. Sem endpoint de listagem de chaves com valor. Sem eco de segredos em erros.
- Checar `Content-Length` máximo (ex.: 1 MB) nos POSTs.

## 5. Modelo de dados (resumo)

- `bars(symbol, tf, open_time_utc, o,h,l,c, tick_volume, spread_points, source, server_offset_min, ingested_at)` — PK `(symbol,tf,open_time_utc,source)`. `tf` ∈ `M15,H1,H4,D1` (M1/M5 opcionais).
- `calendar_snapshots(id, fetched_at, source, payload_hash)` e `calendar_events(event_key, snapshot_id, title, currency, impact, time_utc, forecast, previous, actual, first_seen_at, last_seen_at, raw)`. `event_key = sha1(currency|title|time_utc)`. **Manter histórico por snapshot** (revisões).
- `news_items(id, source, title, url, published_at_utc, first_seen_at, tags[], sentiment_score|null, sentiment_label|null, raw)`; dedupe por `sha1(normalized_title)` + janela de 24 h.
- `macro_points(series_id, obs_date, value, fetched_at, release_lag_note)`; `cot_points(report_date, market, mm_long, mm_short, open_interest, fetched_at)`.
- `dossiers(dossier_id, asof_utc, params_json, payload_json, payload_sha256, created_at)` — append-only.
- `verdicts(verdict_id, created_at, dossier_id, answers_json, gate_json, action, entry, stop, target, side, executed, notes)` — append-only (correções = novo registro com `supersedes`).
- `fimathe_plans(plan_id, created_at, symbol, side, cr_mode, cr_tf, cr_price_basis, cr_high, cr_low, cr_start_utc, cr_candles, status[active|superseded|closed], valid_until, note, geometry_mode, entry_trigger_mode, params_snapshot_json)` — append-only (mudança de status é um novo evento em `fimathe_plan_events`).
- `outcomes(verdict_id, horizon_h, labeled_at, mfe_atr, mae_atr, hit_t1_first, hit_t2_first, hit_stop_first, r_multiple, green, green_t2, notes)`.
- `source_status(source, last_ok_at, last_error_at, last_error, items_last_run, latency_ms, stale)`.

## 6. Endpoints (v1)

Base: `/v1`. Todos devolvem JSON `application/json; charset=utf-8`. Erros: `{"error":{"code":"...","message":"..."}}`.
Regra global: **campo sem dado = a string `"missing"`** (nunca `null`, nunca valor chutado). Listas vazias são `[]` (significa "consultei e não há").

### 6.1 `GET /v1/health` (sem escopo extra além de `read`)
```json
{
  "status": "ok",
  "time_utc": "2026-12-10T20:41:07Z",
  "version": "0.1.0",
  "sources": {
    "price.mt5_push":   {"last_ok_utc": "2026-12-10T20:30:02Z", "stale": false, "age_s": 665},
    "calendar.ff":      {"last_ok_utc": "2026-12-10T20:00:11Z", "stale": false},
    "news.rss":         {"last_ok_utc": "2026-12-10T20:35:00Z", "stale": false},
    "news.alphavantage":{"last_ok_utc": "missing", "stale": true},
    "macro.fred":       {"last_ok_utc": "2026-12-10T12:00:03Z", "stale": false}
  }
}
```
`stale` = sem sucesso há mais que 3× o intervalo da fonte (preço M15: > 20 min em horário de mercado).

### 6.2 `GET /v1/dossier/xauusd`

Query:
- `tf` (padrão `M15`; timeframe de entrada/gatilho).
- **Fimathe — escolha o modo do canal de referência (CR):**
  - `cr_mode=manual` (**padrão**): o Vision informa `cr_high` e `cr_low` (preços) lidos do gráfico dele. Opcionais: `cr_tf` (padrão da config), `cr_price_basis` (`wick`|`body`|`manual`), `cr_note`.
  - `cr_mode=opening_channel` (**opcional**; não é o uso atual do Vision): o motor monta o CR com as **N primeiras velas** a partir de `cr_start` (ISO com offset; ex.: `2026-12-10T20:00:00-03:00` = 20:00 BRT) em `cr_tf`, com `cr_candles` (padrão 4) e `cr_price_basis` (`wick` = máxima/mínima; `body` = extremos dos corpos).
  - `plan_id=<id>`: usa um plano de canal já salvo (ver 6.12) — **preferido no dia a dia**, para não "redesenhar o canal a cada print".
- `side`: `buy` | `sell` | `auto` (padrão `auto`: o motor deduz o lado pela posição do último fechamento em relação ao CR/ZN — acima de `H` = compra, abaixo de `L` = venda — e, se estiver dentro do CR, pela linha de 50%; quando ambíguo devolve `side_resolved:"missing"`). O Vision pode sempre informar o lado.
- `stop`, `target` (opcionais, do Vision, só para comparar com a sugestão do motor).
- `asof` (opcional, ISO UTC; padrão agora; **replay/backtest**), `persist` (padrão `true`: grava em `dossiers` e devolve `dossier_id`).

Regras:
- Usa **apenas** barras com `close_time_utc <= asof` e dados com `first_seen_at <= asof`. A barra em formação **nunca** entra.
- Todos os cálculos Fimathe estão em `calc/fimathe/` e seguem os parâmetros de `config/fimathe.yaml` (6.2.1). O dossiê devolve `fimathe.rules_version`, `fimathe.geometry_mode`, `fimathe.entry_trigger_mode` e `fimathe.param_status` para o juiz saber o que é CONFIRMADO, CONFIRMADO PELO USUÁRIO, DECISÃO DE PROJETO ou LACUNA.
- Query opcional de comparação: `geometry_mode` (valor do parâmetro `zn_side_mode`): `zn_on_breakout_side` (padrão) ou `opposite_to_breakout` (modo alternativo desligado).
- O bloco `volatility` (ATR) é **métrica auxiliar** (e para o aviso de "atrasado" por ATR); o gatilho da Fimathe **não** usa ATR.

Exemplo de resposta (**modo do Vision**; valores ilustrativos; o contrato é a **estrutura**). Números: `L = 4062`, `H = 4070`, `size = 8` → ZN de compra = `[4070, 4078]`, borda externa da ZN (gatilho) = 4078, stop = 4062 − 0,3 = 4061,7, T1 = 4086, T2 = 4094. O último fechamento (4079,5) está além da ZN.
```json
{
  "schema_version": "3.0",
  "dossier_id": "dos_20261210T204107Z_cr4062-4070_buy_9f3a1c",
  "asof_utc": "2026-12-10T20:41:07Z",
  "asof_brt": "2026-12-10T17:41:07-03:00",
  "instrument": {
    "canonical": "XAUUSD", "broker_symbol": "GOLD", "broker_server": "XMGlobal-MT5 10", "account_type": "demo-hedge",
    "price_source": "mt5_push",
    "server_utc_offset_min": 120, "server_tz_assumed": "Europe/Athens"
  },
  "price": {
    "last_close_m15": 4079.5, "last_bar_close_utc": "2026-12-10T20:30:00Z",
    "bid": 4079.5, "ask": 4079.8, "spread": 0.30,
    "spread_vs_cr_size_pct": 3.75, "spread_vs_zn_size_pct": 3.75,
    "data_age_s": 667, "basis_vs_reference": "missing"
  },
  "fimathe": {
    "rules_version": "fimathe.v2",
    "geometry_mode": "zn_on_breakout_side",
    "entry_trigger_mode": "close_beyond_zn_outer_edge",
    "param_status": {
      "cr_tf": "confirmado_pelo_usuario",
      "entry_trigger": "confirmado_pelo_usuario",
      "zn_side_mode": "confirmado_pelo_usuario",
      "min_rr_gate": "removido_confirmado_pelo_usuario",
      "cr_price_basis": "decisao_de_projeto",
      "stop_rule": "decisao_de_projeto",
      "stop_buffer": "decisao_de_projeto",
      "targets_origin": "decisao_de_projeto",
      "late_threshold_pct": "decisao_de_projeto",
      "slices": "confirmado",
      "preferred_target": "lacuna"
    },
    "side_requested": "buy", "side_resolved": "buy",
    "marking": {
      "mode": "manual", "cr_tf": "M15", "price_basis": "manual",
      "source": "vision_input", "plan_id": "missing",
      "start_utc": "missing", "start_server_time": "missing", "candles_used": [],
      "notes": "CR marcado manualmente pelo usuário no gráfico M15"
    },
    "cr": {
      "cr_high": 4070.0, "cr_low": 4062.0, "cr_size": 8.0,
      "cr_size_atr_m15": 1.01,
      "touches_high": {"count": 3, "lookback_days": 5, "rule": "m15 high within tol of cr_high then close back below"},
      "touches_low":  {"count": 2, "lookback_days": 5, "rule": "m15 low within tol of cr_low then close back above"},
      "checks": {
        "high_gt_low": true,
        "size_in_soft_bounds": true,
        "package_size": 16.0, "package_size_atr_m15": 2.03,
        "stop_distance_from_zn_outer_atr_m15": 2.06,
        "h1_alignment": "missing",
        "warnings": []
      }
    },
    "slices": [
      {"pct": 25, "price": 4064.0}, {"pct": 50, "price": 4066.0}, {"pct": 75, "price": 4068.0}
    ],
    "slice_50": 4066.0,
    "slicing": {"applied": false, "rule": "off", "reason": "cr_size below fatiar threshold"},
    "zn": {
      "zn_side": "above_cr", "zn_low": 4070.0, "zn_high": 4078.0, "zn_size": 8.0, "zn_50": 4074.0,
      "zn_outer_edge": 4078.0, "zn_inner_edge": 4070.0
    },
    "trigger_level": {"price": 4078.0, "rule": "zn_outer_edge"},
    "box": {"low": 4062.0, "high": 4078.0, "size": 16.0, "box_50": 4070.0},
    "expansions": [
      {"n": 1, "direction": "up", "from": 4078.0, "to": 4086.0, "size": 8.0},
      {"n": 2, "direction": "up", "from": 4086.0, "to": 4094.0, "size": 8.0}
    ],
    "last_close_vs_zn": "beyond_zn_outer_edge",
    "last_close_vs_50": {"price": 4066.0, "side": "above", "distance": 13.5, "confirms_side": true},
    "trigger": {
      "rule": "m15_close_beyond_zn_outer_edge",
      "level": 4078.0,
      "occurred": true,
      "bar_open_utc": "2026-12-10T20:15:00Z",
      "bar": {"o": 4076.9, "h": 4080.1, "l": 4076.2, "c": 4079.5},
      "close_beyond_level": 1.5, "close_beyond_level_atr_m15": 0.19,
      "closes_beyond_since": 1, "bars_since_trigger": 0,
      "returned_inside_zn": false,
      "returned_inside_cr": false,
      "retest": {"occurred": false, "min_distance_to_level_since": 1.5}
    },
    "armed": {"occurred": true, "first_close_outside_cr_inside_zn_utc": "2026-12-10T20:00:00Z", "closes_in_zn": 2},
    "consumed": {
      "from_level": 4078.0,
      "extreme_since_trigger": 4080.1,
      "trigger_close_consumed_pct": 18.75,
      "expansion1_consumed_pct": 26.25,
      "current_expansion1_consumed_pct": 18.75,
      "late_threshold_pct": 50.0, "late_flag": false,
      "distance_since_trigger_atr_m15": 0.27
    },
    "stop_suggestion": {
      "price": 4061.7, "rule": "beyond_cr_far_edge_minus_buffer",
      "anchor": "cr_low", "anchor_price": 4062.0,
      "buffer": 0.3, "buffer_rule": "spread * 1.0 (decisao_de_projeto)",
      "distance_from_zn_outer_edge": 16.3, "distance_from_ref": 18.1, "levels_from_zn_outer_edge": 2.04
    },
    "targets": [
      {"label": "T1", "levels": 1, "price": 4086.0, "distance_from_zn_outer_edge": 8.0, "distance_from_ref": 6.2, "rr_from_zn_outer_edge": 0.49, "rr_from_ref": 0.34},
      {"label": "T2", "levels": 2, "price": 4094.0, "distance_from_zn_outer_edge": 16.0, "distance_from_ref": 14.2, "rr_from_zn_outer_edge": 0.98, "rr_from_ref": 0.78}
    ],
    "preferred_target": "missing",
    "reference_entry": {"price": 4079.8, "basis": "ask_at_asof"},
    "state": "buy_triggered",
    "state_detail": {"since_utc": "2026-12-10T20:30:00Z", "events": [], "invalidated": false, "invalidation_reason": "none"},
    "reversal_after_stop": "missing",
    "user_plan_compare": {"stop": "missing", "target": "missing"}
  },
  "volatility": {
    "atr_method": "sma", "atr_period": 14,
    "atr14_m15": 7.9, "atr14_h1": 17.4,
    "atr_vs_30d_median_m15": "missing",
    "current_bar_range_vs_atr": 0.64
  },
  "trend": {
    "h1": {"state": "up", "ema20_gt_ema50": true, "ema20_slope_atr": 0.12, "structure": "HH_HL"},
    "h4": {"state": "range", "ema20_gt_ema50": true, "ema20_slope_atr": 0.01, "structure": "mixed"},
    "d1": {"state": "up", "ema20_gt_ema50": true, "ema20_slope_atr": 0.05, "structure": "HH_HL"}
  },
  "session": {"name": "ny_afternoon", "minutes_to_next_session_open": 380, "daily_pause_in_minutes": "missing"},
  "calendar": {
    "next_high_impact": {
      "title": "Retail Sales m/m", "currency": "USD", "time_utc": "2026-12-11T13:30:00Z",
      "minutes_until": 1009, "forecast": "0.3%", "previous": "0.2%", "actual": "missing"
    },
    "events_next_4h": [],
    "events_last_2h": [],
    "news_risk": {
      "score_1_5": 1, "version": "event_risk.v1",
      "reasons": ["no High-impact USD event within [-15m,+30m]", "no High-impact USD event within next 4h"]
    }
  },
  "news": {
    "window_hours": 6, "count": 14,
    "headlines": [
      {"published_utc": "2026-12-10T20:12:00Z", "source": "fxstreet", "title": "Gold holds gains as US yields ease", "tags": ["yields"], "sentiment": "missing", "url": "https://..."}
    ],
    "tag_counts": {"fed": 1, "yields": 3, "geopolitics": 0, "usd": 2},
    "sentiment_avg": "missing"
  },
  "macro": {
    "real_yield_10y_dfii10": {"value": 1.82, "obs_date": "2026-12-09", "chg_5d_bp": -6},
    "us10y_dgs10": {"value": 4.18, "obs_date": "2026-12-09"},
    "usd_broad_dtwexbgs": {"value": 121.4, "obs_date": "2026-12-04", "chg_5d_pct": -0.3},
    "vix": {"value": 15.2, "obs_date": "2026-12-09"},
    "cot_gold_managed_money": {"report_date": "2026-12-01", "net": 92294, "net_chg_1w": "missing"},
    "dxy_intraday": "missing", "us10y_intraday": "missing"
  },
  "missing": ["price.basis_vs_reference", "fimathe.marking.start_utc", "fimathe.preferred_target", "fimathe.cr.checks.h1_alignment", "volatility.atr_vs_30d_median_m15", "news.sentiment_avg", "macro.dxy_intraday", "macro.us10y_intraday"],
  "data_quality": {
    "warnings": ["calendar source has no 'actual' values", "macro series are daily (1-day lag)"],
    "stale_sources": [],
    "bar_gaps_m15_last_24h": 0
  }
}
```
(Os números são ilustrativos e internamente coerentes. Risco a partir da borda externa da ZN: 4078 − 4061,7 = 16,3; T1 a 8,0 → R:R ≈ 0,49; T2 a 16,0 → ≈ 0,98. Ver 6.2.2. Nos campos `*_atr` o ATR M15 usado é 7,9.)

**Campos novos/alterados em relação à v2 do brief:** `geometry_mode`, `entry_trigger_mode`, `zn.zn_outer_edge`, `zn.zn_inner_edge`, `trigger_level`, `box` (caixinha = CR + ZN), `armed`, `consumed.from_level`, `stop_suggestion.anchor`, `targets[].rr_from_zn_outer_edge`. `last_close_vs_zn` ganhou valores novos (6.2.0).

#### 6.2.0 Convenções de valores

- Para o que for "não aplicável" ao estado atual (ex.: `trigger.bar` quando ainda não houve gatilho), usar `"missing"` **ou** estrutura com `occurred:false` e campos de detalhe `"missing"`. **Nunca `null`.**
- `last_close_vs_zn` descreve o **último fechamento** M15 em relação à grade (compra; venda é o espelho):
  - `inside_cr_above_50` | `inside_cr_below_50`: fechamento dentro do CR (`L ≤ close ≤ H`);
  - `beyond_cr_inside_zn`: fechamento fora do CR e **ainda dentro da ZN** (compra: `H < close ≤ H + size`) → estado `buy_armed`;
  - `beyond_zn_outer_edge`: fechamento **além da borda externa da ZN** (compra: `close > H + size`) → estado `buy_triggered` (se não invalidado);
  - `beyond_cr_opposite_side`: fechamento além da borda do CR **do lado oposto** ao rompimento (compra: `close < L`) → invalidação se já havia gatilho.
  - No **modo alternativo** (`zn_side_mode=opposite_to_breakout`) o enum antigo (`inside_zn`, `beyond_zn_far_edge`, `above_cr_high_zn_below`, `below_cr_low_zn_above`) continua válido; documentar o mapa.
  - Se `side_resolved="missing"`, calcular só `inside_cr_*`, `above_cr_high` ou `below_cr_low`.
- `state` ∈ `no_cr` | `waiting` | `buy_armed` | `sell_armed` | `buy_triggered` | `sell_triggered` | `invalidated`. Regras em 6.2.3.

#### 6.2.1 Parâmetros da Fimathe (`config/fimathe.yaml`) — valor padrão, fonte e status

Implementar **todos** como configuráveis, e expor em `param_status` o status dos que foram usados. Status possíveis: `confirmado` (fonte primária/consistente), **`confirmado_pelo_usuario`** (regra do Vision, 10/12/2026), `decisao_de_projeto`, `lacuna`, **`removido_confirmado_pelo_usuario`**. Fontes: **U** = Vision (usuário), 10/12/2026; **V** = vídeos/descrições de Marcelo Ferreira (canal YouTube oficial; legendas automáticas ruidosas); **R** = repositório não oficial `carllos43/fimathe-engine` (docs `REGRAS_OPERACIONAIS`, `fimathe_rules`, `LACUNAS`); **I** = indicador gratuito "Indicador Fimathe" no MQL5 (Thiago Pereira Pinho; terceiro); **B** = blog tradersautomatizados (terceiro, também vende EAs); **C** = comentários de espectadores (não confiável).

| Parâmetro | Padrão | Fonte | Status |
|---|---|---|---|
| `zn_side_mode` (lado da ZN) | **`zn_on_breakout_side`**: compra → ZN `[H, H+size]`; venda → ZN `[L−size, L]` | **U**: "entro só quando fecha além da zona neutra" + geometria definida pelo pedido; V (vídeo *fatiar ou não*: "primeiro ciclo" adjacente ao canal de abertura do lado do rompimento — interpretação) | **CONFIRMADO PELO USUÁRIO (10/12/2026)** |
| `entry_trigger` | **`close_beyond_zn_outer_edge`**: compra `close > H + size`; venda `close < L − size`, candle **M15 fechado** | **U**: "Entro só quando fecha além da zona neutra"; R B03: "só fechamento, sombra não conta" | **CONFIRMADO PELO USUÁRIO (10/12/2026)** |
| `entry_trigger_alt` | `close_beyond_cr_edge` (compra `close > H`; venda `close < L`), **desligado** (`enabled=false`) | R §4.1 (venda abaixo do L); geometria antiga deste brief | Modo alternativo, desligado. Só liga por configuração explícita |
| `cr_tf` (timeframe do CR) | **`M15`** | **U**: "Marco o canal no M15" | **CONFIRMADO PELO USUÁRIO (10/12/2026)** — saiu das lacunas |
| `min_rr` (R:R mínimo do gate) | **não existe** | **U**: "Pode tirar o R:R mínimo do filtro" | **REMOVIDO — confirmado pelo usuário (10/12/2026)** |
| `cr_mode` | `manual` (o Vision informa `cr_high`/`cr_low`) | — | DECISÃO DE PROJETO. `opening_channel` (4 velas) é **opcional** |
| `cr_price_basis` | `manual` (preço informado); `wick` (máx/mín) se `opening_channel` | V: aceita pavio **ou** corpo; C: "se o pavio é curto, marque o pavio" | Aceitar pavio/corpo = CONFIRMADO; padrão = DECISÃO DE PROJETO |
| `cr_candles` (só `opening_channel`) | `4` | V: "conte as 4 velas de referência" | CONFIRMADO (opcional) |
| `cr_start_*` (só `opening_channel`) | sem padrão | V: "escolha um horário que se encaixe na sua rotina" | Opcional; horário exato = LACUNA (só importa se o Vision usar as 4 velas) |
| `zn_size` | `= cr_size` | V (ZN "copia" o canal); R | CONFIRMADO |
| `stop_rule` | **`beyond_cr_far_edge`**: compra `L − buffer`; venda `H + buffer` (≈ 2 × `cr_size` a partir da borda externa da ZN) | V: "stop fora da caixinha", "sempre dois níveis"; B: "dois níveis abaixo da entrada (fora da ZN)" | Posição "fora da caixinha" = compatível com as fontes. **Nível exato e buffer = DECISÃO DE PROJETO**, validar com print. Alternativas configuráveis: `inside_cr_edge` (borda do CR colada à ZN: compra `H`; venda `L`), `zn_mid`, `manual` |
| `stop_buffer` | `spread × 1.0` | R: "buffer exato não especificado" | DECISÃO DE PROJETO (validar com print) |
| `targets_origin` | **`zn_outer_edge`** (compra `H+size`; venda `L−size`) | V (*fatiar ou não*: rompe o "primeiro ciclo" e busca take de 1 nível); I: botão "Rompeu ZN" gera canais de take após o rompimento da ZN | DECISÃO DE PROJETO, apoiada por fontes (validar com print). Alternativas: `cr_edge` (borda do CR), `reference_entry` (preço de entrada real) |
| `targets` | T1 = origem ± 1×`cr_size`; T2 = origem ± 2×`cr_size`; **sem alvo preferido** | V: "take de 1 nível / take de 2 níveis"; R: "nunca marcar alvo oficial automático" | CONFIRMADO (conceito); escolha entre T1/T2 = decisão do trader |
| `take_offset` ("deixar pro santo") | `0.0` | V: "deixar um pouquinho para o santo" | Conceito CONFIRMADO; tamanho = LACUNA |
| `slices` | 25/50/75 % do CR | I; V: 50% | CONFIRMADO (50% como filtro: V; 25/75: só I) |
| `slice_50_filter` | **só informativo** (não arma mais o estado): reporta se o último fechamento está acima/abaixo dos 50% do CR, da ZN e da caixinha | V: "acima dos 50% = força compradora" | CONFIRMADO (conceito). Qual 50% prevalece = LACUNA → reportar os três |
| `slicing_mode` ("fatiar") | `off` | V (*fatiar ou não*) | Conceito CONFIRMADO; limite e metade usada = LACUNA |
| `late_threshold_pct` | `50` (% da 1ª expansão já consumida, medida **a partir da borda externa da ZN**) | — | DECISÃO DE PROJETO (calibrar) |
| `late_flag_atr` (auxiliar) | `1.0` × ATR(14) M15 desde o gatilho | — | DECISÃO DE PROJETO (métrica auxiliar) |
| `cr_size_soft_bounds` | `[0.6, 4.0]` × ATR(14) M15 (aviso, **não** rejeita) | V: "nem largo, nem estreito" | DECISÃO DE PROJETO |
| `invalidate_on_back_inside_zn` | `true` (após o gatilho, fechamento de volta **dentro da ZN** invalida) | — | DECISÃO DE PROJETO (validar) |
| `reversal_after_stop` ("virada de mão") | só informativo | V; R/glossário | Conceito CONFIRMADO; regra exata = LACUNA (v2) |
| `pcm` (encadeamento) | `off` (v2) | V; R/glossário; C | Conceito CONFIRMADO; qual vela inicia a contagem = LACUNA |

**Nota sobre o gatilho (leia antes de implementar):** o Vision confirmou (10/12/2026) que **entra só quando um candle de M15 fecha além da borda externa da ZN**, com a ZN do lado do rompimento. O gatilho antigo — fechamento além da borda do CR do lado oposto à ZN — permanece **implementado como modo alternativo desligado**, para comparação/estudo; o dossiê informa `entry_trigger_mode` para o juiz saber qual regra foi usada. Não confunda os dois: no modo do Vision, `close > H` (compra) **não** é gatilho; é só "armado".

#### 6.2.2 Sobre R:R na Fimathe (consequência da geometria) — sem R:R mínimo no gate

No modo do Vision, a entrada fica na **borda externa da ZN** e o stop ≈ 2 níveis atrás dela (na borda externa do CR). Os alvos ficam 1 e 2 níveis além da borda externa da ZN. Por isso, **a partir da borda externa da ZN**, o R:R é ≈ **0,5 em T1** e ≈ **1,0 em T2** (`rr_from_zn_outer_edge`); a partir do preço de referência de entrada (`rr_from_ref`) é um pouco pior, porque o fechamento do gatilho costuma ficar além da borda.

**O gate NÃO tem R:R mínimo — confirmado pelo usuário em 10/12/2026.** O motor calcula e registra o R:R (informativo) e a **calibração semanal mede a taxa de acerto e a expectância em R** (média de `r_multiple`), que é o que diz se a geometria compensa. Não prometer nada sobre taxa de acerto (as afirmações de "99%" dos vídeos são do autor e não verificadas).

#### 6.2.3 Máquina de estados (determinística) — modo do Vision

Avaliada a cada barra M15 **fechada** até `asof`, a partir do instante de criação/início do CR (`marking.start_utc` ou o `created_at` do plano). Lado resolvido descrito para **compra**; venda é o espelho (trocar `>`/`<`, `high`/`low`, L↔H).

Definições de níveis: `cr_high = H`, `cr_low = L`, `size = H − L`, **borda externa da ZN (compra) = `H + size`**, borda externa da ZN (venda) = `L − size`.

- `no_cr`: sem CR válido (`cr_high <= cr_low`, valores ausentes, ou `opening_channel` incompleto).
- `waiting`: último fechamento **dentro do CR** (`L ≤ close ≤ H`), ou `side_resolved="missing"` sem gatilho.
- `buy_armed`: último fechamento **fora do CR e ainda dentro da ZN**: `H < close ≤ H + size`. Registra `armed.first_close_outside_cr_inside_zn_utc` e `armed.closes_in_zn`. (Venda: `L − size ≤ close < L` → `sell_armed`.)
- `buy_triggered`: existe barra M15 fechada (após o início do plano) com `close > H + size` **e** não houve invalidação desde então. `bars_since_trigger`, `armed` e `consumed` descrevem o caminho até ali.
- `invalidated`, com `invalidation_reason` ∈:
  - `closed_back_inside_zn`: depois do gatilho, uma barra **fechou de volta dentro da ZN** (`H < close ≤ H + size`) ou dentro do CR — controlado por `invalidate_on_back_inside_zn` (padrão `true`; DECISÃO DE PROJETO). Se `false`, o estado continua `buy_triggered` e o evento é só registrado;
  - `stop_level_hit`: depois do gatilho, o `low` de qualquer barra (inclusive pavio) tocou o `stop_suggestion.price`;
  - `closed_beyond_opposite_cr_edge`: fechamento abaixo de `L` (atravessou a caixinha inteira);
  - `cr_replaced`: novo plano substituiu este (v2/PCM).
- **Bordas exatas:** fechamento **igual** à borda (`close == H + size` na compra) **não** é gatilho (estritamente além). Fechamento igual a `H` ainda está dentro do CR.
- **Pavio** além da borda externa da ZN sem fechamento = **não** é gatilho (`trigger.occurred=false`; `events` registra `wick_beyond_zn_outer_edge`).
- **Gap** que abre além da borda externa da ZN: o gatilho só existe quando uma barra **fecha** além; registrar `gap_through_zn` em `data_quality.warnings`.
- `events[]` (informativo), cada um com `time_utc`: `armed_entered_zn`, `trigger_close_beyond_zn`, `tp1_reached`, `tp2_reached`, `retest_of_zn_outer_edge`, `closed_back_inside_zn`, `stop_level_hit`. Se uma barra toca T1 **e** o stop, assumir **stop primeiro** (pior caso).
- A decisão final **não** é do motor: `state` descreve fatos; o juiz decide entrar/aguardar/passar.

**Transições típicas (compra):** `waiting` → (fecha `> H`, `≤ H+size`) `buy_armed` → (fecha `> H+size`) `buy_triggered` → (fecha de volta dentro da ZN, ou toca o stop) `invalidated`. Também pode ir direto de `waiting` a `buy_triggered` (uma barra fecha além da ZN sem fechar antes dentro dela) e de `buy_armed` de volta a `waiting` (fecha dentro do CR). Não volta de `buy_triggered` para `buy_armed`: se `invalidate_on_back_inside_zn=true`, vira `invalidated` (não reaproveitar gatilho); se `false`, permanece `buy_triggered`.

#### 6.2.4 Modo `opening_channel` (e base do PCM)

1. Converter `cr_start` para UTC; achar a barra `cr_tf` cujo `open_time_utc == cr_start` (alinhar ao início do período; se não alinhar, `422 start_not_aligned`).
2. Usar as `cr_candles` barras consecutivas **fechadas** (`close_time ≤ asof`). Se faltar alguma barra (lacuna do feed), `state="no_cr"` com `data_quality.warnings=["opening_channel_incomplete"]`; **não interpolar**.
3. `cr_high = max(high)` e `cr_low = min(low)` (`wick`) ou `max(max(o,c))`/`min(min(o,c))` (`body`).
4. Expor `marking.candles_used` com `open_utc`, `open_server_time` (convertido com o `server_utc_offset_min` **medido** daquele lote) e OHLC, para auditoria visual no MT5.
5. **Horário/fuso:** Vision pensa em BRT (UTC−3 fixo); a XM usa horário de servidor GMT+2/+3 (medir; ver seção 8). Exemplo: 20:00 BRT = 23:00 UTC = 01:00 do servidor (offset +2) ou 02:00 (offset +3). Sempre derivar do instante UTC; nunca somar horas fixas.
6. **PCM (v2, `cr_mode=pcm`)**: dado um `anchor_time` (candle em que o take ou o stop da operação anterior foi atingido), `cr_start` = abertura da **barra seguinte** ao `anchor_time` (padrão — **LACUNA**; opção `include_anchor_bar=true` usa a própria barra do take/stop). Sem virada de mão; take de 1 nível. Entregar como v2 e marcar LACUNA no `param_status`.

#### 6.2.5 Definições auxiliares (documentar no README e cobrir com testes)

- **Toque de borda** (para `cr.touches_*`): barra M15 cujo `high` (para `cr_high`) ou `low` (para `cr_low`) fica dentro de `tol = 0.15 × ATR(14) M15` da borda **e** fecha de volta do lado de dentro do CR; barras consecutivas na mesma visita contam 1. É métrica de apoio à pergunta "CR válido?", não regra da Fimathe.
- **`expansion1_consumed_pct`** (**a partir da borda externa da ZN**): compra = `(extreme_since_trigger − (H + size)) / size × 100`, onde `extreme_since_trigger` é o maior `high` desde a barra do gatilho (inclusive); venda = `((L − size) − extreme_since_trigger) / size × 100`. Pode passar de 100. Antes do gatilho: `"missing"` (não calcular "atraso" sem entrada). `consumed.from_level` mostra o nível de origem.
- **`current_expansion1_consumed_pct`** usa a mesma fórmula com o fechamento atual no lugar do extremo. Pode ser negativo após recuo e fica `"missing"` antes do gatilho. Só o percentual do extremo determina `late_flag`.
- **`distance_since_trigger_atr_m15`** = `(extreme − borda externa da ZN)/ATR`, ATR no instante do gatilho (auxiliar).
- **Tendência H1/H4/D1** (`trend`): `up` se `EMA20 > EMA50` e inclinação EMA20 (últimas 5 barras, normalizada por ATR) > +0,05 e estrutura HH_HL; `down` simétrico; senão `range`. Parâmetros em config. Estrutura via swings (pivô com 2 barras de cada lado; marcar `confirmed_at`).
- **`h1_alignment`** (compra): `aligned` se `trend.h1.state=="up"`, `against` se `down`, `neutral` se `range` (informação, não regra Fimathe).
- **news_risk.score_1_5** (versão `event_risk.v1`, tudo em `config/event_risk.yaml`):
  - **5**: evento `High` de USD com `-15 min ≤ minutos_até ≤ +30 min`;
  - **4**: evento `High` de USD em `(30, 120]` min à frente, **ou** de `[-60, -15)` min atrás, **ou** `High` de outra moeda (EUR, GBP, JPY, CNY) dentro da janela de 5;
  - **3**: `High` de USD em `(120, 240]` min, **ou** `Medium` de USD dentro de `[-15, +30]`;
  - **2**: `Medium` de USD em `(30, 240]` min;
  - **1**: nenhuma das anteriores.
  - Sempre retornar `reasons[]` com a regra que disparou.
- **Spread**: `price.spread_vs_cr_size_pct = spread / cr_size × 100`; avisar em `data_quality.warnings` se `> spread_warn_pct` (padrão 15). O gatilho usa o `close` do candle como o MT5 desenha (Bid); perto da borda externa da ZN o spread pode fazer o preço executável (Ask na compra) já estar além da borda — reportar `spread` e a distância `close_beyond_level`.

### 6.3 `GET /v1/calendar/next`
Query: `currency` (padrão `USD`; aceita lista), `impact` (padrão `High`; `Medium` inclui High), `hours` (padrão 24), `asof`.
```json
{
  "asof_utc": "2026-12-10T20:41:07Z",
  "events": [
    {"event_key": "a1b2c3", "title": "Retail Sales m/m", "currency": "USD", "impact": "High",
     "time_utc": "2026-12-11T13:30:00Z", "time_brt": "2026-12-11T10:30:00-03:00",
     "minutes_until": 1009, "forecast": "0.3%", "previous": "0.2%", "actual": "missing",
     "first_seen_utc": "2026-12-06T22:00:11Z"}
  ],
  "source": {"name": "faireconomy_ff", "fetched_utc": "2026-12-10T20:00:11Z", "stale": false, "has_actuals": false}
}
```

### 6.4 `GET /v1/news/gold`
Query: `hours` (padrão 12), `limit` (padrão 20, máx 100), `tags` (opcional), `asof`.
```json
{
  "asof_utc": "2026-12-10T20:41:07Z", "window_hours": 12, "count": 2,
  "items": [
    {"id": "n_91ac", "published_utc": "2026-12-10T20:12:00Z", "first_seen_utc": "2026-12-10T20:15:03Z",
     "source": "fxstreet", "title": "Gold holds gains as US yields ease", "url": "https://...",
     "tags": ["yields"], "sentiment_score": "missing", "sentiment_label": "missing"}
  ],
  "tag_counts": {"fed": 1, "yields": 3},
  "source_status": {"rss": "ok", "alphavantage": "missing"}
}
```
O filtro "gold" usa `keywords.yaml` (gold, XAU, bullion, Fed, FOMC, CPI, PCE, NFP, payrolls, yields, Treasury, US Dollar, USD, DXY, greenback, inflation, geopolitic*, war, tariff…). Manchetes sobre CAD, AUD, NZD ou MXN exigem menção aos EUA, ao dólar americano, ao Fed ou ao ouro. As tags vêm do mesmo arquivo.

### 6.5 `GET /v1/macro/snapshot`
```json
{
  "asof_utc": "2026-12-10T20:41:07Z",
  "series": {
    "DFII10": {"name": "10y TIPS real yield", "value": 1.82, "obs_date": "2026-12-09", "chg_1d": -0.02, "chg_5d": -0.06, "fetched_utc": "2026-12-10T12:00:03Z"},
    "DGS10":  {"value": 4.18, "obs_date": "2026-12-09"},
    "DTWEXBGS": {"value": "missing", "obs_date": "missing"}
  },
  "cot_gold": {"report_date": "2026-12-01", "managed_money_long": 120824, "managed_money_short": 28530,
               "net": 92294, "open_interest": 349733, "net_chg_1w": "missing"},
  "notes": ["FRED series are daily with ~1 day lag; not intraday", "DTWEXBGS is the broad dollar index, not DXY"]
}
```

### 6.6 `GET /v1/bars/xauusd`
Query: `tf`, `limit` (≤ 1000), `to` (ISO UTC; padrão agora; só barras fechadas). Retorna `[{"open_utc","o","h","l","c","tick_volume","spread_points"}]` e `gaps`.

### 6.7 `GET /v1/fimathe/cr/candidates` (v2)
Sugestões **automáticas** de CR para o Vision conferir (nunca substituem a marcação dele; a técnica é subjetiva e o próprio R do fimathe-engine diz que "candidato não é canal oficial"). Query: `tf` (padrão `M15`), `lookback_hours` (padrão 48), `max` (padrão 5).
Método: pivôs (2 barras de cada lado, com `confirmed_at`) → pares (suporte, resistência) que contêm o preço atual e cujo tamanho fica em `cr_size_soft_bounds`; ordenar por nº de toques nas duas bordas.
```json
{
  "asof_utc": "2026-12-10T20:41:07Z", "tf": "M15",
  "candidates": [
    {"cr_low": 4062.0, "cr_high": 4070.0, "cr_size": 8.0, "touches_low": 2, "touches_high": 3,
     "low_evidence": ["2026-12-09T09:30:00Z","2026-12-10T13:45:00Z"], "high_evidence": ["2026-12-08T14:15:00Z","2026-12-09T15:00:00Z","2026-12-10T13:45:00Z"],
     "price_basis_low": "wick", "price_basis_high": "wick", "status": "candidate_not_official"}
  ]
}
```

### 6.8 `POST /v1/ingest/bars` (escopo `ingest`)
```json
{
  "symbol": "XAUUSD", "broker_symbol": "GOLD", "source": "mt5_push",
  "server_utc_offset_min": 120,
  "tf": "M15",
  "bars": [
    {"open_time_server": "2026-12-10 22:30:00", "o": 4070.1, "h": 4071.4, "l": 4069.8, "c": 4070.9, "tick_volume": 312, "spread_points": 32}
  ]
}
```
- O cliente manda o horário **do servidor** + `server_utc_offset_min` medido (MQL5: `(TimeCurrent() − TimeGMT())/60`; Python: hora do último tick do servidor menos UTC, arredondada a 15 min). O servidor converte para UTC e grava `server_offset_min` por barra.
- Aceitar **somente barras fechadas** (rejeitar a barra cujo `open_time + tf > now`). Upsert idempotente. Resposta: `{"accepted": 96, "duplicates": 0, "rejected": [{"index":3,"reason":"bar_not_closed"}], "gaps_detected": []}`.
- Validar `h ≥ max(o,c)`, `l ≤ min(o,c)`, preço > 0, sequência monotônica.

### 6.8b `POST /v1/ingest/quote` (escopo `ingest`, opcional)
`{"symbol":"XAUUSD","source":"mt5_push","time_server":"2026-12-10 22:41:05","server_utc_offset_min":120,"bid":4072.00,"ask":4072.30}` → guarda o último `bid/ask` (e histórico curto de spread por barra) para `price.spread` e `stop_buffer`. Sem quote recente (> 2 min em horário de mercado), `price.spread` = `"missing"` e `stop_suggestion.buffer` usa `buffer_fallback` da config (aviso em `data_quality.warnings`).

### 6.9 `POST /v1/verdicts` (escopo `verdicts`)

Perguntas fechadas (mesmo texto em todo veredito; `gate.fimathe.v2`). A segunda pergunta passou a ser **"fechou além da ZN?"**.

| Chave | Tipo | Pergunta (texto fixo) |
|---|---|---|
| `cr_valid` | yes/no | O canal de referência está válido? (suporte e resistência com reação visível, tamanho proporcional ao preço atual — nem estreito nem largo —, caixinha CR+ZN com stop viável) |
| `closed_beyond_zn` | yes/no | Um candle de M15 fechou **além da borda externa da zona neutra** (fechamento, não pavio) e não voltou para dentro da ZN? |
| `with_50_context` | yes/no | O preço está do lado forte da linha de 50% do CR (compra acima, venda abaixo) e o H1/H4 não contraria? |
| `late` | yes/no | Já consumiu mais de X% da 1ª expansão, medida **a partir da borda externa da ZN** (X = `late_threshold_pct`, padrão 50)? |
| `news_risk` | 1–5 | Risco de notícia (5 = evento de alto impacto nos próximos 30 min) |
| `action` | enter / wait_retest / pass | Ação |

```json
{
  "dossier_id": "dos_20261210T204107Z_cr4062-4070_buy_9f3a1c",
  "side": "buy",
  "cr": {"high": 4070.0, "low": 4062.0},
  "zn_outer_edge": 4078.0,
  "entry": 4079.8, "stop": 4061.7, "target": 4086.0, "target_label": "T1",
  "answers": {
    "cr_valid":          {"answer": "yes", "p": 0.80},
    "closed_beyond_zn":  {"answer": "yes", "p": 0.90},
    "with_50_context":   {"answer": "yes", "p": 0.72},
    "late":              {"answer": "no",  "p": 0.70},
    "news_risk":         {"score": 1, "p": 0.90},
    "action":            {"answer": "enter", "p": 0.72}
  },
  "gate": {
    "version": "gate.fimathe.v2",
    "passed": true,
    "failed_conditions": [],
    "applied_by": "trader"
  },
  "executed": false,
  "notes": "free text"
}
```
- Probabilidades em `[0,1]`. `target_label` ∈ `T1|T2|other|missing`.
- **Compatibilidade:** vereditos antigos com a chave `closed_outside` continuam legíveis (o servidor aceita `closed_outside` como alias de `closed_beyond_zn` **somente** se `fimathe.entry_trigger_mode` do dossiê for o modo antigo; caso contrário 422 `question_key_mismatch`).
- **O servidor não recalcula nem altera o gate**: valida o formato e a **coerência** com o dossiê e a regra. Respostas `422 gate_inconsistent` com a regra violada, por exemplo:
  - `gate.passed=true` com `action != enter`, ou com `news_risk.score > 3`, ou `late.answer=yes`;
  - `action=enter` com `fimathe.state` do dossiê ≠ `buy_triggered`/`sell_triggered` do mesmo lado, ou com `fimathe.state_detail.invalidated=true`;
  - `closed_beyond_zn=yes` mas `fimathe.trigger.occurred=false` (contradição com fato do motor — exigir `notes` com justificativa e marcar `override=true`, registrado);
  - `late=no` mas `fimathe.consumed.late_flag=true` (idem, exige override).
- **Gate de referência `gate.fimathe.v2`** (em `config/gate.yaml`; **mudança só pelo dono, por escrito**):
  `action=enter (p≥0.70) AND cr_valid=yes AND closed_beyond_zn=yes AND with_50_context=yes AND late=no AND news_risk≤3 AND fimathe.state=*_triggered (mesmo lado) AND stop_suggestion presente`.
  - **Sem R:R mínimo — confirmado pelo usuário em 10/12/2026.** O R:R é registrado e a calibração mede acerto e expectância em R.
  - `late=yes` com o resto ok → a ação só pode ser `wait_retest` ou `pass` ("reteste" = preço voltar à borda externa da ZN sem fechar dentro da ZN).
  - `fimathe.state` = `*_armed` (fechou fora do CR mas ainda dentro da ZN) ou `waiting` → `pass` (ainda não há gatilho).
- Resposta `201`: `{"verdict_id":"ver_000123","created_at":"...","dossier_sha256":"..."}`.
- `GET /v1/verdicts?from=&to=&action=` lista. `PATCH /v1/verdicts/{id}` só aceita `{"executed": bool, "fill_price": float, "close_price": float, "closed_at": "...", "manual_result_r": float}` (resultado real do Vision); nunca altera respostas/gate (append-only; correção = novo veredito com `supersedes`).

### 6.10 `GET /v1/calibration/weekly`
Query: `week` (ISO, ex.: `2026-W50`; padrão semana passada), `horizon_h` (padrão 24).
```json
{
  "week": "2026-W50", "horizon_h": 24, "gate_version": "gate.fimathe.v2",
  "totals": {"verdicts": 31, "enter": 7, "wait_retest": 6, "pass": 18},
  "enter_by_probability": [
    {"bucket": "0.70-0.79", "n": 4, "green": 2, "green_rate": 0.50, "avg_r": 0.2, "status": "inconclusive"},
    {"bucket": "0.80-0.89", "n": 2, "green": 2, "green_rate": 1.00, "avg_r": 1.1, "status": "inconclusive"},
    {"bucket": "0.90+",     "n": 1, "green": 1, "green_rate": 1.00, "avg_r": 1.4, "status": "inconclusive"}
  ],
  "passes": {"n": 18, "would_be_green_after_horizon": 7, "rate": 0.39, "definition": "hypothetical entry at the ZN outer edge (or trigger close) with the dossier stop_suggestion/targets; green = T1 before stop"},
  "expectancy_r": {"enter_all": 0.05, "by_target_label": {"T1": -0.1, "T2": 0.3}},
  "monotonic_check": {"higher_buckets_win_more": "inconclusive", "note": "n<30 per bucket"},
  "warnings": ["sample too small for any conclusion"]
}
```
Definições: `green` = **T1 da Fimathe** atingido antes do `stop_suggestion` (ou do stop/alvo informados no veredito) dentro do horizonte (`green_t2` = T2 antes do stop) **usando só barras posteriores ao veredito**; barra que toca ambos = pior caso (stop). Para "passar"/"aguardar", usar entrada hipotética na **borda externa da ZN** do dossiê (ou no fechamento do gatilho, se houve) e o `stop_suggestion`/`targets` do próprio dossiê. Quebrar também por `target_label` (T1/T2) e por `fimathe.state` no momento do veredito. **Expectância em R** (`expectancy_r` = média de `r_multiple`, onde `r_multiple` usa o risco = distância entre entrada de referência e `stop_suggestion`): como **não há R:R mínimo no gate (confirmado pelo usuário em 10/12/2026)**, é ela, junto com a taxa de acerto, que diz se a geometria compensa. Reportar separadamente T1 e T2. `status = "inconclusive"` quando `n < CALIB_MIN_SAMPLE`. Gerar também `GET /v1/calibration/weekly.md` (tabela em Markdown para colar no relatório de domingo).

### 6.11 `POST /v1/webhooks/tradingview` (v2)
Autenticado por `?secret=` ou campo `secret` no corpo (comparação em tempo constante), responde em < 1 s (o TradingView aguarda ~3 s), grava o evento (`alert_events`) e retorna 200. Não calcula dossiê na hora.

### 6.12 Planos de canal Fimathe (persistência do CR) — escopo `read` + `verdicts`
Para não redesenhar o canal a cada print (o fimathe-engine descreve o mesmo problema), o CR marcado fica salvo como um **plano**.

- `POST /v1/fimathe/plans`
```json
{
  "symbol": "XAUUSD", "side": "buy",
  "cr_mode": "manual", "cr_tf": "M15", "cr_price_basis": "manual",
  "cr_high": 4070.0, "cr_low": 4062.0,
  "created_from": "chart_screenshot_2026-12-10T17:40-03:00", "note": "suporte testado 2x, resistência 3x"
}
```
ou, no modo mecânico: `{"cr_mode":"opening_channel","cr_tf":"M15","cr_candles":4,"cr_start":"2026-12-10T20:00:00-03:00","cr_price_basis":"wick"}`.
Resposta `201`: `{"plan_id":"pln_000045","status":"active","cr":{...},"zn":{...},"slices":[...],"expansions":[...],"marking":{...}}`. Se já houver plano ativo do mesmo lado/símbolo, ele vira `superseded` (nunca é apagado).
- `GET /v1/fimathe/plans/active?symbol=XAUUSD` → plano ativo (ou `{"plan":"missing"}`).
- `GET /v1/fimathe/plans/{id}` e `GET /v1/fimathe/plans?from=&to=`.
- `POST /v1/fimathe/plans/{id}/close` com `{"reason":"tp1|tp2|stop|manual|new_week"}`.
- O dossiê aceita `plan_id` e passa a devolver `fimathe.marking.plan_id`.
- Semana nova: o plano ativo do dia anterior só é reutilizado se o Vision confirmar (campo `valid_until`; padrão fim da sessão do dia — DECISÃO DE PROJETO).

### 6.13 `GET /v1/fimathe/channel` (somente cálculo, sem notícias/macro)
Mesmos parâmetros Fimathe do dossiê; devolve só o bloco `fimathe` (útil para testar o módulo e para validar com prints do gráfico, ver Fase 0). Resposta idêntica ao bloco `fimathe` de 6.2.

## 7. Coletores (regras)

- Cada coletor roda no APScheduler (um scheduler, `max_instances=1`, `coalesce=True`), com jitter, timeout de 10–15 s, retry exponencial (máx. 3), User-Agent identificável, respeito a `Retry-After`/429.
- **Calendário FF** (a cada `FF_REFRESH_MINUTES`; mais frequente só em janela de evento): parse de `date` ISO **com o offset do próprio timestamp** → UTC. Dedupe. Gravar snapshot. Se o payload vier vazio/inválido, **manter o anterior** e marcar `stale`. Domingo: renovar para a nova semana. Campos ausentes (`forecast`/`previous` vazios) → `"missing"`. O feed não traz `actual`: expor `"missing"` e `has_actuals:false`.
- **RSS**: a cada 5–10 min; normalizar `published` para UTC; descartar itens sem data; dedupe por título normalizado.
- **Alpha Vantage NEWS_SENTIMENT** (opcional): no máximo 1 chamada a cada ~60 min útil (orçamento 25/dia); `topics=economy_monetary,economy_macro,financial_markets` e `tickers=FOREX:USD`; mapear `overall_sentiment_score` para o item por URL/título; contador de cota diária persistido.
- **FRED**: 1×/dia após ~13:00 UTC e no startup; `observations` das séries de `FRED_SERIES`; ignorar valor `"."`; guardar `obs_date`.
- **CFTC**: 1×/dia (dados saem semanalmente; sexta à tarde ET). Dataset `72hh-3qpy`, filtro `cftc_contract_market_code = '088691'`, mais recente. Campos: `m_money_positions_long_all`, `m_money_positions_short_all`, `open_interest_all`, `report_date_as_yyyy_mm_dd`.
- **Preço**: padrão `mt5_push`. Fornecedores externos (v2) entram como **séries separadas** (`source` diferente), nunca mescladas.

## 8. Script cliente do MT5 (entregar em `scripts/mt5_push.py` + exemplo EA MQL5 opcional)

**Ambiente do Vision (primeiro uso):** conta **demo** XM, servidor **`XMGlobal-MT5 10`**, tipo **Hedge**, símbolo **`GOLD`**, rodando em **Windows**, com o terminal MT5 aberto e logado. O push usa o pacote Python oficial `MetaTrader5` (**só Windows**).

- A cada ~60 s (ou no fechamento de cada barra M15), para `tf ∈ {M15,H1,H4,D1}`: `copy_rates_from_pos(symbol, tf, 1, N)` (posição 1 = última barra **fechada**), enviar via `POST /v1/ingest/bars` com a chave `ingest`. Opcional: enviar `bid/ask/spread` atuais via `POST /v1/ingest/quote` (para `price.spread` e `stop_buffer`).
- **Login do MT5 (login/senha/servidor) fica só no Windows do Vision**, em variáveis de ambiente (`MT5_LOGIN`, `MT5_PASSWORD`, `MT5_SERVER=XMGlobal-MT5 10`) ou no terminal já logado; **nunca** enviar para a API nem gravar em log. O script usa `mt5.initialize()` (terminal já logado) e só chama `mt5.login(...)` se as variáveis existirem.
- Validar na inicialização: `symbol_info("GOLD")` existe (`mt5.symbol_select`), `digits`, `trade_mode`, `account_info().trade_mode == ACCOUNT_TRADE_MODE_DEMO` (**recusar rodar em conta real** enquanto `ALLOW_REAL_ACCOUNT` não for `true`), `terminal_info().connected`.
- **Offset do servidor:** usar `symbol_info_tick(symbol).time` (hora do servidor) vs `datetime.now(timezone.utc)` arredondado a 15 min → `server_utc_offset_min`; registrar em log e avisar se o valor ≠ `BROKER_SERVER_TZ` esperado. Medir a cada lote (muda no horário de verão).
- Backfill inicial: 30 dias de M15, 120 de H1, 365 de H4/D1.
- Ao passar datetimes para o MT5, usar **UTC com tzinfo** (o doc do MT5 pede UTC; os dados voltam em horário do servidor).
- Chave em `XAU_INGEST_KEY`, URL em `XAU_API_URL`. O script **não** envia ordens (nenhuma chamada `order_send`; teste que verifica isso por grep no CI).
- Para o modo `opening_channel`, o script não precisa saber do CR; o motor busca as 4 barras no banco (por isso M15 precisa estar completo no horário do canal).

## 9. Observabilidade e operação

- Logs JSON com `request_id`; métricas simples em `/v1/health`; (v2) `/metrics` Prometheus.
- Backup diário `sqlite3 data/xau.db ".backup data/backup-YYYYMMDD.db"` (script `scripts/backup.sh`), retenção 14 dias.
- Retenção: M15 indefinida (volume pequeno); notícias 90 dias; snapshots do calendário 1 ano.
- Alerta (log + `/health`) quando preço está `stale` em horário de mercado.

## 10. Critérios de aceitação (MVP) — todos testáveis

**Geral**
1. `docker compose up` sobe a API; `GET /v1/health` responde 200 com `X-API-Key` válida e 401 sem chave; 403 com escopo errado.
2. Nenhuma resposta JSON contém `null`; campos sem dado são `"missing"` (teste de propriedade percorre o dossiê).
3. Todos os timestamps de saída terminam em `Z` (UTC) ou, nos campos `*_brt`, trazem offset `-03:00`.
4. `ruff`, `mypy --strict` (módulos `calc/`), `pytest` verdes; cobertura ≥ 85% em `calc/` e `services/` e **100% de ramos** em `calc/fimathe/`.

**Ingestão e preço**
5. `POST /v1/ingest/bars` é idempotente (2× o mesmo lote → 0 duplicatas), rejeita barra não fechada e OHLC inválido, e converte horário do servidor para UTC usando `server_utc_offset_min` **por lote** (teste com lote em GMT+2 e outro em GMT+3 cruzando a troca de horário).
6. Lacunas de M15 detectadas e reportadas em `data_quality.bar_gaps_m15_last_24h` e `/v1/bars`.

**Módulo Fimathe — candles sintéticos, modo do Vision** (tabela de casos em `tests/fimathe_cases/*.yaml`; cada caso = lista de barras OHLC + parâmetros + `expected`). Base de referência: `L = 4062`, `H = 4070`, `size = 8` → compra: ZN `[4070, 4078]`, gatilho `close > 4078`, stop `4062 − buffer`, T1 `4086`, T2 `4094`; venda: ZN `[4054, 4062]`, gatilho `close < 4054`, stop `4070 + buffer`, T1 `4046`, T2 `4038`.
7. **Geometria (modo do Vision)**: para vários `(L, H)` e para compra **e** venda: `cr_size = H−L`; `slice_50 = (L+H)/2`; fatias 25/75 corretas; **compra: ZN = `[H, H+size]`, `zn_outer_edge = H+size`; venda: ZN = `[L−size, L]`, `zn_outer_edge = L−size`**; `zn_size == cr_size`; caixinha = CR + ZN (2 × size); T1/T2 a partir da **borda externa da ZN** (1×/2× size além); stop = borda externa do CR oposta ∓ buffer; distância da borda externa da ZN ao stop = `2×size + buffer` (testes de propriedade com `hypothesis`, incluindo `cr_size` muito pequeno e tick de 0,01).
8. **CR inválido**: `H ≤ L`, valor ausente ou NaN → `state="no_cr"`, nunca exceção.
9. **Gatilho limpo (compra)**: barras dentro do CR → fechamento dentro da ZN (`H < close ≤ H+size`) = `buy_armed` → fechamento `> H+size` = `buy_triggered`, `trigger.occurred=true`, `bars_since_trigger` correto. **Espelho (venda)** idem (`L−size ≤ close < L` armado; `close < L−size` disparado).
10. **Gatilho direto**: uma única barra fecha além da borda externa da ZN vindo de dentro do CR (sem fechar antes dentro da ZN) → `buy_triggered`/`sell_triggered` direto, `armed.occurred=false`.
11. **Só pavio**: `high > H+size` mas `close ≤ H+size` → **sem gatilho** (`wick_beyond_zn_outer_edge` em `events`). Fechamento **exatamente igual** à borda externa da ZN = **sem gatilho** (estritamente além); fechamento exatamente igual a `H` (compra) ainda está dentro do CR.
12. **Fechar além do CR não é gatilho**: fechamento `H < close ≤ H+size` → `buy_armed`, **nunca** `buy_triggered` (teste que garante que o modo antigo não vaza para o padrão).
13. **Volta para dentro / movimento em V**: (a) armado, depois fecha de volta dentro do CR → `waiting`; (b) disparado, depois fecha de volta **dentro da ZN** → `invalidated: closed_back_inside_zn` (e, com `invalidate_on_back_inside_zn=false`, permanece `buy_triggered` com o evento registrado); (c) V profundo que toca o stop por pavio sem fechar abaixo → `invalidated: stop_level_hit`; (d) fechamento abaixo de `L` (compra) → `invalidated: closed_beyond_opposite_cr_edge`.
14. **Atrasado (a partir da borda externa da ZN)**: `expansion1_consumed_pct` em 49,9 / 50,0 / 50,1 com `late_threshold_pct=50` → `late_flag` conforme `>` estrito; funciona para venda; passa de 100 sem erro; **antes do gatilho** = `"missing"`; `consumed.from_level == zn_outer_edge`. ATR auxiliar não altera `late_flag`.
15. **Stop e alvos na mesma barra**: barra que toca T1 e o stop → stop primeiro (pior caso); barra que toca T1 e T2 → eventos em ordem correta.
16. **Barra em formação ignorada**: dossiê com `asof` no meio de uma barra M15 não usa essa barra no gatilho (teste com barra aberta com close além da borda externa da ZN).
17. **Gap**: abertura além da borda externa da ZN sem barra anterior fechada além → sem gatilho até o primeiro fechamento além; aviso `gap_through_zn`.
18. **Modo alternativo (desligado)**: com `entry_trigger=close_beyond_cr_edge` e `zn_side_mode=opposite_to_breakout`, a geometria e o gatilho antigos (fechamento além da borda do CR do lado oposto à ZN) funcionam como na v2 do brief; sem essa configuração explícita, **nunca** é usado; `entry_trigger_mode` no dossiê diz qual foi.
19. **Fatiamento** (quando ligado por config de teste): canal acima do limiar vira a metade correta e `slicing.applied=true`; abaixo do limiar não muda nada.
20. **Spread na ZN**: com `spread` alto vs. `cr_size`, `stop_suggestion.buffer` = `spread × mult`, aviso `spread_warn` acima de `spread_warn_pct`; `targets` ajustados por `take_offset`.
21. **`opening_channel` (opcional)**: 4 barras M15 a partir de `2026-12-10T20:00:00-03:00` com `server_utc_offset_min=120` e outro caso com 180 → mesmo conjunto de barras em UTC (23:00Z–23:45Z), `candles_used[].open_server_time` correto; `price_basis` `wick` vs `body`; barra faltando → `no_cr` + aviso; `cr_start` fora de alinhamento → 422.
22. **Replay**: `asof` no passado reproduz exatamente o mesmo bloco `fimathe` que o cálculo ao vivo daquele instante (teste de propriedade sobre séries sintéticas).
23. **Determinismo**: mesma entrada → mesmo JSON, byte a byte (ordenação estável das chaves e listas).

**Cálculo auxiliar**
24. ATR(14) M15/H1 bate com valores de referência de teste para `sma` e `rma`; `atr_method` aparece no dossiê.
25. Tendência H1/H4/D1 retorna `up|down|range` conforme as regras; swings marcam `confirmed_at`.
26. `news_risk.score_1_5` implementa exatamente a tabela de 6.2.5 (≥ 15 casos de borda: −15, 0, +30, +31, +120, +240 min; USD vs EUR; High vs Medium) e sempre devolve `reasons`.

**Calendário, notícias, macro**
27. Parser do FF converte `2026-12-10T08:30:00-05:00` para `2026-12-10T13:30:00Z`, e `time_brt` = `2026-12-10T10:30:00-03:00`. Teste cobrindo semana com horário de verão dos EUA e sem.
28. Feed vazio/erro/429 mantém o último snapshot com `stale=true`; a API continua respondendo.
29. Dedupe: o evento duplicado do fixture real (mesmo título/moeda/horário) aparece uma vez; RSS: item sem data é descartado; título repetido em 2 feeds conta 1.
30. `macro/snapshot` ignora `"."` do FRED, usa o último valor válido e expõe `obs_date`; COT traz o relatório mais recente com `report_date`.

**Dossiê, planos, replay e anti look-ahead**
31. `dossier?...&asof=T` reproduz o **mesmo JSON** (exceto `dossier_id`/`created_at`) que o calculado ao vivo em T. Nenhum dado com `first_seen_at > asof` ou barra com `close_time > asof` entra.
32. `missing` lista exatamente os caminhos com valor `"missing"`; `fimathe.param_status` lista apenas parâmetros efetivamente usados e cada status ∈ {confirmado, confirmado_pelo_usuario, decisao_de_projeto, lacuna, removido_confirmado_pelo_usuario}.
33. Planos: `POST /v1/fimathe/plans` valida e calcula ZN/expansões no modo do Vision; um novo plano do mesmo lado marca o anterior `superseded` (histórico preservado); dossiê com `plan_id` usa os valores salvos.
34. p95 < 500 ms em 100 requisições sequenciais com banco local e 30 dias de M15.

**Vereditos e calibração**
35. `POST /v1/verdicts` valida o schema (chave `closed_beyond_zn`), rejeita probabilidade fora de [0,1], aplica as checagens de coerência de 6.9 (422 `gate_inconsistent`; overrides exigem `notes` e ficam registrados) e é append-only (PATCH não altera `answers`/`gate`).
36. O gate **não** tem condição de R:R mínimo (teste: veredito com R:R 0,3 e demais condições ok → `gate.passed=true`).
37. Rotulador: com dados sintéticos de resultado conhecido, calcula `hit_t1_first`, `hit_t2_first`, `hit_stop_first`, `mfe_atr`, `mae_atr`, `r_multiple`, `green` (= T1 atingido antes do stop dentro do horizonte; variante `green_t2`) exatos; barra que toca stop e alvo = stop.
38. `GET /v1/calibration/weekly` reproduz exatamente as contagens de um conjunto sintético, marca `inconclusive` com `n < CALIB_MIN_SAMPLE`, inclui o grupo "pass" hipotético (entrada na borda externa da ZN, stop/alvos do dossiê), quebra por `target_label` e por `state`, e reporta **taxa de acerto** e **expectância em R** (`expectancy_r` = média de `r_multiple`, por faixa de probabilidade e no total).

**Segurança e operação**
39. Chaves só como hash; nenhuma chave nem credencial do MT5 aparece em logs (teste que busca o valor nos logs).
40. Rate limit devolve 429 com `Retry-After`; POST > 1 MB devolve 413.
41. `scripts/smoke.sh` chama todos os endpoints com a chave `read`/`verdicts` e valida os schemas; `scripts/backup.sh` gera backup restaurável.
42. `mt5_push.py`: recusa conta não demo sem `ALLOW_REAL_ACCOUNT=true`; nenhuma chamada de envio de ordem existe no código (teste estático).

## 11. Fase 0 (faça primeiro e reporte)

**Já confirmado pelo usuário (Vision) em 10/12/2026 — não perguntar de novo:** (1) entra **só quando um candle de M15 fecha além da borda externa da ZN** (ZN do lado do rompimento); (2) marca o **CR no M15**; (3) **sem R:R mínimo** no gate.

**Parte A — pontos que o Vision ainda precisa validar com prints (lista curta).** O agente de código prepara o `GET /v1/fimathe/channel` e pede **3 a 5 prints de M15** do GOLD na demo, com o CR e a ZN que ele marcaria, o stop e os alvos desenhados, e a hora do servidor visível:
1. **Stop:** o padrão é a borda externa do CR oposta ao rompimento (compra: `L`; venda: `H`), menos/mais buffer — ≈ 2 níveis a partir da borda externa da ZN. Confere com o dele?
2. **Buffer do stop:** quanto (US$)? Padrão = 1× spread.
3. **Alvos:** as expansões T1/T2 são medidas a partir da **borda externa da ZN** (padrão)? Ele usa T1, T2 ou os dois? "Deixar pro santo" (quanto)?
4. **Armado:** fechar fora do CR mas ainda dentro da ZN = "armado/aguardando" (padrão). Concorda?
5. **Invalidação após o gatilho:** fechar de volta dentro da ZN invalida (padrão)?
6. **X% da 1ª expansão** para "atrasado" (padrão 50%).
7. **Pavio ou corpo** nas bordas do CR; **quando o plano vence**; o que ele faz após take/stop (PCM, virada de mão, nada); **fatiamento** (a partir de quantos dólares; qual metade; 1 "ponto" do ouro na XM = US$ 0,01?).

**Parte B — técnica e ambiente**
1. No MT5 da XM (`XMGlobal-MT5 10`, demo Hedge): confirmar símbolo `GOLD`, `digits`, `point`, spread típico, e medir `server_utc_offset_min` agora; comparar uma vela M15/H1/H4 do gráfico com o que o script lê.
2. Conferir qual ATR o gráfico dele usa (comparar ATR(14) M15 do MT5 com `sma` e `rma` do motor) — só métrica auxiliar.
3. Teste da Twelve Data (plano B de preço): `GET https://api.twelvedata.com/time_series?symbol=XAU/USD&interval=15min&outputsize=5&apikey=$KEY` — reportar se funciona no plano grátis.
4. Capturar 1 semana de `ff_calendar_thisweek.json` a cada hora para estudar revisões/duplicatas.
5. **Validação visual do motor:** para cada print da Parte A, o motor calcula CR/ZN/borda externa da ZN/fatias/expansões/stop/alvos e o Vision confere se **as linhas batem com as que ele desenharia** (print do MT5 com as linhas do motor sobrepostas, ou tabela de preços). Divergências viram ajuste de parâmetro (nunca de regra "oficial").
6. Entregar um relatório curto com os resultados e as divergências com este brief **antes** de implementar a Fase 1.

## 12. Entrega em fatias (ordem sugerida)

1. Esqueleto + auth + health + DB + CI local (`make test`).
2. Ingestão de barras + script MT5 + `/bars`.
3. **`calc/fimathe/`** (geometria, ZN, slices, expansões, gatilho, estado, stop/alvos) com os testes de candles sintéticos (critérios 7–22) + `GET /v1/fimathe/channel` + planos (6.12). **Esta fatia vem antes do calendário e das notícias.**
4. ATR/tendência auxiliares (`calc/atr.py`, `calc/trend.py`).
5. Calendário + `event_risk` + `/calendar/next`.
6. Notícias RSS + `/news/gold`.
7. Dossiê completo + replay (`asof`).
8. Vereditos (POST/GET/PATCH) com checagens de coerência.
9. (v2) `opening_channel` completo + PCM (LACUNA), `cr/candidates`, macro/COT, sentimento AV, rotulador + calibração, webhook TradingView, fonte secundária de preço, Postgres.

**Referência opcional (não dependência):** o repositório `github.com/carllos43/fimathe-engine` (terceiro, não oficial; "motor educacional e de simulação") pode ser **lido** para comparar nomes de regras e casos de teste. **Licença: o repositório não traz arquivo LICENSE e a API do GitHub reporta `license: null`** — por padrão isso significa que **todos os direitos são reservados**; portanto **não copie código nem texto dele**; reimplemente a partir das regras públicas e cite a fonte em comentários. Seu próprio README também pede para citar Marcelo Ferreira e não copiar os PDFs. (Não é parecer jurídico.) O repositório declara que a construção do CR é subjetiva, que a ZN de alta é provisória e que "Fimathe 350" ainda está pendente — não use isso como regra.

Cada fatia: PR/commit pequeno, testes, README atualizado, e **uma rodada de revisão focada em**: fuso/DST (horário do CR vs. servidor da XM), look-ahead, off-by-one de barras (aberta vs. fechada), condições de corrida do scheduler, arredondamento (comparar com a borda usando o `point`/`digits` do símbolo, não `==` em float), **gatilho por fechamento vs. pavio**, e **spread dentro da ZN**.

## 13. Regras de ouro

- Fatos, nunca opinião. Dúvida = `"missing"` + `data_quality.warnings`.
- **Nunca chamar de "regra oficial da Fimathe" algo que seja decisão de projeto ou lacuna**; o JSON e o README devem mostrar o status.
- A Fimathe é subjetiva na marcação do CR: o motor calcula **a partir** do CR informado/configurado e **mostra os checks**, não decide por ele.
- UTC por dentro, BRT só para mostrar. Horário do servidor da XM vem **medido**, nunca assumido.
- Nada de barra aberta, nada de dado do futuro. Gatilho = **fechamento**, nunca pavio.
- Gate e limiares só mudam por escrito pelo dono; o motor guarda a versão usada em cada veredito.
- Segredos (chaves da API, login do MT5) só em variáveis de ambiente; nunca em código, URL, log ou resposta.
- Conta **demo** primeiro; nenhuma ordem é enviada por este sistema.

