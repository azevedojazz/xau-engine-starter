"""Linhas informativas e fatiamento opcional (metade a validar com o Vision)."""

from decimal import Decimal

from xau.calc.types import MISSING, Missing

from .channel import Channel, PriceScale, Side
from .result import JsonObject, JsonValue, whole_or_rounded


def slice_channel(
    channel: Channel | Missing,
    side: Side | Missing,
    threshold: Decimal | Missing,
    scale: PriceScale,
) -> tuple[Channel | Missing, JsonObject]:
    if threshold == MISSING:
        return channel, {"applied": False, "rule": "off", "reason": "slicing threshold is disabled"}
    if channel == MISSING:
        reason = "cr unavailable"
    elif channel.size <= threshold:
        reason = "cr_size below fatiar threshold"
    elif side == MISSING:
        reason = "side unresolved"
    else:
        split = scale.snap(channel.mid)
        if channel.low < split < channel.high:
            selected = Channel(split, channel.high) if side == "buy" else Channel(channel.low, split)
            return selected, {"applied": True, "rule": "breakout_half", "reason": f"{side} breakout half"}
        reason = "cr_size cannot be split on the price grid"
    return channel, {"applied": False, "rule": "off", "reason": reason}


def levels(channel: Channel | Missing, pcts: tuple[Decimal, ...], scale: PriceScale) -> list[JsonValue]:
    if channel == MISSING:
        return []
    return [
        {"pct": whole_or_rounded(pct), "price": scale.output(channel.low + channel.size * pct / 100)}
        for pct in pcts
    ]


def last_close_vs_50(
    channel: Channel | Missing,
    side: Side | Missing,
    close: Decimal | Missing,
    scale: PriceScale,
    *,
    enabled: bool,
) -> JsonObject:
    if channel == MISSING:
        return dict.fromkeys(("price", "side", "distance", "confirms_side"), MISSING)
    price = scale.output(channel.mid)
    if close == MISSING or not enabled:
        return {"price": price, "side": MISSING, "distance": MISSING, "confirms_side": MISSING}
    delta = close - scale.display_price(channel.mid)
    position = "above" if delta > 0 else "below" if delta < 0 else "at"
    return {
        "price": price,
        "side": position,
        "distance": scale.output(delta),
        "confirms_side": MISSING if side == MISSING else delta > 0 if side == "buy" else delta < 0,
    }
