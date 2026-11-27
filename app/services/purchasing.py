from dataclasses import dataclass
from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP

from app.core.normalize import MONEY_STEP, name_key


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


def pantry_key(name, unit):
    aliases = {"куриное филе": "филе грудки курицы", "овсяные хлопья": "хлопья овсяные"}
    key = name_key(name)
    return aliases.get(key, key), unit


def pantry_stock(entries):
    stock = {}
    for item in entries:
        key = pantry_key(item.name, item.unit)
        stock[key] = stock.get(key, Decimal(0)) + item.amount
    return stock


def take_from_home(stock, row):
    if not row.get("amount") or not stock:
        return Decimal(0)
    key = pantry_key(row["name"], row["unit"])
    quantity = min(stock.get(key, Decimal(0)), row["amount"])
    if quantity:
        stock[key] -= quantity
    return quantity


@dataclass
class Allocation:
    selections: list[dict | None]
    home_used: list[Decimal]
    line_costs: list[Decimal | None]
    pantry_left: dict
    contents_used: dict
    purchase_cost: Decimal | None
    used_cost: Decimal | None


def allocate(rows, contents_used=None, retailer=None, pantry=None):
    used = dict(contents_used or {})
    stock = dict(pantry or {})
    selections = []
    home_used, line_costs = [], []
    purchase = consumed = Decimal(0)
    for row in rows:
        home = take_from_home(stock, row) if row.get("included", True) else Decimal(0)
        home_used.append(home)
        line_costs.append(None)
        if not row.get("included", True):
            selections.append(None)
            continue
        amount = row["amount"]
        amount = amount - home if amount is not None else None
        choices = []
        for option in row["offers"]:
            if retailer and option["source"] != retailer:
                continue
            key = purchase_key(option)
            before = used.get(key, Decimal(0))
            delta = purchase_value(before + amount, option) - purchase_value(before, option)
            choices.append((option, key, delta))
        if amount == 0:
            line_costs[-1] = Decimal(0)
        if not choices:
            selections.append(None)
            if retailer is None:
                rate = row.get("estimate_per_unit")
                delta = amount * rate if rate is not None else Decimal(0)
                line_costs[-1] = delta
                purchase += delta
                if consumed is not None and rate is not None:
                    consumed += row["amount"] * rate
            if (amount == 0 and "estimate_per_unit" not in row) or row.get("usage") == "frying_oil":
                consumed = None
            continue
        option, key, delta = min(choices, key=lambda choice: (
            bool(choice[0].get("stale")), choice[2], choice[0]["cost"], choice[0]["available"] is not True,
        ))
        selections.append(option)
        used[key] = used.get(key, Decimal(0)) + amount
        line_costs[-1] = delta
        purchase += delta
        if row.get("usage") == "frying_oil":
            consumed = None
        elif consumed is not None:
            consumed += option["cost"]

    needed = [cost for row, cost in zip(rows, line_costs) if row.get("included", True)]
    if retailer is not None and (not needed or None in needed):
        return Allocation(selections, home_used, line_costs, dict(pantry or {}), dict(contents_used or {}), None, None)
    return Allocation(selections, home_used, line_costs, stock, used, purchase, consumed)
