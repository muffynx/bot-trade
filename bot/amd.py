"""AMD / Power of 3 (Accumulation - Manipulation - Distribution), written as fixed rules.

Per local trading day (TZ, default Asia/Bangkok), on M15 bars:

  A  Accumulation : the range = highest high / lowest low of bars opening in
                    [AMD_RANGE_START, AMD_RANGE_END)  (default 05:00-14:00 = Asia session)
                    Range width must be between AMD_MIN_RANGE_ATR and AMD_MAX_RANGE_ATR x ATR.
  M  Manipulation : during [AMD_RANGE_END, AMD_TRADE_END) price trades beyond one edge
                    (a "sweep"), but not further than AMD_MAX_SWEEP_ATR x ATR
                    (further = a real breakout, not a fake-out), and comes back inside
                    within AMD_MAX_SWEEP_BARS bars.
  D  Distribution : entry signal on the first bar that CLOSES back inside the range,
                    trading against the sweep. Optional (AMD_REQUIRE_FVG): a Fair Value Gap
                    in the reversal direction must have formed since the sweep extreme.

  Stop loss   : beyond the sweep extreme + AMD_SL_BUFFER_ATR x ATR
  Take profit : the opposite edge of the range (skip if reward < AMD_MIN_RR x risk)
  At most one signal per day.

Every decision uses only bars that have already closed (no look-ahead).
"""
from __future__ import annotations

from dataclasses import dataclass, fields
from datetime import time as dtime

import numpy as np
import pandas as pd

from .indicators import atr as atr_ind


@dataclass
class AmdParams:
    range_start: str = "05:00"
    range_end: str = "14:00"
    trade_end: str = "23:00"
    atr_period: int = 14
    min_range_atr: float = 2.0
    max_range_atr: float = 15.0
    max_sweep_atr: float = 1.5
    max_sweep_bars: int = 8
    sl_buffer_atr: float = 0.2
    min_rr: float = 1.0
    require_fvg: bool = False
    tz: str = "Asia/Bangkok"

    @classmethod
    def from_env(cls, env) -> "AmdParams":
        kw = {}
        for f in fields(cls):
            key = f"AMD_{f.name.upper()}" if f.name != "tz" else "TZ"
            if key in env and str(env[key]).strip() != "":
                v = str(env[key]).strip()
                if f.type in ("bool", bool):
                    kw[f.name] = v.lower() in ("1", "true", "yes")
                elif f.type in ("int", int):
                    kw[f.name] = int(v)
                elif f.type in ("float", float):
                    kw[f.name] = float(v)
                else:
                    kw[f.name] = v
        return cls(**kw)

    @property
    def warmup(self) -> int:
        return self.atr_period * 3


def _t(s: str) -> dtime:
    h, m = s.split(":")
    return dtime(int(h), int(m))


def amd_signals(df: pd.DataFrame, p: AmdParams) -> pd.DataFrame:
    """Return df + columns: atr, rh, rl (range of the day once complete), signal, sl_px, tp_px."""
    out = df.reset_index(drop=True).copy()
    out["atr"] = atr_ind(out, p.atr_period)
    n = len(out)
    sig = np.zeros(n, dtype=int)
    sl_px = np.full(n, np.nan)
    tp_px = np.full(n, np.nan)
    rh_col = np.full(n, np.nan)
    rl_col = np.full(n, np.nan)

    local = out["time"].dt.tz_convert(p.tz)
    day = local.dt.date.to_numpy()
    tod = local.dt.time.to_numpy()
    rs, re, te = _t(p.range_start), _t(p.range_end), _t(p.trade_end)
    o, h, l, c = (out[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    a = out["atr"].to_numpy(float)

    cur_day = None
    rh = rl = None
    r_atr = np.nan
    range_bars = 0
    traded = False
    sweep_hi = sweep_lo = None       # extreme of the current sweep
    sweep_hi_i = sweep_lo_i = None   # index of first bar of the sweep
    hi_ext_i = lo_ext_i = None       # index of the extreme bar
    dead_hi = dead_lo = False        # side invalidated (real breakout) for the day

    for i in range(n):
        if day[i] != cur_day:
            cur_day, rh, rl, range_bars, traded = day[i], -np.inf, np.inf, 0, False
            sweep_hi = sweep_lo = sweep_hi_i = sweep_lo_i = hi_ext_i = lo_ext_i = None
            dead_hi = dead_lo = False
            r_atr = np.nan
        t = tod[i]
        if rs <= t < re:                         # A: build the range
            rh, rl = max(rh, h[i]), min(rl, l[i])
            range_bars += 1
            r_atr = a[i]
            continue
        if not (re <= t < te) or range_bars < 8:
            continue
        rh_col[i], rl_col[i] = rh, rl            # for charts: the day's range during the trade window
        if traded or i < p.warmup or np.isnan(r_atr):
            continue
        width = rh - rl
        if not (p.min_range_atr * r_atr <= width <= p.max_range_atr * r_atr):
            continue

        # ---- M: track sweeps above / below ----
        if not dead_hi and h[i] > rh:
            if sweep_hi is None:
                sweep_hi, sweep_hi_i, hi_ext_i = h[i], i, i
            elif h[i] > sweep_hi:
                sweep_hi, hi_ext_i = h[i], i
            if sweep_hi - rh > p.max_sweep_atr * r_atr:
                dead_hi, sweep_hi = True, None    # ran too far: real breakout
        if not dead_lo and l[i] < rl:
            if sweep_lo is None:
                sweep_lo, sweep_lo_i, lo_ext_i = l[i], i, i
            elif l[i] < sweep_lo:
                sweep_lo, lo_ext_i = l[i], i
            if rl - sweep_lo > p.max_sweep_atr * r_atr:
                dead_lo, sweep_lo = True, None

        # ---- D: close back inside -> trade against the sweep ----
        for side, sweep, first_i, ext_i in ((-1, sweep_hi, sweep_hi_i, hi_ext_i),
                                            (+1, sweep_lo, sweep_lo_i, lo_ext_i)):
            if sweep is None:
                continue
            back_inside = c[i] < rh if side < 0 else c[i] > rl
            if not back_inside:
                continue
            if i - first_i > p.max_sweep_bars:
                if side < 0:
                    sweep_hi = None
                else:
                    sweep_lo = None
                continue
            if p.require_fvg and not _fvg_since(h, l, ext_i, i, side):
                continue
            entry = c[i]
            stop = sweep + (-side) * p.sl_buffer_atr * r_atr   # beyond the extreme
            target = rl if side < 0 else rh
            risk, reward = abs(entry - stop), (target - entry) * side
            if risk <= 0 or reward < p.min_rr * risk:
                continue
            sig[i], sl_px[i], tp_px[i] = side, stop, target
            traded = True
            break

    out["rh"], out["rl"] = rh_col, rl_col
    out["signal"], out["sl_px"], out["tp_px"] = sig, sl_px, tp_px
    return out


def _fvg_since(h, l, start: int, end: int, side: int) -> bool:
    """A 3-bar Fair Value Gap in `side` direction completed between start and end (inclusive)."""
    for j in range(max(start + 2, 2), end + 1):
        if side < 0 and l[j - 2] > h[j]:   # bearish FVG: gap between bar j-2 low and bar j high
            return True
        if side > 0 and h[j - 2] < l[j]:   # bullish FVG
            return True
    return False
