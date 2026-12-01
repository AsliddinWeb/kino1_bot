"""Umumiy Redis ulanishi (dispatcher yaratilganda o'rnatiladi)."""
from redis.asyncio import Redis

_redis: Redis | None = None


def set_redis(redis: Redis) -> None:
    global _redis
    _redis = redis


def get_redis() -> Redis:
    if _redis is None:
        raise RuntimeError("Redis hali o'rnatilmagan")
    return _redis
