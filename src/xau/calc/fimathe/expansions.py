"""Expansões, alvos, stop e relações de risco/retorno.

No modo alternativo, a origem padrão das projeções é a borda de entrada do CR.
Os campos ``*_from_zn_outer_edge`` continuam medindo da borda externa da ZN.
"""

from dataclasses import dataclass
from decimal import Decimal

from xau.calc.types import MISSING, Missing

from .channel import PriceScale
from .params import FimatheParams
from .result import JsonObject, JsonValue, rounded, whole_or_rounded
from .zone import Grid


@dataclass(frozen=True, slots=True)
class ReferenceEntry:
    price: float
    basis: str = "reference_entry_input"


@dataclass(frozen=True, slots=True)
class Stop:
    price: Decimal | Missing = MISSING
    rule: str = MISSING
    anchor: str = MISSING
    anchor_price: Decimal | Missing = MISSING
    buffer: Decimal | Missing = MISSING
    buffer_rule: str = MISSING

    def to_dict(self, grid: Grid | Missing, ref: Decimal | Missing, scale: PriceScale) -> JsonObject:
        distance = MISSING if grid == MISSING else _distance(self.price, grid.outer)
        return {
            "price": scale.output(self.price),
            "rule": self.rule,
            "anchor": self.anchor,
            "anchor_price": scale.output(self.anchor_price),
            "buffer": scale.output(self.buffer),
            "buffer_rule": self.buffer_rule,
            "distance_from_zn_outer_edge": scale.output(distance),
            "distance_from_ref": scale.output(_distance(self.price, ref)),
            "levels_from_zn_outer_edge": MISSING
            if distance == MISSING or grid == MISSING
            else rounded(distance / grid.channel.size),
        }


def _distance(first: Decimal | Missing, second: Decimal | Missing) -> Decimal | Missing:
    return MISSING if first == MISSING or second == MISSING else abs(first - second)


def suggest_stop(
    grid: Grid,
    params: FimatheParams,
    scale: PriceScale,
    spread: Decimal | Missing,
    user_stop: Decimal | Missing,
    *,
    frozen: bool = False,
) -> Stop:
    direction = grid.direction
    rule = params.stop_rule
    if rule == "manual":
        return Stop(user_stop, "manual", "user_stop", user_stop)
    if rule == "zn_mid":
        anchor, price = "zn_50", grid.zn.mid
    elif rule == "inside_cr_edge":
        anchor, price = ("cr_high" if grid.zn_side == "above_cr" else "cr_low"), grid.inner
    elif grid.trigger_rule == "cr_edge":
        anchor, price = "zn_outer_edge", grid.outer
    else:
        anchor, price = ("cr_low" if grid.side == "buy" else "cr_high"), grid.opposite_cr_edge

    if spread == MISSING:
        buffer, buffer_rule = params.buffer_fallback, "buffer_fallback (decisao_de_projeto)"
    else:
        buffer = spread * params.stop_buffer
        prefix = "trigger_bar_spread" if frozen else "spread"
        buffer_rule = f"{prefix} * {float(params.stop_buffer)} (confirmado_pelo_usuario)"
    price = scale.snap(price)
    buffer = scale.snap(buffer)
    stop_price = price - direction * buffer
    suffix = "minus_buffer" if direction == 1 else "plus_buffer"
    return Stop(stop_price, f"{rule}_{suffix}", anchor, price, buffer, buffer_rule)


def _rr(
    target: Decimal,
    stop: Decimal | Missing,
    entry: Decimal | Missing,
    direction: int,
) -> float | Missing:
    if entry == MISSING or stop == MISSING:
        return MISSING
    risk = direction * (entry - stop)
    return MISSING if risk <= 0 else rounded(direction * (target - entry) / risk)


@dataclass(frozen=True, slots=True)
class Take:
    n: int
    levels: Decimal
    start: Decimal
    end: Decimal
    target: Decimal

    def expansion_dict(self, grid: Grid, scale: PriceScale) -> JsonObject:
        return {
            "n": self.n,
            "direction": "up" if grid.direction == 1 else "down",
            "from": scale.output(self.start),
            "to": scale.output(self.end),
            "size": scale.output(abs(self.end - self.start)),
        }

    def target_dict(self, grid: Grid, stop: Stop, ref: Decimal | Missing, scale: PriceScale) -> JsonObject:
        return {
            "label": f"T{self.n}",
            "levels": whole_or_rounded(self.levels),
            "price": scale.output(self.target),
            "distance_from_zn_outer_edge": scale.output(grid.direction * (self.target - grid.outer)),
            "distance_from_ref": MISSING
            if ref == MISSING
            else scale.output(grid.direction * (self.target - ref)),
            "rr_from_zn_outer_edge": _rr(self.target, stop.price, grid.outer, grid.direction),
            "rr_from_ref": _rr(self.target, stop.price, ref, grid.direction),
        }


def build_takes(
    grid: Grid,
    params: FimatheParams,
    ref: Decimal | Missing,
    scale: PriceScale,
) -> tuple[Take, ...]:
    if params.targets_origin == "reference_entry":
        if ref == MISSING:
            return ()
        origin = ref
    elif params.targets_origin == "cr_edge":
        origin = grid.entry_edge
    else:
        origin = grid.trigger_level
    previous = origin
    takes = []
    offset = scale.snap(params.take_offset)
    for n, levels in enumerate(params.targets, 1):
        end = origin + grid.direction * scale.snap(levels * grid.channel.size)
        target = end - grid.direction * offset
        takes.append(Take(n, levels, previous, end, target))
        previous = end
    return tuple(takes)


def compare_user_plan(
    user_stop: Decimal | Missing,
    user_target: Decimal | Missing,
    stop: Stop,
    takes: tuple[Take, ...],
    scale: PriceScale,
) -> JsonObject:
    stop_comparison: JsonValue = MISSING
    if user_stop != MISSING:
        stop_comparison = {
            "price": scale.output(user_stop),
            "difference_from_suggestion": MISSING
            if stop.price == MISSING
            else scale.output(user_stop - stop.price),
        }
    target_comparison: JsonValue = MISSING
    if user_target != MISSING:
        target_comparison = {
            "price": scale.output(user_target),
            "difference_from_t1": scale.output(user_target - takes[0].target) if takes else MISSING,
            "difference_from_t2": scale.output(user_target - takes[1].target) if takes else MISSING,
        }
    return {"stop": stop_comparison, "target": target_comparison}
