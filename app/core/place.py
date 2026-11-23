import asyncio
from collections import OrderedDict
from time import monotonic

import httpx


class PlaceNames:
    def __init__(self, client):
        self.client = client
        self.cache = OrderedDict()
        self.lock = asyncio.Lock()
        self.last = 0.0

    async def lookup(self, latitude, longitude):
        key = round(latitude, 3), round(longitude, 3)
        async with self.lock:
            if key in self.cache:
                self.cache.move_to_end(key)
                return self.cache[key]
            await asyncio.sleep(max(0, self.last + 1.1 - monotonic()))
            self.last = monotonic()
            response = await self.client.get("/reverse", params={"lat": key[0], "lon": key[1],
                "format": "jsonv2", "zoom": 10, "accept-language": "ru"})
            response.raise_for_status()
            address = response.json().get("address", {})
            place = {"country": address.get("country"), "city": next((address[k] for k in
                     ("city", "town", "village", "municipality", "hamlet") if address.get(k)), None)}
            self.cache[key] = place
            if len(self.cache) > 512:
                self.cache.popitem(last=False)
            return place
