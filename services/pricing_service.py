"""Decimal-based server-side pricing engine for PrintFlow Express."""
from __future__ import annotations

import math
from decimal import Decimal, ROUND_HALF_UP
from typing import Any


def _d(val: Any, fallback: str = "0") -> Decimal:
    try:
        return Decimal(str(val))
    except Exception:
        return Decimal(fallback)


def _money(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def calculate_cost(
    selected_pages: int,
    copies: int,
    color_mode: str,
    sides: str,
    paper_size: str,
    finishing: str,
    settings: dict[str, Any],
    nup: int = 1,
    tax_percent: float | None = None,
    discount_percent: float = 0.0,
    discount_fixed: float = 0.0,
) -> dict[str, Any]:
    """Calculate print cost using exact Decimal arithmetic.

    Supports B&W/Color, Single/Double-sided, A4/A3/A5/Letter/Legal,
    N-up (1, 2, 4, 6, 9, 16), stapling, spiral binding, lamination,
    coupons/discounts, tax %, and minimum order amount.
    """
    copies = max(1, int(copies))
    nup = nup if nup in (1, 2, 4, 6, 9, 16) else 1
    logical_pages = max(1, math.ceil(max(1, int(selected_pages)) / nup))

    size_mult = Decimal("1.0")
    if paper_size == "A3":
        size_mult = _d(settings.get("a3_multiplier", 2.0), "2.0")
    elif paper_size == "A5":
        size_mult = _d(settings.get("a5_multiplier", 0.75), "0.75")

    is_duplex = sides in ("duplex-long", "duplex-short")
    is_color = color_mode == "color"
    single_rate = _d(settings.get("color_single_rate" if is_color else "bw_single_rate", 2.0))
    duplex_rate = _d(settings.get("color_duplex_rate" if is_color else "bw_duplex_rate", 3.0))

    if is_duplex:
        full_pairs = logical_pages // 2
        remainder = logical_pages % 2
        per_copy_print = (full_pairs * duplex_rate + remainder * single_rate) * size_mult
        sheets_per_copy = math.ceil(logical_pages / 2)
    else:
        per_copy_print = logical_pages * single_rate * size_mult
        sheets_per_copy = logical_pages

    finishing_per_copy = Decimal("0")
    if finishing == "stapled":
        finishing_per_copy = _d(settings.get("staple_fee", 5.0))
    elif finishing == "spiral":
        finishing_per_copy = _d(settings.get("spiral_binding_fee", 40.0))
    elif finishing == "lamination":
        finishing_per_copy = _d(settings.get("lamination_fee", 20.0))

    print_subtotal = _money(per_copy_print * copies)
    finishing_fee = _money(finishing_per_copy * copies)
    subtotal = print_subtotal + finishing_fee

    discount = Decimal("0")
    if discount_percent > 0:
        discount += subtotal * (_d(discount_percent) / Decimal("100"))
    if discount_fixed > 0:
        discount += _d(discount_fixed)
    discount = _money(min(subtotal, max(Decimal("0"), discount)))

    taxable = max(Decimal("0"), subtotal - discount)
    tax_rate = _d(settings.get("tax_percent", 0.0) if tax_percent is None else tax_percent)
    tax_amount = _money(taxable * (tax_rate / Decimal("100"))) if tax_rate > 0 else Decimal("0.00")

    total = _money(taxable + tax_amount)
    min_order = _d(settings.get("min_order_amount", 0.0))
    if min_order > 0 and total < min_order:
        total = _money(min_order)

    return {
        "logical_pages": logical_pages,
        "nup": nup,
        "sheets_per_copy": sheets_per_copy,
        "total_sheets": sheets_per_copy * copies,
        "print_subtotal": float(print_subtotal),
        "finishing_fee": float(finishing_fee),
        "discount": float(discount),
        "tax_percent": float(tax_rate),
        "tax_amount": float(tax_amount),
        "total": float(total),
    }
