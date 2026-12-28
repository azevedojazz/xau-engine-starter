# Dossiê, canal e planos

`GET /v1/dossier/xauusd` usa `asof` com offset explícito e segue o contrato do [brief](brief.md#62-get-v1dossierxauusd).
`GET /v1/fimathe/channel` devolve o mesmo bloco Fimathe com `asof_utc` no nível superior. A consulta do canal usa as séries de preço e de tendência.

## Decisões de projeto

- Para um CR manual sem plano, `cr_since` define o instante que antecede o primeiro fechamento elegível. O padrão subtrai `manual_cr_lookback_hours` (24 h) do último fechamento M15 até `asof`. Sem barra fechada, subtrai de `asof`. A janela de toque das bordas tem configuração própria. Informar os dois limites exige `cr_low < cr_high` na API.
- Com o lado resolvido e sem cotação recente, `reference_entry` usa o último fechamento M15 (`last_close_m15_fallback`). O aviso `quote_missing_or_stale` permanece. Sem barra M15, o preço fica desatualizado. Com barra, a idade do preço conta apenas o tempo de negociação entre o último fechamento M15 e `asof`, inclusive em consultas com o mercado fechado.
- Em estado disparado, `returned_inside_zn_after_trigger` indica que `last_close_vs_zn` difere de `beyond_zn_outer_edge`. A geometria alternativa usa outros nomes de posição e também recebe o aviso. Consulte `trigger.returned_inside_zn` e `trigger.returned_inside_cr` para verificar o histórico de retorno.
- Novos planos vencem no próximo fechamento semanal da sessão de metais adotada pelo motor, sexta-feira às 17h de Nova York, com horário de verão. `valid_until` aceita um instante com offset posterior à criação. `/plans/active` entrega o plano vigente mais recente entre os dois lados. O ID explícito também permite consultar um plano histórico.
- Um plano congela o CR, lado, parâmetros de geometria e velas de abertura com seus offsets medidos. No dossiê, preço, spread e indicadores auxiliares são calculados em `asof`. Quando a barra do gatilho traz `spread_points`, o buffer do stop congela nesse valor (`trigger_bar_spread`) para impedir que uma abertura posterior do spread desfaça invalidações históricas. O histórico de gatilhos começa na criação do plano manual ou na conclusão das velas de marcação do canal de abertura.
- `BROKER_SERVER` e `ACCOUNT_TYPE` são metadados opcionais da API. Os campos legados `start_server_time` e `open_server_time` preservam o offset do servidor na API e no snapshot de replay. Os instantes UTC terminam em `Z` e `*_brt` usa o fuso de São Paulo.
- O ATR do M15 usa uma janela de pelo menos 30 dias para a mediana, com aquecimento de um período no SMA e dez no RMA. Uma janela de CR mais longa estende a série. Para as tendências, são usadas até as últimas 300 barras nativas por timeframe, ou dez períodos de ATR quando excedem 300.
- O sufixo de `dossier_id` usa os primeiros seis caracteres do SHA-256 do JSON canônico antes de incluir o próprio ID. `payload_sha256` cobre o JSON completo. Repetir a mesma consulta com o mesmo `asof` e os mesmos dados reutiliza o registro persistido.

## Replay

O dossiê seleciona barras pelo horário de fechamento. Para cotações, exige que o horário e o recebimento sejam anteriores ou iguais a `asof`, com idade de até dois minutos. A tabela `source_status_observations` guarda os estados disponíveis para replay a partir da migração 0003.

O replay usa a versão disponível de cada barra fechada. A ingestão atual permite correções de OHLC e poda cotações após sete dias. Para revisar o que uma consulta devolveu originalmente após uma correção ou poda, use o `payload_json` do dossiê persistido.

Os provedores `app.state.calendar_provider(session, asof)` e `app.state.news_provider(session, asof, window_hours)` recebem o instante UTC. A janela solicitada para notícias é de seis horas. Cabe a cada provedor selecionar apenas os dados disponíveis em `asof` e ordenar suas listas de forma estável.

## Contexto observacional e diário

- Em `trend`, cada período informa `bars_available`, `last_bar_close_utc`, `ema50`, `ema200` e `ema50_gt_ema200` mesmo sem pivôs. A comparação requer 200 barras fechadas. A consulta busca pelo menos 300 quando disponíveis.
- Em `fimathe.consumed`, `trigger_close_consumed_pct` mede o fechamento do gatilho. O máximo inclui essa vela e continua determinando `late_flag`. O último fechamento pode recuar.
- Em `session`, `ny_daily_pause_in_minutes` zera no fechamento. `next_daily_pause_utc` aponta para as próximas 17h úteis de Nova York (`ny_1700_estimated`). O relógio da corretora permanece separado.
- Em `price`, `quote_time_utc` e `quote_age_s` descrevem a cotação viva. `trigger_bar_min_spread` usa somente pontos observados na vela. Em `execution`, o risco usa ask na compra ou bid na venda até o stop. Os múltiplos T1/T2 incluem apenas o spread. Alvos ultrapassados ficam `missing`.
- `management.alerts` agrega motivos simultâneos em ordem de severidade. O retorno à ZN é cautela e o clímax de volume é informativo. O campo legado `status` permanece disponível.
- A preparação usa `persist=true` no mesmo canal e exige revisão se o ID mudar. O ID inclui o instante e o conteúdo, portanto pode mudar mesmo sem nova vela. O plano manual salvo começa na criação. O campo Desde serve à consulta.
- A calibração inclui apenas decisões vigentes avaliáveis. O resultado manual de 0R conta como par. A média por oportunidade atribui 0R a pass e wait_retest, mantendo o cenário hipotético separado.

## Leitura exploratória do rompimento

`observation` usa os fatos do dossiê em `asof_utc`. O Diário lê o dossiê vinculado
ao veredito. ATR relativo e RVOL20 usam a última M15 fechada e as razões já
gravadas, incluindo a vela atual nas médias de 20. A referência é ATR entre
0,80 e 1,40 inclusive e RVOL ≥ 0,80. Acima de 1,80 há apenas alerta de volume.
Os regimes descritivos continuam independentes. ADX, D1/H4 e corpo/ATR dão
contexto. `body_source` identifica gatilho ou última vela. Em registros antigos
sem origem explícita, ela fica indisponível.

H1 compara as EMAs sem arredondamento nas barras fechadas da mesma fonte
(até o instante do dossiê, mínimo de 200 barras). Compra exige 20 > 50 > 200
e venda exige 20 < 50 < 200. Empate ou ordem mista não alinham. Sem histórico,
direção congelada ou lado conhecido, a concordância fica indisponível.
A evidência original é de M30. Esta exploração em M15 não altera o gate ou a gestão.

### Calibração semanal

`enter_filters.by_source` separa ATR, RVOL, ambos e H1 duplo por fonte. Apenas
entradas registradas com resultado mecânico avaliável após as exclusões,
correções e horizonte do relatório participam. Não representa execuções reais
nem o universo de sinais. Não inclui pass ou espera. Não se recompõem indicadores
com barras posteriores. Dados inválidos ou ausentes são desconhecidos e ficam
fora dos dois denominadores, inclusive se faltar apenas uma razão na combinação.

Cada filtro compara a média R da própria base elegível com a média R das
mantidas e com a soma R das mantidas dividida pelas elegíveis (excluídas
valem 0 R). Denominador vazio produz `missing`. A comparação é inconclusiva
com menos de `calib_min_sample` mantidas, mesmo quando há médias descritivas.

### Força por período

O M15 continua sendo o período de execução. O painel e o Diário mostram
`observation.strength` em M15, H1 e H4. Cada linha usa a última vela fechada
do próprio período na mesma fonte e exibe o horário de fechamento em BRT.
O ADX de Wilder (14) mede a força. A pressão é compradora se +DI > −DI,
vendedora se −DI > +DI e neutra no empate, usando as duas casas exibidas.
As leituras podem divergir entre períodos ou das médias móveis. Nenhuma
divergência muda o gate, as saídas ou a gestão.

Os cartões de RVOL, ATR relativo, ADX e corpo/ATR mantêm o M15 em destaque.
Cada cartão compara H1 e H4 abaixo da escala, com as velas fechadas da própria
série. Os dados vêm de `trend.h1` e `trend.h4`. O corpo M15 pode se referir
ao gatilho identificado no cartão. Em H1 e H4 vale sempre a última vela fechada.
As faixas experimentais continuam exclusivas do M15. Histórico insuficiente
para um indicador não oculta os demais.

O cálculo exige pelo menos 28 velas. Um fechamento com idade de um período
inteiro ou mais no instante do dossiê é marcado como desatualizado. Horário
futuro, ausente ou sem fuso não serve para comparação. O Diário não preenche
lacunas de dossiês antigos com dados de hoje.

A calibração compara `di_m15`, `di_h1`, `di_h4` e `di_h1_h4` com a base
elegível de cada filtro. A pressão deve coincidir com a entrada, sem limiar de
ADX. Empate não confirma. A combinação exige os dois períodos disponíveis e
alinhados. Amostra suficiente para exibir médias não prova ganho estatístico.
