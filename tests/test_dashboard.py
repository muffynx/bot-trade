import base64
import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from bot import dashboard, demo
from bot.main import snapshot, sync_closed_trades
from bot.store import Store


@pytest.fixture
def demo_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    demo.main()
    return tmp_path


def test_summary_from_demo(demo_dir):
    s = dashboard.build_summary(demo_dir)
    assert "error" not in s
    assert s["status"]["healthy"] is True
    assert len(s["chart"]) == 200 and {"c", "ef", "es", "et", "adx", "sig"} <= set(s["chart"][0])
    assert s["stats"]["count"] == len(s["closed_trades"]) > 0
    assert s["live"]["open_trades"][0]["sl"] < s["live"]["open_trades"][0]["price"]


def test_summary_without_db(tmp_path):
    assert "error" in dashboard.build_summary(tmp_path)


def test_dashboard_db_is_read_only(demo_dir):
    import sqlite3
    db = sqlite3.connect(f"file:{demo_dir / 'journal.sqlite'}?mode=ro", uri=True)
    with pytest.raises(sqlite3.OperationalError):
        db.execute("DELETE FROM events")


class FakeApi:
    def __init__(self, closed):
        self.closed = closed

    def trade(self, tid):
        return self.closed[tid]


def test_sync_records_trades_closed_at_broker(tmp_path):
    st = Store(tmp_path / "j.sqlite")
    sync_closed_trades(FakeApi({}), st, [{"id": "7"}, {"id": "8"}])
    closed7 = {"id": "7", "state": "CLOSED", "instrument": "XAU_USD", "initialUnits": "2",
               "openTime": "2026-12-01T00:00:00Z", "price": "2600", "closeTime": "2026-12-01T05:00:00Z",
               "averageClosePrice": "2630", "realizedPL": "60", "financing": "-0.5"}
    sync_closed_trades(FakeApi({"7": closed7}), st, [{"id": "8"}])
    rows = st.db.execute("SELECT id, realized_pl, financing FROM trades").fetchall()
    assert rows == [("7", 60.0, -0.5)]
    assert json.loads(st.get("open_ids")) == ["8"]


def test_snapshot_shape(tmp_path):
    st = Store(tmp_path / "j.sqlite")
    snapshot(st, {"NAV": "1000", "balance": "990", "unrealizedPL": "10", "currency": "USD"},
             [{"id": "1", "currentUnits": "-2", "price": "2650.5", "unrealizedPL": "10",
               "stopLossOrder": {"price": "2680"}, "openTime": "x"}])
    live = json.loads(st.get("live"))
    assert live["open_trades"][0] == {"id": "1", "units": -2.0, "lots": None, "price": 2650.5, "open_time": "x",
                                      "unrealized": 10.0, "sl": 2680.0, "tp": None}


def test_http_auth_and_pages(demo_dir):
    dashboard.Handler.data_dir = str(demo_dir)
    dashboard.Handler.password = "s3cret"
    srv = ThreadingHTTPServer(("127.0.0.1", 0), dashboard.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        assert urllib.request.urlopen(base + "/healthz").read() == b"ok"
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(base + "/api/summary")
        assert e.value.code == 401
        auth = "Basic " + base64.b64encode(b"admin:s3cret").decode()
        for path in ("/", "/api/summary", "/static/chart.umd.js"):
            r = urllib.request.urlopen(urllib.request.Request(base + path, headers={"Authorization": auth}))
            assert r.status == 200
    finally:
        srv.shutdown()
        dashboard.Handler.password = ""
