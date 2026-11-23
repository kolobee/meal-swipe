from sqlalchemy import and_, func, or_, select, tuple_

from app.db.catalog import row_dict
from app.db.models import Nutrition, Offer, PriceHistory, Product, RetailerProduct
from app.schemas.catalog import NutritionInput, OfferInput, ProductInput


async def saved_ingredient_products(db, retailer, context, rule):
    statement = (
        select(Product, RetailerProduct, Offer, Nutrition)
        .select_from(RetailerProduct)
        .join(Product, Product.id == RetailerProduct.product_id)
        .join(Offer, Offer.retailer_product_id == RetailerProduct.id)
        .outerjoin(Nutrition, and_(Nutrition.product_id == Product.id, Nutrition.source == retailer))
        .where(
            RetailerProduct.retailer_id == retailer,
            Offer.store_id == (context.store_id or ""),
            Offer.channel == context.channel,
            *(func.lower(RetailerProduct.catalog_name).contains(prefix, autoescape=True) for prefix in rule.prefixes),
        )
        .order_by(Offer.fetched_at.desc(), Offer.id)
        .limit(60)
    )
    rows = (await db.execute(statement)).all()
    snapshots = {}
    incomplete = [offer.id for _, _, offer, _ in rows if not offer.price_basis or
                  (offer.price_type == "loyalty" and offer.regular is None)]
    if incomplete:
        price = PriceHistory.prices
        previous = select(PriceHistory).where(
            PriceHistory.offer_id.in_(incomplete), price["currency"].astext == "RUB",
            price["price_basis"].astext.is_not(None),
            or_(price["price_type"].astext != "loyalty", price["regular"].astext.is_not(None)),
        ).distinct(PriceHistory.offer_id).order_by(PriceHistory.offer_id, PriceHistory.fetched_at.desc(), PriceHistory.id.desc())
        snapshots = {row.offer_id: row for row in await db.scalars(previous)}

    def last_price(offer):
        values = row_dict(offer)
        if previous := snapshots.get(offer.id):
            values.update(previous.prices, fetched_at=previous.fetched_at, available=offer.available)
        return OfferInput.model_validate(values)

    return [
        ProductInput(
            external_id=ref.external_id, name=ref.catalog_name, url=ref.url, quantity=product.quantity,
            unit=product.unit, pack_count=product.pack_count, fetched_at=ref.fetched_at,
            offers=[last_price(offer)],
            nutrition=NutritionInput.model_validate(row_dict(nutrition)) if nutrition else None,
        )
        for product, ref, offer, nutrition in rows
        if rule.matches(ref.catalog_name)
    ]


async def saved_product_nutrition(db, keys):
    statement = (
        select(RetailerProduct.retailer_id, RetailerProduct.external_id, Nutrition)
        .join(Nutrition, Nutrition.product_id == RetailerProduct.product_id)
        .where(
            tuple_(RetailerProduct.retailer_id, RetailerProduct.external_id).in_(keys),
            (Nutrition.source == RetailerProduct.retailer_id) | (Nutrition.source == "openfoodfacts"),
        )
        .order_by((Nutrition.source == RetailerProduct.retailer_id).desc(), Nutrition.fetched_at.desc())
    )
    profiles = {}
    for retailer, sku, row in (await db.execute(statement)).all():
        profiles.setdefault((retailer, sku), []).append((row.source, NutritionInput.model_validate(row_dict(row))))
    return profiles
