from pathlib import Path

from xau.settings import Settings


def test_defaults_and_overrides(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    for k in ("APP_ENV", "DATABASE_URL", "FIMATHE_LATE_THRESHOLD_PCT", "FIMATHE_SLICING_THRESHOLD_USD"):
        monkeypatch.delenv(k, raising=False)
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert s.app_env == "prod" and not s.is_strict
    assert s.database_url == "sqlite:///./data/xau.db"
    assert s.rate_limit_per_min == 120 and s.api_host == "127.0.0.1"
    assert s.broker_server_tz == "Europe/Athens" and s.atr_method == "sma"
    assert s.fimathe_env_overrides() == {}
    assert len(s.rss_feed_list) == 3 and "DFII10" in s.fred_series_list
    assert s.outcome_horizons == [4, 24]

    monkeypatch.setenv("FIMATHE_LATE_THRESHOLD_PCT", "40")
    monkeypatch.setenv("FIMATHE_SLICING_THRESHOLD_USD", "")
    monkeypatch.setenv("FRED_API_KEY", "fred-secret-123")
    monkeypatch.setenv("API_KEYS_BOOTSTRAP", "read:abcdefghijklmnopq,ingest:zyxwvutsrqponmlk")
    s2 = Settings(_env_file=None)  # type: ignore[call-arg]
    assert s2.fimathe_env_overrides() == {"late_threshold_pct": 40.0}
    assert s2.fimathe_slicing_threshold_usd is None
    assert set(s2.secret_values()) == {"fred-secret-123", "abcdefghijklmnopq", "zyxwvutsrqponmlk"}
    assert "fred-secret-123" not in repr(s2)


def test_database_password_hidden_and_redacted(settings: Settings) -> None:
    settings.database_url = "postgresql://user:secret%40db@example.org/xau"
    assert "database_url" not in repr(settings) and "secret%40db" not in repr(settings)
    assert "secret@db" in settings.secret_values()
