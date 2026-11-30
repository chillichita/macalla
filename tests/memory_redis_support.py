"""An in-memory Redis with sync and asyncio clients over the same data, for the voice tests."""

import asyncio
import math
import time
from datetime import timedelta

import redis.exceptions


def _b(value) -> bytes:
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value)
    return str(value).encode()


def _seconds(value) -> float:
    return value.total_seconds() if isinstance(value, timedelta) else float(value)


def _within(score: float, low, high) -> bool:
    def bound(raw):
        text = raw.decode() if isinstance(raw, bytes) else str(raw)
        return float(text.lstrip("(")), text.startswith("(")

    (lo, lo_open), (hi, hi_open) = bound(low), bound(high)
    return (score > lo if lo_open else score >= lo) and (score < hi if hi_open else score <= hi)


def _cut(items: list, start: int, end: int) -> list:
    """Slice with the inclusive, possibly negative indexes of Redis."""
    start = max(start + len(items), 0) if start < 0 else start
    end = end + len(items) if end < 0 else end
    return items[start : end + 1]


class Commands:
    """Redis commands on in-memory data; keys expire by time.time(), and there is no Lua and no WATCH."""

    def __init__(self):
        self.data: dict[bytes, object] = {}
        self.deadline: dict[bytes, float] = {}
        self.down = False

    def _key(self, name) -> bytes:
        if self.down:
            raise redis.exceptions.ConnectionError("redis-secret-host:6379 refused")
        key = _b(name)
        if key in self.deadline and self.deadline[key] <= time.time():
            self.data.pop(key, None)
            del self.deadline[key]
        return key

    def _drop(self, key: bytes) -> bool:
        self.deadline.pop(key, None)
        return self.data.pop(key, None) is not None

    def holding(self, marker: bytes) -> list[int]:
        """Return the TTL of every live key whose value contains the marker."""

        def has(value):
            if isinstance(value, bytes):
                return marker in value
            if isinstance(value, dict):
                return any(has(x) for pair in value.items() for x in pair)
            return any(has(x) for x in value) if isinstance(value, list) else False

        return [self.ttl(k) for k in list(self.data) if self._key(k) in self.data and has(self.data[k])]

    def ping(self):
        self._key("ping")
        return True

    def time(self):
        self._key("time")
        now = time.time()
        return int(now), int(now % 1 * 1_000_000)

    def get(self, name):
        return self.data.get(self._key(name))

    def set(self, name, value, ex=None, px=None, nx=False, xx=False, keepttl=False, get=False, exat=None, pxat=None):
        key = self._key(name)
        old = self.data.get(key)
        if (nx and old is not None) or (xx and old is None):
            return old if get else None
        self.data[key] = _b(value)
        if ex is not None:
            self.deadline[key] = time.time() + _seconds(ex)
        elif px is not None:
            self.deadline[key] = time.time() + _seconds(px) / 1000
        elif exat is not None:
            self.deadline[key] = float(exat)
        elif pxat is not None:
            self.deadline[key] = float(pxat) / 1000
        elif not keepttl:
            self.deadline.pop(key, None)
        return old if get else True

    def setex(self, name, time, value):
        return self.set(name, value, ex=time)

    def psetex(self, name, time_ms, value):
        return self.set(name, value, px=time_ms)

    def setnx(self, name, value):
        return bool(self.set(name, value, nx=True))

    def getdel(self, name):
        key = self._key(name)
        value = self.data.get(key)
        self._drop(key)
        return value

    def mget(self, keys, *args):
        names = [keys, *args] if isinstance(keys, (str, bytes)) else [*keys, *args]
        return [self.get(n) for n in names]

    def delete(self, *names):
        return sum(self._drop(self._key(n)) for n in names)

    unlink = delete

    def exists(self, *names):
        return sum(self._key(n) in self.data for n in names)

    def expireat(self, name, when, nx=False, xx=False, gt=False, lt=False):
        key = self._key(name)
        if key not in self.data:
            return False
        old = self.deadline.get(key)
        if (nx and old is not None) or (xx and old is None):
            return False
        if (gt and (old is None or when <= old)) or (lt and old is not None and when >= old):
            return False
        self.deadline[key] = float(when)
        self._key(name)
        return True

    def expire(self, name, time_, **kw):
        return self.expireat(name, time.time() + _seconds(time_), **kw)

    def pexpire(self, name, time_ms, **kw):
        return self.expireat(name, time.time() + _seconds(time_ms) / 1000, **kw)

    def pexpireat(self, name, when_ms, **kw):
        return self.expireat(name, when_ms / 1000, **kw)

    def pttl(self, name):
        key = self._key(name)
        if key not in self.data:
            return -2
        return int((self.deadline[key] - time.time()) * 1000) if key in self.deadline else -1

    def ttl(self, name):
        left = self.pttl(name)
        return left if left < 0 else math.ceil(left / 1000)

    def persist(self, name):
        return self.deadline.pop(self._key(name), None) is not None

    def incrby(self, name, amount=1):
        key = self._key(name)
        value = int(self.data.get(key, 0)) + amount
        self.data[key] = _b(value)
        return value

    incr = incrby

    def decrby(self, name, amount=1):
        return self.incrby(name, -amount)

    decr = decrby

    def _box(self, name, kind):
        return self.data.setdefault(self._key(name), kind())

    def _peek(self, name, kind):
        return self.data.get(self._key(name), kind())

    def _trim(self, name):
        key = self._key(name)
        if key in self.data and not self.data[key]:
            self._drop(key)

    def hset(self, name, key=None, value=None, mapping=None, items=None):
        pairs = [(key, value)] if key is not None else []
        pairs += list((mapping or {}).items()) + list(zip((items or [])[::2], (items or [])[1::2]))
        box = self._box(name, dict)
        added = sum(_b(k) not in box for k, _ in pairs)
        box.update({_b(k): _b(v) for k, v in pairs})
        return added

    def hget(self, name, key):
        return self._peek(name, dict).get(_b(key))

    def hmget(self, name, keys, *args):
        names = [keys, *args] if isinstance(keys, (str, bytes)) else [*keys, *args]
        return [self.hget(name, k) for k in names]

    def hgetall(self, name):
        return dict(self._peek(name, dict))

    def hexists(self, name, key):
        return _b(key) in self._peek(name, dict)

    def hlen(self, name):
        return len(self._peek(name, dict))

    def hdel(self, name, *keys):
        box = self._peek(name, dict)
        removed = sum(box.pop(_b(k), None) is not None for k in keys)
        self._trim(name)
        return removed

    def hincrby(self, name, key, amount=1):
        box = self._box(name, dict)
        value = int(box.get(_b(key), 0)) + amount
        box[_b(key)] = _b(value)
        return value

    # A sorted set is a dict of member to float score.
    def zadd(self, name, mapping, nx=False, xx=False, **kw):
        box = self._box(name, dict)
        added = 0
        for member, score in mapping.items():
            m = _b(member)
            if (nx and m in box) or (xx and m not in box):
                continue
            added += m not in box
            box[m] = float(score)
        self._trim(name)
        return added

    def _ranked(self, name) -> list[tuple[bytes, float]]:
        return sorted(self._peek(name, dict).items(), key=lambda p: (p[1], p[0]))

    def zcard(self, name):
        return len(self._peek(name, dict))

    def zscore(self, name, member):
        return self._peek(name, dict).get(_b(member))

    def zcount(self, name, min, max):
        return sum(_within(s, min, max) for _, s in self._ranked(name))

    def zrange(self, name, start, end, desc=False, withscores=False, byscore=False, offset=None, num=None, **kw):
        pairs = self._ranked(name)
        if desc:
            pairs.reverse()
        if byscore:
            low, high = (end, start) if desc else (start, end)
            pairs = [p for p in pairs if _within(p[1], low, high)]
            if offset is not None:
                pairs = pairs[offset : offset + num]
        else:
            pairs = _cut(pairs, start, end)
        return pairs if withscores else [m for m, _ in pairs]

    def zrangebyscore(self, name, min, max, start=None, num=None, withscores=False, **kw):
        return self.zrange(name, min, max, withscores=withscores, byscore=True, offset=start, num=num)

    def zrem(self, name, *members):
        box = self._peek(name, dict)
        removed = sum(box.pop(_b(m), None) is not None for m in members)
        self._trim(name)
        return removed

    def zremrangebyscore(self, name, min, max):
        return self.zrem(name, *self.zrangebyscore(name, min, max))

    def zremrangebyrank(self, name, min, max):
        return self.zrem(name, *self.zrange(name, min, max))

    def rpush(self, name, *values):
        box = self._box(name, list)
        box.extend(_b(v) for v in values)
        return len(box)

    def lpush(self, name, *values):
        box = self._box(name, list)
        for value in values:
            box.insert(0, _b(value))
        return len(box)

    def _pop(self, name, index):
        box = self._peek(name, list)
        value = box.pop(index) if box else None
        self._trim(name)
        return value

    def lpop(self, name):
        return self._pop(name, 0)

    def rpop(self, name):
        return self._pop(name, -1)

    def llen(self, name):
        return len(self._peek(name, list))

    def lrange(self, name, start, end):
        return _cut(self._peek(name, list), start, end)

    def lindex(self, name, index):
        box = self._peek(name, list)
        return box[index] if -len(box) <= index < len(box) else None

    def ltrim(self, name, start, end):
        key = self._key(name)
        if key in self.data:
            self.data[key] = _cut(self.data[key], start, end)
            self._trim(name)
        return True


class Pipe:
    """Queued commands run together on execute, as in MULTI."""

    def __init__(self, commands: Commands):
        self.commands, self.queued = commands, []

    def __getattr__(self, name):
        command = getattr(self.commands, name)

        def queue(*args, **kwargs):
            self.queued.append((command, args, kwargs))
            return self

        return queue

    def multi(self):
        pass

    def execute(self, raise_on_error=True):
        queued, self.queued = self.queued, []
        return [command(*args, **kwargs) for command, args, kwargs in queued]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.queued = []


class AsyncPipe(Pipe):
    async def execute(self, raise_on_error=True):
        await asyncio.sleep(0)
        return Pipe.execute(self)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        self.queued = []


class SyncClient:
    def __init__(self, commands: Commands):
        self.commands = commands

    def __getattr__(self, name):
        return getattr(self.commands, name)

    def pipeline(self, *args, **kwargs):
        return Pipe(self.commands)

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass


class AsyncClient:
    def __init__(self, commands: Commands):
        self.commands = commands

    def __getattr__(self, name):
        command = getattr(self.commands, name)

        async def call(*args, **kwargs):
            # A real call yields to the event loop, which lets concurrent requests interleave.
            await asyncio.sleep(0)
            return command(*args, **kwargs)

        return call

    def pipeline(self, *args, **kwargs):
        return AsyncPipe(self.commands)

    async def aclose(self):
        pass
