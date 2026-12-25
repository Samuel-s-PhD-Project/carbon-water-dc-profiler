"""
A JSON file of key -> value, shared across runs, so that re-running a period, or two
sites in the same grid zone, does not query an API again.

Instances on the same path share one in-memory store. The file is written every
FLUSH_EVERY new entries, at exit and on flush(), not on every set(): rewriting a
multi-MB file per response made long runs spend a third of their time in I/O. A hard
kill loses at most FLUSH_EVERY entries, which the next run fetches again. Processes
sharing a file take turns under a lock and merge each other's entries.
"""

from __future__ import annotations

import atexit
import fcntl
import json
import os
from typing import Any

FLUSH_EVERY = 500


class _Store:
    def __init__(self, path: str):
        self.path = path
        self.data = self._read()
        self.pending = 0
        atexit.register(self.flush)

    def _read(self) -> dict:
        if not os.path.exists(self.path):
            return {}
        with open(self.path, encoding="utf-8") as f:
            return json.load(f)

    def flush(self) -> None:
        if not self.pending:
            return
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        with open(f"{self.path}.lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            merged = self._read()
            merged.update(self.data)
            self.data = merged
            tmp_path = f"{self.path}.{os.getpid()}.tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(self.data, f)
            os.replace(tmp_path, self.path)
        self.pending = 0


_STORES: dict[str, _Store] = {}


class DiskCache:
    def __init__(self, path: str, flush_every: int = FLUSH_EVERY):
        key = os.path.abspath(path)
        if key not in _STORES:
            _STORES[key] = _Store(path)
        self._store = _STORES[key]
        self.flush_every = flush_every

    def get(self, key: str) -> Any:
        return self._store.data.get(key)

    def set(self, key: str, value: Any) -> None:
        self._store.data[key] = value
        self._store.pending += 1
        if self._store.pending >= self.flush_every:
            self._store.flush()

    def flush(self) -> None:
        self._store.flush()
