"""Live loop. Run: python -m bot.main

Safety features:
  * DRY_RUN=true (default) logs intended orders without sending them
  * live account requires OANDA_ENV=live AND ALLOW_LIVE=yes
  * every order carries a broker-side stop loss and take profit
  * daily loss limit (from the day's high-water mark) blocks new entries for the rest of the day
  * MAX_LOSSES_PER_DAY losing trades -> no new entries until tomorrow
  * news filter: no new entries around high-impact USD news (ForexFactory calendar or own CSV)
  * kill switch: create file $DATA_DIR/KILL -> closes bot trades, stops new entries
  * heartbeat file $DATA_DIR/heartbeat for the Docker healthcheck
  * single-instance lock: a second copy on the same data folder refuses to start
"""
from __future__ import annotations

import json
import logging
import signal
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .config import load_config
from .broker import make_broker
from .guards import evaluate as evaluate_guards
from .lock import AlreadyRunning, acquire as acquire_lock
from .news import NewsFilter
from .risk import position_units
from .store import Store
import os

from .amd import AmdParams, amd_signals
from .strategy import Params, add_indicators, latest_signal, sl_tp, strategy_name

log = logging.getLogger("bot")
_running = True


def _stop(signum, _frame):
    global _running
    log.info("Signal %s received, shutting down", signum)
    _running = False


def run() -> None:
    logging.basicConfig(level=logging.INFO, stream=sys.stdout,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    cfg = load_config()
    p = AmdParams.from_env(os.environ) if cfg.strategy == "amd" else Params.from_config(cfg)
    data = Path(cfg.data_dir)
    data.mkdir(parents=True, exist_ok=True)
    try:
        _lock = acquire_lock(data / "bot.lock")  # noqa: F841  (held until exit)
    except AlreadyRunning as e:
        raise SystemExit(str(e))
    store = Store(data / "journal.sqlite")
    tz = ZoneInfo(cfg.tz)

    api = make_broker(cfg)
    env_label = getattr(api, "env_label", cfg.env)
    acct = api.account_summary()
    if acct.get("currency") not in ("USD", "USC"):
        raise SystemExit(f"Account currency is {acct.get('currency')}; sizing assumes USD (or US cent). "
                         "Use a USD account.")
    info = api.instrument_info(cfg.instrument)
    news = NewsFilter(cfg.news_filter, data, cfg.tz, cfg.news_currencies, cfg.news_impacts,
                      cfg.news_before_min, cfg.news_after_min, cfg.news_file)

    instrument = cfg.mt5_symbol if cfg.broker == "mt5" else cfg.instrument
    log.info("Started: broker=%s env=%s instrument=%s tf=%s dry_run=%s NAV=%s",
             cfg.broker, env_label, instrument, cfg.granularity, cfg.dry_run, acct["NAV"])
    store.event("start", broker=cfg.broker, env=env_label, dry_run=cfg.dry_run, nav=acct["NAV"],
                params=p.__dict__)
    store.set_json("meta", dict(
        env=env_label, broker=cfg.broker, strategy=strategy_name(p), currency=acct.get("currency"), dry_run=cfg.dry_run,
        instrument=instrument, granularity=cfg.granularity,
        risk_pct=cfg.risk_pct, daily_loss_pct=cfg.daily_loss_pct, max_open_trades=cfg.max_open_trades,
        max_losses_per_day=cfg.max_losses_per_day, news_filter=cfg.news_filter,
        tz=cfg.tz, params=p.__dict__, started=datetime.now(tz).isoformat(timespec="seconds")))

    while _running:
        try:
            tick(cfg, p, api, info, store, data, tz, news)
        except Exception as e:  # keep running; broker-side SL protects open trades
            log.exception("tick failed: %s", e)
            store.event("error", error=str(e))
        (data / "heartbeat").write_text(str(int(time.time())))
        for _ in range(cfg.poll_seconds):
            if not _running:
                break
            time.sleep(1)
    store.event("stop")


def tick(cfg, p, api, info, store, data: Path, tz, news=None) -> None:
    summary = api.account_summary()
    nav = float(summary["NAV"])
    trades = api.open_trades(cfg.instrument)
    sync_closed_trades(api, store, trades)
    snapshot(store, summary, trades)
    guards = evaluate_guards(cfg, store, nav, float(summary["balance"]), news)
    store.set_json("guards", guards)
    if guards["blocked"] and store.get("guard_reasons") != json.dumps(guards["reasons"]):
        log.warning("Entries paused: %s", "; ".join(guards["reasons"]))
        store.event("guard_on", reasons=guards["reasons"])
    elif not guards["blocked"] and store.get("guard_reasons") not in (None, "[]"):
        log.info("Entry guards cleared")
        store.event("guard_off")
    store.set("guard_reasons", json.dumps(guards["reasons"]))

    # ---- kill switch ----
    if (data / "KILL").exists():
        if store.get("killed") != "1":
            log.warning("KILL file found: closing %d trade(s) and halting entries", len(trades))
            for t in trades:
                if not cfg.dry_run:
                    api.close_trade(t["id"])
                store.event("kill_close", trade_id=t["id"], dry_run=cfg.dry_run)
            store.set("killed", "1")
        return
    if store.get("killed") == "1":
        log.info("KILL file removed: resuming")
        store.set("killed", "0")

    # ---- new closed candle? ----
    df = api.candles(cfg.instrument, cfg.granularity, count=max(p.warmup + 100, 400))
    closed = df[df["complete"]].reset_index(drop=True)
    if closed.empty:
        return
    last_time = closed["time"].iloc[-1].isoformat()
    if store.get("last_candle") == last_time:
        return
    store.set("last_candle", last_time)
    store.equity(nav, float(summary["balance"]), float(summary["unrealizedPL"]))
    save_chart(store, closed, p)

    sig = latest_signal(closed, p)
    if sig is None:
        log.info("Candle %s closed: no signal (NAV %.2f, open trades %d)", last_time, nav, len(trades))
        return
    side_name = "LONG" if sig.side > 0 else "SHORT"
    log.info("Signal %s at candle %s (close %.3f, ATR %.3f)", side_name, last_time, sig.close, sig.atr)

    # ---- reversal: close trades in the opposite direction ----
    for t in list(trades):
        if (float(t["currentUnits"]) > 0) != (sig.side > 0):
            log.info("Closing opposite trade %s", t["id"])
            if not cfg.dry_run:
                api.close_trade(t["id"])
            store.event("close_opposite", trade_id=t["id"], dry_run=cfg.dry_run)
            trades.remove(t)

    # ---- guards block NEW entries only (closing the opposite trade above still happens) ----
    if guards["blocked"]:
        log.info("Signal skipped, entries paused: %s", "; ".join(guards["reasons"]))
        store.event("skip_guard", side=side_name, reasons=guards["reasons"])
        return

    if len(trades) >= cfg.max_open_trades:
        log.info("Max open trades reached (%d): skip", len(trades))
        return

    bid, ask = api.pricing(cfg.instrument)
    spread = ask - bid
    if spread > cfg.max_spread:
        log.info("Spread %.3f > MAX_SPREAD %.3f: skip", spread, cfg.max_spread)
        store.event("skip_spread", spread=spread)
        return

    entry = ask if sig.side > 0 else bid
    levels = sl_tp(entry, sig.side, sig.atr, p, sig)
    if levels is None:
        log.info("Price moved past the planned SL/TP (entry %.3f): skip", entry)
        store.event("skip_levels", entry=entry, sl=sig.sl_price, tp=sig.tp_price)
        return
    sl, tp = levels
    units = position_units(nav, cfg.risk_pct, abs(entry - sl),
                           info.trade_units_precision, info.minimum_trade_size,
                           getattr(info, "units_step", None))
    if units <= 0:
        log.warning("Position size below broker minimum (NAV %.2f, risk %.2f%%, SL dist %.3f): skip",
                    nav, cfg.risk_pct, abs(entry - sl))
        store.event("skip_size", nav=nav, sl_distance=abs(entry - sl))
        return

    signed = units * sig.side
    order = dict(side=side_name, units=signed, entry=entry, sl=sl, tp=tp,
                 risk_usd=units * abs(entry - sl), dry_run=cfg.dry_run)
    if cfg.dry_run:
        log.info("[DRY RUN] would place %s", order)
        store.event("order_dry", **order)
        return
    resp = api.market_order(cfg.instrument, signed, sl, tp,
                            info.display_precision, info.trade_units_precision)
    fill = resp.get("orderFillTransaction")
    if fill:
        log.info("FILLED %s units%s @ %s (trade %s)", fill.get("units"),
                 f" ({fill['lots']} lots)" if fill.get("lots") else "", fill.get("price"),
                 (fill.get("tradeOpened") or {}).get("tradeID"))
        store.event("order_filled", **order, response=resp)
    else:
        log.warning("Order not filled: %s", resp)
        store.event("order_rejected", **order, response=resp)


def sync_closed_trades(api, store, trades: list[dict]) -> None:
    """Trades that were open last tick but not now were closed (SL/TP/manual): record them."""
    now_ids = {t["id"] for t in trades}
    prev = json.loads(store.get("open_ids") or "[]")
    for tid in prev:
        if tid in now_ids:
            continue
        try:
            t = api.trade(tid)
            if t.get("state") == "CLOSED":
                store.closed_trade(t)
                store.event("trade_closed", trade_id=tid, realized_pl=t.get("realizedPL"),
                            close_price=t.get("averageClosePrice"))
        except Exception as e:
            log.warning("Could not fetch closed trade %s: %s", tid, e)
    store.set_json("open_ids", sorted(now_ids))


def snapshot(store, summary: dict, trades: list[dict]) -> None:
    store.set_json("live", dict(
        ts=datetime.now().astimezone().isoformat(timespec="seconds"),
        nav=float(summary["NAV"]), balance=float(summary["balance"]),
        unrealized=float(summary["unrealizedPL"]), margin_used=float(summary.get("marginUsed", 0)),
        currency=summary.get("currency"),
        open_trades=[dict(
            id=t["id"], units=float(t["currentUnits"]), lots=t.get("lots"), price=float(t["price"]),
            open_time=t.get("openTime"), unrealized=float(t.get("unrealizedPL", 0)),
            sl=float((t.get("stopLossOrder") or {}).get("price", 0)) or None,
            tp=float((t.get("takeProfitOrder") or {}).get("price", 0)) or None,
        ) for t in trades]))


def save_chart(store, closed, p, n: int = 200) -> None:
    if isinstance(p, AmdParams):
        ind = add_indicators(closed, Params())           # EMAs/ADX for context only
        amd = amd_signals(closed, p)
        ind["signal"], ind["rh"], ind["rl"] = amd["signal"].values, amd["rh"].values, amd["rl"].values
    else:
        ind = add_indicators(closed, p)
    ind = ind.tail(n)

    def num(v, d=3):
        return None if v is None or v != v else round(float(v), d)
    store.set_json("chart", [dict(
        t=r.time.isoformat(), o=r.open, h=r.high, l=r.low, c=r.close,
        ef=num(r.ema_fast), es=num(r.ema_slow), et=num(r.ema_trend),
        adx=num(r.adx, 1), atr=num(r.atr), sig=int(r.signal),
        rh=num(getattr(r, "rh", None)), rl=num(getattr(r, "rl", None)),
    ) for r in ind.itertuples()])


if __name__ == "__main__":
    run()
