"""Read-only web dashboard. Run: python -m bot.dashboard

Reads $DATA_DIR/journal.sqlite in read-only mode; it cannot place or close trades.
Optional HTTP basic auth: set DASHBOARD_PASSWORD (user: DASHBOARD_USER, default "admin").
Intended to be reached through an SSH tunnel; docker-compose binds it to 127.0.0.1 only.
"""
from __future__ import annotations

import base64
import hmac
import json
import logging
import os
import sqlite3
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from zoneinfo import ZoneInfo

log = logging.getLogger("dashboard")
STATIC = Path(__file__).parent / "static" / "dashboard.html"


def _kv(db, k, default=None):
    row = db.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
    if not row:
        return default
    try:
        return json.loads(row[0])
    except (TypeError, ValueError):
        return row[0]


def build_summary(data_dir: str | Path, tz_name: str = "Asia/Bangkok") -> dict:
    data_dir = Path(data_dir)
    path = data_dir / "journal.sqlite"
    if not path.exists():
        return {"error": "ยังไม่มีข้อมูล — บอทยังไม่เคยรัน หรือ DATA_DIR ไม่ถูก"}
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        tz = ZoneInfo(tz_name)
        meta = _kv(db, "meta", {}) or {}
        live = _kv(db, "live", {}) or {}

        hb_file = data_dir / "heartbeat"
        hb_age = int(time.time()) - int(hb_file.read_text()) if hb_file.exists() else None

        today = datetime.now(tz).strftime("%Y-%m-%d")
        row = db.execute("SELECT start_nav FROM daily WHERE day=?", (today,)).fetchone()
        start_nav = float(row[0]) if row else None
        nav = live.get("nav")
        day_pnl = (nav - start_nav) if (nav is not None and start_nav) else None

        eq = db.execute("SELECT ts, nav FROM equity ORDER BY ts").fetchall()
        step = max(1, len(eq) // 1500)
        equity = [{"t": t, "nav": n} for t, n in eq[::step]]
        if eq and (not equity or equity[-1]["t"] != eq[-1][0]):
            equity.append({"t": eq[-1][0], "nav": eq[-1][1]})

        closed = [dict(zip(("id", "instrument", "units", "open_time", "open_price", "close_time",
                            "close_price", "realized_pl", "financing"), r))
                  for r in db.execute("SELECT * FROM trades ORDER BY close_time DESC LIMIT 200")]
        pls = [c["realized_pl"] + (c["financing"] or 0) for c in closed]
        wins = [x for x in pls if x > 0]
        losses = [x for x in pls if x <= 0]
        stats = {
            "count": len(pls),
            "win_rate": (len(wins) / len(pls) * 100) if pls else None,
            "net": sum(pls) if pls else 0.0,
            "profit_factor": (sum(wins) / abs(sum(losses))) if losses and sum(losses) != 0 else None,
            "avg_win": (sum(wins) / len(wins)) if wins else None,
            "avg_loss": (sum(losses) / len(losses)) if losses else None,
        }

        events = [{"ts": ts, "kind": k, "data": json.loads(d) if d else {}}
                  for ts, k, d in db.execute(
                      "SELECT ts, kind, data FROM events ORDER BY id DESC LIMIT 60")]
        daily = [{"day": d, "start_nav": s} for d, s in db.execute(
            "SELECT day, start_nav FROM daily ORDER BY day DESC LIMIT 30")]

        return {
            "guards": _kv(db, "guards", {}) or {},
            "meta": meta,
            "live": live,
            "status": {
                "heartbeat_age": hb_age,
                "healthy": hb_age is not None and hb_age < 300,
                "killed": _kv(db, "killed") in ("1", 1),
                "last_candle": _kv(db, "last_candle"),
            },
            "today": {"day": today, "start_nav": start_nav, "pnl": day_pnl,
                      "pnl_pct": (day_pnl / start_nav * 100) if day_pnl is not None else None,
                      "limit_pct": meta.get("daily_loss_pct")},
            "equity": equity,
            "chart": _kv(db, "chart", []) or [],
            "closed_trades": closed[:50],
            "stats": stats,
            "events": events,
            "daily": daily,
            "server_time": datetime.now(tz).isoformat(timespec="seconds"),
        }
    finally:
        db.close()


class Handler(BaseHTTPRequestHandler):
    data_dir = "/data"
    tz = "Asia/Bangkok"
    user = "admin"
    password = ""

    def log_message(self, fmt, *args):
        log.info("%s %s", self.address_string(), fmt % args)

    def _authorized(self) -> bool:
        if not self.password:
            return True
        hdr = self.headers.get("Authorization", "")
        if not hdr.startswith("Basic "):
            return False
        try:
            u, _, pw = base64.b64decode(hdr[6:]).decode().partition(":")
        except Exception:
            return False
        return hmac.compare_digest(u, self.user) and hmac.compare_digest(pw, self.password)

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; script-src 'self' 'unsafe-inline'; "
                         "style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        if self.path == "/healthz":
            return self._send(200, b"ok", "text/plain")
        if not self._authorized():
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="xau-bot"')
            self.end_headers()
            return
        if self.path in ("/", "/index.html"):
            return self._send(200, STATIC.read_bytes(), "text/html; charset=utf-8")
        if self.path == "/static/chart.umd.js":
            return self._send(200, (STATIC.parent / "chart.umd.js").read_bytes(),
                              "application/javascript; charset=utf-8")
        if self.path.startswith("/api/summary"):
            try:
                body = json.dumps(build_summary(self.data_dir, self.tz), default=str).encode()
                return self._send(200, body, "application/json")
            except Exception as e:  # surface DB errors to the page instead of a blank screen
                log.exception("summary failed")
                return self._send(500, json.dumps({"error": str(e)}).encode(), "application/json")
        self._send(404, b"not found", "text/plain")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    Handler.data_dir = os.environ.get("DATA_DIR", "/data")
    Handler.tz = os.environ.get("TZ", "Asia/Bangkok")
    Handler.user = os.environ.get("DASHBOARD_USER", "admin")
    Handler.password = os.environ.get("DASHBOARD_PASSWORD", "")
    host = os.environ.get("DASHBOARD_HOST", "0.0.0.0")
    port = int(os.environ.get("DASHBOARD_PORT", "8080"))
    if not Handler.password:
        log.warning("DASHBOARD_PASSWORD not set: no login required (keep it behind an SSH tunnel)")
    log.info("Dashboard on http://%s:%s (data: %s)", host, port, Handler.data_dir)
    ThreadingHTTPServer((host, port), Handler).serve_forever()


if __name__ == "__main__":
    main()
