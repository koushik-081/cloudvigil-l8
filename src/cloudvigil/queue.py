import time
import uuid
from collections import defaultdict, deque
from typing import Protocol

import redis

QUEUE_KEY = "cloudvigil:runs"


class JobBroker(Protocol):
    def enqueue(self, run_id: str) -> None: ...
    def dequeue(self, timeout_seconds: int = 2) -> str | None: ...
    def check_rate_limit(self, tenant_id: str, limit: int, window_s: int = 60) -> bool: ...
    def ping(self) -> bool: ...


class RedisJobBroker:
    """Combines Layer 5 FIFO job queue with Layer 7 ZSET sliding-window rate limiter."""

    def __init__(self, redis_url: str, queue_key: str = QUEUE_KEY) -> None:
        self.queue_key = queue_key
        self._client = redis.Redis.from_url(redis_url, decode_responses=True)

    def enqueue(self, run_id: str) -> None:
        self._client.lpush(self.queue_key, run_id)

    def dequeue(self, timeout_seconds: int = 2) -> str | None:
        item = self._client.brpop(self.queue_key, timeout=timeout_seconds)
        if item is None:
            return None
        _, run_id = item
        return str(run_id)

    def check_rate_limit(self, tenant_id: str, limit: int, window_s: int = 60) -> bool:
        now = time.time()
        key = f"cloudvigil:rl:{tenant_id}"
        member = f"{now}:{uuid.uuid4().hex[:8]}"
        pipe = self._client.pipeline()
        pipe.zremrangebyscore(key, 0, now - window_s)
        pipe.zcard(key)
        pipe.zadd(key, {member: now})
        pipe.expire(key, window_s + 5)
        _, count, _, _ = pipe.execute()
        if int(count) >= limit:
            self._client.zrem(key, member)
            return False
        return True

    def ping(self) -> bool:
        try:
            return bool(self._client.ping())
        except redis.RedisError:
            return False


class InMemoryJobBroker:
    """Fast offline broker for pytest."""

    def __init__(self, *, healthy: bool = True) -> None:
        self._items: deque[str] = deque()
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._healthy = healthy

    def enqueue(self, run_id: str) -> None:
        self._items.appendleft(run_id)

    def dequeue(self, timeout_seconds: int = 2) -> str | None:
        return self._items.pop() if self._items else None

    def check_rate_limit(self, tenant_id: str, limit: int, window_s: int = 60) -> bool:
        now = time.monotonic()
        bucket = self._hits[tenant_id]
        while bucket and (now - bucket[0]) >= window_s:
            bucket.popleft()
        if len(bucket) >= limit:
            return False
        bucket.append(now)
        return True

    def ping(self) -> bool:
        return self._healthy