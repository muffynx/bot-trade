"""Entry guards evaluated every tick: daily drawdown, losing trades today, news window.

Guards only block NEW entries; open trades keep their broker-side SL/TP.
The result is also saved for the dashboard.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from .risk import daily_drawdown_pct


def local_day_bounds_utc(now_local: datetime) -> tuple[str, str]:
    start = datetime.combine(now_local.date(), time.min, tzinfo=now_local.tzinfo)
    end = start + timedelta(days=1)
    fmt = "%Y-%m-%dT%H:%M:%S"
    return (start.astimezone(timezone.utc).strftime(fmt), end.astimezone(timezone.utc).strftime(fmt))


def evaluate(cfg, store, nav: float, balance: float, news, now_utc: datetime | None = None) -> dict:
    now_utc = now_utc or datetime.now(timezone.utc)
    now_local = now_utc.astimezone(ZoneInfo(cfg.tz))
    day = now_local.strftime("%Y-%m-%d")

    start_nav, peak_bal = store.day_track(day, nav, balance)
    dd = daily_drawdown_pct(start_nav, peak_bal, nav)
    daily_blocked = dd >= cfg.daily_loss_pct

    s, e = local_day_bounds_utc(now_local)
    losses = store.losses_between(s, e)
    losses_blocked = cfg.max_losses_per_day > 0 and losses >= cfg.max_losses_per_day

    ev = news.blocking(now_utc) if news else None
    upcoming = news.upcoming(now_utc) if news else []

    reasons = []
    if daily_blocked:
        reasons.append(f"ขาดทุนจากจุดสูงสุดของวัน {dd:.2f}% ≥ {cfg.daily_loss_pct}%")
    if losses_blocked:
        reasons.append(f"โดน SL วันนี้ {losses} ไม้ ≥ {cfg.max_losses_per_day}")
    if ev:
        reasons.append(f"ช่วงข่าว {ev.currency} {ev.title}")

    return {
        "day": day,
        "start_nav": start_nav,
        "peak_balance": peak_bal,
        "daily_dd_pct": dd,
        "daily_limit_pct": cfg.daily_loss_pct,
        "daily_blocked": daily_blocked,
        "losses_today": losses,
        "max_losses": cfg.max_losses_per_day,
        "losses_blocked": losses_blocked,
        "news_mode": getattr(news, "mode", "off") if news else "off",
        "news_ok": getattr(news, "ok", True) if news else True,
        "news_source": getattr(news, "source_info", "off") if news else "off",
        "news_window": [cfg.news_before_min, cfg.news_after_min],
        "news_blocked": ev is not None,
        "news_event": ev.as_dict() if ev else None,
        "upcoming_news": [x.as_dict() for x in upcoming],
        "blocked": bool(reasons),
        "reasons": reasons,
        "ts": now_utc.isoformat(timespec="seconds"),
    }
