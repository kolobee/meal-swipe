from dataclasses import dataclass
from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP

from app.core.normalize import MONEY_STEP


def rubles(value):
    return value.quantize(MONEY_STEP, rounding=ROUND_HALF_UP) if value is not None else None


def purchase_value(amount, option):
    units = amount / option["sale_quantity"]
    if option["price_basis"] in ("pack", "pc"):
        units = units.to_integral_value(rounding=ROUND_CEILING)
    return units * option["sale_price"]


def purchase_key(option):
    # Reuse package contents only for the same SKU, context and sale terms.
    return tuple(option.get(field) for field in (
        "source", "sku", "store_id", "channel", "sale_unit", "price_basis", "sale_quantity", "sale_price",
    ))


@dataclass
class Allocation:
    selections: list[dict | None]
    contents_used: dict
    purchase_cost: Decimal | None
    used_cost: Decimal | None


def allocate(rows, contents_used=None, retailer=None):
    used = dict(contents_used or {})
    selections = []
    purchase = consumed = Decimal(0)
    for row in rows:
        if not row.get("included", True):
            selections.append(None)
            continue
        amount = row["amount"]
        choices = []
        for option in row["offers"]:
            if retailer and option["source"] != retailer:
                continue
            key = purchase_key(option)
            before = used.get(key, Decimal(0))
            delta = purchase_value(before + amount, option) - purchase_value(before, option)
            choices.append((option, key, delta))
        if not choices:
            selections.append(None)
            continue
        option, key, delta = min(choices, key=lambda choice: (
            bool(choice[0].get("stale")), choice[2], choice[0]["cost"], choice[0]["available"] is not True,
        ))
        selections.append(option)
        used[key] = used.get(key, Decimal(0)) + amount
        purchase += delta
        if row.get("usage") == "frying_oil":
            consumed = None
        elif consumed is not None:
            consumed += option["cost"]

    needed = [selection for row, selection in zip(rows, selections) if row.get("included", True)]
    if not needed or any(selection is None for selection in needed):
        return Allocation(selections, dict(contents_used or {}), None, None)
    return Allocation(selections, used, purchase, consumed)
