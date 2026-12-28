"""Geometria da ZN e enum da última posição.

No modo alternativo, ``inside_zn`` cobre a ZN com a borda externa inclusiva.
``beyond_zn_far_edge`` fica depois dela, no lado protetor. O rompimento do CR
no lado da operação usa ``above_cr_high_zn_below`` (compra) ou
``below_cr_low_zn_above`` (venda). As bordas compartilhadas ficam no CR.
"""

from dataclasses import dataclass
from decimal import Decimal

from xau.calc.types import MISSING, Missing

from .channel import Channel, PriceScale, Side
from .params import FimatheParams
from .result import JsonObject


@dataclass(frozen=True, slots=True)
class Grid:
    channel: Channel
    zn: Channel
    box: Channel
    side: Side
    direction: int
    zn_side: str
    inner: Decimal
    outer: Decimal
    entry_edge: Decimal
    opposite_cr_edge: Decimal
    trigger_level: Decimal
    trigger_rule: str
    protection_behind: bool

    def beyond_trigger(self, price: Decimal) -> bool:
        return self.direction * (price - self.trigger_level) > 0

    def inside_zn(self, price: Decimal) -> bool:
        return self.zn.contains(price) and price != self.inner

    def beyond_invalidation(self, price: Decimal) -> bool:
        boundary = self.outer if self.protection_behind else self.opposite_cr_edge
        return self.direction * (price - boundary) < 0


def build_grid(channel: Channel, side: Side, params: FimatheParams, scale: PriceScale) -> Grid:
    vision = params.zn_side_mode == "zn_on_breakout_side"
    direction = 1 if side == "buy" else -1
    zn_above = (side == "buy") == vision
    inner = channel.high if zn_above else channel.low
    size = max(scale.point, scale.snap(channel.size * params.zn_size))
    outer = inner + size if zn_above else inner - size
    zn = Channel(min(inner, outer), max(inner, outer))
    box = Channel(min(channel.low, zn.low), max(channel.high, zn.high))
    edge, opposite = (channel.high, channel.low) if side == "buy" else (channel.low, channel.high)
    return Grid(
        channel,
        zn,
        box,
        side,
        direction,
        "above_cr" if zn_above else "below_cr",
        inner,
        outer,
        edge,
        opposite,
        outer if vision else edge,
        "zn_outer_edge" if vision else "cr_edge",
        params.zn_side_mode == "zn_behind_cr",
    )


def zone_dict(grid: Grid | Missing, scale: PriceScale) -> JsonObject:
    if grid == MISSING:
        return dict.fromkeys(
            ("zn_side", "zn_low", "zn_high", "zn_size", "zn_50", "zn_outer_edge", "zn_inner_edge"),
            MISSING,
        )
    return {
        "zn_side": grid.zn_side,
        "zn_low": scale.output(grid.zn.low),
        "zn_high": scale.output(grid.zn.high),
        "zn_size": scale.output(grid.zn.size),
        "zn_50": scale.output(grid.zn.mid),
        "zn_outer_edge": scale.output(grid.outer),
        "zn_inner_edge": scale.output(grid.inner),
    }


def box_dict(grid: Grid | Missing, scale: PriceScale) -> JsonObject:
    if grid == MISSING:
        return dict.fromkeys(("low", "high", "size", "box_50"), MISSING)
    box = grid.box
    return {
        "low": scale.output(box.low),
        "high": scale.output(box.high),
        "size": scale.output(box.size),
        "box_50": scale.output(box.mid),
    }


def last_close_vs_zn(
    channel: Channel | Missing,
    grid: Grid | Missing,
    close: Decimal | Missing,
    scale: PriceScale,
) -> str:
    if channel == MISSING or close == MISSING:
        return MISSING
    if channel.contains(close):
        # O contrato agrupa igualdade aos 50% na faixa inferior; o lado auto fica indefinido.
        return "inside_cr_above_50" if close > scale.display_price(channel.mid) else "inside_cr_below_50"
    if grid == MISSING:
        return "above_cr_high" if close > channel.high else "below_cr_low"
    if grid.trigger_rule == "zn_outer_edge":
        if grid.beyond_trigger(close):
            return "beyond_zn_outer_edge"
        return "beyond_cr_inside_zn" if grid.inside_zn(close) else "beyond_cr_opposite_side"
    if grid.beyond_trigger(close):
        return "above_cr_high_zn_below" if grid.side == "buy" else "below_cr_low_zn_above"
    return "inside_zn" if grid.inside_zn(close) else "beyond_zn_far_edge"
