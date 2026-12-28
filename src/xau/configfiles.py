"""Leitura (com cache por caminho + mtime) dos YAML versionados em `config/`."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml


@lru_cache(maxsize=32)
def _load(path: str, _mtime_ns: int) -> dict[str, Any]:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path}: YAML root must be a mapping")
    return data


def load_yaml(path: str | Path) -> dict[str, Any]:
    """Conteúdo do YAML como dict. Recarrega se o arquivo mudar (mtime)."""
    p = Path(path)
    return _load(str(p), p.stat().st_mtime_ns)
