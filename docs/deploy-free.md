# Deploy gratuito 24/7 (Render + Supabase/Neon + OANDA Practice)

Guia enxuto para hospedar o **XAU Engine** em URL fixa HTTPS **sem cartão de crédito** (R$ 0,00), usando o mesmo [`Dockerfile`](../Dockerfile), PostgreSQL padrão e `POST /v1/internal/sync`.

| Camada | Serviço gratuito | Papel |
|---|---|---|
| API + `/ui` (Docker) | **Render** (Free Web Service) | Executa o container (750 h/mês, 512 MB RAM) em `https://<app>.onrender.com` |
| PostgreSQL permanente | **Supabase Free** *(recomendado)* ou **Neon Free** | Persiste barras, planos, dossiês, vereditos e calibração |
| Cron | **cron-job.org** *(recomendado)* ou GitHub Actions | Chama `POST /v1/internal/sync` e mantém a API quente no pregão |
| Preço fallback | **OANDA v20 Practice** | Mantém M15/H1/H4/D1 atualizados quando o notebook está desligado |
| Preço prioritário | `scripts/mt5_push.py` (Windows) | Envia `GOLD` da XM (`xm_mt5`) quando o notebook está ligado |

> **Atenção:** **não** use o PostgreSQL gratuito da Render — ele expira e é apagado após 30 dias.

---

## 1. Criar o PostgreSQL gratuito (permanente)

### Opção A — Supabase Free *(recomendada)*

- 500 MB, sem limite mensal de horas de compute (pausa apenas se ficar **7 dias** sem nenhuma requisição).
- **Segurança antes do deploy** — em **Project Settings → Data API**, desative a Data API do Supabase. Se precisar mantê-la ligada, habilite RLS sem políticas de acesso em todas as tabelas do motor no esquema `public`, inclusive nas criadas por futuras migrações. O XAU Engine usa exclusivamente a conexão PostgreSQL via `DATABASE_URL`.
- Ao criar o projeto, clique em **Connect** e copie a string do **Session Pooler (porta `5432`)**.
  - **Por que `Session Pooler` (`5432`)?** Suporta IPv4 (necessário na Render Free) e mantém suporte ao `pg_advisory_lock` das migrações Alembic.
  - **Evite** a conexão direta (`db.<ref>.supabase.co`, apenas IPv6 no plano grátis) e **evite** o **Transaction Pooler (porta `6543`)**, que não suporta locks de sessão.

### Opção B — Neon Free *(alternativa)*

- 1 GB, conexão direta IPv4 com `?sslmode=require`, suspende após 5 min ocioso e acorda em milissegundos.
- Limite de **100 CU-horas/mês** (~400 h ativas em 0,25 CU). Se escolher Neon, rode o cron a cada **20–30 min** ou apenas nas sessões de Londres e Nova York para não estourar a cota mensal.

O motor normaliza `postgres://` e `postgresql://` automaticamente para `postgresql+psycopg://`.

---

## 2. Gerar chaves da API e credenciais OANDA Practice

Gere três chaves locais (nunca commitar no Git):

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Separe uma para cada escopo:

- `XAU_VERDICTS_KEY` — usada pelo Trader e pelo painel `/ui` (inclui `read`);
- `XAU_INGEST_KEY` — usada por `scripts/mt5_push.py` e pelo cron `/v1/internal/sync`;
- `XAU_ADMIN_KEY` — chave administrativa.

Na **OANDA v20 Practice** (conta demo gratuita), separe `OANDA_API_TOKEN` e `OANDA_ACCOUNT_ID` (mantenha `OANDA_ENV=practice`).

---

## 3. Subir na Render (1 clique via Blueprint)

1. No painel da Render, vá em **New → Blueprint**.
2. Conecte o seu repositório (criado a partir do template `xau-engine-starter`) na branch `main`.
3. A Render lê [`render.yaml`](../render.yaml) automaticamente (`runtime: docker`, `plan: free`, `healthCheckPath: /ui`) e pede os 8 secrets (`sync: false`):
   - `DATABASE_URL` (string do Supabase Session Pooler `:5432` ou Neon `?sslmode=require`);
   - `UI_ACCESS_PASSWORD` (senha exclusiva do painel, mínimo de 8 caracteres);
   - `UI_SESSION_SECRET` (opcional/recomendado — segredo aleatório independente para assinar a sessão do painel);
   - `XAU_VERDICTS_KEY`;
   - `XAU_INGEST_KEY`;
   - `XAU_ADMIN_KEY`;
   - `OANDA_API_TOKEN`;
   - `OANDA_ACCOUNT_ID`.
4. Clique em **Apply**. No startup, a API aplica `alembic upgrade head` com `pg_advisory_lock` (`AUTO_MIGRATE=true`) e registra as chaves com hash.

Para ativar em um serviço existente, abra **Render → Web Service → Environment → Add Environment Variable**, defina `UI_ACCESS_PASSWORD` com uma senha longa, aleatória e exclusiva e salve com redeploy. Enquanto estiver ausente ou vazia, a interface permanece pública. Com a senha ativa, `/ui` responde 200 com a tela de login e a API continua exigindo `X-API-Key`.

Por padrão, a assinatura deriva da senha e sobrevive a reinícios. Opcionalmente, configure `UI_SESSION_SECRET` com um segredo aleatório independente. A troca da senha ou do segredo invalida as sessões anteriores. A sessão dura 7 dias com “Manter conectado” ou até 12 horas sem essa opção. O limite de 5 falhas por IP em 5 minutos é local a cada processo e reinicia com ele.

> **Se preferir criar manualmente:** escolha **New → Web Service**, Language **Docker**, Instance Type **Free**, configure **Health Check Path = `/ui`** (pois `/` retorna `404` e `/v1/health` exige `X-API-Key`) e adicione as mesmas variáveis listadas em [`render.yaml`](../render.yaml), incluindo `TRUSTED_PROXY_HOPS=1` para o limite de falhas de login ler o IP real atrás do proxy. Não defina `PORT` manualmente — a Render injeta essa variável e o container já escuta em `${PORT:-8000}`.

---

## 4. Configurar cron para `POST /v1/internal/sync`

### Opção A — cron-job.org *(recomendada, grátis e sem cartão)*

- **URL:** `https://<app>.onrender.com/v1/internal/sync`
- **Método:** `POST`
- **Header:** `X-API-Key: <XAU_INGEST_KEY>`
- **Frequência sugerida:** a cada **12 minutos**, de segunda a sexta (~520 h/mês, abaixo das 750 h grátis da Render; mantém o container quente no pregão e deixa dormir no fim de semana).
  - Se usar **Neon Free**, prefira intervalo de **20–30 min** ou janela Londres/NY (07:00–21:00 UTC) para ficar dentro de 100 CU-h/mês.

### Opção B — GitHub Actions *(opcional)*

O workflow [`.github/workflows/sync.yml`](../.github/workflows/sync.yml) já está pronto, com o `schedule` comentado por padrão:

1. Em **Settings → Secrets and variables → Actions**, crie `XAU_API_URL` (`https://<app>.onrender.com`) e `XAU_INGEST_KEY`.
2. Teste manualmente em **Actions → XAU Engine Sync → Run workflow**.
3. Só então descomente o bloco `schedule:` no arquivo.

*(Em repositórios privados, prefira o `cron-job.org` para não gastar minutos grátis do GitHub Actions.)*

---

## 5. Atualizar `scripts/mt5_push.py` e o Trader

No arquivo local `.env.mt5` (fora do repositório), aponte para a URL fixa da Render:

```dotenv
XAU_API_URL=https://<app>.onrender.com
XAU_INGEST_KEY=<mesma XAU_INGEST_KEY da Render>
MT5_SOURCE=xm_mt5
ALLOW_REAL_ACCOUNT=false
```

Envie apenas a URL fixa `https://<app>.onrender.com` ao Trader (configure a `XAU_VERDICTS_KEY` pelo cofre do agente, nunca em arquivo versionado ou chat).

---

## 6. Validação pós-deploy

Com as chaves exportadas no ambiente local (nunca imprimir os valores):

**PowerShell:**
```powershell
$env:XAU_READ_KEY = "<chave>"
$env:XAU_VERDICTS_KEY = "<chave>"
uv run python scripts/smoke.py --base-url https://<app>.onrender.com
```

**Bash:**
```bash
XAU_READ_KEY=... XAU_VERDICTS_KEY=... uv run python scripts/smoke.py --base-url https://<app>.onrender.com
```

Depois abra `https://<app>.onrender.com/ui`, entre com a senha se ativada e cole a `XAU_VERDICTS_KEY` no campo de acesso. Na primeira carga, se ainda não houver barras `xm_mt5` frescas, o painel exibirá o aviso de fallback em nuvem (`oanda_practice`).
