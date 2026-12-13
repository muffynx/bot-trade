"""Configuration loaded from environment variables (see .env.example)."""
from __future__ import annotations

import os
from dataclasses import dataclass

HOSTS = {
    "practice": "https://api-fxpractice.oanda.com",
    "live": "https://api-fxtrade.oanda.com",
}


def _env(name: str, default: str | None = None) -> str:
    val = os.environ.get(name, default)
    if val is None:
        raise SystemExit(f"Missing required environment variable: {name}")
    return val


def _float(name: str, default: float) -> float:
    return float(os.environ.get(name, default))


def _int(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


@dataclass(frozen=True)
class Config:
    broker: str  # mt5 | oanda
    allow_live: bool
    # MT5 (Windows)
    mt5_symbol: str
    mt5_login: int | None
    mt5_password: str
    mt5_server: str
    mt5_path: str
    mt5_magic: int
    mt5_deviation: int
    mt5_server_utc_offset: float | None
    # OANDA connection
    api_token: str
    account_id: str
    env: str  # practice | live
    strategy: str  # ema | amd
    # Market
    instrument: str
    granularity: str
    # Strategy
    ema_fast: int
    ema_slow: int
    ema_trend: int
    adx_period: int
    adx_min: float
    atr_period: int
    sl_atr: float
    tp_atr: float
    # Risk
    risk_pct: float          # % of NAV risked per trade
    daily_loss_pct: float    # stop opening trades after this % daily drawdown
    max_open_trades: int
    max_spread: float        # skip entries if spread (price units) is wider
    max_losses_per_day: int  # stop opening trades after this many losing trades today (0 = off)
    # News filter
    news_filter: str         # forexfactory | file | off
    news_file: str
    news_currencies: tuple
    news_impacts: tuple
    news_before_min: int
    news_after_min: int
    # Runtime
    dry_run: bool
    poll_seconds: int
    data_dir: str
    tz: str

    @property
    def host(self) -> str:
        return HOSTS[self.env]


def load_config(require_credentials: bool = True) -> Config:
    broker = os.environ.get("BROKER", "oanda").strip().lower()
    if broker not in ("oanda", "mt5"):
        raise SystemExit("BROKER must be 'mt5' or 'oanda'")
    allow_live = os.environ.get("ALLOW_LIVE", "").strip().lower() == "yes"
    env = os.environ.get("OANDA_ENV", "practice").strip().lower()
    if env not in HOSTS:
        raise SystemExit("OANDA_ENV must be 'practice' or 'live'")
    if env == "live" and os.environ.get("ALLOW_LIVE", "").strip().lower() != "yes":
        raise SystemExit(
            "Refusing to start on a LIVE account: set ALLOW_LIVE=yes explicitly "
            "after you have tested on practice."
        )

    strategy = os.environ.get("STRATEGY", "ema").strip().lower()
    if strategy not in ("ema", "amd"):
        raise SystemExit("STRATEGY must be 'ema' or 'amd'")
    need_oanda = require_credentials and broker == "oanda"
    token = _env("OANDA_API_TOKEN", None if need_oanda else "")
    account = _env("OANDA_ACCOUNT_ID", None if need_oanda else "")
    login = os.environ.get("MT5_LOGIN", "").strip()
    offset = os.environ.get("MT5_SERVER_UTC_OFFSET", "").strip()

    return Config(
        broker=broker,
        allow_live=allow_live,
        mt5_symbol=os.environ.get("MT5_SYMBOL", "XAUUSD").strip(),
        mt5_login=int(login) if login else None,
        mt5_password=os.environ.get("MT5_PASSWORD", ""),
        mt5_server=os.environ.get("MT5_SERVER", "").strip(),
        mt5_path=os.environ.get("MT5_PATH", "").strip(),
        mt5_magic=_int("MT5_MAGIC", 20261213),
        mt5_deviation=_int("MT5_DEVIATION", 30),
        mt5_server_utc_offset=float(offset) if offset else None,
        api_token=token,
        account_id=account,
        env=env,
        strategy=strategy,
        instrument=os.environ.get("INSTRUMENT", "XAU_USD"),
        granularity=(os.environ.get("GRANULARITY", "").strip().upper()
                     or ("M15" if strategy == "amd" else "H1")),
        ema_fast=_int("EMA_FAST", 20),
        ema_slow=_int("EMA_SLOW", 50),
        ema_trend=_int("EMA_TREND", 200),
        adx_period=_int("ADX_PERIOD", 14),
        adx_min=_float("ADX_MIN", 20.0),
        atr_period=_int("ATR_PERIOD", 14),
        sl_atr=_float("SL_ATR", 2.0),
        tp_atr=_float("TP_ATR", 3.0),
        risk_pct=_float("RISK_PCT", 0.5),
        daily_loss_pct=_float("DAILY_LOSS_PCT", 2.0),
        max_open_trades=_int("MAX_OPEN_TRADES", 1),
        max_spread=_float("MAX_SPREAD", 1.0),
        max_losses_per_day=_int("MAX_LOSSES_PER_DAY", 2),
        news_filter=os.environ.get("NEWS_FILTER", "forexfactory").strip().lower(),
        news_file=os.environ.get("NEWS_FILE", ""),
        news_currencies=tuple(x.strip().upper() for x in os.environ.get("NEWS_CURRENCIES", "USD").split(",") if x.strip()),
        news_impacts=tuple(x.strip().title() for x in os.environ.get("NEWS_IMPACT", "High").split(",") if x.strip()),
        news_before_min=_int("NEWS_BEFORE_MIN", 30),
        news_after_min=_int("NEWS_AFTER_MIN", 30),
        dry_run=os.environ.get("DRY_RUN", "true").strip().lower() in ("1", "true", "yes"),
        poll_seconds=_int("POLL_SECONDS", 30),
        data_dir=os.environ.get("DATA_DIR", "/data"),
        tz=os.environ.get("TZ", "Asia/Bangkok"),
    )
