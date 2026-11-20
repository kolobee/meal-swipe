import asyncio
import re
from collections import OrderedDict
from string import ascii_lowercase
from time import monotonic
from urllib.parse import urlsplit

from app.core.normalize import text, url
from app.providers.base import ProviderError
from app.providers.http import Transport, object_json
from app.recipe_sources.base import RecipeBatch


def ingredient_usage(recipe_id, name):
    # This oil fills the pan. The source supplies the starting volume only.
    if (recipe_id, name.casefold()) in {("53567", "vegetable oil"), ("53356", "oil")}:
        return {"usage": "frying_oil"}
    return {}


class MealDbProvider:
    id = "themealdb"
    name = "TheMealDB"
    language = "en"

    def __init__(self, client, key):
        self.transport = Transport(client, interval=0.4)
        self.discovery_transports = [Transport(client, interval=0.4) for _ in range(4)]
        self.client = client
        self.images = OrderedDict()
        self.image_slots = asyncio.Semaphore(4)
        self.key = key

    async def search(self, query, limit):
        return (await self.read("search.php", {"s": query}))[:limit]

    async def category(self, category):
        return await self.read("filter.php", {"c": category})

    async def lookup(self, recipe_id):
        if not recipe_id.isascii() or not recipe_id.isdecimal():
            return None
        meals = await self.read("lookup.php", {"i": recipe_id})
        return next((meal for meal in meals if meal["id"] == recipe_id), None)

    @staticmethod
    def thumbnail(original):
        if not original:
            return None
        parts = urlsplit(original)
        if parts.scheme != "https" or parts.hostname not in ("www.themealdb.com", "themealdb.com"):
            return None
        match = re.fullmatch(r"/images/media/meals/([A-Za-z0-9_-]{1,100}\.(?:jpg|jpeg|png|webp))", parts.path)
        return f"/api/v1/recipes/photo/{match[1]}?source=themealdb" if match else None

    async def photo(self, filename):
        cached = self.images.get(filename)
        if cached and monotonic() - cached[0] < 1800:
            self.images.move_to_end(filename)
            return cached[1]
        async with self.image_slots:
            transport = Transport(self.client)
            path = f"/images/media/meals/{filename}"
            response = await transport.request("GET", f"{path}/preview", attempts=2)
            if response.status_code == 404:
                response = await transport.request("GET", path, attempts=1)
        if response.status_code == 404:
            return None
        content_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if content_type not in ("image/jpeg", "image/png", "image/webp") or len(response.content) > 1_000_000:
            raise ProviderError("degraded", "Источник вернул неподдерживаемое изображение")
        image = (response.content, content_type)
        self.images[filename] = (monotonic(), image)
        self.images.move_to_end(filename)
        if len(self.images) > 120:
            self.images.popitem(last=False)
        return image

    async def read(self, route, params, *, transport=None, attempts=3):
        if not self.key or not self.key.isascii() or not self.key.isalnum():
            raise ProviderError("auth_required", "Укажите ключ TheMealDB")
        response = await (transport or self.transport).request(
            "GET", f"/api/json/v1/{self.key}/{route}", params=params, ttl=900, attempts=attempts,
        )
        payload = object_json(response)
        if "meals" not in payload:
            raise ProviderError("degraded", "Ответ TheMealDB не содержит meals")
        return [
            {
                "id": row["idMeal"], "name": text(row.get("strMeal")), "category": text(row.get("strCategory")),
                "image_url": self.thumbnail(url(row.get("strMealThumb"))),
                "original_image_url": url(row.get("strMealThumb")),
                "url": url(row.get("strSource")) or f"https://www.themealdb.com/meal/{row['idMeal']}",
                "instructions": row.get("strInstructions"), "source": "themealdb", "price": None, "nutrition": None,
                "ingredients": [
                    {"name": name, "quantity": text(row.get(f"strMeasure{i}")), **ingredient_usage(row["idMeal"], name)}
                    for i in range(1, 21) if (name := text(row.get(f"strIngredient{i}")))
                ],
            }
            for row in (payload["meals"] or [])
        ]

    async def categories(self):
        response = await self.transport.request(
            "GET", f"/api/json/v1/{self.key}/list.php", params={"c": "list"}, ttl=3600,
        )
        data = object_json(response).get("meals")
        if not isinstance(data, list):
            raise ProviderError("degraded", "Ответ TheMealDB не содержит категории")
        return [{"id": category, "name": category} for row in data if (category := text(row.get("strCategory")))]

    async def discover(self, cursor):
        async def search_from(index, **params):
            transport = self.discovery_transports[index % len(self.discovery_transports)]
            return await self.read("search.php", params, transport=transport, attempts=1)

        if cursor is None:
            queries = ("pancake", "omelette", "banana", "rice", "potato", "dumplings", "doughnut", "arepa")
            results = await asyncio.gather(*(search_from(index, s=query) for index, query in enumerate(queries)), return_exceptions=True)
            if all(isinstance(result, ProviderError) for result in results):
                raise results[0]
            recipes = {}
            for result in results:
                if isinstance(result, ProviderError):
                    continue
                if isinstance(result, BaseException):
                    raise result
                recipes.update((recipe["id"], recipe) for recipe in result[:20])
            return RecipeBatch(list(recipes.values()), ascii_lowercase[0])

        position = ascii_lowercase.find(cursor)
        if len(cursor) != 1 or position == -1:
            raise ProviderError("degraded", "Неизвестная страница TheMealDB")
        letters = ascii_lowercase[position:position + 2]
        results = await asyncio.gather(*(search_from(index, f=letter) for index, letter in enumerate(letters)), return_exceptions=True)
        if all(isinstance(result, ProviderError) for result in results):
            raise results[0]
        recipes = {}
        for group in results:
            if isinstance(group, ProviderError):
                continue
            if isinstance(group, BaseException):
                raise group
            recipes.update((recipe["id"], recipe) for recipe in group)
        following = ascii_lowercase[position + 2:position + 3]
        return RecipeBatch(list(recipes.values()), following or None)
