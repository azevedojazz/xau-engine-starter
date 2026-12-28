"""Lookup puro de símbolos a partir do dict de ``config/symbols.yaml``."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from xau.calc.types import MISSING, Missing


def resolve_symbol(raw: str, mapping: Mapping[str, Any]) -> str | Missing:
    """Resolve ``raw`` para o canônico. Desconhecido → ``\"missing\"``.

    Aceita o dict YAML completo (com ``aliases``) ou um mapa plano alias→canônico.
    """
    key = raw.strip()
    aliases: Mapping[str, Any]
    if "aliases" in mapping and isinstance(mapping["aliases"], Mapping):
        aliases = mapping["aliases"]
    else:
        aliases = mapping

    # Exact then case-folded match.
    if key in aliases:
        return str(aliases[key])
    lowered = {str(k).lower(): str(v) for k, v in aliases.items()}
    found = lowered.get(key.lower())
    if found is None:
        return MISSING
    return found


def broker_aliases(mapping: Mapping[str, Any], canonical: str | None = None) -> list[str]:
    """Lista aliases que apontam para o canônico (ex.: GOLD, XAU/USD, …)."""
    if "aliases" in mapping and isinstance(mapping["aliases"], Mapping):
        aliases = mapping["aliases"]
        canon = canonical or str(mapping.get("canonical", "XAUUSD"))
    else:
        aliases = mapping
        canon = canonical or "XAUUSD"
    return sorted({str(k) for k, v in aliases.items() if str(v) == canon})
