"""Print a quick status from the journal: python -m bot.status [N]"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from .store import Store


def main() -> None:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 20
    st = Store(Path(os.environ.get("DATA_DIR", "/data")) / "journal.sqlite")
    eq = st.db.execute("SELECT ts, nav, balance, unrealized FROM equity ORDER BY ts DESC LIMIT 1").fetchone()
    print("Last equity :", eq if eq else "-")
    print("Last candle :", st.get("last_candle"))
    print("Killed      :", st.get("killed") == "1")
    hb = Path(os.environ.get("DATA_DIR", "/data")) / "heartbeat"
    print("Heartbeat   :", hb.read_text() if hb.exists() else "-")
    print(f"\nLast {n} events:")
    for ts, kind, data in st.db.execute(
            "SELECT ts, kind, data FROM events ORDER BY id DESC LIMIT ?", (n,)):
        print(f"  {ts}  {kind:<15} {data[:160] if data else ''}")


if __name__ == "__main__":
    main()
