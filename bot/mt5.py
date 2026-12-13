"""MetaTrader 5 adapter (Windows only) with the same interface as OandaClient.

Works with any broker that offers MT5. The MT5 terminal must be installed and
"Algo Trading" enabled. Python talks to the running terminal through the official
`MetaTrader5` package.

Units
-----
The rest of the bot sizes positions in "units" = account currency gained per 1.0
price move (for XAUUSD on a USD account that is exactly troy ounces). MT5 trades in
lots whose size differs per broker (100 oz, 10 oz, 1 oz ...), so the adapter reads
tick value / tick size from the broker and converts:  lots = units / value_per_lot.

Times
-----
MT5 bar and deal times are in the broker's SERVER time (often UTC+2/+3). The
adapter detects the offset from a fresh tick, or uses MT5_SERVER_UTC_OFFSET.
"""
from __future__ import annotations

import logging
import math
import time
from datetime import datetime, timezone

import pandas as pd

from .oanda import InstrumentInfo

log = logging.getLogger(__name__)

TIMEFRAMES = {"M1": "TIMEFRAME_M1", "M5": "TIMEFRAME_M5", "M15": "TIMEFRAME_M15",
              "M30": "TIMEFRAME_M30", "H1": "TIMEFRAME_H1", "H4": "TIMEFRAME_H4", "D": "TIMEFRAME_D1",
              "D1": "TIMEFRAME_D1"}
RETCODE_DONE = (10008, 10009)          # placed, done
ACCOUNT_TRADE_MODE = {0: "demo", 1: "contest", 2: "real"}
DEAL_ENTRY_IN, DEAL_ENTRY_OUT, DEAL_ENTRY_INOUT, DEAL_ENTRY_OUT_BY = 0, 1, 2, 3
SYMBOL_FILLING_FOK, SYMBOL_FILLING_IOC = 1, 2


class MT5Error(RuntimeError):
    pass


class MT5Client:
    def __init__(self, symbol: str, login: int | None = None, password: str = "", server: str = "",
                 path: str = "", magic: int = 20261213, deviation: int = 30,
                 server_utc_offset: float | None = None, allow_live: bool = False, mt5_module=None):
        if mt5_module is None:
            try:
                import MetaTrader5 as mt5_module  # noqa: N813
            except ImportError as e:
                raise SystemExit("The MetaTrader5 package is not installed. It only runs on Windows: "
                                 "pip install MetaTrader5") from e
        self.mt5 = mt5_module
        self.symbol = symbol
        self.magic = magic
        self.deviation = deviation
        self._login, self._password, self._server, self._path = login, password, server, path
        self._offset_override = server_utc_offset
        self.server_offset_h: float = server_utc_offset or 0.0
        self.allow_live = allow_live
        self.env_label = "?"
        self._connect()

    # ---------- connection ----------
    def _connect(self) -> None:
        kw = {}
        if self._path:
            kw["path"] = self._path
        if self._login:
            kw.update(login=int(self._login), password=self._password, server=self._server)
        if not self.mt5.initialize(**kw):
            raise MT5Error(f"MT5 initialize failed: {self.mt5.last_error()}  "
                           "(is the MT5 terminal installed and logged in?)")
        acct = self.mt5.account_info()
        if acct is None:
            raise MT5Error(f"No MT5 account: {self.mt5.last_error()}")
        self.env_label = ACCOUNT_TRADE_MODE.get(int(acct.trade_mode), "real")
        if self.env_label != "demo" and not self.allow_live:
            self.mt5.shutdown()
            raise SystemExit(f"MT5 account {acct.login} on {acct.server} is a {self.env_label.upper()} "
                             "account. Refusing to start: set ALLOW_LIVE=yes after testing on demo.")
        term = self.mt5.terminal_info()
        if term is not None and not getattr(term, "trade_allowed", True):
            log.warning("MT5 'Algo Trading' is OFF in the terminal: orders will be rejected (retcode 10027). "
                        "Click the Algo Trading button in MT5.")
        if not self.mt5.symbol_select(self.symbol, True):
            raise MT5Error(f"Symbol {self.symbol!r} not found at this broker. Check the name in Market Watch "
                           "(e.g. XAUUSD, XAUUSD.m, GOLD) and set MT5_SYMBOL.")
        self._detect_offset()
        log.info("MT5 connected: account %s (%s) server=%s currency=%s symbol=%s server_utc_offset=%+gh",
                 acct.login, self.env_label, acct.server, acct.currency, self.symbol, self.server_offset_h)

    def _ensure(self) -> None:
        if self.mt5.terminal_info() is None or self.mt5.account_info() is None:
            log.warning("MT5 connection lost, reconnecting")
            self.mt5.shutdown()
            self._connect()

    def _detect_offset(self) -> None:
        if self._offset_override is not None:
            self.server_offset_h = float(self._offset_override)
            return
        tick = self.mt5.symbol_info_tick(self.symbol)
        if tick is None:
            return
        diff = float(tick.time) - time.time()
        hours = round(diff / 3600)
        if -12 <= hours <= 14 and abs(diff - hours * 3600) < 600:   # tick is fresh
            self.server_offset_h = float(hours)
        else:
            log.warning("Could not detect MT5 server time offset (market closed?): using %+gh. "
                        "Set MT5_SERVER_UTC_OFFSET to be exact.", self.server_offset_h)

    def _to_utc(self, server_ts: float) -> datetime:
        return datetime.fromtimestamp(float(server_ts) - self.server_offset_h * 3600, tz=timezone.utc)

    # ---------- helpers ----------
    def _sym(self):
        info = self.mt5.symbol_info(self.symbol)
        if info is None:
            raise MT5Error(f"symbol_info({self.symbol}) failed: {self.mt5.last_error()}")
        return info

    def value_per_lot(self, info=None) -> float:
        """Account currency per 1.0 price move per 1 lot (conservative: uses the loss tick value)."""
        info = info or self._sym()
        tick_value = float(getattr(info, "trade_tick_value_loss", 0) or info.trade_tick_value or 0)
        tick_size = float(info.trade_tick_size or getattr(info, "point", 0) or 0)
        if tick_value and tick_size:
            return tick_value / tick_size
        # Some brokers report tick value 0 while the market is closed: derive it from the contract
        acct = self.mt5.account_info()
        acct_ccy = (getattr(acct, "currency", "") or "").upper()
        profit_ccy = (getattr(info, "currency_profit", "") or "USD").upper()
        contract = float(getattr(info, "trade_contract_size", 0) or 0)
        factor = {(profit_ccy, profit_ccy): 1.0, ("USD", "USC"): 100.0}.get((profit_ccy, acct_ccy))
        if not contract or factor is None:
            raise MT5Error(f"Broker did not report tick value for {self.symbol} and it cannot be derived "
                           f"(profit {profit_ccy}, account {acct_ccy}); try again when the market is open")
        if not getattr(self, "_warned_tick", False):
            log.warning("Tick value not reported (market closed?): using contract size %g x %g", contract, factor)
            self._warned_tick = True
        return contract * factor

    def units_to_lots(self, units: float, info=None) -> float:
        info = info or self._sym()
        step = float(info.volume_step)
        lots = math.floor(abs(units) / self.value_per_lot(info) / step + 1e-9) * step
        lots = min(lots, float(info.volume_max))
        return round(lots, 8)

    def _filling(self, info) -> int:
        mode = int(getattr(info, "filling_mode", 0))
        if mode & SYMBOL_FILLING_FOK:
            return self.mt5.ORDER_FILLING_FOK
        if mode & SYMBOL_FILLING_IOC:
            return self.mt5.ORDER_FILLING_IOC
        return self.mt5.ORDER_FILLING_RETURN

    def _positions(self):
        ps = self.mt5.positions_get(symbol=self.symbol) or ()
        return [p for p in ps if int(p.magic) == self.magic]

    # ---------- interface used by the bot ----------
    def account_summary(self) -> dict:
        self._ensure()
        a = self.mt5.account_info()
        return {"NAV": a.equity, "balance": a.balance, "unrealizedPL": a.profit,
                "marginUsed": a.margin, "currency": a.currency}

    def instrument_info(self, instrument: str | None = None) -> InstrumentInfo:
        info = self._sym()
        vpl = self.value_per_lot(info)
        return InstrumentInfo(
            name=self.symbol,
            display_precision=int(info.digits),
            trade_units_precision=8,
            minimum_trade_size=float(info.volume_min) * vpl,
            units_step=float(info.volume_step) * vpl,
        )

    def pricing(self, instrument: str | None = None) -> tuple[float, float]:
        t = self.mt5.symbol_info_tick(self.symbol)
        if t is None:
            raise MT5Error(f"No tick for {self.symbol}: {self.mt5.last_error()}")
        return float(t.bid), float(t.ask)

    def candles(self, instrument: str | None, granularity: str, count: int = 500, **_) -> pd.DataFrame:
        self._ensure()
        tf = getattr(self.mt5, TIMEFRAMES[granularity.upper()])
        rates = self.mt5.copy_rates_from_pos(self.symbol, tf, 0, int(count))
        if rates is None or len(rates) == 0:
            raise MT5Error(f"No bars for {self.symbol} {granularity}: {self.mt5.last_error()}")
        df = pd.DataFrame(rates)
        df["time"] = pd.to_datetime(df["time"].astype("int64") - int(self.server_offset_h * 3600),
                                    unit="s", utc=True)
        df = df.rename(columns={"tick_volume": "volume"})[["time", "open", "high", "low", "close", "volume"]]
        df["complete"] = True
        df.loc[df.index[-1], "complete"] = False   # position 0 = the bar still forming
        return df

    def open_trades(self, instrument: str | None = None) -> list[dict]:
        self._ensure()
        vpl = self.value_per_lot()
        out = []
        for p in self._positions():
            sign = 1 if int(p.type) == self.mt5.POSITION_TYPE_BUY else -1
            out.append({
                "id": str(p.ticket),
                "instrument": self.symbol,
                "currentUnits": str(sign * float(p.volume) * vpl),
                "lots": float(p.volume),
                "price": str(p.price_open),
                "openTime": self._to_utc(p.time).isoformat(),
                "unrealizedPL": str(float(p.profit) + float(p.swap)),
                "stopLossOrder": {"price": str(p.sl)} if p.sl else None,
                "takeProfitOrder": {"price": str(p.tp)} if p.tp else None,
            })
        return out

    def market_order(self, instrument: str | None, units: float, sl: float, tp: float,
                     price_precision: int, units_precision: int = 0) -> dict:
        self._ensure()
        info = self._sym()
        lots = self.units_to_lots(units, info)
        if lots < float(info.volume_min):
            return {"orderRejectTransaction": {"reason": f"lots {lots} < minimum {info.volume_min}"}}
        bid, ask = self.pricing()
        buy = units > 0
        req = {
            "action": self.mt5.TRADE_ACTION_DEAL,
            "symbol": self.symbol,
            "volume": lots,
            "type": self.mt5.ORDER_TYPE_BUY if buy else self.mt5.ORDER_TYPE_SELL,
            "price": ask if buy else bid,
            "sl": round(sl, price_precision),
            "tp": round(tp, price_precision),
            "deviation": self.deviation,
            "magic": self.magic,
            "comment": "xau-bot",
            "type_time": self.mt5.ORDER_TIME_GTC,
            "type_filling": self._filling(info),
        }
        res = self.mt5.order_send(req)
        if res is None:
            raise MT5Error(f"order_send returned None: {self.mt5.last_error()}")
        if int(res.retcode) not in RETCODE_DONE:
            return {"orderRejectTransaction": {"retcode": int(res.retcode), "comment": res.comment,
                                               "request": req}}
        vpl = self.value_per_lot(info)
        return {"orderFillTransaction": {
            "units": (1 if buy else -1) * float(res.volume) * vpl,
            "lots": float(res.volume),
            "price": float(res.price),
            "tradeOpened": {"tradeID": str(res.order)},
        }}

    def close_trade(self, trade_id: str) -> dict:
        self._ensure()
        pos = [p for p in self._positions() if str(p.ticket) == str(trade_id)]
        if not pos:
            return {"note": f"position {trade_id} already closed"}
        p = pos[0]
        bid, ask = self.pricing()
        is_buy = int(p.type) == self.mt5.POSITION_TYPE_BUY
        req = {
            "action": self.mt5.TRADE_ACTION_DEAL,
            "symbol": self.symbol,
            "position": int(p.ticket),
            "volume": float(p.volume),
            "type": self.mt5.ORDER_TYPE_SELL if is_buy else self.mt5.ORDER_TYPE_BUY,
            "price": bid if is_buy else ask,
            "deviation": self.deviation,
            "magic": self.magic,
            "comment": "xau-bot close",
            "type_time": self.mt5.ORDER_TIME_GTC,
            "type_filling": self._filling(self._sym()),
        }
        res = self.mt5.order_send(req)
        if res is None or int(res.retcode) not in RETCODE_DONE:
            raise MT5Error(f"close {trade_id} failed: {getattr(res, 'retcode', None)} "
                           f"{getattr(res, 'comment', self.mt5.last_error())}")
        return {"closed": trade_id, "price": float(res.price)}

    def trade(self, trade_id: str) -> dict:
        """Closed-position summary in the same shape as an OANDA trade."""
        deals = self.mt5.history_deals_get(position=int(trade_id)) or ()
        if not deals:
            return {"id": str(trade_id), "state": "UNKNOWN"}
        vpl = self.value_per_lot()
        ins = [d for d in deals if int(d.entry) == DEAL_ENTRY_IN]
        outs = [d for d in deals if int(d.entry) in (DEAL_ENTRY_OUT, DEAL_ENTRY_INOUT, DEAL_ENTRY_OUT_BY)]
        still_open = any(str(p.ticket) == str(trade_id) for p in self._positions())
        first = ins[0] if ins else deals[0]
        sign = 1 if int(first.type) == 0 else -1          # DEAL_TYPE_BUY = 0
        pl = sum(float(d.profit) + float(d.commission) + float(getattr(d, "fee", 0) or 0) for d in deals)
        swap = sum(float(d.swap) for d in deals)
        out_vol = sum(float(d.volume) for d in outs)
        avg_close = (sum(float(d.price) * float(d.volume) for d in outs) / out_vol) if out_vol else None
        return {
            "id": str(trade_id),
            "state": "OPEN" if still_open or not outs else "CLOSED",
            "instrument": self.symbol,
            "initialUnits": str(sign * float(first.volume) * vpl),
            "price": str(first.price),
            "openTime": self._to_utc(first.time).isoformat(),
            "closeTime": self._to_utc(outs[-1].time).isoformat() if outs else None,
            "averageClosePrice": str(avg_close) if avg_close is not None else None,
            "realizedPL": str(pl),
            "financing": str(swap),
        }

    def history(self, granularity: str, since: str, max_bars: int = 200_000) -> pd.DataFrame:
        """Bars from `since` (UTC date) up to now, for backtests. Limited by the terminal's
        'Max bars in chart' setting (Tools > Options > Charts)."""
        df = None
        for n in (max_bars, 100_000, 50_000, 20_000, 5_000):   # terminal may hold fewer bars
            try:
                df = self.candles(None, granularity, count=n)
                break
            except MT5Error:
                continue
        if df is None:
            raise MT5Error(f"Could not load history for {self.symbol} {granularity}")
        df = df[df["complete"] & (df["time"] >= pd.Timestamp(since, tz="UTC"))]
        return df.reset_index(drop=True)
