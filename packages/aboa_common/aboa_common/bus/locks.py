"""Redis leases: the single-runner lock per workflow (``SET wf:{id}:lock <token> NX PX``,
LLD section 8) and the scheduler's leader lease.

Renew and release are compare-and-set Lua scripts, so a worker can never extend or delete a
lock that has expired and been taken by another worker.
"""

import secrets
from uuid import UUID

from redis.asyncio import Redis

_RENEW = """
if redis.call('get', KEYS[1]) == ARGV[1] then
  return redis.call('pexpire', KEYS[1], ARGV[2])
end
return 0
"""
_RELEASE = """
if redis.call('get', KEYS[1]) == ARGV[1] then
  return redis.call('del', KEYS[1])
end
return 0
"""


class RedisLease:
    """A renewable lease on one key, owned by a random token (lock or leader election)."""

    def __init__(self, redis: Redis, key: str, ttl_ms: int = 60_000) -> None:
        self.redis = redis
        self.key = key
        self.ttl_ms = ttl_ms
        self.token = secrets.token_hex(16)

    async def acquire(self) -> bool:
        return bool(await self.redis.set(self.key, self.token, nx=True, px=self.ttl_ms))

    async def renew(self) -> bool:
        return bool(await self.redis.eval(_RENEW, 1, self.key, self.token, str(self.ttl_ms)))

    async def release(self) -> bool:
        return bool(await self.redis.eval(_RELEASE, 1, self.key, self.token))


class WorkflowLock(RedisLease):
    def __init__(self, redis: Redis, workflow_id: UUID | str, ttl_ms: int = 60_000) -> None:
        super().__init__(redis, f"wf:{workflow_id}:lock", ttl_ms)
