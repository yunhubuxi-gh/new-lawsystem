# -*- coding: utf-8 -*-
"""缓存后端（Redis 优先，缺失自动降级为进程内 TTL 字典）。

为什么要降级：Redis 是答辩架构里的必要组件，但本机/演示环境不一定装了；
业务代码不应该因为少一个中间件就起不来。降级后单进程可用（多副本需 Redis），
启动日志会明确提示当前后端，避免"以为在用 Redis 其实没用"的误判。
"""
from __future__ import annotations

import json
import threading
import time
from typing import Any, Optional

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)


class BaseCache:
    name: str = "base"

    def get(self, key: str) -> Optional[str]: ...
    def set(self, key: str, value: str, ttl: Optional[int] = None) -> None: ...
    def delete(self, key: str) -> None: ...
    def exists(self, key: str) -> bool: ...
    def incr_with_ttl(self, key: str, ttl: int) -> int: ...
    def get_json(self, key: str) -> Any: ...
    def set_json(self, key: str, value: Any, ttl: Optional[int] = None) -> None: ...


class MemoryCache(BaseCache):
    """进程内 TTL 字典。线程安全，适合单进程开发与单元测试。"""

    name = "memory"

    def __init__(self) -> None:
        self._data: dict[str, tuple[str, float]] = {}
        self._lock = threading.Lock()

    def _now(self) -> float:
        return time.time()

    def get(self, key: str) -> Optional[str]:
        with self._lock:
            item = self._data.get(key)
            if not item:
                return None
            value, expire_at = item
            if expire_at and expire_at < self._now():
                self._data.pop(key, None)
                return None
            return value

    def set(self, key: str, value: str, ttl: Optional[int] = None) -> None:
        expire_at = self._now() + ttl if ttl else 0.0
        with self._lock:
            self._data[key] = (value, expire_at)

    def delete(self, key: str) -> None:
        with self._lock:
            self._data.pop(key, None)

    def exists(self, key: str) -> bool:
        return self.get(key) is not None

    def incr_with_ttl(self, key: str, ttl: int) -> int:
        with self._lock:
            item = self._data.get(key)
            now = self._now()
            if item and (not item[1] or item[1] >= now):
                value, expire_at = item
                new_value = int(value) + 1
                self._data[key] = (str(new_value), expire_at)
                return new_value
            self._data[key] = ("1", now + ttl)
            return 1

    def get_json(self, key: str) -> Any:
        raw = self.get(key)
        if raw is None:
            return None
        try:
            return json.loads(raw)
        except (ValueError, TypeError):
            return None

    def set_json(self, key: str, value: Any, ttl: Optional[int] = None) -> None:
        self.set(key, json.dumps(value, ensure_ascii=False), ttl)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()


class RedisCache(BaseCache):
    name = "redis"

    def __init__(self, url: str) -> None:
        import redis  # 局部导入：未安装时不影响其它后端

        self._client = redis.Redis.from_url(url, decode_responses=True, socket_connect_timeout=2)
        self._client.ping()  # 连不上直接抛，由工厂函数捕获后降级

    def get(self, key: str) -> Optional[str]:
        return self._client.get(key)

    def set(self, key: str, value: str, ttl: Optional[int] = None) -> None:
        if ttl:
            self._client.setex(key, ttl, value)
        else:
            self._client.set(key, value)

    def delete(self, key: str) -> None:
        self._client.delete(key)

    def exists(self, key: str) -> bool:
        return bool(self._client.exists(key))

    def incr_with_ttl(self, key: str, ttl: int) -> int:
        value = self._client.incr(key)
        if value == 1:
            self._client.expire(key, ttl)
        return int(value)

    def get_json(self, key: str) -> Any:
        raw = self.get(key)
        if raw is None:
            return None
        try:
            return json.loads(raw)
        except (ValueError, TypeError):
            return None

    def set_json(self, key: str, value: Any, ttl: Optional[int] = None) -> None:
        self.set(key, json.dumps(value, ensure_ascii=False), ttl)


_cache_instance: Optional[BaseCache] = None
_cache_lock = threading.Lock()


def get_cache() -> BaseCache:
    """获取缓存实例。未配置 REDIS_URL 或连接失败时降级为内存缓存。"""
    global _cache_instance
    if _cache_instance is not None:
        return _cache_instance
    with _cache_lock:
        if _cache_instance is not None:
            return _cache_instance
        url = (settings.REDIS_URL or "").strip()
        if url:
            try:
                _cache_instance = RedisCache(url)
                logger.info("缓存后端：Redis（%s）", _mask_url(url))
                return _cache_instance
            except Exception as e:  # noqa: BLE001 - 任何连接异常都降级
                logger.warning("Redis 不可用，降级为进程内缓存：%s", e)
        else:
            logger.info("未配置 REDIS_URL，使用进程内缓存（单进程可用）")
        _cache_instance = MemoryCache()
        return _cache_instance


def reset_cache() -> None:
    """仅测试用：重置缓存单例。"""
    global _cache_instance
    with _cache_lock:
        _cache_instance = None


def _mask_url(url: str) -> str:
    """日志里不回显 Redis 口令。"""
    if "@" in url:
        head, tail = url.split("@", 1)
        if "://" in head:
            scheme = head.split("://", 1)[0]
            return f"{scheme}://***@{tail}"
    return url


def redis_available() -> bool:
    return get_cache().name == "redis"
