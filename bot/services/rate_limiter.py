from __future__ import annotations

from collections import defaultdict, deque
from datetime import datetime, timedelta


class RateLimiter:
    """Simple in-memory fixed-window limiter per user."""

    def __init__(self, max_requests_per_minute: int):
        self.max_requests_per_minute = max_requests_per_minute
        self._hits: dict[int, deque[datetime]] = defaultdict(deque)

    def allow(self, user_id: int) -> bool:
        now = datetime.utcnow()
        window_start = now - timedelta(minutes=1)
        queue = self._hits[user_id]

        while queue and queue[0] < window_start:
            queue.popleft()

        if len(queue) >= self.max_requests_per_minute:
            return False

        queue.append(now)
        return True
