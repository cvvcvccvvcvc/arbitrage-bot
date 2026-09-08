from decimal import Decimal

import pytest

from domain.models.exchange import CommissionSchedule, OrderBookLevel
from domain.planners.market_sell_quote import (
    effective_sell_commission_rate,
    quote_market_sell,
)


def _schedule(**overrides):
    values = {
        "standard_taker": Decimal("0.00095"),
        "standard_seller": Decimal("0.00005"),
        "special_taker": Decimal("0.00010"),
        "special_seller": Decimal("0.00002"),
        "tax_taker": Decimal("0.00003"),
        "tax_seller": Decimal("0.00001"),
        "discount_enabled": True,
        "discount_asset": "BNB",
        "discount_multiplier": Decimal("0.75"),
    }
    values.update(overrides)
    return CommissionSchedule(**values)


def test_effective_sell_commission_discounts_only_standard_component():
    assert effective_sell_commission_rate(
        _schedule(), apply_standard_discount=True
    ) == Decimal("0.00091")


def test_effective_sell_commission_without_discount_uses_all_sell_components():
    assert effective_sell_commission_rate(
        _schedule(), apply_standard_discount=False
    ) == Decimal("0.00116")


def test_effective_sell_commission_rejects_non_finite_components():
    with pytest.raises(ValueError, match="finite and non-negative"):
        effective_sell_commission_rate(
            _schedule(tax_seller=Decimal("NaN")),
            apply_standard_discount=False,
        )


def test_market_sell_quote_walks_depth_and_reports_vwap_cost():
    quote = quote_market_sell(
        quantity=Decimal("3"),
        bids=(
            OrderBookLevel(Decimal("1.00"), Decimal("1")),
            OrderBookLevel(Decimal("0.99"), Decimal("5")),
        ),
        commission_rate=Decimal("0.001"),
        commission_discount_applied=False,
    )

    assert quote.gross_quote == Decimal("2.98")
    assert quote.vwap_price == Decimal("0.9933333333333333333333333333")
    assert quote.expected_commission == Decimal("0.00298")
    assert quote.net_quote == Decimal("2.97702")
    assert quote.depth_cost_bps == Decimal("66.66666666666666666666666700")
    assert quote.levels_consumed == 2


@pytest.mark.parametrize(
    "bids, message",
    [
        ((), "no bids"),
        ((OrderBookLevel(Decimal("1"), Decimal("1")),), "Insufficient bid depth"),
        (
            (
                OrderBookLevel(Decimal("1"), Decimal("2")),
                OrderBookLevel(Decimal("1.01"), Decimal("2")),
            ),
            "descending price",
        ),
    ],
)
def test_market_sell_quote_rejects_unexecutable_books(bids, message):
    with pytest.raises(ValueError, match=message):
        quote_market_sell(
            quantity=Decimal("3"),
            bids=bids,
            commission_rate=Decimal("0.001"),
            commission_discount_applied=False,
        )
