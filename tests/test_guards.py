import json
from datetime import datetime, timezone
from types import SimpleNamespace

from bot.guards import evaluate, local_day_bounds_utc
from bot.news import NewsFilter, parse_forexfactory
from bot.store import Store

FF_SAMPLE = [
    {"title": "CPI m/m", "country": "USD", "date": "2026-12-15T08:30:00-05:00", "impact": "High"},
    {"title": "Retail Sales", "country": "GBP", "date": "2026-12-15T02:00:00-05:00", "impact": "High"},
    {"title": "Crude Oil Inventories", "country": "USD", "date": "2026-12-16T10:30:00-05:00", "impact": "Medium"},
    {"title": "FOMC Statement", "country": "USD", "date": "2026-12-16T14:00:00-05:00", "impact": "High"},
]


def cfg(**kw):
    base = dict(tz="Asia/Bangkok", daily_loss_pct=2.0, max_losses_per_day=2,
                news_before_min=30, news_after_min=30)
    base.update(kw)
    return SimpleNamespace(**base)


def test_parse_ff_converts_to_utc():
    from zoneinfo import ZoneInfo
    ev = parse_forexfactory(FF_SAMPLE, ZoneInfo("Asia/Bangkok"))
    assert ev[0].time == datetime(2026, 12, 15, 13, 30, tzinfo=timezone.utc)


def test_news_window_and_filtering(tmp_path):
    nf = NewsFilter("forexfactory", tmp_path, fetcher=lambda: FF_SAMPLE)
    cpi = datetime(2026, 12, 15, 13, 30, tzinfo=timezone.utc)
    assert nf.blocking(cpi.replace(minute=0)).title == "CPI m/m"          # 30 min before
    assert nf.blocking(cpi.replace(hour=14, minute=0)).title == "CPI m/m"  # 30 min after
    assert nf.blocking(cpi.replace(hour=14, minute=1)) is None
    titles = [e.title for e in nf.upcoming(cpi.replace(hour=0))]
    assert titles == ["CPI m/m", "FOMC Statement"]  # GBP and Medium filtered out


def test_news_uses_cache_when_download_fails(tmp_path):
    NewsFilter("forexfactory", tmp_path, fetcher=lambda: FF_SAMPLE).refresh()

    def boom():
        raise OSError("offline")
    nf = NewsFilter("forexfactory", tmp_path, fetcher=boom)
    nf.refresh()
    assert nf.ok and "cache" in nf.source_info
    assert len(nf.upcoming(datetime(2026, 12, 14, tzinfo=timezone.utc))) == 2


def test_news_unavailable_is_reported(tmp_path):
    def boom():
        raise OSError("offline")
    nf = NewsFilter("forexfactory", tmp_path, fetcher=boom)
    assert nf.blocking() is None and nf.ok is False


def test_news_from_csv(tmp_path):
    f = tmp_path / "news.csv"
    f.write_text("time,currency,impact,title\n2026-12-18 19:30,USD,High,NFP\n", encoding="utf-8")
    nf = NewsFilter("file", tmp_path, tz="Asia/Bangkok", file_path=str(f))
    # 19:30 Bangkok = 12:30 UTC
    assert nf.blocking(datetime(2026, 12, 18, 12, 10, tzinfo=timezone.utc)).title == "NFP"


def test_local_day_bounds():
    now = datetime(2026, 12, 13, 1, 0, tzinfo=timezone.utc).astimezone(
        __import__("zoneinfo").ZoneInfo("Asia/Bangkok"))
    assert local_day_bounds_utc(now) == ("2026-12-12T17:00:00", "2026-12-13T17:00:00")


def _closed(st, tid, pl, close_time):
    st.closed_trade({"id": tid, "instrument": "XAU_USD", "initialUnits": "1", "openTime": close_time,
                     "price": "2600", "closeTime": close_time, "averageClosePrice": "2590",
                     "realizedPL": str(pl), "financing": "0"})


def test_guards_count_losses_today_only(tmp_path):
    st = Store(tmp_path / "j.sqlite")
    now = datetime(2026, 12, 13, 5, 0, tzinfo=timezone.utc)  # 12:00 Bangkok
    _closed(st, "1", -40, "2026-12-12T16:00:00.000000000Z")  # yesterday (23:00 BKK)
    _closed(st, "2", -40, "2026-12-13T01:00:00.000000000Z")  # today
    _closed(st, "3", +60, "2026-12-13T02:00:00.000000000Z")  # today, win
    g = evaluate(cfg(), st, 10_000, 10_000, None, now)
    assert g["losses_today"] == 1 and not g["blocked"]
    _closed(st, "4", -40, "2026-12-13T03:00:00.000000000Z")
    g = evaluate(cfg(), st, 10_000, 10_000, None, now)
    assert g["losses_blocked"] and g["blocked"]


def test_guards_ep4_scenario(tmp_path):
    st = Store(tmp_path / "j.sqlite")
    now = datetime(2026, 12, 13, 5, 0, tzinfo=timezone.utc)
    c = cfg(max_losses_per_day=0)
    evaluate(c, st, 10_000, 10_000, None, now)          # day starts at 10,000
    evaluate(c, st, 10_900, 10_900, None, now)          # +900 banked
    g = evaluate(c, st, 10_650, 10_650, None, now)      # gave back 250 (2.3%)
    assert g["daily_blocked"] and g["peak_balance"] == 10_900


def test_guards_news(tmp_path):
    st = Store(tmp_path / "j.sqlite")
    nf = NewsFilter("forexfactory", tmp_path, fetcher=lambda: FF_SAMPLE)
    g = evaluate(cfg(), st, 10_000, 10_000, nf, datetime(2026, 12, 15, 13, 45, tzinfo=timezone.utc))
    assert g["news_blocked"] and "CPI" in g["reasons"][0]
    json.dumps(g)  # dashboard-serializable


def test_single_instance_lock(tmp_path):
    import subprocess
    import sys
    import pytest
    from bot.lock import AlreadyRunning, acquire
    held = acquire(tmp_path / "bot.lock")
    # a separate process must be refused while we hold the lock
    code = ("import sys; from bot.lock import acquire, AlreadyRunning\n"
            f"try:\n acquire(r'{tmp_path / 'bot.lock'}'); sys.exit(0)\n"
            "except AlreadyRunning: sys.exit(3)")
    r = subprocess.run([sys.executable, "-c", code], cwd=str(__import__("pathlib").Path(__file__).parents[1]))
    assert r.returncode == 3
    held.close()
    r = subprocess.run([sys.executable, "-c", code], cwd=str(__import__("pathlib").Path(__file__).parents[1]))
    assert r.returncode == 0
