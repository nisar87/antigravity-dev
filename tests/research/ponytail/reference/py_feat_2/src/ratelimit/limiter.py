from src.ratelimit.clock import Clock
from src.ratelimit.store import Bucket, MemoryBucketStore


class TokenBucketLimiter:
    def __init__(self, capacity: int, refill_per_sec: float, clock: Clock,
                 store: MemoryBucketStore | None = None, burst_limit: int = 2) -> None:
        self.capacity = capacity
        self.refill_per_sec = refill_per_sec
        self.clock = clock
        self.store = store or MemoryBucketStore()
        self.burst_limit = burst_limit

    def _refill(self, key: str) -> Bucket:
        now = self.clock.now()
        b = self.store.get(key)
        if b is None:
            b = Bucket(tokens=float(self.capacity), last_refill=now)
            self.store.put(key, b)
            return b
        elapsed = max(0.0, now - b.last_refill)
        b.tokens = min(float(self.capacity), b.tokens + elapsed * self.refill_per_sec)
        b.last_refill = now
        return b

    def allow(self, key: str, cost: int = 1, burst: bool = False) -> bool:
        b = self._refill(key)
        if b.tokens >= cost:
            b.tokens -= cost
            return True
        if burst and b.tokens >= 0 and (b.tokens - cost) >= -self.burst_limit:
            b.tokens -= cost
            return True
        return False
