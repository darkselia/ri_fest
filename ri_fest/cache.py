from django.core.cache.backends.redis import RedisCache


class RateLimitRedisCache(RedisCache):
    def incr(self, key, delta=1, version=None):
        key = self.make_and_validate_key(key, version=version)
        client = self._cache.get_client(key, write=True)
        # INCRBY would recreate an expired key without its original TTL.
        count = client.eval(
            "if redis.call('EXISTS', KEYS[1]) == 0 then return nil end "
            "return redis.call('INCRBY', KEYS[1], ARGV[1])",
            1,
            key,
            delta,
        )
        if count is None:
            raise ValueError(f"Key '{key}' not found.")
        return count
