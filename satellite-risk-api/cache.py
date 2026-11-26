"""Two-level cache: in-process TTL dict, plus Redis when REDIS_URL is set.

Redis lets cached results survive restarts / cold starts and be shared by
several instances. Without REDIS_URL, or if Redis is unreachable, everything
keeps working from memory (a failing Redis is retried at most once a minute).
"""
from __future__ import annotations

import json
import logging
import os
import time

log = logging.getLogger("cache")
PREFIX = "solarsentinel:"
_local: dict[str, tuple[float, object]] = {}
_redis = None
_redis_failed_at = 0.0


def _client():
    global _redis, _redis_failed_at
    url = os.getenv("REDIS_URL")
    if not url:
        return None
    if _redis is None and time.time() - _redis_failed_at > 60:
        try:
            import redis  # optional dependency

            client = redis.Redis.from_url(url, socket_timeout=0.5, socket_connect_timeout=0.5, decode_responses=True)
            client.ping()
            _redis = client
        except Exception as err:  # noqa: BLE001 - any Redis problem falls back to memory
            log.warning("Redis unavailable, using memory cache: %s", err)
            _redis_failed_at = time.time()
    return _redis


def _drop_redis(err):
    global _redis, _redis_failed_at
    log.warning("Redis error, falling back to memory: %s", err)
    _redis, _redis_failed_at = None, time.time()


def get(key: str):
    hit = _local.get(key)
    if hit and hit[0] > time.time():
        return hit[1]
    client = _client()
    if client is not None:
        try:
            raw = client.get(PREFIX + key)
            if raw is not None:
                value = json.loads(raw)
                ttl = client.ttl(PREFIX + key)
                _local[key] = (time.time() + max(1, min(ttl if ttl and ttl > 0 else 30, 30)), value)
                return value
        except Exception as err:  # noqa: BLE001
            _drop_redis(err)
    return None


def set(key: str, value, ttl_seconds: int) -> None:  # noqa: A001 - mirrors the cache API
    _local[key] = (time.time() + ttl_seconds, value)
    client = _client()
    if client is not None:
        try:
            client.setex(PREFIX + key, ttl_seconds, json.dumps(value))
        except Exception as err:  # noqa: BLE001
            _drop_redis(err)


def backend() -> str:
    return "redis" if _client() is not None else "memory"
