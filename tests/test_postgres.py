import asyncio
import os
from datetime import timedelta
from hashlib import sha256
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.catalog import by_barcode, confirm_match, import_product, lock_import, offer_query
from app.db.ingredient_prices import saved_ingredient_products
from app.db.models import MatchCandidate, Offer, PriceHistory, Retailer, RetailerProduct
from app.schemas.catalog import Context, NutritionInput, OfferInput, ProductInput, utcnow
from app.api.recipes import localize
from app.recipe_sources.stored import StoredRecipes
from app.services.ingredients import IngredientRule
from app.services.recipe_translations import REVIEWED_STEPS
from app.services.translation import Translator

database_url = os.getenv("TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.postgres,
    pytest.mark.skipif(not database_url, reason="Set TEST_DATABASE_URL for an isolated migrated PostgreSQL database"),
]


async def test_recipe_steps_survive_restart_retry_missing_steps_and_follow_revisions(tmp_path, monkeypatch):
    engine = create_async_engine(database_url)
    sessions = async_sessionmaker(engine)
    source = StoredRecipes(SimpleNamespace(id="fixture", name="Fixture", language="en"), sessions)
    recipe_id = uuid4().hex
    steps = ["Mix.", "Serve."]
    recipe = {"id": recipe_id, "source": source.id, "name": "Pancakes", "instructions": "\r\n".join(steps)}
    try:
        async with sessions.begin() as db:
            await db.execute(text("INSERT INTO recipes(source,external_id,data) VALUES ('fixture',:id,'{}')"),
                             {"id": recipe_id})

        async def cold_read(item, translations, expected_inputs):
            calls = []
            def translate(values, direction):
                calls.extend(values)
                return [translations.get(value, value) for value in values]

            translator = Translator(tmp_path)
            monkeypatch.setattr(translator, "translate", translate)
            request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(translator=translator)))
            result, = await localize(request, source, [item], detail=True)
            assert calls == expected_inputs
            return result

        partial = await cold_read(recipe, {"Mix.": "Смешайте."}, steps)
        assert partial["translation_status"] == "partial"
        full = await cold_read(recipe, {"Serve.": "Подавайте."}, ["Serve."])
        assert full["instruction_steps"] == ["Смешайте.", "Подавайте."]
        # The plan sends a list of steps and includes current shopping data.
        plan = await cold_read({**recipe, "instructions": steps, "price": 100}, {}, [])
        assert plan["instructions"] == full["instruction_steps"] and plan["price"] == 100
        assert plan["original_instruction_steps"] == steps and plan["translation_status"] == "machine"

        changed = {**recipe, "instructions": "Bake."}
        assert (await cold_read(changed, {}, ["Bake."]))["translation_status"] == "original"
        assert (await cold_read(changed, {"Bake.": "Выпекайте."}, ["Bake."]))["instructions"] == "Выпекайте."
        reviewed = ["Смешайте и подавайте."]
        monkeypatch.setitem(REVIEWED_STEPS, (source.id, recipe_id),
                            (sha256("Mix. Serve.".encode()).hexdigest(), reviewed))
        manual = await cold_read(recipe, {}, [])
        assert manual["translation_status"] == "reviewed" and manual["instruction_steps"] == reviewed
    finally:
        await engine.dispose()


async def test_cross_retailer_identity_and_price_timeline():
    engine = create_async_engine(database_url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    prefix = uuid4().hex[:8]
    source_a, source_b = f"{prefix}-a", f"{prefix}-b"
    digits = f"46{uuid4().int % (10 ** 10):010d}"
    total = sum(int(digit) * (3 if index % 2 == 0 else 1) for index, digit in enumerate(reversed(digits)))
    barcode = digits + str(-total % 10)
    now = utcnow()

    async def record(source, item):
        async with sessions.begin() as db:
            await lock_import(db)
            row = await import_product(db, source, item)
            return row.id if row else None

    try:
        async with sessions.begin() as db:
            db.add_all([Retailer(id=source, name=source, is_store=True) for source in (source_a, source_b)])

        first = ProductInput(
            external_id="a", name="Продукт " + prefix, brand="Бренд " + prefix, quantity=300, unit="g",
            barcodes=[barcode], fetched_at=now,
            nutrition=NutritionInput(basis="100g", confidence="community", kcal=500),
            offers=[OfferInput(store_id="a1", channel="pickup", current=100, fetched_at=now)],
        )
        second = ProductInput(
            external_id="b", name=first.name, quantity=300, unit="g", barcodes=[barcode.zfill(14)],
            fetched_at=now, offers=[OfferInput(store_id="b1", channel="delivery", current=110, fetched_at=now)],
        )
        first_id, second_id = await asyncio.gather(record(source_a, first), record(source_b, second))
        assert first_id == second_id

        for minute, price in ((1, 100), (2, 90), (1, 500), (3, 100), (4, 100)):
            stamp = now + timedelta(minutes=minute)
            offer = OfferInput(store_id="a1", channel="pickup", current=price, fetched_at=stamp)
            await record(source_a, first.model_copy(update={"offers": [offer], "fetched_at": stamp}))

        different_pack = second.model_copy(update={"external_id": "b-150", "quantity": 150, "offers": []})
        smaller_id = await record(source_b, different_pack)
        assert smaller_id != first_id

        candidate = first.model_copy(update={"external_id": "c", "barcodes": [], "offers": []})
        candidate_origin = await record(source_b, candidate)
        assert candidate_origin != first_id

        async with sessions.begin() as db:
            rows = (await db.execute(offer_query(first_id).order_by(Offer.store_id))).all()
            assert [(o.store_id, o.channel, o.current) for o, _ in rows] == [
                ("a1", "pickup", 100), ("b1", "delivery", 110),
            ]
            samples = (await db.scalars(select(PriceHistory).where(PriceHistory.offer_id == rows[0][0].id)
                                        .order_by(PriceHistory.id))).all()
            assert [entry.prices["current"] for entry in samples] == ["100.00", "90.00", "100.00"]
            assert not await saved_ingredient_products(db, source_a, Context(store_id="b1", channel="pickup"),
                                                       IngredientRule("тест", ("продукт",)))
            saved = await saved_ingredient_products(db, source_a, Context(store_id="a1", channel="pickup"),
                                                     IngredientRule("тест", ("продукт",)))
            assert saved[0].offers[0].current == 100
            assert saved[0].offers[0].fetched_at == now + timedelta(minutes=4)
            assert {p.id for p in (await db.scalars(by_barcode(barcode))).all()} == {first_id, smaller_id}

            source_ref = await db.scalar(select(RetailerProduct).filter_by(retailer_id=source_b, external_id="c"))
            match = await db.get(MatchCandidate, (source_ref.id, first_id))
            assert match.state == "pending"
            assert await confirm_match(db, source_ref.id, first_id) == "confirmed"
            assert source_ref.product_id == first_id
    finally:
        await engine.dispose()
