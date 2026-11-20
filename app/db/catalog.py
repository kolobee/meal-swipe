from datetime import timedelta
from decimal import Decimal

from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.normalize import gtin_key, name_key, scaled_nutrition
from app.db.models import MatchCandidate, Nutrition, Offer, PriceHistory, Product, ProductBarcode, Retailer, RetailerProduct, Store
from app.schemas.catalog import NutritionValues, ProductInput, utcnow

PRODUCT_FIELDS = ("name", "brand", "category", "description", "ingredients", "image_url", "quantity", "unit", "pack_count")
PRICE_FIELDS = ("currency", "price_type", "current", "regular", "old", "discount", "loyalty", "price_basis", "available")


def row_dict(row):
    return {column.name: getattr(row, column.name) for column in row.__table__.columns}


async def lock_import(db):
    # One transaction owns identity resolution and price transitions at a time.
    await db.execute(text("SELECT pg_advisory_xact_lock(21844, 1)"))


async def seed_retailers(db, providers):
    rows = [{"id": p.id, "name": p.name, "is_store": p.is_store} for p in providers]
    if rows:
        statement = insert(Retailer).values(rows)
        await db.execute(statement.on_conflict_do_nothing(index_elements=[Retailer.id]))


def packaging(item):
    return item.quantity, item.unit, item.pack_count


def exact_pack(first, second):
    return first.quantity is not None and second.quantity is not None and packaging(first) == packaging(second)


def packaging_conflict(first, second):
    return any(a is not None and b is not None and a != b for a, b in zip(packaging(first), packaging(second)))


def merge_fields(product, item, retailer, *, refresh_own=False):
    sources = dict(product.sources or {})
    for field in PRODUCT_FIELDS:
        value = getattr(item, field)
        provenance = sources.get(field, {})
        if value is not None and (getattr(product, field) is None or (refresh_own and provenance.get("source") == retailer)):
            setattr(product, field, value)
            sources[field] = {"source": retailer, "fetched_at": item.fetched_at.isoformat()}
    product.sources = sources
    product.name_key = name_key(product.name)
    product.brand_key = name_key(product.brand) if product.brand else None
    product.updated_at = max(product.updated_at or item.fetched_at, item.fetched_at)


async def import_offer(db, ref, offer):
    current = await db.scalar(select(Offer).filter_by(
        retailer_product_id=ref.id, store_id=offer.store_id, channel=offer.channel,
    ))
    if current and current.fetched_at >= offer.fetched_at:
        return
    values = offer.model_dump()
    snapshot = {field: values[field] for field in PRICE_FIELDS}
    for field, value in snapshot.items():
        if isinstance(value, Decimal):
            snapshot[field] = format(value, ".2f")
    if current is None:
        current = Offer(retailer_product_id=ref.id, **values)
        db.add(current)
        await db.flush()
        previous = None
    else:
        previous = await db.scalar(
            select(PriceHistory.prices).where(PriceHistory.offer_id == current.id)
            .order_by(PriceHistory.id.desc()).limit(1)
        )
        for key, value in values.items():
            setattr(current, key, value)
    # The comparison uses canonical decimal strings produced by normalized inputs.
    if previous is None or any(previous.get(field) != snapshot[field] for field in PRICE_FIELDS):
        db.add(PriceHistory(offer_id=current.id, prices=snapshot, fetched_at=offer.fetched_at))


async def upsert_nutrition(db, source, product_id, item):
    if item.nutrition is None:
        return
    values = {"product_id": product_id, "source": source, "fetched_at": item.fetched_at, **item.nutrition.model_dump()}
    statement = insert(Nutrition).values(**values)
    await db.execute(statement.on_conflict_do_update(
        index_elements=[Nutrition.product_id, Nutrition.source],
        set_={key: val for key, val in values.items() if key not in ("product_id", "source")},
        where=Nutrition.fetched_at < item.fetched_at,
    ))


async def import_product(db: AsyncSession, retailer: str, item: ProductInput) -> Product | None:
    ref = await db.scalar(select(RetailerProduct).filter_by(retailer_id=retailer, external_id=item.external_id))
    candidates = []
    match_source = "source_id"
    if ref:
        product = await db.get(Product, ref.product_id)
        if packaging_conflict(product, item):
            return None
    else:
        keys = [gtin_key(code) for code in item.barcodes]
        if keys:
            by_code = (await db.scalars(select(Product).where(
                Product.id.in_(select(ProductBarcode.product_id).where(ProductBarcode.gtin14.in_(keys))),
            ).limit(30))).all()
            exact = [candidate for candidate in by_code if exact_pack(candidate, item)]
            product = exact[0] if len(exact) == 1 else None
            if product:
                match_source = "gtin_and_packaging"
            else:
                candidates = [(candidate.id, "gtin_review", Decimal("0.850"))
                              for candidate in by_code if not packaging_conflict(candidate, item)]
        else:
            product = None
            if item.brand and item.quantity and item.unit:
                by_name = (await db.scalars(select(Product).filter_by(
                    name_key=name_key(item.name), brand_key=name_key(item.brand),
                    quantity=item.quantity, unit=item.unit, pack_count=item.pack_count,
                ).limit(10))).all()
                candidates = [(candidate.id, "name_brand_packaging", Decimal("0.650")) for candidate in by_name]
        if product is None:
            product = Product(name=item.name, name_key=name_key(item.name), sources={})
            product.sources = {"name": {"source": retailer, "fetched_at": item.fetched_at.isoformat()}}
            db.add(product)
        merge_fields(product, item, retailer)
        await db.flush()
        ref = RetailerProduct(
            product_id=product.id, retailer_id=retailer, external_id=item.external_id, catalog_name=item.name,
            url=item.url, attributes=item.attributes, fetched_at=item.fetched_at, match_source=match_source,
            match_confidence=Decimal("1") if match_source == "gtin_and_packaging" else None,
        )
        db.add(ref)
        await db.flush()
        for candidate_id, source, confidence in candidates:
            db.add(MatchCandidate(retailer_product_id=ref.id, candidate_id=candidate_id,
                                  source=source, confidence=confidence))

    if item.fetched_at >= ref.fetched_at:
        merge_fields(product, item, retailer, refresh_own=True)
        ref.catalog_name = item.name
        ref.url = item.url or ref.url
        ref.attributes = {**ref.attributes, **item.attributes}
        ref.fetched_at = item.fetched_at

    for code in item.barcodes:
        statement = insert(ProductBarcode).values(
            product_id=product.id, code=code, gtin14=gtin_key(code), source=retailer,
            barcode_type={8: "EAN-8", 12: "UPC-A", 13: "EAN-13", 14: "GTIN-14"}[len(code)],
        )
        await db.execute(statement.on_conflict_do_nothing())
    await upsert_nutrition(db, retailer, product.id, item)
    for offer in item.offers:
        await import_offer(db, ref, offer)
    return product


async def save_stores(db, retailer, stores):
    for offset in range(0, len(stores), 300):
        unique = {store.external_id: store for store in stores[offset:offset + 300]}
        stmt = insert(Store).values([{"retailer_id": retailer, **s.model_dump()} for s in unique.values()])
        fields = ("code", "city", "address", "latitude", "longitude", "store_type", "fetched_at")
        await db.execute(stmt.on_conflict_do_update(
            index_elements=[Store.retailer_id, Store.external_id],
            set_={field: getattr(stmt.excluded, field) for field in fields},
            where=Store.fetched_at < stmt.excluded.fetched_at,
        ))


def by_barcode(code):
    return select(Product).where(
        Product.id.in_(select(ProductBarcode.product_id).where(ProductBarcode.gtin14 == gtin_key(code)))
    ).order_by(Product.updated_at.desc(), Product.id)


def offer_query(product_id=None, retailer=None, city=None, store_id=None, channel=None):
    query = select(Offer, RetailerProduct).join(RetailerProduct, Offer.retailer_product_id == RetailerProduct.id)
    if product_id:
        query = query.where(RetailerProduct.product_id == product_id)
    if retailer:
        query = query.where(RetailerProduct.retailer_id.in_(retailer))
    if city:
        query = query.where(func.lower(Offer.city) == city.lower())
    if store_id:
        query = query.where(Offer.store_id == store_id)
    if channel:
        query = query.where(Offer.channel == channel)
    return query


def search_query(query, imported, retailers, city, store, channel, nutrition):
    result = select(Product)
    term = name_key(query)
    if term:
        result = result.where(or_(Product.name_key.contains(term, autoescape=True), Product.id.in_(imported)))
    else:
        result = result.where(Product.id.in_(imported))
    if city or store or channel:
        offers = offer_query(retailer=retailers, city=city, store_id=store, channel=channel)
        result = result.where(Product.id.in_(offers.with_only_columns(RetailerProduct.product_id)))
    elif retailers:
        result = result.where(Product.id.in_(
            select(RetailerProduct.product_id).where(RetailerProduct.retailer_id.in_(retailers))
        ))
    if nutrition is not None:
        present = select(Nutrition.product_id).where(Nutrition.product_id == Product.id).exists()
        result = result.where(present if nutrition else ~present)
    return result.order_by(Product.name_key, Product.id)


async def nutrition_for(db, product):
    rows = (await db.scalars(select(Nutrition).filter_by(product_id=product.id).order_by(Nutrition.fetched_at.desc(), Nutrition.source))).all()
    response = []
    for row in rows:
        data = row_dict(row)
        data.pop("product_id")
        scaled = scaled_nutrition(NutritionValues.model_validate(data), row.basis, product.quantity, product.unit)
        response.append({**data, "per_package": scaled})
    return response


async def describe_product(db, product, *, full=False):
    codes = (await db.scalars(select(ProductBarcode).filter_by(product_id=product.id).order_by(ProductBarcode.code, ProductBarcode.source))).all()
    result = row_dict(product)
    result.pop("name_key")
    result.pop("brand_key")
    result["barcodes"] = [{"code": b.code, "type": b.barcode_type, "source": b.source} for b in codes]
    result["nutrition"] = await nutrition_for(db, product)
    if full:
        refs = (await db.scalars(select(RetailerProduct).filter_by(product_id=product.id).order_by(RetailerProduct.retailer_id))).all()
        result["retailer_products"] = [row_dict(ref) for ref in refs]
    return result


def describe_offer(offer, ref, max_age_minutes):
    return {**row_dict(offer), "source": ref.retailer_id, "retailer_id": ref.retailer_id,
            "external_id": ref.external_id, "product_id": ref.product_id, "store_id": offer.store_id or None,
            "stale": utcnow() - offer.fetched_at > timedelta(minutes=max_age_minutes)}


async def confirm_match(db, ref_id, candidate_id):
    await lock_import(db)
    match = await db.get(MatchCandidate, (ref_id, candidate_id))
    if match is None:
        return "missing"
    if match.state == "confirmed":
        return "confirmed"
    reference = await db.get(RetailerProduct, ref_id)
    origin, target = await db.get(Product, reference.product_id), await db.get(Product, candidate_id)
    if origin.id == target.id or packaging_conflict(origin, target):
        return "conflict"
    ref_count = await db.scalar(select(func.count()).select_from(RetailerProduct).filter_by(product_id=origin.id))
    if ref_count != 1:
        return "conflict"
    for b in (await db.scalars(select(ProductBarcode).filter_by(product_id=origin.id))).all():
        data = {**row_dict(b), "product_id": target.id}
        await db.execute(insert(ProductBarcode).values(**data).on_conflict_do_nothing())
    for n in (await db.scalars(select(Nutrition).filter_by(product_id=origin.id))).all():
        values = {**row_dict(n), "product_id": target.id}
        await db.execute(insert(Nutrition).values(**values).on_conflict_do_nothing())
    sources = dict(target.sources)
    for field in PRODUCT_FIELDS:
        if getattr(target, field) is None and getattr(origin, field) is not None:
            setattr(target, field, getattr(origin, field))
            sources[field] = origin.sources.get(field)
    target.sources = sources
    target.brand_key = name_key(target.brand) if target.brand else None
    target.updated_at = utcnow()
    reference.product_id = target.id
    reference.match_source = "manual"
    reference.match_confidence = Decimal("1")
    match.state = "confirmed"
    for other in (await db.scalars(select(MatchCandidate).where(
        MatchCandidate.retailer_product_id == ref_id, MatchCandidate.candidate_id != candidate_id,
    ))).all():
        other.state = "rejected"
    await db.flush()
    await db.delete(origin)
    return "confirmed"
