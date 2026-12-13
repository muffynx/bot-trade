"""Single-instance lock: a second bot on the same data folder refuses to start.

Prevents the "restarted the PC, opened the bot again, two bots doubled the lot" problem.
The OS releases the lock automatically if the process dies, so no stale-lock cleanup is needed.
"""
from __future__ import annotations

import os
from pathlib import Path


class AlreadyRunning(RuntimeError):
    pass


def acquire(path: str | Path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    f = open(path, "a+")
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        raise AlreadyRunning(f"Another bot is already running with this data folder ({path.parent})")
    f.seek(0)
    f.truncate()
    f.write(str(os.getpid()))
    f.flush()
    return f  # keep a reference for the life of the process
