"""
Read-only Binance service: prices, balances, and symbol metadata.
"""

from decimal import Decimal

from loguru import logger

from adapters.exchange.binance.planner import build_market_order_request
from domain.models.exchange import (
    CommissionSchedule,
    MarketSellQuote,
    OrderBookLevel,
    SymbolMeta,
)
from domain.planners.market_sell_quote import (
    effective_sell_commission_rate,
    quote_market_sell,
)


class BinanceReadService:
    MARKET_QUOTE_DEPTH_LIMIT = 100
    DISCOUNT_BALANCE_SAFETY_FACTOR = Decimal("1.20")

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

    def get_best_bid_price(self) -> float:
        if self.additional_pair:
            raise NotImplementedError("Best-bid prefilter is not implemented for routed pairs")
        bids = self._read_bid_levels(self.symbol, limit=5)
        return float(bids[0].price)

    @staticmethod
    def _parse_commission_schedule(payload: dict) -> CommissionSchedule:
        try:
            standard = payload["standardCommission"]
            special = payload["specialCommission"]
            tax = payload["taxCommission"]
            discount = payload["discount"]
            enabled = bool(discount["enabledForAccount"] and discount["enabledForSymbol"])
            return CommissionSchedule(
                standard_taker=Decimal(standard["taker"]),
                standard_seller=Decimal(standard["seller"]),
                special_taker=Decimal(special["taker"]),
                special_seller=Decimal(special["seller"]),
                tax_taker=Decimal(tax["taker"]),
                tax_seller=Decimal(tax["seller"]),
                discount_enabled=enabled,
                discount_asset=str(discount["discountAsset"]).upper(),
                discount_multiplier=Decimal(discount["discount"]),
            )
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError("Invalid Binance account commission response") from error

    def _read_bid_levels(self, symbol: str, *, limit: int) -> tuple[OrderBookLevel, ...]:
        payload = self.gateway.get_order_book(symbol=symbol, limit=limit)
        try:
            raw_bids = payload["bids"]
            bids = tuple(
                OrderBookLevel(price=Decimal(level[0]), quantity=Decimal(level[1]))
                for level in raw_bids
            )
        except (KeyError, TypeError, ValueError, IndexError) as error:
            raise ValueError(f"Invalid Binance order book response for {symbol}") from error
        if not bids:
            raise ValueError(f"Binance order book has no bids for {symbol}")
        return bids

    def _get_discount_balance_quote_value(
        self,
        *,
        schedule: CommissionSchedule,
        quote_asset: str,
    ) -> Decimal | None:
        if not schedule.discount_enabled or schedule.discount_asset != "BNB":
            return None

        try:
            free_bnb = Decimal(self.gateway.get_asset_balance(asset="BNB")["free"])
            bnb_quote_bids = self._read_bid_levels(f"BNB{quote_asset}", limit=5)
            conservative_bnb_price = bnb_quote_bids[0].price
        except Exception as error:
            logger.warning(f"Unable to verify BNB commission balance; discount ignored: {error}")
            return None
        return free_bnb * conservative_bnb_price

    def get_market_sell_quote(self, paired_amount: float) -> MarketSellQuote:
        """Estimate a direct market sell using executable depth and account fees."""
        if self.additional_pair:
            raise NotImplementedError("Exact market quote is not implemented for routed pairs")

        symbol_meta = self.get_symbol_meta(self.symbol)
        order_request = build_market_order_request(
            symbol_meta=symbol_meta,
            amount_to_sell=Decimal(str(paired_amount)),
            asset_to_sell=self.paired_token_name,
        )
        if order_request.side != "SELL" or order_request.quantity is None:
            raise ValueError(f"Expected direct SELL request for {self.symbol}")

        quantity = Decimal(order_request.quantity)
        if quantity <= 0:
            raise ValueError("Executable Binance market sell quantity is zero")
        try:
            schedule = self._parse_commission_schedule(
                self.gateway.get_account_commission(symbol=self.symbol)
            )
        except Exception as error:
            raise RuntimeError("Exact Binance account commission is unavailable") from error

        discount_balance_quote_value = self._get_discount_balance_quote_value(
            schedule=schedule,
            quote_asset=symbol_meta.quote_asset,
        )

        # Read the main book last so its bids are as fresh as possible when the
        # plan is accepted.
        bids = self._read_bid_levels(self.symbol, limit=self.MARKET_QUOTE_DEPTH_LIMIT)
        undiscounted_rate = effective_sell_commission_rate(
            schedule,
            apply_standard_discount=False,
        )
        undiscounted_quote = quote_market_sell(
            quantity=quantity,
            bids=bids,
            commission_rate=undiscounted_rate,
            commission_discount_applied=False,
        )
        discounted_rate = effective_sell_commission_rate(
            schedule,
            apply_standard_discount=True,
        )
        required_discount_quote_value = (
            undiscounted_quote.gross_quote
            * discounted_rate
            * self.DISCOUNT_BALANCE_SAFETY_FACTOR
        )
        use_discount = (
            discount_balance_quote_value is not None
            and discount_balance_quote_value >= required_discount_quote_value
        )
        if not use_discount:
            return undiscounted_quote

        return quote_market_sell(
            quantity=quantity,
            bids=bids,
            commission_rate=discounted_rate,
            commission_discount_applied=True,
        )

    def get_recent_1s_price_points(self, limit: int) -> tuple[tuple[float, float], ...]:
        if self.additional_pair:
            raise NotImplementedError("Latency price history is not implemented for routed pairs")
        if limit < 2 or limit > 1000:
            raise ValueError("Binance 1s price history limit must be in [2, 1000]")
        payload = self.gateway.get_klines(symbol=self.symbol, interval="1s", limit=limit)
        try:
            points = tuple((float(row[0]) / 1000.0, float(row[4])) for row in payload)
        except (TypeError, ValueError, IndexError) as error:
            raise ValueError(f"Invalid Binance kline response for {self.symbol}") from error
        if len(points) < 2:
            raise ValueError(f"Insufficient Binance kline history for {self.symbol}")
        return points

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
