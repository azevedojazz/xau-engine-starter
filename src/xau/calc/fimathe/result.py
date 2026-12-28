"""Contrato JSON do bloco Fimathe e metadados para o dossiê."""

from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal

from xau.calc.types import MISSING, Missing

type JsonValue = str | float | int | bool | list[JsonValue] | dict[str, JsonValue]
type JsonObject = dict[str, JsonValue]


def utc_text(value: datetime | Missing) -> str:
    if value == MISSING:
        return MISSING
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def aware_utc(value: datetime) -> datetime:
    if value.utcoffset() is None:
        raise ValueError("expected a timezone-aware datetime")
    return value.astimezone(UTC)


def missing_paths(value: JsonValue, path: str = "") -> list[str]:
    if isinstance(value, dict):
        return [
            p for key, item in value.items() for p in missing_paths(item, f"{path}.{key}" if path else key)
        ]
    if isinstance(value, list):
        return [p for index, item in enumerate(value) for p in missing_paths(item, f"{path}[{index}]")]
    return [path] if value == MISSING else []


@dataclass(frozen=True, slots=True)
class FimatheResult:
    """Entrega os avisos e caminhos relativos, como `targets[0].rr_from_ref`."""

    _block: JsonObject
    warnings: list[str]
    missing_paths: list[str]

    def to_dict(self) -> JsonObject:
        return deepcopy(self._block)


def whole_or_rounded(value: Decimal) -> int | float:
    """Inteiro quando o valor é inteiro (ex.: `levels: 1`, `pct: 25`), senão arredondado a 2 casas."""
    if value == value.to_integral_value():
        return int(value)
    return float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def rounded(value: Decimal | Missing, digits: int = 2) -> float | Missing:
    if value == MISSING:
        return MISSING
    return float(value.quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP))
