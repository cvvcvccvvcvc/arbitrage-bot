"""
Token USD price resolution service with pair fallbacks.
"""

from loguru import logger


class TokenPriceResolver:
    def __init__(self, *, exchange, is_stable_token_fn):
        self.exchange = exchange
        self.is_stable_token_fn = is_stable_token_fn

    def resolve_usd_price(self, token_name: str) -> float:
        token = str(token_name or "").upper()
        if self.is_stable_token_fn(token):
            return 1.0

        symbols_to_try = (f"{token}USDT", f"{token}USDC")
        last_error = None
        for symbol in symbols_to_try:
            try:
                price = float(self.exchange.get_price(specific_symbol=symbol))
            except Exception as e:
                last_error = e
                logger.warning(f"Failed to fetch {symbol} price: {e}")
                continue

            if price > 0:
                return price
            logger.warning(f"Invalid {symbol} price {price}. Trying fallback pair.")

        raise RuntimeError(
            f"Unable to resolve USD price for token {token}. "
            f"Tried pairs: {symbols_to_try[0]}, {symbols_to_try[1]}"
        ) from last_error
