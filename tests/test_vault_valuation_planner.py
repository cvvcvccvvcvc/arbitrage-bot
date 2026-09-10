import pytest

from domain.planners.vault_valuation import (
    average_tick,
    quote_at_tick,
    sqrt_ratio_at_tick,
)


PAIRED = "0x039e2fB66102314Ce7b64Ce5Ce3E5183bc94aD38"
DEPOSIT = "0x29219dd400f2Bf60E5a23d13Be72B486D4038894"


def test_tick_math_matches_researched_susdc_block():
    assert sqrt_ratio_at_tick(-311388) == 13725024864096480249669
    assert quote_at_tick(
        tick=-311388,
        base_amount=10**18,
        base_token_address=PAIRED,
        quote_token_address=DEPOSIT,
    ) == 30010


def test_tick_zero_quotes_one_whole_token_at_decimal_parity():
    assert sqrt_ratio_at_tick(0) == 2**96
    assert quote_at_tick(
        tick=0,
        base_amount=10**18,
        base_token_address="0x0000000000000000000000000000000000000001",
        quote_token_address="0x0000000000000000000000000000000000000002",
    ) == 10**18


def test_average_tick_rounds_negative_delta_toward_negative_infinity():
    assert average_tick(-5, 2) == -3
    with pytest.raises(ValueError, match="positive"):
        average_tick(-5, 0)


@pytest.mark.parametrize("tick", [-887273, 887273])
def test_tick_math_rejects_out_of_range_tick(tick):
    with pytest.raises(ValueError, match="outside"):
        sqrt_ratio_at_tick(tick)
