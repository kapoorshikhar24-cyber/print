"""Unit tests for Decimal-based pricing service."""
from services.pricing_service import calculate_cost

BASE_SETTINGS = {
    "bw_single_rate": 2.0,
    "bw_duplex_rate": 3.0,
    "color_single_rate": 10.0,
    "color_duplex_rate": 16.0,
    "staple_fee": 5.0,
    "spiral_binding_fee": 40.0,
    "lamination_fee": 20.0,
    "a3_multiplier": 2.0,
    "a5_multiplier": 0.75,
    "tax_percent": 0.0,
    "min_order_amount": 0.0,
}


def test_bw_single_basic():
    res = calculate_cost(10, 2, "bw", "single", "A4", "none", BASE_SETTINGS)
    assert res["total_sheets"] == 20
    assert res["total"] == 40.0


def test_bw_duplex_odd_pages():
    res = calculate_cost(5, 1, "bw", "duplex-long", "A4", "none", BASE_SETTINGS)
    # 2 duplex pairs (2 * 3 = 6) + 1 single remainder (2) = 8
    assert res["sheets_per_copy"] == 3
    assert res["total"] == 8.0


def test_nup_and_a3_color():
    res = calculate_cost(8, 1, "color", "single", "A3", "lamination", BASE_SETTINGS, nup=4)
    # 8 pages / 4-up = 2 logical pages * 10 * 2 (A3) = 40 + 20 lamination = 60
    assert res["logical_pages"] == 2
    assert res["print_subtotal"] == 40.0
    assert res["finishing_fee"] == 20.0
    assert res["total"] == 60.0


def test_coupon_discount_and_tax():
    res = calculate_cost(
        10, 1, "color", "single", "A4", "none", BASE_SETTINGS,
        tax_percent=18.0, discount_percent=10.0,
    )
    # Subtotal 100 - 10% (10) = 90 taxable + 18% GST (16.20) = 106.20
    assert res["discount"] == 10.0
    assert res["tax_amount"] == 16.2
    assert res["total"] == 106.2


def test_min_order_amount():
    s = dict(BASE_SETTINGS, min_order_amount=10.0)
    res = calculate_cost(1, 1, "bw", "single", "A4", "none", s)
    assert res["total"] == 10.0
