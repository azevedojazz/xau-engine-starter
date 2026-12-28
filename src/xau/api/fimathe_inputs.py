"""Validação de entrada compartilhada entre dossiê, canal e criação de plano."""

from datetime import datetime
from typing import Annotated, Literal, Self

from fastapi import Depends, Request
from pydantic import AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field, model_validator
from sqlalchemy.orm import Session

from xau.api.params import _reject_bool, checked_time
from xau.calc.fimathe import CRInput, SideRequest
from xau.calc.fimathe.params import CRMode, GeometryMode, PriceBasis
from xau.calc.types import MISSING, Timeframe
from xau.db import get_session
from xau.jsonutil import ApiError
from xau.services.channel import ChannelRequest, ChannelRules, with_geometry
from xau.timeutil import bounded_utc, ensure_utc


def _parse_iso(value: object) -> datetime:
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if isinstance(value, datetime):
        return bounded_utc(value)
    raise ValueError("expected an ISO-8601 date and time with offset")


type IsoDatetime = Annotated[AwareDatetime, BeforeValidator(_parse_iso)]
type Price = Annotated[float, Field(allow_inf_nan=False, gt=0, le=1e12), BeforeValidator(_reject_bool)]
type DbSession = Annotated[Session, Depends(get_session)]


class MarkingInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cr_mode: CRMode | None = None
    cr_tf: Timeframe | None = None
    cr_price_basis: PriceBasis | None = None
    cr_high: Price | None = None
    cr_low: Price | None = None
    cr_start: IsoDatetime | None = None
    cr_candles: Annotated[int, Field(ge=1, le=5000), BeforeValidator(_reject_bool)] | None = None
    geometry_mode: GeometryMode | None = None
    side: SideRequest = "auto"

    @model_validator(mode="after")
    def validate_bounds(self) -> Self:
        if self.cr_low is not None and self.cr_high is not None and self.cr_high <= self.cr_low:
            raise ValueError("cr_high must be greater than cr_low")
        return self

    def cr_input(self, note: str | None, plan_id: str | None = None) -> CRInput:
        return CRInput(
            cr_mode=self.cr_mode or MISSING,
            cr_tf=self.cr_tf or MISSING,
            cr_price_basis=self.cr_price_basis or MISSING,
            cr_high=self.cr_high or MISSING,
            cr_low=self.cr_low or MISSING,
            cr_start=ensure_utc(self.cr_start) if self.cr_start is not None else MISSING,
            cr_candles=self.cr_candles or MISSING,
            note=note if note is not None else MISSING,
            plan_id=plan_id or MISSING,
        )


class ChannelQuery(MarkingInput):
    tf: Literal["M15"] = "M15"
    cr_note: str | None = None
    cr_since: IsoDatetime | None = None
    plan_id: Annotated[str, Field(min_length=1, max_length=32)] | None = None
    stop: Price | None = None
    target: Price | None = None
    asof: IsoDatetime | None = None

    def channel_request(self, rules: ChannelRules) -> ChannelRequest:
        return ChannelRequest(
            self.cr_input(self.cr_note, self.plan_id),
            with_geometry(rules.params, self.geometry_mode),
            self.side,
            start=ensure_utc(self.cr_since) if self.cr_since is not None else MISSING,
            stop=self.stop or MISSING,
            target=self.target or MISSING,
        )


def request_time(request: Request, asof: datetime | None = None) -> tuple[datetime, datetime]:
    now = ensure_utc(request.app.state.clock())
    instant = checked_time(asof) if asof is not None else now
    if instant > now:
        raise ApiError(422, "asof_in_future", "asof must be at or before the current time")
    return now, instant
