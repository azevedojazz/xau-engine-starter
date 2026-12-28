"""Calibração semanal de leitura em JSON e Markdown (brief §6.10)."""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.orm import Session

from xau.auth import Principal, require_scope
from xau.db import get_session
from xau.jsonutil import ApiError, json_response
from xau.services.calibration import weekly_markdown, weekly_report
from xau.timeutil import ensure_utc

router = APIRouter(prefix="/v1/calibration", tags=["calibration"])


def _report(
    request: Request,
    _: Annotated[Principal, Depends(require_scope("read"))],
    session: Annotated[Session, Depends(get_session)],
    week: Annotated[str | None, Query(pattern=r"^[0-9]{4}-W[0-9]{2}$")] = None,
    horizon_h: Annotated[int, Query(ge=1)] = 24,
) -> dict[str, Any]:
    now = ensure_utc(request.app.state.clock())
    if week is None:
        year, number, _day = (now - timedelta(weeks=1)).isocalendar()
    else:
        year, number = map(int, week.split("-W"))
    try:
        start = datetime.fromisocalendar(year, number, 1).replace(tzinfo=UTC)
        # Verifica o intervalo representável inclusive para a última decisão da semana.
        start + timedelta(weeks=1, hours=horizon_h)
    except (ValueError, OverflowError) as exc:
        raise ApiError(422, "validation_error", "invalid ISO week or horizon_h") from exc
    return weekly_report(session, request.app.state.settings, now, start, horizon_h)


type Report = Annotated[dict[str, Any], Depends(_report)]


@router.get("/weekly")
def get_weekly(request: Request, report: Report) -> Response:
    return json_response(request, report)


@router.get("/weekly.md", response_class=Response)
def get_weekly_markdown(report: Report) -> Response:
    return Response(weekly_markdown(report), media_type="text/markdown; charset=utf-8")
