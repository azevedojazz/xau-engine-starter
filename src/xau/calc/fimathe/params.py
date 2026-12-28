"""Parâmetros e proveniência do cálculo Fimathe."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from types import MappingProxyType
from typing import Literal

from xau.calc.types import MISSING, Missing, Timeframe

type GeometryMode = Literal["zn_on_breakout_side", "opposite_to_breakout", "zn_behind_cr"]
type EntryTrigger = Literal["close_beyond_zn_outer_edge", "close_beyond_cr_edge"]
type CRMode = Literal["manual", "opening_channel"]
type PriceBasis = Literal["manual", "wick", "body"]
type StopRule = Literal["beyond_cr_far_edge", "inside_cr_edge", "zn_mid", "manual"]
type TargetsOrigin = Literal["zn_outer_edge", "cr_edge", "reference_entry"]
type PreferredTarget = Literal["T1", "T2"] | Missing
type Status = Literal[
    "confirmado",
    "confirmado_pelo_usuario",
    "decisao_de_projeto",
    "lacuna",
    "removido_confirmado_pelo_usuario",
]


@dataclass(frozen=True, slots=True)
class Parameter:
    value: object
    source: str
    status: Status


@dataclass(frozen=True, slots=True)
class FimatheParams:
    rules_version: str
    zn_side_mode: GeometryMode
    entry_trigger: EntryTrigger
    cr_tf: Timeframe
    cr_mode: CRMode
    manual_price_basis: PriceBasis
    opening_price_basis: Literal["wick", "body"]
    cr_candles: int
    cr_start: datetime | Missing
    zn_size: Decimal
    stop_rule: StopRule
    stop_buffer: Decimal
    buffer_fallback: Decimal
    targets_origin: TargetsOrigin
    targets: tuple[Decimal, Decimal]
    preferred_target: PreferredTarget
    take_offset: Decimal
    slices: tuple[Decimal, ...]
    slice_50_filter: Literal["informational", "off"]
    slicing_threshold_usd: Decimal | Missing
    late_threshold_pct: Decimal
    late_flag_atr: Decimal
    cr_size_soft_bounds: tuple[Decimal, Decimal]
    invalidate_on_back_inside_zn: bool
    spread_warn_pct: Decimal
    touch_tolerance_atr: Decimal
    touch_lookback_days: int
    point: Decimal
    digits: int
    parameters: Mapping[str, Parameter]


_STATUSES: tuple[Status, ...] = (
    "confirmado",
    "confirmado_pelo_usuario",
    "decisao_de_projeto",
    "lacuna",
    "removido_confirmado_pelo_usuario",
)

# A ordem segue o exemplo para os parâmetros comuns e é estável para os demais.
STATUS_ORDER = (
    "cr_tf",
    "entry_trigger",
    "entry_trigger_alt",
    "zn_side_mode",
    "cr_price_basis",
    "stop_rule",
    "stop_buffer",
    "targets_origin",
    "late_threshold_pct",
    "slices",
    "preferred_target",
    "cr_mode",
    "cr_candles",
    "cr_start",
    "zn_size",
    "buffer_fallback",
    "targets",
    "take_offset",
    "slice_50_filter",
    "slicing_mode",
    "slicing_threshold_usd",
    "late_flag_atr",
    "cr_size_soft_bounds",
    "invalidate_on_back_inside_zn",
    "spread_warn_pct",
    "touch_tolerance_atr",
    "touch_lookback_days",
    "point",
    "digits",
)

_ENV_OVERRIDES = {
    "FIMATHE_CR_TF": "cr_tf",
    "FIMATHE_CR_CANDLES": "cr_candles",
    "FIMATHE_CR_PRICE_BASIS": "cr_price_basis",
    "FIMATHE_ZN_SIDE_MODE": "zn_side_mode",
    "FIMATHE_ENTRY_TRIGGER": "entry_trigger",
    "FIMATHE_STOP_RULE": "stop_rule",
    "FIMATHE_TARGETS_ORIGIN": "targets_origin",
    "FIMATHE_STOP_BUFFER_SPREAD_MULT": "stop_buffer",
    "FIMATHE_LATE_THRESHOLD_PCT": "late_threshold_pct",
    "FIMATHE_INVALIDATE_ON_BACK_INSIDE_ZN": "invalidate_on_back_inside_zn",
    "FIMATHE_SLICING_THRESHOLD_USD": "slicing_threshold_usd",
    "SPREAD_WARN_PCT": "spread_warn_pct",
    "LATE_FLAG_ATR": "late_flag_atr",
    "TOUCH_TOLERANCE_ATR": "touch_tolerance_atr",
}


def _number(value: object, minimum: Decimal = Decimal(0)) -> Decimal:
    try:
        number = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError(f"invalid numeric parameter: {value!r}") from exc
    if not number.is_finite() or number < minimum:
        raise ValueError(f"expected a finite number >= {minimum}: {value!r}")
    return number


def _integer(value: object, minimum: int) -> int:
    number = _number(value, Decimal(minimum))
    if number % 1 != 0:
        raise ValueError(f"expected an integer: {value!r}")
    return int(number)


def _choice[T: str](value: object, *choices: T) -> T:
    if value not in choices:
        raise ValueError(f"expected one of {choices}: {value!r}")
    return value


def _boolean(value: object) -> bool:
    return _choice(str(value).lower(), "true", "false") == "true"


def _sequence(value: object) -> tuple[Decimal, ...]:
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"expected a sequence: {value!r}")
    return tuple(_number(item) for item in value)


def _pair(value: object) -> tuple[Decimal, Decimal]:
    numbers = _sequence(value)
    if len(numbers) != 2 or numbers[0] >= numbers[1]:
        raise ValueError(f"expected an increasing pair: {value!r}")
    return numbers[0], numbers[1]


def _build_params(
    rules_version: str,
    parameters: Mapping[str, Parameter],
    *,
    alt_enabled: bool,
) -> FimatheParams:
    def value(name: str) -> object:
        return parameters[name].value

    mode: GeometryMode = _choice(
        value("zn_side_mode"), "zn_on_breakout_side", "opposite_to_breakout", "zn_behind_cr"
    )
    configured_trigger = value("entry_trigger_alt") if alt_enabled else value("entry_trigger")
    trigger: EntryTrigger = _choice(configured_trigger, "close_beyond_zn_outer_edge", "close_beyond_cr_edge")
    if (mode != "zn_on_breakout_side") != (trigger == "close_beyond_cr_edge"):
        raise ValueError("zn_side_mode and entry_trigger must select the same geometry")

    basis = value("cr_price_basis")
    if not isinstance(basis, Mapping):
        raise ValueError("cr_price_basis must define a basis for each CR mode")

    start = value("cr_start")
    cr_start: datetime | Missing = MISSING if start == MISSING else datetime.fromisoformat(str(start))
    threshold = value("slicing_threshold_usd")
    slicing_mode = _choice(value("slicing_mode"), "off", "breakout_half")
    if slicing_mode == "breakout_half" and threshold == MISSING:
        raise ValueError("breakout_half requires slicing_threshold_usd")

    digits = _integer(value("digits"), 0)
    quantum = Decimal(1).scaleb(-digits)
    point = _number(value("point"), quantum)
    if point % quantum != 0:
        raise ValueError("point must be representable with digits")
    zn_size = _number(value("zn_size"))
    targets = _pair(value("targets"))
    preferred_target: PreferredTarget = _choice(value("preferred_target"), "T1", "T2", MISSING)
    slices = _sequence(value("slices"))
    if zn_size == 0 or targets[0] == 0 or any(pct > 100 for pct in slices):
        raise ValueError("invalid ZN or target multiplier, or slice percentage")
    return FimatheParams(
        rules_version=rules_version,
        zn_side_mode=mode,
        entry_trigger=trigger,
        cr_tf=Timeframe(str(value("cr_tf"))),
        cr_mode=_choice(value("cr_mode"), "manual", "opening_channel"),
        manual_price_basis=_choice(basis["manual"], "manual", "wick", "body"),
        opening_price_basis=_choice(basis["opening_channel"], "wick", "body"),
        cr_candles=_integer(value("cr_candles"), 1),
        cr_start=cr_start,
        zn_size=zn_size,
        stop_rule=_choice(value("stop_rule"), "beyond_cr_far_edge", "inside_cr_edge", "zn_mid", "manual"),
        stop_buffer=_number(value("stop_buffer")),
        buffer_fallback=_number(value("buffer_fallback")),
        targets_origin=_choice(value("targets_origin"), "zn_outer_edge", "cr_edge", "reference_entry"),
        targets=targets,
        preferred_target=preferred_target,
        take_offset=_number(value("take_offset")),
        slices=slices,
        slice_50_filter=_choice(value("slice_50_filter"), "informational", "off"),
        slicing_threshold_usd=MISSING if threshold == MISSING else _number(threshold),
        late_threshold_pct=_number(value("late_threshold_pct")),
        late_flag_atr=_number(value("late_flag_atr")),
        cr_size_soft_bounds=_pair(value("cr_size_soft_bounds")),
        invalidate_on_back_inside_zn=_boolean(value("invalidate_on_back_inside_zn")),
        spread_warn_pct=_number(value("spread_warn_pct")),
        touch_tolerance_atr=_number(value("touch_tolerance_atr")),
        touch_lookback_days=_integer(value("touch_lookback_days"), 1),
        point=point,
        digits=digits,
        parameters=MappingProxyType(dict(parameters)),
    )


def load_fimathe_params(path: str | Path | Mapping[str, object]) -> FimatheParams:
    """Carrega os registros de parâmetros do YAML ou de um mapeamento já lido."""
    if isinstance(path, (str, Path)):
        import yaml

        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    else:
        raw = path
    if not isinstance(raw, Mapping):
        raise ValueError("Fimathe config must be a mapping")
    fields = (*STATUS_ORDER, "min_rr", "reversal_after_stop", "pcm")
    parameters = {}
    for name in fields:
        record = raw[name]
        if not isinstance(record, Mapping):
            raise ValueError(f"expected a parameter record: {name}")
        parameters[name] = Parameter(
            record["value"],
            str(record["source"]),
            _choice(record["status"], *_STATUSES),
        )
    return _build_params(
        str(raw["rules_version"]),
        parameters,
        alt_enabled=_boolean(raw["entry_trigger_alt"].get("enabled", False)),
    )


def apply_overrides(params: FimatheParams, mapping: Mapping[str, str]) -> FimatheParams:
    """Aplica os valores fornecidos pelo chamador, sem acessar o ambiente."""
    parameters = dict(params.parameters)
    # Preserva o gatilho efetivo mesmo quando o YAML o habilitou via entry_trigger_alt.
    trigger = parameters["entry_trigger"]
    parameters["entry_trigger"] = Parameter(params.entry_trigger, trigger.source, trigger.status)
    for env_name, key in _ENV_OVERRIDES.items():
        if env_name not in mapping:
            continue
        old = parameters[key]
        value: object = mapping[env_name].strip()
        if key == "cr_price_basis":
            value = {"manual": params.manual_price_basis, "opening_channel": value}
        elif key == "slicing_threshold_usd" and value == "":
            value = MISSING
            mode = parameters["slicing_mode"]
            parameters["slicing_mode"] = Parameter("off", mode.source, mode.status)
        parameters[key] = Parameter(value, old.source, old.status)
    return _build_params(params.rules_version, parameters, alt_enabled=False)
