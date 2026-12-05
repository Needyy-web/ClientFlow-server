"""Small in-memory rate limiter for sensitive authentication endpoints."""

import threading
import time
from collections import deque

from fastapi import HTTPException, Request


class SlidingWindowLimiter:
    def __init__(self) -> None:
        self._events: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def hit(self, key: str, limit: int, window_seconds: int) -> int:
        """Record an attempt and return 0 when allowed or retry-after seconds."""

        now = time.monotonic()
        with self._lock:
            events = self._events.setdefault(key, deque())
            cutoff = now - window_seconds
            while events and events[0] <= cutoff:
                events.popleft()

            if len(events) >= limit:
                return max(1, int(window_seconds - (now - events[0])) + 1)

            events.append(now)
            if len(self._events) > 10_000:
                self._purge(cutoff)
            return 0

    def reset(self, key: str) -> None:
        with self._lock:
            self._events.pop(key, None)

    def _purge(self, cutoff: float) -> None:
        empty_keys = [
            key
            for key, events in self._events.items()
            if not events or events[-1] <= cutoff
        ]
        for key in empty_keys:
            self._events.pop(key, None)


limiter = SlidingWindowLimiter()


def client_ip(request: Request) -> str:
    if request.client is None:
        return "unknown"
    return request.client.host


def enforce(
    key: str,
    *,
    limit: int,
    window_seconds: int,
) -> None:
    retry_after = limiter.hit(key, limit, window_seconds)
    if retry_after:
        raise HTTPException(
            status_code=429,
            detail="Too many requests. Try again later.",
            headers={"Retry-After": str(retry_after)},
        )


def reject_if_limited(key: str, *, limit: int, window_seconds: int) -> None:
    enforce(key, limit=limit, window_seconds=window_seconds)
