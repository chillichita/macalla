"""In-memory Redis stand-in for step 1.4-B worker tests: set(nx, ex/px), get, delete and enough of
register_script/get_encoder for redis.lock.Lock. Keys never expire by themselves; call expire(key)."""
import redis.exceptions


def _b(v):
    return v if isinstance(v, bytes) else str(v).encode()


class _Enc:
    @staticmethod
    def encode(v):
        return _b(v)

    @staticmethod
    def decode(v):
        return v.decode() if isinstance(v, bytes) else v


class FakeLockRedis:
    def __init__(self):
        self.data: dict[str, bytes] = {}
        self.set_calls: list[tuple] = []  # (name, ex, px, nx)
        self.down = False

    def _chk(self):
        if self.down:
            raise redis.exceptions.ConnectionError("redis-secret-host:6379 refused")

    def get_encoder(self):
        return _Enc

    def set(self, name, value, ex=None, px=None, nx=False, xx=False, **kw):
        self._chk()
        self.set_calls.append((name, ex, px, nx))
        if nx and name in self.data:
            return None
        self.data[name] = _b(value)
        return True

    def get(self, name):
        self._chk()
        return self.data.get(name)

    def delete(self, *names):
        self._chk()
        return sum(self.data.pop(n, None) is not None for n in names)

    def expire(self, name):
        """Test helper: simulate the TTL running out."""
        self.data.pop(name, None)

    def register_script(self, script):
        release = "del" in script.lower()

        def run(keys=(), args=(), client=None):
            self._chk()
            if self.data.get(keys[0]) != _b(args[0]):
                return 0
            if release:
                del self.data[keys[0]]
            return 1

        class Script:  # not a function: as a class attribute of Lock it must not bind to the instance
            __call__ = staticmethod(run)

        return Script()
