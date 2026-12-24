"""Slows down password guessing. Kept in memory: the app runs as exactly one process."""
import time
from collections import defaultdict
from threading import Lock

WINDOW = 15 * 60
PER_DEVICE = 5    # wrong passwords for one account from one address
PER_ACCOUNT = 30  # from everywhere together, so one stranger cannot easily lock the owner out

_tries = defaultdict(list)
_lock = Lock()


def _recent(key) -> list:
    cutoff = time.monotonic() - WINDOW
    kept = [at for at in _tries.get(key, ()) if at > cutoff]
    if kept:
        _tries[key] = kept
    else:
        _tries.pop(key, None)
    return kept


def minutes_to_wait(account: str, address: str) -> int:
    """0 when another try is allowed."""
    account = account.strip().lower()
    with _lock:
        waits = [recent[-limit] + WINDOW - time.monotonic()
                 for key, limit in (((account, address), PER_DEVICE), ((account, None), PER_ACCOUNT))
                 if len(recent := _recent(key)) >= limit]
    return max((int(wait // 60) + 1 for wait in waits), default=0)


def failed(account: str, address: str) -> None:
    account = account.strip().lower()
    with _lock:
        if len(_tries) > 5000:
            for key in list(_tries):
                _recent(key)
        for key in ((account, address), (account, None)):
            _tries[key] = _recent(key) + [time.monotonic()]


def clear(account: str) -> None:
    account = account.strip().lower()
    with _lock:
        for key in [key for key in _tries if key[0] == account]:
            del _tries[key]
