from decimal import Decimal
from pathlib import Path

from xau.calc.fimathe import compute_fimathe, load_fimathe_params
from xau.calc.fimathe.channel import PriceScale, build_channel
from xau.calc.types import MISSING, utc


def test_price_scale_bounds_and_rounded_zero():
    scale = PriceScale(Decimal("0.01"), 2)
    assert scale.read(1e12) == Decimal("1e12")
    for invalid in (1e308, -1e308, float("inf"), float("nan")):
        assert scale.read(invalid) == MISSING
    for low in (0.001, -1):
        assert build_channel(scale.read(low), scale.read(10)) == MISSING


def test_reference_entry_rounds_to_zero():
    result = compute_fimathe(
        bars_m15=[], params=load_fimathe_params(Path("config/fimathe.yaml")),
        asof_utc=utc(2026, 12, 10, 16), reference_entry=0.001,
    )
    assert result.to_dict()["reference_entry"] == {"price": MISSING, "basis": MISSING}
