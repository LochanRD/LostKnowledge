"""Single-instance lock so two `lk sync` runs (e.g. a cron job and a manual run) never overlap."""

from __future__ import annotations

import os
from contextlib import contextmanager
from pathlib import Path


class AlreadyRunning(RuntimeError):
    pass


@contextmanager
def sync_lock(home: Path):
    path = home / "sync.lock"
    fh = open(path, "a+")
    try:
        try:
            import fcntl

            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except ImportError:  # Windows
            import msvcrt

            try:
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as e:
                raise AlreadyRunning(str(path)) from e
        except BlockingIOError as e:
            raise AlreadyRunning(str(path)) from e
        fh.seek(0)
        fh.truncate()
        fh.write(str(os.getpid()))
        fh.flush()
        yield
    finally:
        fh.close()
