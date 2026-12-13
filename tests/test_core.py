import numpy as np
import pandas as pd
import pytest

from bot.backtest import backtest
from bot.config import load_config
from bot.indicators import atr
from bot.risk import daily_limit_hit, position_units
from bot.strategy import Params, add_indicators, latest_signal, sl_tp


def synthetic(n=3000, seed=1):
    """Random walk with alternating trend regimes (no real market data)."""
    rng = np.random.default_rng(seed)
    drift = np.repeat(rng.choice([-0.6, 0.6], size=n // 300 + 1), 300)[:n]
    close = 2000 + np.cumsum(drift + rng.normal(0, 4, n))
    open_ = np.r_[close[0], close[:-1]]
    high = np.maximum(open_, close) + rng.uniform(0.5, 4, n)
    low = np.minimum(open_, close) - rng.uniform(0.5, 4, n)
    t = pd.date_range("2020-01-01", periods=n, freq="h", tz="UTC")
    return pd.DataFrame({"time": t, "open": open_, "high": high, "low": low, "close": close})


def test_position_units_rounds_down_and_respects_min():
    # 10k NAV, 1% risk = 100 USD, SL 30 USD away -> 3.33 oz -> 3
    assert position_units(10_000, 1.0, 30.0, 0, 1) == 3
    # too small for min 1 unit
    assert position_units(1_000, 0.5, 30.0, 0, 1) == 0
    assert position_units(10_000, 1.0, 0, 0, 1) == 0


def test_risk_never_exceeds_target():
    for nav in (2_000, 7_777, 50_000):
        for dist in (5.0, 17.3, 42.0):
            u = position_units(nav, 0.5, dist, 0, 1)
            assert u * dist <= nav * 0.005 + 1e-9


def test_daily_limit_from_start():
    assert daily_limit_hit(10_000, 10_000, 9_800, 2.0)
    assert not daily_limit_hit(10_000, 10_000, 9_850, 2.0)


def test_daily_limit_protects_banked_profit():
    # EP.4 case: +$900 banked today, then two stop losses give back $250.
    # Still above the start of day, but 2.3% below today's realized high -> blocked.
    assert daily_limit_hit(10_000, 10_900, 10_650, 2.0)
    # an open trade's unrealized swing alone does not move the reference
    assert not daily_limit_hit(10_000, 10_000, 9_900, 2.0)


def test_sl_tp_directions():
    p = Params(sl_atr=2, tp_atr=3)
    assert sl_tp(100, 1, 1, p) == (98, 103)
    assert sl_tp(100, -1, 1, p) == (102, 97)


def test_atr_positive_and_signals_after_warmup():
    df = synthetic()
    p = Params()
    assert (atr(df).dropna() > 0).all()
    ind = add_indicators(df, p)
    assert (ind["signal"].iloc[: p.warmup] == 0).all()
    assert set(ind["signal"].unique()) <= {-1, 0, 1}
    assert (ind["signal"] != 0).sum() > 0


def test_latest_signal_uses_only_given_bars():
    df = synthetic()
    p = Params()
    ind = add_indicators(df, p)
    idx = int(np.flatnonzero(ind["signal"].to_numpy() != 0)[0])
    s = latest_signal(df.iloc[: idx + 1], p)
    assert s is not None and s.side == int(ind["signal"].iloc[idx])


def test_backtest_runs_and_accounts_balance():
    df = synthetic()
    trades, curve, _ = backtest(df, Params(), nav=10_000, risk_pct=0.5, spread=0.4)
    assert trades
    assert curve.iloc[-1] == pytest.approx(10_000 + sum(t.pnl for t in trades))
    for t in trades:
        assert t.reason in {"SL", "TP", "REV", "END"}
        assert t.units >= 1


def test_live_requires_explicit_allow(monkeypatch):
    monkeypatch.setenv("OANDA_ENV", "live")
    monkeypatch.delenv("ALLOW_LIVE", raising=False)
    with pytest.raises(SystemExit):
        load_config(require_credentials=False)
    monkeypatch.setenv("ALLOW_LIVE", "yes")
    assert load_config(require_credentials=False).env == "live"


def test_defaults_are_safe(monkeypatch):
    for k in ("OANDA_ENV", "DRY_RUN"):
        monkeypatch.delenv(k, raising=False)
    c = load_config(require_credentials=False)
    assert c.env == "practice" and c.dry_run is True
