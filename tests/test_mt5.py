"""MT5 adapter tests against a fake MetaTrader5 module (the real one only runs on Windows)."""
import time
from types import SimpleNamespace as NS

import numpy as np
import pytest

from bot.mt5 import MT5Client
from bot.risk import position_units


class FakeMT5:
    TIMEFRAME_H1, TIMEFRAME_M15 = 16385, 15
    POSITION_TYPE_BUY, POSITION_TYPE_SELL = 0, 1
    ORDER_TYPE_BUY, ORDER_TYPE_SELL = 0, 1
    TRADE_ACTION_DEAL = 1
    ORDER_TIME_GTC = 0
    ORDER_FILLING_FOK, ORDER_FILLING_IOC, ORDER_FILLING_RETURN = 0, 1, 2

    def __init__(self, trade_mode=0, contract=100.0, server_offset_h=2, algo=True):
        self.trade_mode, self.contract, self.off, self.algo = trade_mode, contract, server_offset_h, algo
        self.sent, self.positions, self.deals = [], [], {}
        self.now_server = time.time() + server_offset_h * 3600

    def initialize(self, **kw): self.init_kw = kw; return True
    def shutdown(self): pass
    def last_error(self): return (0, "ok")
    def account_info(self):
        return NS(login=123, trade_mode=self.trade_mode, server="Demo-Server", currency="USD",
                  equity=2010.0, balance=2000.0, profit=10.0, margin=45.0)
    def terminal_info(self): return NS(trade_allowed=self.algo, connected=True)
    def symbol_select(self, s, on): return s == "XAUUSD"
    def symbol_info(self, s):
        # gold: tick size 0.01, tick value = contract * 0.01 USD per lot
        return NS(digits=2, trade_tick_size=0.01, trade_tick_value=self.contract * 0.01,
                  trade_tick_value_loss=self.contract * 0.01, volume_min=0.01, volume_max=50.0,
                  volume_step=0.01, filling_mode=2, trade_contract_size=self.contract)
    def symbol_info_tick(self, s): return NS(time=int(self.now_server), bid=4300.10, ask=4300.40)
    def copy_rates_from_pos(self, s, tf, start, n):
        t0 = int(self.now_server // 3600 * 3600) - (n - 1) * 3600
        arr = np.zeros(n, dtype=[("time", "i8"), ("open", "f8"), ("high", "f8"), ("low", "f8"),
                                 ("close", "f8"), ("tick_volume", "i8"), ("spread", "i4"), ("real_volume", "i8")])
        arr["time"] = t0 + np.arange(n) * 3600
        arr["open"] = arr["close"] = 4300.0
        arr["high"], arr["low"] = 4305.0, 4295.0
        return arr
    def positions_get(self, symbol=None): return tuple(self.positions)
    def order_send(self, req):
        self.sent.append(req)
        return NS(retcode=10009, volume=req["volume"], price=req["price"], order=555, comment="done")
    def history_deals_get(self, position=None): return self.deals.get(position, ())


def client(**kw):
    return MT5Client("XAUUSD", mt5_module=FakeMT5(**kw))


def test_refuses_real_account_without_allow_live():
    with pytest.raises(SystemExit):
        client(trade_mode=2)
    MT5Client("XAUUSD", mt5_module=FakeMT5(trade_mode=2), allow_live=True)


def test_unknown_symbol_is_explained():
    with pytest.raises(Exception, match="MT5_SYMBOL"):
        MT5Client("GOLD", mt5_module=FakeMT5())


def test_detects_server_offset_and_converts_bar_times():
    c = client(server_offset_h=3)
    assert c.server_offset_h == 3
    df = c.candles(None, "H1", count=10)
    assert df["complete"].tolist() == [True] * 9 + [False]
    # last bar time should be within the current UTC hour (not 3h ahead)
    assert abs(df["time"].iloc[-1].timestamp() - time.time()) < 3600


@pytest.mark.parametrize("contract", [100.0, 10.0, 1.0])
def test_lot_conversion_is_broker_independent(contract):
    c = client(contract=contract)
    info = c.instrument_info()
    # risk $10 with SL $40 away -> 0.25 oz
    units = position_units(2000, 0.5, 40.0, info.trade_units_precision, info.minimum_trade_size,
                           info.units_step)
    lots = c.units_to_lots(units)
    assert lots * contract * 40.0 <= 10.0 + 1e-9          # never risks more than $10
    if contract == 100.0:
        assert units == 0                                 # min 0.01 lot = 1 oz -> $40 risk: too big, skip
    if contract == 1.0:
        assert lots == pytest.approx(0.25)


def test_market_order_request():
    c = client(contract=1.0)
    resp = c.market_order(None, -0.25, 4340.123, 4240.456, 2)
    req = c.mt5.sent[-1]
    assert req["type"] == FakeMT5.ORDER_TYPE_SELL and req["price"] == 4300.10
    assert req["volume"] == pytest.approx(0.25) and req["sl"] == 4340.12 and req["magic"] == c.magic
    assert req["type_filling"] == FakeMT5.ORDER_FILLING_IOC
    assert resp["orderFillTransaction"]["tradeOpened"]["tradeID"] == "555"


def test_open_trades_only_bot_magic_and_closed_trade_summary():
    c = client(contract=100.0)
    t = int(c.mt5.now_server)
    c.mt5.positions = [
        NS(ticket=1, type=0, magic=c.magic, volume=0.02, price_open=4290.0, sl=4250.0, tp=4350.0,
           profit=20.0, swap=-1.0, time=t),
        NS(ticket=2, type=1, magic=999, volume=1.0, price_open=4310.0, sl=0, tp=0, profit=0, swap=0, time=t),
    ]
    ot = c.open_trades()
    assert [x["id"] for x in ot] == ["1"] and float(ot[0]["currentUnits"]) == pytest.approx(2.0)
    assert ot[0]["stopLossOrder"]["price"] == "4250.0"
    c.mt5.positions = []
    c.mt5.deals[1] = (
        NS(type=0, entry=0, volume=0.02, price=4290.0, profit=0.0, commission=-0.1, swap=0.0, fee=0, time=t - 7200),
        NS(type=1, entry=1, volume=0.02, price=4250.0, profit=-80.0, commission=-0.1, swap=-1.5, fee=0, time=t),
    )
    tr = c.trade("1")
    assert tr["state"] == "CLOSED" and float(tr["realizedPL"]) == pytest.approx(-80.2)
    assert float(tr["financing"]) == -1.5 and float(tr["averageClosePrice"]) == 4250.0
    assert tr["closeTime"] < tr["closeTime"].replace("+00:00", "+00:01")  # ISO string, UTC


def test_cent_account_with_zero_tick_value_while_market_closed():
    """HFM XAUUSDc on the weekend: contract 1 oz, tick value shown as 0, account in US cents."""
    fake = FakeMT5(contract=1.0)
    fake.account_info = lambda: NS(login=1, trade_mode=0, server="HFMarketsGlobal-Live15", currency="USC",
                                   equity=10_000.0, balance=10_000.0, profit=0.0, margin=0.0)
    base = fake.symbol_info
    fake.symbol_info = lambda s: NS(**{**base(s).__dict__, "trade_tick_value": 0, "trade_tick_value_loss": 0,
                                       "trade_tick_size": 0.0, "point": 0.01, "currency_profit": "USD"})
    c = MT5Client("XAUUSD", mt5_module=fake)
    assert c.value_per_lot() == 100.0              # 1 lot = 1 oz = 100 US cents per $1 move
    info = c.instrument_info()
    # $100 account = 10,000 USC, risk 0.5% = 50 USC, SL $40 away
    units = position_units(10_000, 0.5, 40.0, info.trade_units_precision, info.minimum_trade_size, info.units_step)
    assert c.units_to_lots(units) == pytest.approx(0.01)   # 0.01 lot -> 40 USC risk (= $0.40)
