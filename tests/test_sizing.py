"""stake_to_qty: округление вниз до qtyStep, min qty / notional (иначе Bybit 10001)."""

from impulse_platform.risk.sizing import floor_to_step, stake_to_qty

XRP = dict(qty_step=0.1, min_qty=0.1, min_notional=5.0)


def test_floor_to_step_no_float_artifacts():
    assert floor_to_step(15.672344, 0.1) == 15.6
    assert floor_to_step(0.3, 0.1) == 0.3  # 0.3/0.1 в float = 2.9999…, Decimal даёт 3
    assert floor_to_step(1.0, 0.001) == 1.0


def test_bug_case_5usdt_3x_xrp_is_now_step_aligned():
    # Раньше: 15.672344 → Bybit 10001. Теперь 15.6 (кратно 0.1).
    assert stake_to_qty(5.0, 0.9571, 3, **XRP) == 15.6


def test_7usdt_3x_xrp():
    # 21 / 0.9571 = 21.9411… → 21.9
    assert stake_to_qty(7.0, 0.9571, 3, **XRP) == 21.9


def test_rounds_down_never_up():
    # 21 / 0.96 = 21.875 → 21.8 (не 21.9)
    assert stake_to_qty(7.0, 0.96, 3, **XRP) == 21.8


def test_below_min_qty_or_notional_returns_zero():
    assert stake_to_qty(1.0, 64226.5, 1, qty_step=0.001, min_qty=0.001, min_notional=5.0) == 0.0
    assert stake_to_qty(1.0, 0.9571, 1, **XRP) == 0.0  # notional ≈ 0.9 < 5


def test_legacy_behaviour_without_step():
    assert stake_to_qty(5.0, 0.9571, 3) == round(15 / 0.9571, 6)
    assert stake_to_qty(0, 1.0) == 0.0
