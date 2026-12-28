"""Cálculo determinístico do canal Fimathe."""

from .channel import CRInput, Side, SideRequest, TrendState
from .engine import compute_fimathe
from .expansions import ReferenceEntry
from .opening_channel import StartNotAligned
from .params import FimatheParams, apply_overrides, load_fimathe_params
from .result import FimatheResult

__all__ = [
    "CRInput",
    "FimatheParams",
    "FimatheResult",
    "ReferenceEntry",
    "Side",
    "SideRequest",
    "StartNotAligned",
    "TrendState",
    "apply_overrides",
    "compute_fimathe",
    "load_fimathe_params",
]
