"""Replay cronológico de um plano, sem reaproveitar gatilho após invalidação.

Os eventos têm o horário do fechamento que tornou a informação disponível.
Stop, takes e reteste começam na barra seguinte ao fechamento do gatilho.
Os extremos e contadores desde o gatilho continuam observáveis após a invalidação.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from xau.calc.types import MISSING, Missing

from .channel import PriceBar
from .expansions import Stop, Take
from .result import JsonObject, JsonValue, utc_text
from .trigger import Trigger
from .zone import Grid


@dataclass(slots=True)
class History:
    state: str = "waiting"
    since: datetime | Missing = MISSING
    events: list[JsonValue] = field(default_factory=list)
    invalidation: str = "none"
    first_armed: datetime | Missing = MISSING
    closes_in_zn: int = 0
    trigger: Trigger | Missing = MISSING
    gap: bool = False
    targets_reached: int = 0
    previous_return: bool = False
    return_rule_used: bool = False
    stop: Stop | Missing = MISSING

    def event(self, kind: str, time: datetime) -> None:
        self.events.append({"type": kind, "time_utc": utc_text(time)})

    def change(self, state: str, time: datetime) -> None:
        if self.state != state or self.since == MISSING:
            self.state = state
            self.since = time

    def invalidate(self, reason: str, time: datetime) -> None:
        self.invalidation = reason
        self.event(reason, time)
        self.change("invalidated", time)

    def state_detail(self) -> JsonObject:
        return {
            "since_utc": utc_text(self.since),
            "events": self.events,
            "invalidated": self.state == "invalidated",
            "invalidation_reason": self.invalidation,
        }

    def armed(self) -> JsonObject:
        return {
            "occurred": self.first_armed != MISSING,
            "first_close_outside_cr_inside_zn_utc": utc_text(self.first_armed),
            "closes_in_zn": self.closes_in_zn,
        }


def _before_trigger(
    history: History,
    grid: Grid,
    row: PriceBar,
    time: datetime,
    favorable: Decimal,
) -> None:
    if grid.beyond_trigger(row.c):
        beyond = grid.direction * (row.c - grid.trigger_level)
        history.trigger = Trigger(row, beyond, favorable, beyond)
        edge = "zn" if grid.trigger_rule == "zn_outer_edge" else "cr"
        event = f"trigger_close_beyond_{edge}"
        history.event(event, time)
        history.change(f"{grid.side}_triggered", time)
        return
    if grid.beyond_trigger(favorable):
        wick = "wick_beyond_zn_outer_edge" if grid.trigger_rule == "zn_outer_edge" else "wick_beyond_cr_edge"
        history.event(wick, time)
    if grid.trigger_rule == "zn_outer_edge" and grid.inside_zn(row.c):
        armed = f"{grid.side}_armed"
        if history.state != armed:
            history.event("armed_entered_zn", time)
        history.change(armed, time)
        if history.first_armed == MISSING:
            history.first_armed = time
        history.closes_in_zn += 1
    else:
        history.change("waiting", time)


def _after_trigger(
    history: History,
    trigger: Trigger,
    grid: Grid,
    row: PriceBar,
    stop: Stop,
    takes: tuple[Take, ...],
    invalidate_on_return: bool,
) -> None:
    direction = grid.direction
    favorable, adverse = (row.h, row.l) if direction == 1 else (row.l, row.h)
    if direction * (favorable - trigger.extreme) > 0:
        trigger.extreme = favorable
    trigger.bars_since_trigger += 1
    trigger.closes_beyond_since += grid.beyond_trigger(row.c)
    if history.state == "invalidated":
        return

    time = row.bar.close_time_utc
    inside_cr = grid.channel.contains(row.c)
    inside_zn = grid.inside_zn(row.c)
    trigger.returned_inside_cr |= inside_cr
    trigger.returned_inside_zn |= inside_zn
    if stop.price != MISSING and direction * (adverse - stop.price) <= 0:
        history.invalidate("stop_level_hit", time)
        return

    for take in takes[history.targets_reached :]:
        if direction * (favorable - take.target) < 0:
            break
        history.event(f"tp{take.n}_reached", time)
        history.targets_reached += 1

    level = grid.trigger_level
    distance = max(row.l - level, level - row.h, Decimal(0))
    trigger.retest_distance = min(trigger.retest_distance, distance)
    if distance == 0 and not trigger.retested:
        event = "retest_of_zn_outer_edge" if grid.trigger_rule == "zn_outer_edge" else "retest_of_cr_edge"
        history.event(event, time)
        trigger.retested = True

    if grid.beyond_invalidation(row.c):
        reason = "closed_beyond_zn_outer_edge" if grid.protection_behind else "closed_beyond_opposite_cr_edge"
        history.invalidate(reason, time)
    elif inside_cr or inside_zn:
        history.return_rule_used = True
        if invalidate_on_return:
            history.invalidate("closed_back_inside_zn", time)
        elif not history.previous_return:
            event = (
                "closed_back_inside_cr" if grid.protection_behind and inside_cr else "closed_back_inside_zn"
            )
            history.event(event, time)
    history.previous_return = inside_cr or inside_zn


def evaluate(
    bars: Sequence[PriceBar],
    grid: Grid | Missing,
    stop: Stop,
    takes: tuple[Take, ...],
    *,
    start: datetime | Missing,
    valid_cr: bool,
    invalidate_on_return: bool,
    stop_on_trigger: Callable[[PriceBar, Grid], Stop],
) -> History:
    if not valid_cr:
        return History(state="no_cr")
    history = History(since=start)
    if grid == MISSING:
        return history
    active_stop = stop
    previous_beyond = False
    for row in bars:
        time = row.bar.close_time_utc
        if start != MISSING and time <= start:
            previous_beyond = grid.beyond_trigger(row.c)
            continue
        if history.state != "invalidated" and not previous_beyond and grid.beyond_trigger(row.o):
            history.gap = True
        if history.trigger == MISSING:
            if grid.protection_behind and grid.beyond_invalidation(row.c):
                history.invalidate("closed_beyond_zn_outer_edge", time)
                break
            favorable = row.h if grid.direction == 1 else row.l
            _before_trigger(history, grid, row, time, favorable)
            if history.trigger != MISSING:
                active_stop = stop_on_trigger(row, grid)
                history.stop = active_stop
        else:
            _after_trigger(history, history.trigger, grid, row, active_stop, takes, invalidate_on_return)
        previous_beyond = grid.beyond_trigger(row.c)
    return history
