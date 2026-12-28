"""Lookup de aliases XAUUSD / GOLD / XAU/USD / XAU_USD / C:XAUUSD."""

from __future__ import annotations

from pathlib import Path

import yaml

from xau.calc.symbols import broker_aliases, resolve_symbol
from xau.calc.types import MISSING

ROOT = Path(__file__).resolve().parents[2]
MAPPING = yaml.safe_load((ROOT / "config" / "symbols.yaml").read_text(encoding="utf-8"))


def test_resolve_known_aliases() -> None:
    for alias in ("XAUUSD", "GOLD", "XAU/USD", "XAU_USD", "C:XAUUSD", "gold"):
        assert resolve_symbol(alias, MAPPING) == "XAUUSD"


def test_resolve_unknown() -> None:
    assert resolve_symbol("EURUSD", MAPPING) == MISSING


def test_broker_aliases_list() -> None:
    aliases = broker_aliases(MAPPING)
    assert "GOLD" in aliases
    assert "XAU/USD" in aliases
    assert "XAU_USD" in aliases
    assert "C:XAUUSD" in aliases
