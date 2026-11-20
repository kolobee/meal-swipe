from sqlalchemy import and_, func, select, tuple_

from app.db.catalog import row_dict
from app.db.models import Nutrition, Offer, Product, RetailerProduct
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
            Offer.available.is_not(False),
            *(func.lower(RetailerProduct.catalog_name).contains(prefix, autoescape=True) for prefix in rule.prefixes),
        )
        .order_by(Offer.fetched_at.desc(), Offer.id)
        .limit(60)
    )
    rows = (await db.execute(statement)).all()
    return [
        ProductInput(
            external_id=ref.external_id, name=ref.catalog_name, url=ref.url, quantity=product.quantity,
            unit=product.unit, pack_count=product.pack_count, fetched_at=ref.fetched_at,
            offers=[OfferInput.model_validate(row_dict(offer))],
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
