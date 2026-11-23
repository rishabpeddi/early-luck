"""Process-level guards for the collector service.

- `single_instance`: an OS file lock so two collectors (e.g. auto-start + a manual run) can never poll
  at once and double-spend credits. The lock is released automatically if the process dies.
- `keep_awake`: on Windows, asks the OS not to idle-sleep while the collector runs (the same request
  media players make). It does not change power settings, and closing the lid still sleeps the laptop.
"""

from __future__ import annotations

import os
import sys
from contextlib import contextmanager
from pathlib import Path


class AlreadyRunning(RuntimeError):
    pass


@contextmanager
def single_instance(lock_path: Path):
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(lock_path, "a+")  # noqa: SIM115 - held for the life of the process
    try:
        if sys.platform == "win32":
            import msvcrt

            fh.seek(0)
            try:
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as e:
                raise AlreadyRunning(f"another collector holds {lock_path}") from e
        else:
            import fcntl

            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as e:
                raise AlreadyRunning(f"another collector holds {lock_path}") from e
        fh.seek(0)
        fh.truncate()
        fh.write(str(os.getpid()))
        fh.flush()
        yield
    finally:
        fh.close()


@contextmanager
def keep_awake():
    if sys.platform != "win32":
        yield
        return
    import ctypes

    es_continuous, es_system_required = 0x80000000, 0x00000001
    kernel32 = ctypes.windll.kernel32
    kernel32.SetThreadExecutionState(es_continuous | es_system_required)
    try:
        yield
    finally:
        kernel32.SetThreadExecutionState(es_continuous)
