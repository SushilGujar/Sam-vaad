from __future__ import annotations

import threading
import time
from collections import deque
from typing import Deque, Dict, Tuple

from fastapi import Request

_LOCK = threading.Lock()
_BUCKETS: Dict[Tuple[str, str], Deque[float]] = {}
_MAX_KEYS = 10_000


def extract_client_ip(request: Request) -> str:
    xff = (request.headers.get("x-forwarded-for") or "").strip()
    if xff:
        first = xff.split(",")[0].strip()
        if first:
            return first
    real_ip = (request.headers.get("x-real-ip") or "").strip()
    if real_ip:
        return real_ip
    if request.client and request.client.host:
        return str(request.client.host)
    return "unknown"


def check_rate_limit(
    bucket: str,
    key: str,
    *,
    limit: int,
    window_seconds: int,
) -> Tuple[bool, int]:
    """
    Sliding-window in-memory rate limiter.
    Returns (allowed, retry_after_seconds).
    """
    now = time.monotonic()
    cutoff = now - float(window_seconds)
    k = (bucket, key)
    with _LOCK:
        if len(_BUCKETS) > _MAX_KEYS:
            # Prune expired buckets to bound memory
            stale = [bk for bk, dq in _BUCKETS.items() if not dq or dq[-1] <= cutoff]
            for bk in stale:
                _BUCKETS.pop(bk, None)
        dq = _BUCKETS.get(k)
        if dq is None:
            dq = deque()
            _BUCKETS[k] = dq
        while dq and dq[0] <= cutoff:
            dq.popleft()
        if len(dq) >= limit:
            retry_after = max(1, int(window_seconds - (now - dq[0])) + 1)
            return False, retry_after
        dq.append(now)
        return True, 0


def clear_rate_limits() -> None:
    with _LOCK:
        _BUCKETS.clear()
