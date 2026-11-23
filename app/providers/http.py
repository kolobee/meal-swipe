import asyncio
import json as jsonlib
import random
from collections import OrderedDict
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from time import monotonic

import httpx

from app.providers.base import ProviderError


def retry_after(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        return max(0, int(value))
    except ValueError:
        try:
            until = parsedate_to_datetime(value)
            if until.tzinfo is None:
                until = until.replace(tzinfo=timezone.utc)
            return max(0, (until - datetime.now(timezone.utc)).total_seconds())
        except (TypeError, ValueError, OverflowError):
            return None


class Transport:
    def __init__(self, client: httpx.AsyncClient, interval: float = 0):
        self.client = client
        self.interval = interval
        self.lock = asyncio.Lock()
        self.next_request = 0.0
        self.throttle_until = 0.0
        self.cache = OrderedDict()

    async def request(self, method, path, *, params=None, headers=None, json=None, ttl=0, attempts=3):
        cacheable = ttl and method in ("GET", "POST")
        body = jsonlib.dumps(json, sort_keys=True) if cacheable and method == "POST" else None
        key = (method, path, tuple(sorted((params or {}).items())), body)
        async with self.lock:
            entry = self.cache.get(key) if cacheable else None
            if entry and entry[0] > monotonic():
                self.cache.move_to_end(key)
                return entry[1]
            for attempt in range(attempts):
                now = monotonic()
                if self.throttle_until > now:
                    raise ProviderError("rate_limited", "Действует Retry-After", self.throttle_until - now)
                await asyncio.sleep(max(0, self.next_request - now))
                self.next_request = monotonic() + self.interval
                try:
                    response = await self.client.request(method, path, params=params, headers=headers, json=json)
                except httpx.RequestError:
                    error = ProviderError("degraded", "Сетевая ошибка или таймаут")
                else:
                    status = response.status_code
                    if status < 300 or status == 404:
                        response.extensions["meal_swipe_observed_at"] = datetime.now(timezone.utc)
                        if cacheable:
                            self.cache[key] = (monotonic() + ttl, response)
                            self.cache.move_to_end(key)
                            if len(self.cache) > 160:
                                self.cache.popitem(last=False)
                        return response
                    if status in (401, 403):
                        raise ProviderError("auth_required", f"HTTP {status}")
                    if status == 429:
                        wait = retry_after(response.headers.get("retry-after"))
                        wait = max(1, wait) if wait is not None else 60
                        self.throttle_until = monotonic() + wait
                        raise ProviderError("rate_limited", "HTTP 429", wait)
                    if status < 500 and status != 408:
                        raise ProviderError("degraded", f"HTTP {status}")
                    error = ProviderError("degraded", f"HTTP {status}")
                if attempt + 1 < attempts:
                    await asyncio.sleep(0.5 * 2 ** attempt + random.random() * 0.2)
            raise error


def object_json(response: httpx.Response) -> dict:
    try:
        result = response.json()
    except ValueError as exc:
        raise ProviderError("degraded", "Источник вернул некорректный JSON") from exc
    if not isinstance(result, dict):
        raise ProviderError("degraded", "Неожиданный формат ответа источника")
    return result


def observed_at(response: httpx.Response):
    return response.extensions["meal_swipe_observed_at"]
