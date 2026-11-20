import json
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from app.core.normalize import gtin, gtin_key, money, name_key, pack_label, scaled_nutrition
from app.db.catalog import exact_pack, packaging_conflict
from app.providers import lenta, openfoodfacts, vkusvill
from app.providers.base import ProviderError
from app.providers.http import Transport
from app.providers.mcp_http import McpClient
from app.schemas.catalog import Context, ProductInput, utcnow
from app.services.catalog import Catalog


def fixture(name):
    return json.loads((Path(__file__).parent / "fixtures" / f"{name}.json").read_text(encoding="utf-8"))


def test_normalization():
    assert name_key("  ТЁМНОЕ_молоко!  ") == "темное молоко"
    assert money("1\u00a0234,56 ₽") == Decimal("1234.56")
    assert money("NaN") is None
    assert pack_label("2 × 0,25 л") == (Decimal("500"), "ml", 2)
    assert pack_label("0,9 кг") == (Decimal("900"), "g", None)
    assert pack_label("2 ст. л.") == (None, None, None)
    assert gtin("003017620422003") is None
    assert gtin("03017620422003") == "03017620422003"
    assert gtin_key("3017620422003") == gtin_key("03017620422003")
    assert gtin("3017620422004") is None
    assert gtin("00000000") is None


def test_matching_keeps_units_and_multipacks_distinct():
    base = ProductInput(external_id="x", name="Паста", quantity=300, unit="g")
    assert exact_pack(base, base.model_copy())
    for changed in [{"unit": "ml"}, {"quantity": 150}]:
        other = base.model_copy(update=changed)
        assert not exact_pack(base, other)
        assert packaging_conflict(base, other)
    bundle = base.model_copy(update={"pack_count": 2})
    assert not exact_pack(base, bundle)


def test_vkusvill_label_and_loyalty():
    raw = fixture("vkusvill")
    item = vkusvill.normalize_product(raw, utcnow())
    assert item.quantity == 400
    assert item.nutrition.protein == Decimal("12.5")
    assert item.offers[0].current == Decimal("99.50")
    assert item.offers[0].regular == Decimal("119.00")
    assert item.offers[0].price_type == "loyalty"
    assert item.offers[0].available is None
    raw["properties"][0]["value"] += "<br>Другой поставщик: белки 10 г; 370 ккал"
    assert vkusvill.normalize_product(raw, utcnow()).nutrition is None


def test_openfoodfacts_missing_values_and_scaling():
    data = fixture("openfoodfacts")
    item = openfoodfacts.normalize_product(data, utcnow())
    assert item.quantity == 300 and item.pack_count == 2
    assert item.nutrition.carbs is None
    package = scaled_nutrition(item.nutrition, item.nutrition.basis, item.quantity, item.unit)
    assert package.kcal == 1617 and package.carbs is None
    assert scaled_nutrition(item.nutrition, item.nutrition.basis, item.quantity, "ml") is None
    data.pop("nutriments")
    assert openfoodfacts.normalize_product(data, utcnow()).nutrition is None


def test_lenta_price_currency_channel_and_store():
    raw = fixture("lenta")
    for channel, code in (("pickup", "locc"), ("delivery", "lo")):
        context = Context(store_id="525", city="Москва", channel=channel)
        assert lenta.LentaProvider.params(context)["channel"] == code
        item = lenta.normalize_product(raw, context, utcnow())
        offer = item.offers[0]
        assert offer.store_id == "525" and offer.channel == channel and offer.available is True
        assert offer.regular == Decimal("159.99") and offer.loyalty == Decimal("139.99")
        assert offer.price_basis == "pack"
        assert item.image_url == "https://cdn.example.test/rice.webp"


@pytest.mark.parametrize("code, expected, attempts", [(403, "auth_required", 1), (429, "rate_limited", 1), (500, "degraded", 2)])
async def test_http_errors(code, expected, attempts):
    calls = []

    def handler(req):
        calls.append(req)
        return httpx.Response(code, headers={"Retry-After": "60"})

    async with httpx.AsyncClient(base_url="https://mock.test", transport=httpx.MockTransport(handler)) as client:
        transport = Transport(client)
        with pytest.raises(ProviderError) as failure:
            await transport.request("GET", "/data", attempts=2)
        assert failure.value.status == expected
        assert len(calls) == attempts
        if code == 429:
            assert failure.value.retry_after == 60
            with pytest.raises(ProviderError):
                await transport.request("GET", "/different")
            assert len(calls) == 1


async def test_retry_timeout_and_stable_cache_timestamp():
    calls = []

    def handler(req):
        calls.append(req)
        if len(calls) == 1:
            raise httpx.ReadTimeout("test")
        return httpx.Response(200, json={"ok": True})

    async with httpx.AsyncClient(base_url="https://mock.test", transport=httpx.MockTransport(handler)) as client:
        transport = Transport(client)
        response = await transport.request("GET", "/data", ttl=30)
        cached = await transport.request("GET", "/data", ttl=30)
        assert len(calls) == 2 and response is cached
        assert response.extensions["meal_swipe_observed_at"] == cached.extensions["meal_swipe_observed_at"]


async def test_mcp_checks_tool_schema_and_is_read_only():
    methods = []

    def handler(req):
        message = json.loads(req.content)
        method = message["method"]
        methods.append(method)
        if method == "notifications/initialized":
            return httpx.Response(202)
        if method == "initialize":
            result = {"protocolVersion": "2025-03-26"}
        elif method == "tools/list":
            assert req.headers["MCP-Protocol-Version"] == "2025-03-26"
            result = {"tools": [{"name": "test", "inputSchema": {
                "type": "object", "properties": {"q": {"type": "string"}}, "required": ["q"],
            }}]}
        else:
            assert message["params"]["name"] == "test"
            result = {"content": [{"type": "text", "text": '{"ok":true,"data":{}}'}]}
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": message["id"], "result": result})

    async with httpx.AsyncClient(base_url="https://mock.test", transport=httpx.MockTransport(handler)) as client:
        mcp = McpClient(Transport(client))
        with pytest.raises(ProviderError):
            await mcp.call("test", {"q": 12})
        assert (await mcp.call("test", {"q": "молоко"}))[0]["ok"]
        assert methods == ["initialize", "notifications/initialized", "tools/list", "tools/call"]


async def test_disabled_provider_is_isolated():
    async with httpx.AsyncClient() as client:
        provider = vkusvill.VkusVillProvider(client, "disabled")
        catalog = Catalog({provider.id: provider}, None, None)
        rows, states = await catalog.search("test", Context(), [provider])
        assert not rows and states[provider.id]["status"] == "unavailable"
        assert (await provider.health_check())["capabilities"] == []
