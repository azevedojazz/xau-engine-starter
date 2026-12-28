#!/usr/bin/env python3
"""Gera a tabela Markdown dos parâmetros Fimathe a partir de config/fimathe.yaml.

Uso: uv run python scripts/gen_param_table.py
Cole a saída no README (seção de regras Fimathe).
"""

from __future__ import annotations

import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
CFG = ROOT / "config" / "fimathe.yaml"


def _fmt(value: object) -> str:
    if value is None:
        return "missing"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return ", ".join(_fmt(v) for v in value)
    if isinstance(value, dict):
        return ", ".join(f"{k}: {_fmt(v)}" for k, v in value.items())
    text = str(value).replace("|", "\\|").replace("\n", " ")
    return text


def main() -> int:
    data = yaml.safe_load(CFG.read_text(encoding="utf-8"))
    print("| Parâmetro | Padrão | Status | Fonte |")
    print("|---|---|---|---|")
    for key, entry in data.items():
        if key == "rules_version" or not isinstance(entry, dict) or "value" not in entry:
            continue
        default = _fmt(entry.get("value"))
        if "enabled" in entry:
            default = f"{default} (enabled={_fmt(entry['enabled'])})"
        status = _fmt(entry.get("status", "missing"))
        source = _fmt(entry.get("source", "missing"))
        print(f"| `{key}` | {default} | {status} | {source} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
