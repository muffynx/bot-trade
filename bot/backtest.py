"""Backtest the same strategy on historical candles.

Download history (needs OANDA_API_TOKEN / OANDA_ACCOUNT_ID, practice is fine):
    python -m bot.backtest fetch --since 2018-01-01 --out /data/xau_h1.csv

Run the backtest:
    python -m bot.backtest run --csv /data/xau_h1.csv --nav 10000 --spread 0.40

Assumptions (deliberately conservative):
  * signal on a closed bar, entry at the NEXT bar's open, paying the full spread
  * if stop loss and take profit are both inside one bar, the stop loss is assumed hit first
  * a reversal signal closes the open trade at the next bar's open
  * units rounded down to --units-precision; no swap/financing costs modelled
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass

import numpy as np
import pandas as pd

from .risk import position_units
from .amd import AmdParams
from .strategy import Params, compute_signals, strategy_name


@dataclass
class Trade:
    side: int
    entry_time: pd.Timestamp
    entry: float
    sl: float
    tp: float
    units: float
    exit_time: pd.Timestamp | None = None
    exit: float | None = None
    reason: str = ""

    @property
    def pnl(self) -> float:
        return 0.0 if self.exit is None else (self.exit - self.entry) * self.side * self.units


def backtest(df: pd.DataFrame, p, nav: float = 10_000.0, risk_pct: float = 0.5,
             spread: float = 0.40, units_precision: int = 0, min_units: float = 1.0):
    ind = compute_signals(df.reset_index(drop=True), p)
    n = len(ind)
    slp = ind["sl_px"].to_numpy() if "sl_px" in ind else np.full(n, np.nan)
    tpp = ind["tp_px"].to_numpy() if "tp_px" in ind else np.full(n, np.nan)
    o, h, l = ind["open"].to_numpy(), ind["high"].to_numpy(), ind["low"].to_numpy()
    sig, atr_v, t = ind["signal"].to_numpy(), ind["atr"].to_numpy(), ind["time"]

    equity = nav
    trades: list[Trade] = []
    pos: Trade | None = None
    curve = np.full(len(ind), np.nan)
    skipped = 0

    for i in range(len(ind) - 1):
        # 1) manage open position on bar i (bars after the entry bar's open)
        if pos is not None and t.iloc[i] >= pos.entry_time:
            hit_sl = (l[i] <= pos.sl) if pos.side > 0 else (h[i] >= pos.sl)
            hit_tp = (h[i] >= pos.tp) if pos.side > 0 else (l[i] <= pos.tp)
            if hit_sl or hit_tp:
                pos.exit, pos.reason = (pos.sl, "SL") if hit_sl else (pos.tp, "TP")
                pos.exit_time = t.iloc[i]
                equity += pos.pnl
                trades.append(pos)
                pos = None
        curve[i] = equity

        # 2) act on the signal of closed bar i at bar i+1 open
        s = int(sig[i])
        if s == 0:
            continue
        if pos is not None and pos.side != s:
            pos.exit = o[i + 1] - pos.side * spread / 2
            pos.exit_time, pos.reason = t.iloc[i + 1], "REV"
            equity += pos.pnl
            trades.append(pos)
            pos = None
        if pos is None:
            entry = o[i + 1] + s * spread / 2
            if not np.isnan(slp[i]):           # price-level stops (AMD)
                sl, tp = slp[i], tpp[i]
                if not ((sl < entry < tp) if s > 0 else (tp < entry < sl)):
                    skipped += 1
                    continue
            else:
                sl = entry - s * p.sl_atr * atr_v[i]
                tp = entry + s * p.tp_atr * atr_v[i]
            units = position_units(equity, risk_pct, abs(entry - sl), units_precision, min_units)
            if units <= 0:
                skipped += 1
                continue
            pos = Trade(s, t.iloc[i + 1], entry, sl, tp, units)

    if pos is not None:  # mark-to-market at the end
        pos.exit, pos.exit_time, pos.reason = ind["close"].iloc[-1], t.iloc[-1], "END"
        equity += pos.pnl
        trades.append(pos)
    curve[-1] = equity
    return trades, pd.Series(curve, index=t).ffill(), skipped


def report(trades: list[Trade], curve: pd.Series, nav: float, skipped: int) -> str:
    if not trades:
        return "No trades."
    pnl = np.array([x.pnl for x in trades])
    wins, losses = pnl[pnl > 0], pnl[pnl <= 0]
    peak = curve.cummax()
    dd = ((curve - peak) / peak).min() * 100
    pf = wins.sum() / abs(losses.sum()) if losses.sum() != 0 else float("inf")
    lines = [
        f"Trades           : {len(trades)}  (skipped for min size: {skipped})",
        f"Win rate         : {len(wins) / len(trades) * 100:.1f}%",
        f"Profit factor    : {pf:.2f}",
        f"Avg win / loss   : {wins.mean() if len(wins) else 0:.2f} / {losses.mean() if len(losses) else 0:.2f}",
        f"Net P/L          : {pnl.sum():,.2f}  ({pnl.sum() / nav * 100:.1f}% of start)",
        f"Final equity     : {curve.iloc[-1]:,.2f}",
        f"Max drawdown     : {dd:.1f}%",
        "",
        "By year (net P/L, trades, win rate):",
    ]
    by = pd.DataFrame({"year": [x.exit_time.year for x in trades], "pnl": pnl})
    for y, g in by.groupby("year"):
        lines.append(f"  {y}: {g.pnl.sum():>12,.2f}  {len(g):>4}  {(g.pnl > 0).mean() * 100:5.1f}%")
    reasons = pd.Series([x.reason for x in trades]).value_counts().to_dict()
    lines.append(f"\nExit reasons     : {reasons}")
    return "\n".join(lines)


def fetch(since: str, out: str, granularity: str, instrument: str) -> None:
    from .broker import make_broker
    from .config import load_config
    cfg = load_config()
    api = make_broker(cfg)
    if cfg.broker == "mt5":
        df = api.history(granularity, since)
        df.drop(columns=["complete"]).to_csv(out, index=False)
        print(f"Saved {len(df)} candles from MT5 ({df['time'].iloc[0]} .. {df['time'].iloc[-1]}) to {out}")
        if df["time"].iloc[0] > pd.Timestamp(since, tz="UTC") + pd.Timedelta(days=7):
            print("Note: history starts later than --since. Raise 'Max bars in chart' in MT5 "
                  "(Tools > Options > Charts) and scroll the chart back to load more.")
        return
    frames, cursor = [], pd.Timestamp(since, tz="UTC")
    while True:
        df = api.candles(instrument, granularity, count=5000, from_time=cursor.isoformat())
        df = df[df["complete"]]
        if df.empty:
            break
        frames.append(df)
        nxt = df["time"].iloc[-1] + pd.Timedelta(seconds=1)
        print(f"  {df['time'].iloc[0]} .. {df['time'].iloc[-1]}  ({len(df)})", file=sys.stderr)
        if len(df) < 4000 or nxt <= cursor:
            break
        cursor = nxt
    all_df = pd.concat(frames).drop_duplicates("time").sort_values("time")
    all_df.drop(columns=["complete"]).to_csv(out, index=False)
    print(f"Saved {len(all_df)} candles to {out}")


def load_csv(path: str) -> pd.DataFrame:
    df = pd.read_csv(path)
    df["time"] = pd.to_datetime(df["time"], utc=True, format="ISO8601")
    return df


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="python -m bot.backtest")
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch", help="download candles from OANDA")
    f.add_argument("--since", default="2018-01-01")
    f.add_argument("--out", default="/data/xau_h1.csv")
    f.add_argument("--granularity", default="H1")
    f.add_argument("--instrument", default="XAU_USD")
    r = sub.add_parser("run", help="run the backtest on a CSV")
    r.add_argument("--csv", required=True)
    r.add_argument("--nav", type=float, default=10_000)
    r.add_argument("--risk", type=float, default=0.5, help="risk %% per trade")
    r.add_argument("--spread", type=float, default=0.40, help="spread in price units (USD)")
    r.add_argument("--units-precision", type=int, default=1, help="decimals allowed in units (OANDA gold: 0.1 oz -> 1)")
    r.add_argument("--min-units", type=float, default=0.1, help="broker minimum trade size in oz")
    r.add_argument("--trades-out", default="")
    r.add_argument("--strategy", choices=["ema", "amd"], default="ema")
    for k, v in Params().__dict__.items():
        r.add_argument(f"--{k.replace('_', '-')}", type=type(v), default=v)
    for k, v in AmdParams().__dict__.items():
        typ = (lambda x: str(x).lower() in ("1", "true", "yes")) if isinstance(v, bool) else type(v)
        r.add_argument(f"--amd-{k.replace('_', '-')}", dest=f"amd_{k}", type=typ, default=v)
    a = ap.parse_args(argv)

    if a.cmd == "fetch":
        fetch(a.since, a.out, a.granularity, a.instrument)
        return
    if a.strategy == "amd":
        p = AmdParams(**{k: getattr(a, f"amd_{k}") for k in AmdParams().__dict__})
    else:
        p = Params(**{k: getattr(a, k) for k in Params().__dict__})
    df = load_csv(a.csv)
    trades, curve, skipped = backtest(df, p, a.nav, a.risk, a.spread, a.units_precision, a.min_units)
    print(f"Data: {df['time'].iloc[0]} .. {df['time'].iloc[-1]}  ({len(df)} candles)")
    print(f"Strategy: {strategy_name(p)}  Params: {p}\n")
    print(report(trades, curve, a.nav, skipped))
    if a.trades_out:
        pd.DataFrame([{**x.__dict__, "pnl": x.pnl} for x in trades]).to_csv(a.trades_out, index=False)
        print(f"\nTrades written to {a.trades_out}")


if __name__ == "__main__":
    main()
