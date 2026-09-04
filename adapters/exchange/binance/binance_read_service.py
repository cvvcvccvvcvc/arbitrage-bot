"""
Read-only Binance service: prices, balances, and symbol metadata.
"""

from decimal import Decimal

from loguru import logger

from domain.models.exchange import SymbolMeta


class BinanceReadService:
    def _init_read_service(self, *, config, gateway) -> None:
        self.config = config
        self.gateway = gateway

        self.deposit_token_name = config.deposit_token_name
        self.paired_token_name = config.paired_token_name
        self.network = config.network
        self.symbol = config.symbol
        self.futures_symbol = config.futures_symbol
        self.exchange_deposit_token_reserve = float(
            getattr(config, "exchange_deposit_token_reserve", 0.0)
        )

        additional_pair = getattr(config, "additional_pair", False)
        if additional_pair:
            # if no direct pair on Binance (e.g. THEUSDC), use two legs
            self.additional_pair = additional_pair
            self.main_pair = config.main_pair
            self.additional_token_name = config.additional_token_name
            self.taker_fee_additional = float(
                self.gateway.get_trade_fee(symbol=self.additional_pair)[0]["takerCommission"]
            )
            self.taker_fee_main = float(
                self.gateway.get_trade_fee(symbol=self.main_pair)[0]["takerCommission"]
            )
            self.taker_fee = self.taker_fee_main + self.taker_fee_additional
        else:
            self.additional_pair = False
            self.main_pair = False
            self.taker_fee = float(
                self.gateway.get_trade_fee(symbol=self.symbol)[0]["takerCommission"]
            )

        self.refresh_balance_cache()

    def get_price(self, specific_symbol=None):
        if specific_symbol:
            ticker = self.gateway.get_symbol_ticker(symbol=specific_symbol)
            return float(ticker["price"])

        if self.additional_pair:
            main_price = float(self.gateway.get_symbol_ticker(symbol=self.main_pair)["price"])
            bridge_price = float(self.gateway.get_symbol_ticker(symbol=self.additional_pair)["price"])
            return main_price / bridge_price

        ticker = self.gateway.get_symbol_ticker(symbol=self.symbol)
        return float(ticker["price"])

    def get_token_price_usd(self, token_name: str) -> float:
        token = str(token_name or "").upper()
        if token in {"USDT", "USDC"}:
            return 1.0

        symbols_to_try = (f"{token}USDT", f"{token}USDC")
        last_error = None
        for symbol in symbols_to_try:
            try:
                price = float(self.get_price(specific_symbol=symbol))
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

    def get_balance(self, deposit_or_paired, spot_or_futures="spot", specific_symbol=None):
        if specific_symbol:
            return float(self.gateway.get_asset_balance(asset=specific_symbol)["free"])

        if deposit_or_paired not in ["deposit", "paired"]:
            raise ValueError("deposit_or_paired должен быть 'deposit' или 'paired'")

        asset_name = (
            self.deposit_token_name if deposit_or_paired == "deposit" else self.paired_token_name
        )

        if spot_or_futures == "spot":
            balance = float(self.gateway.get_asset_balance(asset=asset_name)["free"])
            exchange_reserve = float(getattr(self, "exchange_deposit_token_reserve", 0.0))
            if deposit_or_paired == "deposit" and exchange_reserve > 0:
                balance = max(0.0, balance - exchange_reserve)
            return balance

        if spot_or_futures == "futures":
            futures_positions = self.gateway.futures_position_information()
            for pos in futures_positions:
                if pos["symbol"] == self.futures_symbol:
                    return float(pos["positionAmt"])
            return 0.0

        raise ValueError("spot_or_futures должен быть 'spot' или 'futures'")

    def refresh_balance_cache(self):
        self.paired_spot_last = self.get_balance("paired", spot_or_futures="spot")
        self.paired_futures_last = self.get_balance("paired", spot_or_futures="futures")
        self.deposit_spot_last = self.get_balance("deposit", spot_or_futures="spot")

    def get_symbol_meta(self, symbol: str) -> SymbolMeta:
        info = self.gateway.get_symbol_info(symbol)
        if not info:
            raise ValueError(f"Symbol info not found: {symbol}")
        lot_filter = next(
            (flt for flt in info["filters"] if flt["filterType"] == "LOT_SIZE"),
            None,
        )
        if lot_filter is None:
            raise ValueError(f"LOT_SIZE filter not found: {symbol}")
        return SymbolMeta(
            symbol=symbol,
            base_asset=info["baseAsset"],
            quote_asset=info["quoteAsset"],
            step_size=Decimal(lot_filter["stepSize"]),
            quote_precision=info["quoteAssetPrecision"],
        )
