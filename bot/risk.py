"""Position sizing and daily loss guard.

A "unit" = account currency gained per 1.0 price move. For XAU/USD on a USD account
that is one troy ounce. (OANDA trades in these units directly; the MT5 adapter converts
lots <-> units using the broker's tick value.)
"""
from __future__ import annotations

import math


def position_units(nav: float, risk_pct: float, sl_distance: float,
                   units_precision: int, min_units: float, step: float | None = None) -> float:
    """Units so that hitting the stop loses about risk_pct % of NAV.

    Rounds DOWN (never risks more than intended). Returns 0 if the result is
    below the broker's minimum trade size.
    """
    if nav <= 0 or sl_distance <= 0 or risk_pct <= 0:
        return 0.0
    raw = nav * (risk_pct / 100.0) / sl_distance
    if step:  # MT5: round down to whole lot steps
        units = math.floor(raw / step + 1e-9) * step
    else:
        factor = 10 ** units_precision
        units = math.floor(raw * factor) / factor
    return units if units >= min_units else 0.0


def daily_drawdown_pct(start_nav: float, peak_balance: float, nav: float) -> float:
    """Drop (%) of current NAV from the day's high-water mark.

    The reference is the higher of the NAV at the start of the day and the highest
    REALIZED balance seen today. So profit banked earlier in the day is protected:
    once a winning trade has closed, giving it back counts as a daily loss
    (fixes the "up +$90, hit SL twice, still not negative for the day" problem).
    Unrealized swings of an open trade do not move the reference.
    """
    ref = max(start_nav, peak_balance)
    if ref <= 0:
        return 0.0
    return max(0.0, (ref - nav) / ref * 100.0)


def daily_limit_hit(start_nav: float, peak_balance: float, nav: float, daily_loss_pct: float) -> bool:
    return daily_drawdown_pct(start_nav, peak_balance, nav) >= daily_loss_pct
