"""Configuração via variáveis de ambiente (brief §3).

Observações:
- `MT5_LOGIN`, `MT5_PASSWORD`, `MT5_SERVER` e `ALLOW_REAL_ACCOUNT` existem só para `scripts/mt5_push.py` e
  **não** são lidas pela API (a API nunca vê credenciais da corretora).
- As variáveis `FIMATHE_*` só **sobrescrevem** `config/fimathe.yaml`: quando ausentes ficam `None` e o YAML
  vale
  (os padrões do brief estão no YAML). Use `fimathe_env_overrides()`.
- `None` aqui é estado interno de configuração; nunca vai para o JSON de saída.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

from xau.calc.types import MISSING


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- aplicação ---
    app_env: Literal["dev", "test", "prod"] = "prod"
    database_url: str = Field(default="sqlite:///./data/xau.db", repr=False)
    auto_migrate: bool | None = None
    trusted_proxy_hops: int = Field(default=0, ge=0, le=10)
    ui_access_password: SecretStr | None = None
    ui_session_secret: SecretStr | None = None
    ui_session_ttl_hours: int = Field(default=168, ge=1, le=720)
    ui_login_max_attempts: int = Field(default=5, ge=1, le=50)
    ui_login_window_s: int = Field(default=300, ge=30, le=3600)
    api_keys_bootstrap: SecretStr | None = None
    # Secrets individuais (ex.: Antigravity Apps / Cloud Run) — combinados no bootstrap idempotente
    xau_read_key: SecretStr | None = None
    xau_verdicts_key: SecretStr | None = None
    xau_ingest_key: SecretStr | None = None
    xau_admin_key: SecretStr | None = None
    rate_limit_per_min: int = Field(default=120, ge=1)
    log_level: str = "INFO"
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    port: int | None = None  # Cloud Run injeta PORT
    max_body_bytes: int = Field(default=1_048_576, ge=1024)
    # custo do PBKDF2-SHA256 das chaves (o valor usado fica gravado em cada hash)
    api_key_hash_iterations: int = Field(default=200_000, ge=1_000)

    # --- instrumento / preço ---
    symbol_canonical: str = "XAUUSD"
    broker_symbol: str = "GOLD"
    broker_server: str = MISSING
    account_type: str = MISSING
    price_source_primary: str = "mt5_push"
    broker_server_tz: str = "Europe/Athens"
    price_stale_minutes: int = Field(default=20, ge=1)
    quote_max_age_s: int = Field(default=120, ge=1)

    # --- métricas auxiliares ---
    atr_period: int = Field(default=14, ge=1)
    atr_method: Literal["sma", "rma"] = "sma"

    # --- Fimathe (sobrescrevem o YAML quando definidos) ---
    fimathe_config: str = "config/fimathe.yaml"
    fimathe_cr_tf: str | None = None
    fimathe_cr_candles: int | None = None
    fimathe_cr_price_basis: str | None = None
    fimathe_zn_side_mode: str | None = None
    fimathe_entry_trigger: str | None = None
    fimathe_stop_rule: str | None = None
    fimathe_targets_origin: str | None = None
    fimathe_stop_buffer_spread_mult: float | None = None
    fimathe_late_threshold_pct: float | None = None
    fimathe_invalidate_on_back_inside_zn: bool | None = None
    fimathe_slicing_threshold_usd: float | None = None

    spread_warn_pct: float = 15.0
    late_flag_atr: float = 1.0
    touch_tolerance_atr: float = 0.15

    # --- rotulador / calibração ---
    outcome_horizons_h: str = "4,24"
    calib_min_sample: int = 30

    # --- coletores ---
    ff_calendar_url: str = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
    ff_refresh_minutes: int = Field(default=240, ge=30)
    rss_feeds: str = (
        "https://www.fxstreet.com/rss/news,https://www.investing.com/rss/news_95.rss,"
        "https://www.federalreserve.gov/feeds/press_all.xml"
    )
    alphavantage_api_key: SecretStr | None = None
    fred_api_key: SecretStr | None = None
    fred_series: str = "DFII10,DGS10,DGS2,T10YIE,DTWEXBGS,VIXCLS"
    cftc_gold_code: str = "088691"
    twelvedata_api_key: SecretStr | None = None
    oanda_api_token: SecretStr | None = None
    oanda_account_id: str | None = None
    oanda_token: SecretStr | None = None
    oanda_env: str = "practice"
    tv_webhook_secret: SecretStr | None = None
    # intervalo do RSS (brief §7: 5–10 min) e parâmetros HTTP comuns dos coletores
    rss_refresh_minutes: int = Field(default=10, ge=5, le=10)
    collector_timeout_s: float = Field(default=12.0, ge=10.0, le=15.0)
    # User-Agent identificável e genérico (sem dados pessoais)
    collector_user_agent: str = "xau-engine/0.1 (self-hosted market-data collector)"
    # Sync sob demanda e scheduler: `None` = ligado fora de `APP_ENV=test`
    sync_price_cooldown_s: int = Field(default=120, ge=0)
    sync_calendar_cooldown_minutes: int = Field(default=360, ge=0)
    sync_news_cooldown_minutes: int = Field(default=5, ge=0)
    lazy_sync_enabled: bool | None = None
    scheduler_enabled: bool | None = None
    scheduler_lease_seconds: int = Field(default=900, ge=60)

    # --- arquivos de configuração versionados ---
    event_risk_config: str = "config/event_risk.yaml"
    keywords_config: str = "config/keywords.yaml"
    gate_config: str = "config/gate.yaml"
    symbols_config: str = "config/symbols.yaml"

    @field_validator(
        "port",
        "auto_migrate",
        "api_keys_bootstrap",
        "xau_read_key",
        "xau_verdicts_key",
        "xau_ingest_key",
        "xau_admin_key",
        "alphavantage_api_key",
        "fred_api_key",
        "twelvedata_api_key",
        "oanda_api_token",
        "oanda_account_id",
        "oanda_token",
        "tv_webhook_secret",
        "ui_access_password",
        "ui_session_secret",
        "fimathe_cr_tf",
        "fimathe_cr_candles",
        "fimathe_cr_price_basis",
        "fimathe_zn_side_mode",
        "fimathe_entry_trigger",
        "fimathe_stop_rule",
        "fimathe_targets_origin",
        "fimathe_stop_buffer_spread_mult",
        "fimathe_late_threshold_pct",
        "fimathe_invalidate_on_back_inside_zn",
        "fimathe_slicing_threshold_usd",
        "lazy_sync_enabled",
        "scheduler_enabled",
        mode="before",
    )
    @classmethod
    def _empty_is_unset(cls, v: Any) -> Any:
        if isinstance(v, str) and v.strip() == "":
            return None
        return v

    @field_validator("ui_access_password")
    @classmethod
    def _validate_ui_password(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and len(value.get_secret_value().strip()) < 8:
            raise ValueError("UI_ACCESS_PASSWORD exige pelo menos 8 caracteres")
        return value

    @property
    def is_strict(self) -> bool:
        """Em dev/test, `None` na saída JSON levanta erro (para o bug aparecer); em prod vira "missing"."""
        return self.app_env != "prod"

    @property
    def effective_port(self) -> int:
        """Usa `PORT` (Cloud Run) quando definido; senão `API_PORT`."""
        return self.port if self.port is not None else self.api_port

    @property
    def auto_migrate_on(self) -> bool:
        """Aplica `alembic upgrade head` no startup? Padrão: sim fora de `APP_ENV=test`."""
        if self.auto_migrate is not None:
            return self.auto_migrate
        return self.app_env != "test"

    @property
    def effective_oanda_token(self) -> str | None:
        """Prioriza `OANDA_API_TOKEN`; mantém compatibilidade com `OANDA_TOKEN`."""
        if self.oanda_api_token is not None:
            raw = self.oanda_api_token.get_secret_value().strip()
            if raw:
                return raw
        if self.oanda_token is not None:
            raw = self.oanda_token.get_secret_value().strip()
            if raw:
                return raw
        return None

    def bootstrap_specs(self) -> str | None:
        """Combina `API_KEYS_BOOTSTRAP` e secrets individuais `XAU_*_KEY` para bootstrap idempotente."""
        parts: list[str] = []
        if self.api_keys_bootstrap is not None:
            raw = self.api_keys_bootstrap.get_secret_value().strip()
            if raw:
                parts.extend(p.strip() for p in raw.split(",") if p.strip())
        for scope, field in (
            ("read", self.xau_read_key),
            ("verdicts", self.xau_verdicts_key),
            ("ingest", self.xau_ingest_key),
            ("admin", self.xau_admin_key),
        ):
            if field is not None:
                val = field.get_secret_value().strip()
                if val:
                    parts.append(f"{scope}:{val}")
        return ",".join(parts) if parts else None

    @property
    def lazy_sync_on(self) -> bool:
        return self.lazy_sync_enabled if self.lazy_sync_enabled is not None else self.app_env != "test"

    @property
    def scheduler_on(self) -> bool:
        """Scheduler ligado? Padrão: sim em dev/prod, não em `APP_ENV=test`."""
        if self.scheduler_enabled is not None:
            return self.scheduler_enabled
        return self.app_env != "test"

    @property
    def rss_feed_list(self) -> list[str]:
        return [u.strip() for u in self.rss_feeds.split(",") if u.strip()]

    @property
    def fred_series_list(self) -> list[str]:
        return [s.strip() for s in self.fred_series.split(",") if s.strip()]

    @property
    def outcome_horizons(self) -> list[int]:
        return [int(h) for h in self.outcome_horizons_h.split(",") if h.strip()]

    def fimathe_env_overrides(self) -> dict[str, Any]:
        """Somente os parâmetros Fimathe definidos no ambiente (chave sem o prefixo `fimathe_`)."""
        out: dict[str, Any] = {}
        for name in type(self).model_fields:
            if name.startswith("fimathe_") and name != "fimathe_config":
                value = getattr(self, name)
                if value is not None:
                    out[name.removeprefix("fimathe_")] = value
        return out

    def secret_values(self) -> list[str]:
        """Valores secretos conhecidos (para o filtro de redação dos logs). Nunca logar o retorno."""
        secrets: list[str] = []
        for name in type(self).model_fields:
            value = getattr(self, name)
            if isinstance(value, SecretStr):
                raw = value.get_secret_value()
                if name == "api_keys_bootstrap":
                    secrets.extend(p.split(":", 1)[1] for p in raw.split(",") if ":" in p)
                elif raw:
                    secrets.append(raw)
        values = [s.strip() for s in secrets if len(s.strip()) >= 4]
        if password := make_url(self.database_url).password:
            values.append(password)
        return values


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
