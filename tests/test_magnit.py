import json
from decimal import Decimal

import httpx
import pytest

from app.providers.base import ProviderError
from app.providers.magnit import MagnitProvider, magnit_product
from app.schemas.catalog import Context, utcnow


def test_magnit_distinguishes_pack_kg_and_loyalty():
    context = Context(store_id="410841")
    base = {"id": "1234", "storeCode": "410841", "quantity": 2}
    package = magnit_product({
        **base, "name": "Молоко 930мл", "price": 9999, "weighted": {"isWeighted": False},
        "badges": [{"text": "По карте"}],
        "details": [{"type": "nutritionFactsType", "name": "Пищевая ценность в 100 граммах",
                     "parameters": [{"name": "Белки", "value": "3,4"}]}],
    }, context, utcnow())
    assert package.quantity == 930 and package.unit == "ml"
    assert package.nutrition.protein == Decimal("3.4")
    offer, = package.offers
    assert offer.channel == "catalog" and offer.current == Decimal("99.99")
    assert offer.price_basis == "pack" and offer.price_type == "loyalty" and offer.regular is None

    loose = magnit_product({
        **base, "name": "Картофель", "price": 9998,
        "weighted": {"isWeighted": True, "unitLabel": "кг", "unitPrice": 4999},
    }, context, utcnow())
    assert loose.quantity is None
    assert loose.offers[0].price_basis == "kg" and loose.offers[0].current == Decimal("49.99")


async def test_magnit_checks_branch_and_caches_only_same_search():
    seen = []

    def upstream(request):
        body = json.loads(request.content)
        seen.append((body["term"], body["storeCode"]))
        return httpx.Response(200, json={"items": [
            {"id": "1001", "name": "Молоко 930мл", "storeCode": "410841",
             "price": 9999, "weighted": {"isWeighted": False}},
        ]})

    async with httpx.AsyncClient(base_url="https://magnit.ru", transport=httpx.MockTransport(upstream)) as client:
        source = MagnitProvider(client)
        source.transport.interval = 0
        first = await source.search_products("молоко", Context(store_id="410841"), 8)
        again = await source.search_products("молоко", Context(store_id="410841"), 8)
        await source.search_products("мука", Context(store_id="410841"), 8)
        with pytest.raises(ProviderError, match="другому магазину"):
            await source.search_products("молоко", Context(store_id="777885"), 8)
    assert first[0].offers[0].store_id == "410841"
    assert first[0].fetched_at == again[0].fetched_at
    assert seen == [("молоко", "410841"), ("мука", "410841"), ("молоко", "777885")]
