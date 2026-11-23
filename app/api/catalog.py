import asyncio
import httpx
from secrets import compare_digest
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Query, Request
from sqlalchemy import desc, func, select

from app.core.normalize import gtin
from app.core.settings import SyncTarget
from app.db.catalog import (
    by_barcode, confirm_match, describe_offer, describe_product, lock_import, nutrition_for,
    offer_query, row_dict, save_stores, search_query,
)
from app.db.models import MatchCandidate, Offer, PriceHistory, Product, RetailerProduct, Store, SyncJob
from app.schemas.catalog import Channel, Context
from app.schemas.planning import NearbyRequest, NearbyResponse, RetailersResponse
from app.workers.sync import run_target

router = APIRouter(prefix="/api/v1")
OutputLimit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0)]
NetworkId = Annotated[str, Query(max_length=40)]
City = Annotated[str | None, Query(max_length=80)]
StoreId = Annotated[str | None, Query(max_length=80)]


def get_catalog(request: Request):
    return request.app.state.catalog


def select_providers(catalog, names):
    missing = set(names or ()) - catalog.providers.keys()
    if missing:
        raise HTTPException(422, f"Неизвестные источники: {', '.join(sorted(missing))}")
    return [provider for key, provider in catalog.providers.items() if not names or key in names]


def error_code(status):
    return {"auth_required": 403, "rate_limited": 429, "unavailable": 503}.get(status["status"], 502)


async def require_product(db, product_id):
    product = await db.get(Product, product_id)
    if product is None:
        raise HTTPException(404, "Товар не найден")
    return product


async def context_for(catalog, retailer, city, store_id, channel):
    provider = catalog.providers.get(retailer)
    if provider and provider.requires_store and store_id:
        async with catalog.sessions() as db:
            record = await db.get(Store, (retailer, store_id))
        if record and city and record.city and city.casefold() != record.city.casefold():
            raise HTTPException(422, "Магазин принадлежит другому городу")
        city = record.city if record else None
    effective_channel = provider.price_channel(channel or "pickup") if provider else (channel or "pickup")
    return Context(city=city, store_id=store_id, channel=effective_channel)


@router.get("/products/search", tags=["Товары"])
async def search(
    request: Request, q: Annotated[str, Query(min_length=1, max_length=120)],
    retailer: Annotated[list[str] | None, Query()] = None, city: City = None, store_id: StoreId = None,
    channel: Channel | None = None, has_nutrition: bool | None = None, live: bool = True,
    limit: OutputLimit = 20, offset: Offset = 0,
):
    catalog = get_catalog(request)
    if not q.strip():
        raise HTTPException(422, "Введите название товара")
    providers = select_providers(catalog, retailer)
    scoped = [provider.id for provider in providers if provider.requires_store]
    scoped_retailer = scoped[0] if len(scoped) == 1 else "lenta" if "lenta" in scoped else ""
    context = await context_for(catalog, scoped_retailer, city, store_id, channel)
    if live:
        imported, statuses = await catalog.search(q.strip(), context, providers, scoped_retailer=scoped_retailer)
    else:
        imported, statuses = set(), {}
    statement = search_query(q, imported, retailer, city, store_id, channel, has_nutrition)
    async with catalog.sessions() as db:
        products = (await db.scalars(statement.offset(offset).limit(limit + 1))).all()
        return {
            "items": [await describe_product(db, p) for p in products[:limit]], "sources": statuses,
            "offset": offset, "limit": limit, "has_more": len(products) > limit,
        }


@router.get("/products/barcode/{barcode}", tags=["Товары"])
async def by_gtin(
    request: Request, barcode: str, retailer: Annotated[list[str] | None, Query()] = None, live: bool = True,
    limit: OutputLimit = 20, offset: Offset = 0,
):
    if not gtin(barcode):
        raise HTTPException(422, "Неверный GTIN или контрольная цифра")
    catalog = get_catalog(request)
    providers = select_providers(catalog, retailer)
    statuses = await catalog.barcode(barcode, providers, Context()) if live and offset == 0 else {}
    stmt = by_barcode(barcode)
    if retailer:
        stmt = stmt.where(Product.id.in_(select(RetailerProduct.product_id).where(RetailerProduct.retailer_id.in_(retailer))))
    async with catalog.sessions() as db:
        matches = (await db.scalars(stmt.offset(offset).limit(limit + 1))).all()
        if not matches and not offset:
            if statuses and all(s["status"] != "available" for s in statuses.values()):
                raise HTTPException(503, {"message": "Источники недоступны", "sources": statuses})
            raise HTTPException(404, {"message": "Товар не найден", "sources": statuses})
        return {"items": [await describe_product(db, p) for p in matches[:limit]], "sources": statuses,
                "has_more": len(matches) > limit, "offset": offset, "limit": limit}


@router.get("/products/{product_id}", tags=["Товары"])
async def product(request: Request, product_id: UUID):
    async with get_catalog(request).sessions() as db:
        return await describe_product(db, await require_product(db, product_id), full=True)


@router.get("/products/{product_id}/nutrition", tags=["Товары"])
async def nutrition(request: Request, product_id: UUID):
    async with get_catalog(request).sessions() as db:
        return {"items": await nutrition_for(db, await require_product(db, product_id))}


@router.get("/products/{product_id}/offers", tags=["Товары"])
async def offers(
    request: Request, product_id: UUID, retailer: Annotated[list[str] | None, Query()] = None,
    city: City = None, store_id: StoreId = None, channel: Channel | None = None,
    limit: OutputLimit = 20, offset: Offset = 0,
):
    catalog = get_catalog(request)
    select_providers(catalog, retailer)
    async with catalog.sessions() as db:
        await require_product(db, product_id)
        statement = offer_query(product_id, retailer, city, store_id, channel)
        rows = (await db.execute(statement.order_by(Offer.fetched_at.desc(), Offer.id).offset(offset).limit(limit + 1))).all()
        return {
            "items": [describe_offer(offer, ref, catalog.settings.price_refresh_minutes) for offer, ref in rows[:limit]],
            "has_more": len(rows) > limit, "offset": offset, "limit": limit,
        }


@router.get("/products/{product_id}/price-history", tags=["Товары"])
async def price_history(
    request: Request, product_id: UUID, retailer: Annotated[list[str] | None, Query()] = None,
    city: City = None, store_id: StoreId = None, channel: Channel | None = None,
    limit: OutputLimit = 20, offset: Offset = 0,
):
    catalog = get_catalog(request)
    select_providers(catalog, retailer)
    async with catalog.sessions() as db:
        await require_product(db, product_id)
        statement = offer_query(product_id, retailer, city, store_id, channel).with_only_columns(Offer.id)
        rows = (await db.execute(select(PriceHistory, Offer, RetailerProduct)
                .join(Offer, PriceHistory.offer_id == Offer.id)
                .join(RetailerProduct, Offer.retailer_product_id == RetailerProduct.id)
                .where(PriceHistory.offer_id.in_(statement))
                .order_by(PriceHistory.fetched_at.desc(), PriceHistory.id.desc()).offset(offset).limit(limit + 1))).all()
        entries = [{
            **row_dict(history), "source": ref.retailer_id, "store_id": offer.store_id or None,
            "city": offer.city, "channel": offer.channel,
        } for history, offer, ref in rows[:limit]]
        return {"items": entries, "has_more": len(rows) > limit, "offset": offset, "limit": limit}


@router.get("/retailers", tags=["Источники"], response_model=RetailersResponse)
async def retailers(request: Request):
    return {"items": [
        {**await provider.health_check(), **provider.retailer_info()}
        for provider in get_catalog(request).providers.values() if provider.is_store
    ]}


@router.get("/providers/status", tags=["Источники"])
async def provider_status(request: Request):
    return {"items": [await p.health_check() for p in get_catalog(request).providers.values()]}


@router.get("/retailers/{retailer}/products/{external_id}", tags=["Источники"])
async def external_product(
    request: Request, retailer: str, external_id: str, city: City = None, store_id: StoreId = None,
    channel: Channel | None = None,
):
    catalog = get_catalog(request)
    provider, = select_providers(catalog, [retailer])
    context = await context_for(catalog, retailer, city, store_id, channel)
    item, status = await catalog.request(provider, "product", provider.get_product(external_id, context))
    if status["status"] != "available":
        raise HTTPException(error_code(status), status)
    if item is None:
        raise HTTPException(404, "Товар отсутствует в выбранном каталоге")
    imported = await catalog.import_batches([(retailer, [item])])
    if not imported:
        raise HTTPException(409, "Фасовка товара изменилась, требуется сверка")
    async with catalog.sessions() as db:
        product = await require_product(db, next(iter(imported)))
        return await describe_product(db, product, full=True)


@router.get("/retailers/vkusvill/discounts", tags=["Источники"])
async def vkusvill_discounts(request: Request, q: Annotated[str, Query(max_length=120)] = "", page: Annotated[int, Query(ge=1, le=99999)] = 1):
    catalog = get_catalog(request)
    provider = catalog.providers["vkusvill"]
    items, status = await catalog.request(provider, "discounts", provider.discounts(q, page))
    if items is None:
        raise HTTPException(error_code(status), status)
    await catalog.import_batches([(provider.id, items)])
    return {"items": items, "page": page, "source": provider.id}


@router.get("/stores", tags=["Источники"])
async def stores(
    request: Request, retailer: NetworkId, city: City = None, live: bool = True,
    limit: OutputLimit = 20, offset: Offset = 0,
):
    catalog = get_catalog(request)
    provider, = select_providers(catalog, [retailer])
    status = {"status": "skipped"}
    if live and offset == 0:
        rows, status = await catalog.request(provider, "stores", provider.get_stores(city))
        if rows:
            async with catalog.sessions.begin() as db:
                await lock_import(db)
                await save_stores(db, retailer, rows)
    async with catalog.sessions() as db:
        stmt = select(Store).filter_by(retailer_id=retailer)
        if city:
            stmt = stmt.where(func.lower(Store.city) == city.lower())
        rows = (await db.scalars(stmt.order_by(Store.city, Store.external_id).offset(offset).limit(limit + 1))).all()
        return {"items": [row_dict(s) for s in rows[:limit]], "source": status, "has_more": len(rows) > limit,
                "offset": offset, "limit": limit}


@router.get("/stores/lenta/nearest", tags=["Источники"])
async def lenta_nearest(
    request: Request, latitude: Annotated[float, Query(ge=-90, le=90)],
    longitude: Annotated[float, Query(ge=-180, le=180)],
):
    catalog = get_catalog(request)
    provider = catalog.providers["lenta"]
    rows, status = await catalog.request(provider, "hubs", provider.get_hubs(latitude, longitude))
    if rows is None:
        raise HTTPException(error_code(status), status)
    async with catalog.sessions.begin() as db:
        await lock_import(db)
        await save_stores(db, provider.id, [row for row, _ in rows])
    return {"items": [{**row.model_dump(), "distance_m": distance} for row, distance in sorted(
        rows, key=lambda pair: pair[1] if pair[1] is not None else float("inf"),
    )]}


@router.post("/stores/nearby", tags=["Источники"], response_model=NearbyResponse, response_model_exclude_unset=True)
async def nearby_stores(request: Request, body: NearbyRequest):
    catalog = get_catalog(request)
    providers = [provider for provider in catalog.providers.values()
                 if provider.is_store and not provider.blocked and "nearby" in provider.capabilities]
    latitude, longitude = round(body.latitude, 3), round(body.longitude, 3)
    outcomes = await asyncio.gather(*(
        catalog.request(provider, "nearby", provider.nearby_stores(latitude, longitude))
        for provider in providers
    ))
    batches = []
    retailers = []
    for provider, (rows, status) in zip(providers, outcomes):
        nearest = sorted(rows or [], key=lambda pair: (pair[1], pair[0].external_id))[:body.limit]
        if nearest:
            batches.append((provider.id, [store for store, _ in nearest]))
        retailers.append({
            "retailer": provider.id, "name": provider.name, "status": status,
            "items": [{**store.model_dump(), "distance_m": distance} for store, distance in nearest],
        })
    if batches:
        async with catalog.sessions.begin() as db:
            await lock_import(db)
            for retailer, stores in batches:
                await save_stores(db, retailer, stores)
    return {"retailers": retailers}


def require_admin(request, token):
    actual = get_catalog(request).settings.admin_token.get_secret_value()
    if not actual or not token or not compare_digest(actual.encode(), token.encode()):
        raise HTTPException(401, "Необходим X-Admin-Token")


@router.post("/sync", tags=["Синхронизация"])
async def sync(request: Request, target: SyncTarget, x_admin_token: Annotated[str | None, Header()] = None):
    require_admin(request, x_admin_token)
    catalog = get_catalog(request)
    select_providers(catalog, [target.provider])
    return await run_target(catalog, target)


@router.get("/sync", tags=["Синхронизация"])
async def sync_jobs(request: Request, limit: OutputLimit = 20, offset: Offset = 0, x_admin_token: Annotated[str | None, Header()] = None):
    require_admin(request, x_admin_token)
    async with get_catalog(request).sessions() as db:
        rows = (await db.scalars(select(SyncJob).order_by(desc(SyncJob.started_at), SyncJob.id).offset(offset).limit(limit + 1))).all()
        return {"items": [row_dict(job) for job in rows[:limit]], "has_more": len(rows) > limit}


@router.get("/matches", tags=["Сопоставление"])
async def matches(request: Request, limit: OutputLimit = 20, offset: Offset = 0, x_admin_token: Annotated[str | None, Header()] = None):
    require_admin(request, x_admin_token)
    async with get_catalog(request).sessions() as db:
        rows = (await db.execute(
            select(MatchCandidate, RetailerProduct, Product)
            .join(RetailerProduct, MatchCandidate.retailer_product_id == RetailerProduct.id)
            .join(Product, MatchCandidate.candidate_id == Product.id)
            .where(MatchCandidate.state == "pending").order_by(RetailerProduct.id, Product.id).offset(offset).limit(limit + 1),
        )).all()
        return {"items": [{**row_dict(m), "source_product": row_dict(ref), "candidate_name": p.name}
                          for m, ref, p in rows[:limit]], "has_more": len(rows) > limit}


@router.post("/matches/{retailer_product_id}/{candidate_id}/confirm", tags=["Сопоставление"])
async def confirm(
    request: Request, retailer_product_id: int, candidate_id: UUID, x_admin_token: Annotated[str | None, Header()] = None,
):
    require_admin(request, x_admin_token)
    async with get_catalog(request).sessions.begin() as db:
        status = await confirm_match(db, retailer_product_id, candidate_id)
        if status != "confirmed":
            raise HTTPException(404 if status == "missing" else 409, status)
    return {"state": status, "product_id": candidate_id}

@router.post("/stores/place", summary="Страна и населённый пункт по координатам")
async def place_name(request: Request, body: NearbyRequest):
    try:
        return await request.app.state.places.lookup(body.latitude, body.longitude)
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(503, "Сервис названий мест временно недоступен") from exc
