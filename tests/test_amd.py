"""AMD strategy: hand-built sessions with a known answer, plus a no-look-ahead check."""
import numpy as np
import pandas as pd
import pytest

from bot.amd import AmdParams, amd_signals
from bot.backtest import backtest
from bot.strategy import latest_signal, sl_tp


def base_bars(days=3):
    """M15 bars oscillating inside 3999.5-4010.5, starting 05:00 Bangkok (22:00 UTC)."""
    n = days * 96
    t = pd.date_range("2026-12-01 22:00", periods=n, freq="15min", tz="UTC")
    c = 4005 + 4 * np.sin(np.arange(n) * 2 * np.pi / 16)
    o = np.r_[c[0], c[:-1]]
    df = pd.DataFrame({"time": t, "open": o, "close": c,
                       "high": np.maximum(o, c) + 1.5, "low": np.minimum(o, c) - 1.5})
    df["high"] = df["high"].clip(upper=4010.5)
    df["low"] = df["low"].clip(lower=3999.5)
    return df


def idx_at(df, local_ts):
    ts = pd.Timestamp(local_ts, tz="Asia/Bangkok").tz_convert("UTC")
    return int(df.index[df["time"] == ts][0])


def put(df, i, o, h, l, c):
    df.loc[i, ["open", "high", "low", "close"]] = [o, h, l, c]


def sweep_high_session():
    df = base_bars()
    k = idx_at(df, "2026-12-04 15:00")
    put(df, k, 4008.0, 4011.5, 4007.5, 4011.0)      # M: pokes above the range high, closes outside
    put(df, k + 1, 4011.0, 4011.2, 4007.5, 4008.0)  # back inside -> D (short)
    return df, k


def test_sweep_then_close_inside_gives_short():
    df, k = sweep_high_session()
    out = amd_signals(df, AmdParams())
    sig = np.flatnonzero(out["signal"].to_numpy())
    assert list(sig) == [k + 1]
    row = out.iloc[k + 1]
    assert row["signal"] == -1
    assert row["rh"] == pytest.approx(4010.5) and row["rl"] == pytest.approx(3999.5)
    assert row["sl_px"] > 4011.5          # stop beyond the sweep extreme
    assert row["tp_px"] == pytest.approx(3999.5)   # target: opposite edge


def test_real_breakout_is_not_traded():
    df = base_bars()
    k = idx_at(df, "2026-12-04 15:00")
    put(df, k, 4008.0, 4020.0, 4007.5, 4019.0)      # runs far beyond the range
    put(df, k + 1, 4019.0, 4019.5, 4007.5, 4008.0)  # and comes back
    assert (amd_signals(df, AmdParams())["signal"] == 0).all()


def test_no_trade_during_range_or_after_trade_end():
    df = base_bars()
    k = idx_at(df, "2026-12-04 10:00")              # inside the range window
    put(df, k, 4008.0, 4011.5, 4007.5, 4011.0)
    put(df, k + 1, 4011.0, 4011.2, 4007.5, 4008.0)
    k = idx_at(df, "2026-12-04 23:30")              # after trade end
    put(df, k, 4008.0, 4011.5, 4007.5, 4011.0)
    put(df, k + 1, 4011.0, 4011.2, 4007.5, 4008.0)
    assert (amd_signals(df, AmdParams())["signal"] == 0).all()


def test_require_fvg_blocks_signal_without_gap():
    df, k = sweep_high_session()
    out = amd_signals(df, AmdParams(require_fvg=True))
    assert out["signal"].iloc[k + 1] == 0


def test_rr_filter():
    df, k = sweep_high_session()
    assert (amd_signals(df, AmdParams(min_rr=5.0))["signal"] == 0).all()


def test_no_look_ahead():
    """Signals computed on a prefix must equal the full-history signals on that prefix."""
    df, k = sweep_high_session()
    full = amd_signals(df, AmdParams())["signal"].to_numpy()
    for end in range(k - 3, min(len(df), k + 10)):
        part = amd_signals(df.iloc[:end].copy(), AmdParams())["signal"].to_numpy()
        assert (part == full[:end]).all(), end


def test_live_signal_and_levels():
    df, k = sweep_high_session()
    s = latest_signal(df.iloc[: k + 2].copy(), AmdParams())
    assert s is not None and s.side == -1 and s.sl_price > 4011.5 and s.tp_price == pytest.approx(3999.5)
    assert sl_tp(4008.0, -1, s.atr, AmdParams(), s) == (s.sl_price, s.tp_price)
    assert sl_tp(3999.0, -1, s.atr, AmdParams(), s) is None   # price already past the target


def test_backtest_uses_price_levels():
    df, k = sweep_high_session()
    trades, curve, skipped = backtest(df, AmdParams(), nav=10_000, risk_pct=0.5, spread=0.3,
                                      units_precision=1, min_units=0.1)
    assert len(trades) == 1
    t = trades[0]
    assert t.side == -1 and t.sl > 4011.5 and t.tp == pytest.approx(3999.5)
    assert abs(t.entry - t.sl) * t.units <= 50 + 1e-9
