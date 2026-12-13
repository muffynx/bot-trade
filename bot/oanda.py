"""Minimal OANDA v20 REST client (only what the bot needs)."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass

import pandas as pd
import requests

log = logging.getLogger(__name__)


class OandaError(RuntimeError):
    pass


@dataclass
class InstrumentInfo:
    name: str
    display_precision: int
    trade_units_precision: int
    minimum_trade_size: float
    units_step: float | None = None   # MT5: one lot step expressed in units


class OandaClient:
    def __init__(self, host: str, token: str, account_id: str, timeout: float = 15.0):
        self.host = host.rstrip("/")
        self.account_id = account_id
        self.timeout = timeout
        self.s = requests.Session()
        self.s.headers.update({
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept-Datetime-Format": "RFC3339",
        })

    # ---------- low level ----------
    def _req(self, method: str, path: str, retries: int = 3, **kw) -> dict:
        url = f"{self.host}{path}"
        last: Exception | None = None
        for attempt in range(1, retries + 1):
            try:
                r = self.s.request(method, url, timeout=self.timeout, **kw)
                if r.status_code >= 500 or r.status_code == 429:
                    raise OandaError(f"{r.status_code} {r.text[:300]}")
                if r.status_code >= 400:
                    # client errors are not retried
                    raise OandaError(f"{method} {path} -> {r.status_code} {r.text[:500]}")
                return r.json() if r.content else {}
            except (requests.RequestException, OandaError) as e:
                last = e
                if isinstance(e, OandaError) and " -> 4" in str(e):
                    raise
                wait = 2 ** attempt
                log.warning("OANDA request failed (%s/%s): %s; retrying in %ss", attempt, retries, e, wait)
                time.sleep(wait)
        raise OandaError(f"Request failed after {retries} attempts: {last}")

    # ---------- account ----------
    def account_summary(self) -> dict:
        return self._req("GET", f"/v3/accounts/{self.account_id}/summary")["account"]

    def instrument_info(self, instrument: str) -> InstrumentInfo:
        data = self._req("GET", f"/v3/accounts/{self.account_id}/instruments",
                         params={"instruments": instrument})
        i = data["instruments"][0]
        return InstrumentInfo(
            name=i["name"],
            display_precision=int(i["displayPrecision"]),
            trade_units_precision=int(i["tradeUnitsPrecision"]),
            minimum_trade_size=float(i["minimumTradeSize"]),
        )

    def open_trades(self, instrument: str | None = None) -> list[dict]:
        trades = self._req("GET", f"/v3/accounts/{self.account_id}/openTrades")["trades"]
        if instrument:
            trades = [t for t in trades if t["instrument"] == instrument]
        return trades

    def trade(self, trade_id: str) -> dict:
        return self._req("GET", f"/v3/accounts/{self.account_id}/trades/{trade_id}")["trade"]

    def pricing(self, instrument: str) -> tuple[float, float]:
        data = self._req("GET", f"/v3/accounts/{self.account_id}/pricing",
                         params={"instruments": instrument})
        p = data["prices"][0]
        return float(p["bids"][0]["price"]), float(p["asks"][0]["price"])

    # ---------- market data ----------
    def candles(self, instrument: str, granularity: str, count: int = 500,
                from_time: str | None = None, to_time: str | None = None) -> pd.DataFrame:
        params: dict = {"granularity": granularity, "price": "M"}
        if from_time:
            params["from"] = from_time
            if to_time:
                params["to"] = to_time
            else:
                params["count"] = count
        else:
            params["count"] = count
        data = self._req("GET", f"/v3/instruments/{instrument}/candles", params=params)
        rows = [{
            "time": c["time"],
            "open": float(c["mid"]["o"]),
            "high": float(c["mid"]["h"]),
            "low": float(c["mid"]["l"]),
            "close": float(c["mid"]["c"]),
            "volume": int(c["volume"]),
            "complete": bool(c["complete"]),
        } for c in data.get("candles", [])]
        df = pd.DataFrame(rows)
        if not df.empty:
            df["time"] = pd.to_datetime(df["time"], utc=True, format="ISO8601")
        return df

    # ---------- orders ----------
    def market_order(self, instrument: str, units: float, sl: float, tp: float,
                     price_precision: int, units_precision: int) -> dict:
        body = {"order": {
            "type": "MARKET",
            "instrument": instrument,
            "units": f"{units:.{units_precision}f}",
            "timeInForce": "FOK",
            "positionFill": "DEFAULT",
            "stopLossOnFill": {"price": f"{sl:.{price_precision}f}", "timeInForce": "GTC"},
            "takeProfitOnFill": {"price": f"{tp:.{price_precision}f}", "timeInForce": "GTC"},
        }}
        return self._req("POST", f"/v3/accounts/{self.account_id}/orders", json=body, retries=1)

    def close_trade(self, trade_id: str) -> dict:
        return self._req("PUT", f"/v3/accounts/{self.account_id}/trades/{trade_id}/close", retries=1)
