"""Pure Algebra/ICHI tick valuation helpers."""

_MAX_TICK = 887272
_Q128 = 1 << 128
_Q192 = 1 << 192
_UINT256_MAX = (1 << 256) - 1

_TICK_MULTIPLIERS = (
    (0x2, 0xFFF97272373D413259A46990580E213A),
    (0x4, 0xFFF2E50F5F656932EF12357CF3C7FDCC),
    (0x8, 0xFFE5CACA7E10E4E61C3624EAA0941CD0),
    (0x10, 0xFFCB9843D60F6159C9DB58835C926644),
    (0x20, 0xFF973B41FA98C081472E6896DFB254C0),
    (0x40, 0xFF2EA16466C96A3843EC78B326B52861),
    (0x80, 0xFE5DEE046A99A2A811C461F1969C3053),
    (0x100, 0xFCBE86C7900A88AEDCFFC83B479AA3A4),
    (0x200, 0xF987A7253AC413176F2B074CF7815E54),
    (0x400, 0xF3392B0822B70005940C7A398E4B70F3),
    (0x800, 0xE7159475A2C29B7443B29C7FA6E889D9),
    (0x1000, 0xD097F3BDFD2022B8845AD8F792AA5825),
    (0x2000, 0xA9F746462D870FDF8A65DC1F90E061E5),
    (0x4000, 0x70D869A156D2A1B890BB3DF62BAF32F7),
    (0x8000, 0x31BE135F97D08FD981231505542FCFA6),
    (0x10000, 0x9AA508B5B7A84E1C677DE54F3E99BC9),
    (0x20000, 0x5D6AF8DEDB81196699C329225EE604),
    (0x40000, 0x2216E584F5FA1EA926041BEDFE98),
    (0x80000, 0x48A170391F7DC42444E8FA2),
)


def sqrt_ratio_at_tick(tick: int) -> int:
    """Port of TickMath.getSqrtRatioAtTick with identical integer rounding."""
    tick = int(tick)
    absolute_tick = abs(tick)
    if absolute_tick > _MAX_TICK:
        raise ValueError("Tick is outside the Algebra/Uniswap range")
    ratio = (
        0xFFFcb933BD6FAD37AA2D162D1A594001
        if absolute_tick & 1
        else _Q128
    )
    for mask, multiplier in _TICK_MULTIPLIERS:
        if absolute_tick & mask:
            ratio = (ratio * multiplier) >> 128
    if tick > 0:
        ratio = _UINT256_MAX // ratio
    remainder_mask = (1 << 32) - 1
    return (ratio >> 32) + (1 if ratio & remainder_mask else 0)


def quote_at_tick(
    *,
    tick: int,
    base_amount: int,
    base_token_address: str,
    quote_token_address: str,
) -> int:
    """Port of OracleLibrary.getQuoteAtTick for raw token amounts."""
    if int(base_amount) < 0:
        raise ValueError("Base amount cannot be negative")
    try:
        base_address = int(base_token_address, 16)
        quote_address = int(quote_token_address, 16)
    except (TypeError, ValueError) as error:
        raise ValueError("Token addresses must be hexadecimal") from error
    if base_address == quote_address:
        raise ValueError("Base and quote token addresses must differ")

    sqrt_ratio_x96 = sqrt_ratio_at_tick(tick)
    if sqrt_ratio_x96 <= (1 << 128) - 1:
        ratio_x192 = sqrt_ratio_x96 * sqrt_ratio_x96
        if base_address < quote_address:
            return ratio_x192 * int(base_amount) // _Q192
        return _Q192 * int(base_amount) // ratio_x192

    ratio_x128 = sqrt_ratio_x96 * sqrt_ratio_x96 // (1 << 64)
    if base_address < quote_address:
        return ratio_x128 * int(base_amount) // _Q128
    return _Q128 * int(base_amount) // ratio_x128


def average_tick(tick_cumulative_delta: int, period: int) -> int:
    """Return the contract's time-weighted tick, rounded to negative infinity."""
    if int(period) <= 0:
        raise ValueError("TWAP period must be positive")
    return int(tick_cumulative_delta) // int(period)
