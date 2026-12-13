"""Fill a journal with FAKE data so you can preview the dashboard without OANDA.

    DATA_DIR=./demo-data python -m bot.demo
    DATA_DIR=./demo-data python -m bot.dashboard     # open http://localhost:8080

All numbers come from a synthetic random walk, not from real prices.
"""
from __future__ import annotations

import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from types import SimpleNamespace

from .backtest import backtest
from .guards import evaluate as evaluate_guards
from .news import NewsFilter
from .main import save_chart
from .store import Store
from .amd import AmdParams
from .strategy import Params


def synthetic(n=2500, seed=7, start=2600.0, freq="h"):
    rng = np.random.default_rng(seed)
    drift = np.repeat(rng.choice([-0.5, 0.6], size=n // 250 + 1), 250)[:n]
    close = start + np.cumsum(drift + rng.normal(0, 4, n))
    open_ = np.r_[close[0], close[:-1]]
    high = np.maximum(open_, close) + rng.uniform(0.5, 4, n)
    low = np.minimum(open_, close) - rng.uniform(0.5, 4, n)
    end = pd.Timestamp.now(tz="UTC").floor("h")
    t = pd.date_range(end=end, periods=n, freq=freq)
    return pd.DataFrame({"time": t, "open": open_, "high": high, "low": low, "close": close})


def main() -> None:
    data = Path(os.environ.get("DATA_DIR", "./demo-data"))
    data.mkdir(parents=True, exist_ok=True)
    db_path = data / "journal.sqlite"
    if db_path.exists():
        db_path.unlink()
    st = Store(db_path)
    amd = os.environ.get("STRATEGY", "ema").lower() == "amd"
    p = AmdParams() if amd else Params()
    df = synthetic(n=6000, freq="15min", seed=11) if amd else synthetic()
    nav0 = 10_000.0
    trades, curve, _ = backtest(df, p, nav=nav0, risk_pct=0.5, spread=0.4)

    for ts, nav in curve.iloc[::6].items():
        st.db.execute("INSERT INTO equity VALUES (?,?,?,?)", (ts.isoformat(), float(nav), float(nav), 0.0))
    for i, tr in enumerate(trades[:-1] if trades and trades[-1].reason == "END" else trades):
        st.closed_trade({
            "id": str(1000 + i), "instrument": "XAU_USD", "initialUnits": tr.units * tr.side,
            "openTime": tr.entry_time.isoformat(), "price": tr.entry,
            "closeTime": tr.exit_time.isoformat(), "averageClosePrice": tr.exit,
            "realizedPL": tr.pnl, "financing": 0,
        })
        st.db.execute("INSERT INTO events(ts,kind,data) VALUES (?,?,?)",
                      (tr.exit_time.isoformat(), "trade_closed",
                       f'{{"trade_id":"{1000 + i}","realized_pl":"{tr.pnl:.2f}","close_price":"{tr.exit:.3f}"}}'))
    st.db.commit()

    nav = float(curve.iloc[-1])
    last = df.iloc[-1]
    atr_now = 12.0
    open_trade = dict(id="2001", units=2.0, price=float(last.close) - 6, open_time=(
        datetime.now(timezone.utc) - timedelta(hours=5)).isoformat(),
        unrealized=12.0, sl=float(last.close) - 6 - 2 * atr_now, tp=float(last.close) - 6 + 3 * atr_now)
    st.set_json("live", dict(ts=datetime.now().astimezone().isoformat(timespec="seconds"),
                             nav=nav + 12, balance=nav, unrealized=12.0, margin_used=260.0,
                             currency="USD", open_trades=[open_trade]))
    st.set_json("meta", dict(env="demo", broker="mt5", strategy="amd" if amd else "ema", dry_run=False,
                             instrument="XAUUSD", granularity="M15" if amd else "H1",
                             risk_pct=0.5, daily_loss_pct=2.0, max_open_trades=1, tz="Asia/Bangkok",
                             max_losses_per_day=2, news_filter="forexfactory",
                             params=p.__dict__, started=datetime.now().isoformat()))
    st.set("last_candle", last.time.isoformat())
    st.set("killed", "0")
    day = datetime.now().strftime("%Y-%m-%d")
    st.db.execute("INSERT OR REPLACE INTO daily VALUES (?,?,?)", (day, nav - 20, nav + 45))
    st.db.commit()
    # fake calendar: one event inside the block window, a few later
    now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    fake_news = [
        {"title": "Core PPI m/m (DEMO)", "country": "USD", "date": (now + timedelta(minutes=20)).isoformat(), "impact": "High"},
        {"title": "Unemployment Claims (DEMO)", "country": "USD", "date": (now + timedelta(hours=26)).isoformat(), "impact": "High"},
        {"title": "FOMC Statement (DEMO)", "country": "USD", "date": (now + timedelta(days=2, hours=3)).isoformat(), "impact": "High"},
    ]
    cfg = SimpleNamespace(tz="Asia/Bangkok", daily_loss_pct=2.0, max_losses_per_day=2,
                          news_before_min=30, news_after_min=30)
    nf = NewsFilter("forexfactory", data, fetcher=lambda: fake_news)
    st.set_json("guards", evaluate_guards(cfg, st, nav + 12, nav, nf))
    save_chart(st, df, p)
    st.event("start", env="practice", dry_run=False, nav=f"{nav:.2f}")
    st.event("order_filled", side="LONG", units=2, entry=open_trade["price"], sl=open_trade["sl"],
             tp=open_trade["tp"], risk_usd=2 * 2 * atr_now, dry_run=False)
    (data / "heartbeat").write_text(str(int(time.time())))
    print(f"Demo journal written to {db_path} ({len(trades)} fake trades)")


if __name__ == "__main__":
    main()
