"""Economic-calendar filter: no NEW entries around high-impact news.

Sources (NEWS_FILTER):
  forexfactory  weekly calendar JSON published for ForexFactory (unofficial feed,
                downloaded at most every 6 hours and cached in $DATA_DIR/news_cache.json)
  file          your own CSV (NEWS_FILE) with columns: time,currency,impact,title
                time is ISO 8601; without an offset it is read in the bot's TZ
  off           no filter

Open trades are not touched: their stop loss / take profit stay at the broker.
"""
from __future__ import annotations

import csv
import json
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

log = logging.getLogger(__name__)
FF_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
REFRESH_SECONDS = 6 * 3600
STALE_SECONDS = 8 * 24 * 3600


@dataclass(frozen=True)
class NewsEvent:
    time: datetime  # UTC
    currency: str
    impact: str
    title: str

    def as_dict(self) -> dict:
        return {"time": self.time.isoformat(), "currency": self.currency,
                "impact": self.impact, "title": self.title}


def _utc(dt: datetime, tz: ZoneInfo) -> datetime:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    return dt.astimezone(timezone.utc)


def parse_forexfactory(items: list[dict], tz: ZoneInfo) -> list[NewsEvent]:
    out = []
    for it in items:
        try:
            t = _utc(datetime.fromisoformat(it["date"]), tz)
        except (KeyError, ValueError):
            continue
        out.append(NewsEvent(t, str(it.get("country", "")).upper(), str(it.get("impact", "")).title(),
                             str(it.get("title", ""))))
    return out


def parse_csv(path: Path, tz: ZoneInfo) -> list[NewsEvent]:
    out = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            try:
                t = _utc(datetime.fromisoformat(row["time"].strip()), tz)
            except (KeyError, ValueError):
                log.warning("news file: bad row %s", row)
                continue
            out.append(NewsEvent(t, row.get("currency", "").strip().upper(),
                                 row.get("impact", "High").strip().title(), row.get("title", "").strip()))
    return out


class NewsFilter:
    def __init__(self, mode: str, data_dir: str | Path, tz: str = "Asia/Bangkok",
                 currencies=("USD",), impacts=("High",), before_min: int = 30, after_min: int = 30,
                 file_path: str = "", fetcher=None):
        self.mode = mode
        self.data_dir = Path(data_dir)
        self.tz = ZoneInfo(tz)
        self.currencies = set(currencies)
        self.impacts = set(impacts)
        self.before = timedelta(minutes=before_min)
        self.after = timedelta(minutes=after_min)
        self.file_path = Path(file_path) if file_path else None
        self.fetcher = fetcher or self._fetch_ff
        self._events: list[NewsEvent] = []
        self._loaded_at = 0.0
        self.ok = mode == "off"
        self.source_info = "off" if mode == "off" else "not loaded"

    # ---------- loading ----------
    @staticmethod
    def _fetch_ff() -> list[dict]:
        r = requests.get(FF_URL, timeout=15, headers={"User-Agent": "xau-bot/0.2 (personal use)"})
        r.raise_for_status()
        return r.json()

    def _load_ff(self) -> list[NewsEvent]:
        cache = self.data_dir / "news_cache.json"
        try:
            items = self.fetcher()
            cache.write_text(json.dumps({"fetched_at": time.time(), "items": items}))
            self.ok, self.source_info = True, "forexfactory (fresh)"
            return parse_forexfactory(items, self.tz)
        except Exception as e:
            log.warning("News calendar download failed: %s", e)
        if cache.exists():
            data = json.loads(cache.read_text())
            age = time.time() - float(data.get("fetched_at", 0))
            self.ok = age < STALE_SECONDS
            self.source_info = f"forexfactory (cache {age / 3600:.0f}h old)"
            return parse_forexfactory(data.get("items", []), self.tz)
        self.ok, self.source_info = False, "forexfactory (unavailable)"
        return []

    def refresh(self, force: bool = False) -> None:
        if self.mode == "off":
            return
        if not force and time.time() - self._loaded_at < REFRESH_SECONDS and self._loaded_at:
            return
        if self.mode == "file":
            if self.file_path and self.file_path.exists():
                evs = parse_csv(self.file_path, self.tz)
                self.ok, self.source_info = True, f"file {self.file_path.name}"
            else:
                evs, self.ok, self.source_info = [], False, f"file missing: {self.file_path}"
                log.warning("NEWS_FILTER=file but NEWS_FILE not found: %s", self.file_path)
        else:
            evs = self._load_ff()
        self._events = sorted((e for e in evs if e.currency in self.currencies and e.impact in self.impacts),
                              key=lambda e: e.time)
        self._loaded_at = time.time()

    # ---------- queries ----------
    def blocking(self, now: datetime | None = None) -> NewsEvent | None:
        if self.mode == "off":
            return None
        self.refresh()
        now = now or datetime.now(timezone.utc)
        for e in self._events:
            if e.time - self.before <= now <= e.time + self.after:
                return e
        return None

    def upcoming(self, now: datetime | None = None, n: int = 8) -> list[NewsEvent]:
        if self.mode == "off":
            return []
        self.refresh()
        now = now or datetime.now(timezone.utc)
        return [e for e in self._events if e.time + self.after >= now][:n]
