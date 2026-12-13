"""EMA-cross trend-following with ADX and long-term trend filter.

Rules (evaluated on CLOSED candles only):
  LONG  when EMA_fast crosses above EMA_slow, close > EMA_trend, ADX >= ADX_MIN
  SHORT when EMA_fast crosses below EMA_slow, close < EMA_trend, ADX >= ADX_MIN
  Stop loss  = SL_ATR * ATR from entry
  Take profit= TP_ATR * ATR from entry
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .indicators import adx, atr, ema


@dataclass
class Params:
    ema_fast: int = 20
    ema_slow: int = 50
    ema_trend: int = 200
    adx_period: int = 14
    adx_min: float = 20.0
    atr_period: int = 14
    sl_atr: float = 2.0
    tp_atr: float = 3.0

    @classmethod
    def from_config(cls, c) -> "Params":
        return cls(c.ema_fast, c.ema_slow, c.ema_trend, c.adx_period, c.adx_min,
                   c.atr_period, c.sl_atr, c.tp_atr)

    @property
    def warmup(self) -> int:
        return max(self.ema_trend, self.ema_slow, self.adx_period * 3, self.atr_period) + 5


@dataclass
class Signal:
    side: int          # +1 long, -1 short
    atr: float
    close: float
    time: pd.Timestamp
    sl_price: float | None = None   # set by strategies with price-level stops (AMD)
    tp_price: float | None = None


def add_indicators(df: pd.DataFrame, p: Params) -> pd.DataFrame:
    out = df.copy()
    out["ema_fast"] = ema(out["close"], p.ema_fast)
    out["ema_slow"] = ema(out["close"], p.ema_slow)
    out["ema_trend"] = ema(out["close"], p.ema_trend)
    out["atr"] = atr(out, p.atr_period)
    out["adx"] = adx(out, p.adx_period)
    diff = out["ema_fast"] - out["ema_slow"]
    prev = diff.shift(1)
    cross_up = (prev <= 0) & (diff > 0)
    cross_dn = (prev >= 0) & (diff < 0)
    strong = out["adx"] >= p.adx_min
    out["signal"] = 0
    out.loc[cross_up & strong & (out["close"] > out["ema_trend"]), "signal"] = 1
    out.loc[cross_dn & strong & (out["close"] < out["ema_trend"]), "signal"] = -1
    out.loc[out.index[: p.warmup], "signal"] = 0
    return out


def compute_signals(df: pd.DataFrame, p) -> pd.DataFrame:
    """Dispatch on the parameter type: Params -> EMA/ADX, AmdParams -> AMD."""
    from .amd import AmdParams, amd_signals
    if isinstance(p, AmdParams):
        return amd_signals(df, p)
    return add_indicators(df, p)


def strategy_name(p) -> str:
    from .amd import AmdParams
    return "amd" if isinstance(p, AmdParams) else "ema"


def latest_signal(closed: pd.DataFrame, p) -> Signal | None:
    """Signal on the most recent CLOSED candle, or None."""
    if len(closed) < p.warmup + 2:
        return None
    ind = compute_signals(closed, p)
    last = ind.iloc[-1]
    if int(last["signal"]) == 0:
        return None
    sl = last.get("sl_px", np.nan)
    tp = last.get("tp_px", np.nan)
    return Signal(int(last["signal"]), float(last["atr"]), float(last["close"]), last["time"],
                  None if pd.isna(sl) else float(sl), None if pd.isna(tp) else float(tp))


def sl_tp(entry: float, side: int, atr_value: float, p, sig: Signal | None = None):
    """Stop/target for an entry. Price-level stops from the signal win; else ATR multiples.
    Returns None when the levels are no longer valid for this entry price."""
    if sig is not None and sig.sl_price is not None and sig.tp_price is not None:
        sl, tp = sig.sl_price, sig.tp_price
        ok = (sl < entry < tp) if side > 0 else (tp < entry < sl)
        return (sl, tp) if ok else None
    sl = entry - side * p.sl_atr * atr_value
    tp = entry + side * p.tp_atr * atr_value
    return sl, tp
