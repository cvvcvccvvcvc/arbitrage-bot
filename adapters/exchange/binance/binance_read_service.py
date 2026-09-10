"""
Read-only Binance service: prices, balances, and symbol metadata.
"""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import time

from loguru import logger

from domain.models.exchange import (
    CommissionSchedule,
    MarketBuyContext,
    MarketExitContext,
    MarketExitQuote,
    MarketSellContext,
    MarketSellQuote,
    OrderBookLevel,
    SellRouteLeg,
    SellRoutePlan,
    SymbolMeta,
)
from domain.planners.market_sell_quote import (
    choose_market_exit_quote,
    effective_sell_commission_rate,
    quote_market_sell_from_context,
)


class BinanceReadService:
    MARKET_QUOTE_DEPTH_LIMIT = 100
    DISCOUNT_BALANCE_SAFETY_FACTOR = Decimal("1.20")
    SYMBOL_META_TTL_SECONDS = 60.0
    MARKET_SNAPSHOT_MAX_AGE_SECONDS = 5.0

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
        self.alternative_main_pair = str(
            getattr(config, "alternative_main_pair", "") or ""
        ).upper()
        self.alternative_additional_pair = str(
            getattr(config, "alternative_additional_pair", "") or ""
        ).upper()
        self.alternative_token_name = str(
            getattr(config, "alternative_token_name", "") or ""
        ).upper()
        self._symbol_meta_cache: dict[str, SymbolMeta] = {}
        self._symbol_meta_cached_at = 0.0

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
        if self.alternative_main_pair:
            # Exchange metadata is large and stable. Pay this cost at startup,
            # before an opportunity exists, and keep the hot path to live data.
            self._get_cached_symbol_metas(
                (
                    self.symbol,
                    self.alternative_main_pair,
                    self.alternative_additional_pair,
                )
            )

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

    def get_best_market_exit_price(self) -> float:
        """Return the best direct or routed top-of-book price in deposit tokens."""
        if not self.alternative_main_pair:
            return self.get_best_bid_price()
        payload = self.gateway.get_orderbook_tickers(
            (
                self.symbol,
                self.alternative_main_pair,
                self.alternative_additional_pair,
            )
        )
        try:
            by_symbol = {str(row["symbol"]).upper(): row for row in payload}
            direct = Decimal(by_symbol[self.symbol]["bidPrice"])
            routed = (
                Decimal(by_symbol[self.alternative_main_pair]["bidPrice"])
                / Decimal(by_symbol[self.alternative_additional_pair]["askPrice"])
            )
        except (KeyError, TypeError, ValueError, ArithmeticError) as error:
            raise ValueError("Invalid Binance multi-symbol book ticker response") from error
        if direct <= 0 or routed <= 0:
            raise ValueError("Binance market-exit top-of-book prices must be positive")
        return float(max(direct, routed))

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
                standard_buyer=Decimal(standard["buyer"]),
                special_taker=Decimal(special["taker"]),
                special_seller=Decimal(special["seller"]),
                special_buyer=Decimal(special["buyer"]),
                tax_taker=Decimal(tax["taker"]),
                tax_seller=Decimal(tax["seller"]),
                tax_buyer=Decimal(tax["buyer"]),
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

    @staticmethod
    def _parse_book_levels(
        payload: dict,
        *,
        symbol: str,
        side: str,
    ) -> tuple[OrderBookLevel, ...]:
        try:
            raw_levels = payload[side]
            levels = tuple(
                OrderBookLevel(price=Decimal(level[0]), quantity=Decimal(level[1]))
                for level in raw_levels
            )
        except (KeyError, TypeError, ValueError, IndexError) as error:
            raise ValueError(
                f"Invalid Binance order book response for {symbol}"
            ) from error
        if not levels:
            raise ValueError(f"Binance order book has no {side} for {symbol}")
        return levels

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
        return self.quote_market_sell_context(
            self.get_market_sell_context(),
            paired_amount,
        )

    def _get_market_notional_reference_price(
        self,
        symbol_meta: SymbolMeta,
    ) -> Decimal | None:
        if (
            symbol_meta.min_notional <= 0
            and not symbol_meta.max_notional.is_finite()
        ):
            return None
        try:
            if symbol_meta.notional_avg_price_mins == 0:
                payload = self.gateway.get_symbol_ticker(symbol=symbol_meta.symbol)
            else:
                payload = self.gateway.get_avg_price(symbol=symbol_meta.symbol)
                if int(payload["mins"]) != symbol_meta.notional_avg_price_mins:
                    raise ValueError(
                        "Binance average-price interval does not match symbol filter"
                    )
            reference_price = Decimal(payload["price"])
        except Exception as error:
            raise RuntimeError(
                "Binance market-notional reference price is unavailable"
            ) from error
        if not reference_price.is_finite() or reference_price <= 0:
            raise ValueError("Invalid Binance market-notional reference price")
        return reference_price

    def get_market_sell_context(self) -> MarketSellContext:
        """Read quantity-independent inputs once for local size selection."""
        if self.additional_pair:
            raise NotImplementedError("Exact market quote is not implemented for routed pairs")

        symbol_meta = self.get_symbol_meta(self.symbol)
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
        notional_reference_price = self._get_market_notional_reference_price(
            symbol_meta
        )

        paired_available = Decimal(str(self.get_balance("paired")))
        # Read the main book last so its bids are as fresh as possible when the
        # local selection starts.
        bids = self._read_bid_levels(self.symbol, limit=self.MARKET_QUOTE_DEPTH_LIMIT)
        return MarketSellContext(
            symbol_meta=symbol_meta,
            commission_schedule=schedule,
            bids=bids,
            discount_balance_quote_value=discount_balance_quote_value,
            paired_available=paired_available,
            inventory_buffer_rate=Decimal(str(self.taker_fee)),
            captured_at_monotonic=time.monotonic(),
            notional_reference_price=notional_reference_price,
        )

    @staticmethod
    def _account_free_balance(account: dict, asset: str) -> Decimal:
        try:
            row = next(
                balance
                for balance in account["balances"]
                if str(balance["asset"]).upper() == asset.upper()
            )
            value = Decimal(row["free"])
        except (KeyError, StopIteration, TypeError, ValueError) as error:
            raise ValueError(f"Binance account balance is unavailable for {asset}") from error
        if not value.is_finite() or value < 0:
            raise ValueError(f"Invalid Binance free balance for {asset}")
        return value

    @staticmethod
    def _reference_price_from_snapshot(
        payload: dict,
        *,
        symbol_meta: SymbolMeta,
    ) -> Decimal | None:
        if symbol_meta.min_notional <= 0 and not symbol_meta.max_notional.is_finite():
            return None
        try:
            if symbol_meta.notional_avg_price_mins:
                if int(payload["mins"]) != symbol_meta.notional_avg_price_mins:
                    raise ValueError("Binance average-price interval does not match symbol filter")
            price = Decimal(payload["price"])
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError(
                f"Invalid Binance notional reference for {symbol_meta.symbol}"
            ) from error
        if not price.is_finite() or price <= 0:
            raise ValueError(f"Invalid Binance notional reference for {symbol_meta.symbol}")
        return price

    def _get_cached_symbol_metas(self, symbols: tuple[str, ...]) -> dict[str, SymbolMeta]:
        if time.monotonic() - getattr(self, "_symbol_meta_cached_at", 0.0) > self.SYMBOL_META_TTL_SECONDS:
            self._symbol_meta_cache.clear()
        missing = tuple(symbol for symbol in symbols if symbol not in self._symbol_meta_cache)
        if missing:
            try:
                exchange_info = self.gateway.get_exchange_info()
                rows = {
                    str(row["symbol"]).upper(): row
                    for row in exchange_info["symbols"]
                }
            except (KeyError, TypeError, ValueError) as error:
                raise ValueError("Invalid Binance exchange-info response") from error
            for symbol in missing:
                info = rows.get(symbol)
                if info is None:
                    raise ValueError(f"Symbol info not found: {symbol}")
                self._symbol_meta_cache[symbol] = self._parse_symbol_meta(
                    symbol,
                    info,
                )
            self._symbol_meta_cached_at = time.monotonic()
        return {symbol: self._symbol_meta_cache[symbol] for symbol in symbols}

    def get_market_exit_contexts(
        self,
        *,
        commission_schedules: dict[str, CommissionSchedule] | None = None,
    ) -> tuple[MarketExitContext, ...]:
        """Read all direct/routed market inputs with parallel public snapshots."""
        if not self.alternative_main_pair:
            direct = self.get_market_sell_context()
            route = SellRoutePlan(
                legs=(
                    SellRouteLeg(
                        symbol=self.symbol,
                        asset_to_sell=self.paired_token_name,
                        amount_source="input",
                        amount_multiplier=1.0,
                    ),
                ),
                name="direct",
            )
            return (
                MarketExitContext(
                    route=route,
                    sell=direct,
                    buy=None,
                    discount_balance_deposit_value=direct.discount_balance_quote_value,
                ),
            )

        symbols = (
            self.symbol,
            self.alternative_main_pair,
            self.alternative_additional_pair,
        )
        metas = self._get_cached_symbol_metas(symbols)
        reference_periods = {
            symbol: metas[symbol].notional_avg_price_mins for symbol in symbols
        }
        reference_periods["BNBUSDT"] = 0
        captured_at = time.monotonic()
        try:
            worker_count = 3 if commission_schedules is None else 2
            with ThreadPoolExecutor(max_workers=worker_count) as executor:
                commissions_future = None
                if commission_schedules is None:
                    commissions_future = executor.submit(
                        self.gateway.get_account_commissions,
                        symbols,
                    )
                account_future = executor.submit(self.gateway.get_account)
                market_future = executor.submit(
                    self.gateway.get_parallel_market_data,
                    reference_periods,
                    limit=self.MARKET_QUOTE_DEPTH_LIMIT,
                )
                account = account_future.result()
                market_data = market_future.result()
                if commissions_future is not None:
                    commission_payloads = commissions_future.result()
                    schedules = {
                        symbol: self._parse_commission_schedule(
                            commission_payloads[symbol]
                        )
                        for symbol in symbols
                    }
                else:
                    schedules = {
                        symbol: commission_schedules[symbol]
                        for symbol in symbols
                    }
        except Exception as error:
            raise RuntimeError("Complete Binance market-exit snapshot is unavailable") from error
        if time.monotonic() - captured_at > self.MARKET_SNAPSHOT_MAX_AGE_SECONDS:
            raise RuntimeError("Binance market-exit snapshot is stale after slow network reads")

        direct_meta = metas[self.symbol]
        routed_sell_meta = metas[self.alternative_main_pair]
        bridge_meta = metas[self.alternative_additional_pair]
        if (
            direct_meta.base_asset != self.paired_token_name
            or direct_meta.quote_asset != self.deposit_token_name
            or routed_sell_meta.base_asset != self.paired_token_name
            or routed_sell_meta.quote_asset != self.alternative_token_name
            or bridge_meta.base_asset != self.deposit_token_name
            or bridge_meta.quote_asset != self.alternative_token_name
        ):
            raise ValueError("Configured market exit symbols do not form S -> USDT -> USDC")

        paired_available = self._account_free_balance(account, self.paired_token_name)
        free_discount_asset = self._account_free_balance(account, "BNB")
        direct_bids = self._parse_book_levels(
            market_data[self.symbol]["book"], symbol=self.symbol, side="bids"
        )
        routed_bids = self._parse_book_levels(
            market_data[self.alternative_main_pair]["book"],
            symbol=self.alternative_main_pair,
            side="bids",
        )
        bridge_asks = self._parse_book_levels(
            market_data[self.alternative_additional_pair]["book"],
            symbol=self.alternative_additional_pair,
            side="asks",
        )
        bnb_bids = self._parse_book_levels(
            market_data["BNBUSDT"]["book"], symbol="BNBUSDT", side="bids"
        )
        bnb_usdt_value = free_discount_asset * bnb_bids[0].price
        bnb_deposit_value = bnb_usdt_value / bridge_asks[0].price

        direct_schedule = schedules[self.symbol]
        routed_schedule = schedules[self.alternative_main_pair]
        direct_buffer = max(
            Decimal(str(self.taker_fee)),
            effective_sell_commission_rate(
                direct_schedule,
                apply_standard_discount=False,
            ),
        )
        routed_buffer = effective_sell_commission_rate(
            routed_schedule,
            apply_standard_discount=False,
        )
        direct_context = MarketSellContext(
            symbol_meta=direct_meta,
            commission_schedule=direct_schedule,
            bids=direct_bids,
            discount_balance_quote_value=bnb_deposit_value,
            paired_available=paired_available,
            inventory_buffer_rate=direct_buffer,
            captured_at_monotonic=captured_at,
            notional_reference_price=self._reference_price_from_snapshot(
                market_data[self.symbol]["reference"],
                symbol_meta=direct_meta,
            ),
        )
        routed_context = MarketSellContext(
            symbol_meta=routed_sell_meta,
            commission_schedule=routed_schedule,
            bids=routed_bids,
            discount_balance_quote_value=bnb_usdt_value,
            paired_available=paired_available,
            inventory_buffer_rate=routed_buffer,
            captured_at_monotonic=captured_at,
            notional_reference_price=self._reference_price_from_snapshot(
                market_data[self.alternative_main_pair]["reference"],
                symbol_meta=routed_sell_meta,
            ),
        )
        bridge_context = MarketBuyContext(
            symbol_meta=bridge_meta,
            commission_schedule=schedules[self.alternative_additional_pair],
            asks=bridge_asks,
            captured_at_monotonic=captured_at,
            notional_reference_price=self._reference_price_from_snapshot(
                market_data[self.alternative_additional_pair]["reference"],
                symbol_meta=bridge_meta,
            ),
        )
        return (
            MarketExitContext(
                route=SellRoutePlan(
                    legs=(
                        SellRouteLeg(
                            symbol=self.symbol,
                            asset_to_sell=self.paired_token_name,
                            amount_source="input",
                            amount_multiplier=1.0,
                        ),
                    ),
                    name="direct",
                ),
                sell=direct_context,
                buy=None,
                discount_balance_deposit_value=bnb_deposit_value,
            ),
            MarketExitContext(
                route=SellRoutePlan(
                    legs=(
                        SellRouteLeg(
                            symbol=self.alternative_main_pair,
                            asset_to_sell=self.paired_token_name,
                            amount_source="input",
                            amount_multiplier=1.0,
                        ),
                        SellRouteLeg(
                            symbol=self.alternative_additional_pair,
                            asset_to_sell=self.alternative_token_name,
                            amount_source="previous_received",
                            amount_multiplier=1.0,
                        ),
                    ),
                    name="via_usdt",
                ),
                sell=routed_context,
                buy=bridge_context,
                discount_balance_deposit_value=bnb_deposit_value,
            ),
        )

    def refresh_market_exit_contexts(
        self,
        contexts: tuple[MarketExitContext, ...],
    ) -> tuple[MarketExitContext, ...]:
        schedules = {}
        for context in contexts:
            schedules[context.sell.symbol_meta.symbol] = (
                context.sell.commission_schedule
            )
            if context.buy is not None:
                schedules[context.buy.symbol_meta.symbol] = (
                    context.buy.commission_schedule
                )
        return self.get_market_exit_contexts(commission_schedules=schedules)

    def quote_market_exit_contexts(
        self,
        contexts: tuple[MarketExitContext, ...],
        paired_amount: float,
        *,
        deposit_price_usd: float,
        route_min_increment_usd: float,
    ) -> tuple[MarketExitQuote, dict[str, MarketExitQuote]]:
        return choose_market_exit_quote(
            contexts=contexts,
            paired_amount=paired_amount,
            route_min_increment_usd=Decimal(str(route_min_increment_usd)),
            deposit_price_usd=Decimal(str(deposit_price_usd)),
            discount_balance_safety_factor=self.DISCOUNT_BALANCE_SAFETY_FACTOR,
        )

    def quote_market_sell_context(
        self,
        context: MarketSellContext,
        paired_amount: float,
    ) -> MarketSellQuote:
        return quote_market_sell_from_context(
            context=context,
            paired_amount=paired_amount,
            discount_balance_safety_factor=self.DISCOUNT_BALANCE_SAFETY_FACTOR,
        )

    def refresh_market_sell_context(self, context: MarketSellContext) -> MarketSellContext:
        """Refresh volatile book and free inventory before final acceptance."""
        paired_available = Decimal(str(self.get_balance("paired")))
        return MarketSellContext(
            symbol_meta=context.symbol_meta,
            commission_schedule=context.commission_schedule,
            bids=self._read_bid_levels(self.symbol, limit=self.MARKET_QUOTE_DEPTH_LIMIT),
            discount_balance_quote_value=context.discount_balance_quote_value,
            paired_available=paired_available,
            inventory_buffer_rate=context.inventory_buffer_rate,
            captured_at_monotonic=time.monotonic(),
            notional_reference_price=context.notional_reference_price,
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
        if (
            symbol in getattr(self, "_symbol_meta_cache", {})
            and time.monotonic() - self._symbol_meta_cached_at < self.SYMBOL_META_TTL_SECONDS
        ):
            return self._symbol_meta_cache[symbol]
        info = self.gateway.get_symbol_info(symbol)
        if not info:
            raise ValueError(f"Symbol info not found: {symbol}")
        return self._parse_symbol_meta(symbol, info)

    @staticmethod
    def _parse_symbol_meta(symbol: str, info: dict) -> SymbolMeta:
        if info.get("status", "TRADING") != "TRADING":
            raise ValueError(f"Binance symbol is not trading: {symbol}")
        if info.get("isSpotTradingAllowed") is False:
            raise ValueError(f"Binance Spot trading is disabled: {symbol}")
        if info.get("quoteOrderQtyMarketAllowed") is False:
            raise ValueError(f"Binance quoteOrderQty MARKET orders are disabled: {symbol}")
        lot_filter = next(
            (flt for flt in info["filters"] if flt["filterType"] == "LOT_SIZE"),
            None,
        )
        if lot_filter is None:
            raise ValueError(f"LOT_SIZE filter not found: {symbol}")
        market_lot_filter = next(
            (flt for flt in info["filters"] if flt["filterType"] == "MARKET_LOT_SIZE"),
            None,
        )
        notional_filters = tuple(
            flt
            for flt in info["filters"]
            if flt["filterType"] in {"NOTIONAL", "MIN_NOTIONAL"}
        )
        market_min_qty = Decimal("0")
        market_max_qty = Decimal("Infinity")
        market_step_size = Decimal("0")
        if market_lot_filter is not None:
            market_min_qty = Decimal(market_lot_filter.get("minQty", "0"))
            raw_market_max = Decimal(market_lot_filter.get("maxQty", "0"))
            market_max_qty = raw_market_max if raw_market_max > 0 else Decimal("Infinity")
            market_step_size = Decimal(market_lot_filter.get("stepSize", "0"))
        min_notional = Decimal("0")
        max_notional = Decimal("Infinity")
        notional_avg_price_mins = 0
        applicable_periods: set[int] = set()
        for notional_filter in notional_filters:
            if notional_filter["filterType"] == "MIN_NOTIONAL":
                applies_min = bool(notional_filter.get("applyToMarket", False))
                applies_max = False
            else:
                applies_min = bool(notional_filter.get("applyMinToMarket", False))
                applies_max = bool(notional_filter.get("applyMaxToMarket", False))
            if applies_min:
                min_notional = max(
                    min_notional,
                    Decimal(notional_filter.get("minNotional", "0")),
                )
            if applies_max:
                raw_max_notional = Decimal(notional_filter.get("maxNotional", "0"))
                if raw_max_notional > 0:
                    max_notional = min(max_notional, raw_max_notional)
            if applies_min or applies_max:
                applicable_periods.add(int(notional_filter.get("avgPriceMins", 0)))
        if len(applicable_periods) > 1:
            raise ValueError(
                f"Conflicting market-notional average periods for {symbol}"
            )
        if applicable_periods:
            notional_avg_price_mins = applicable_periods.pop()
        raw_max_qty = Decimal(lot_filter.get("maxQty", "0"))
        return SymbolMeta(
            symbol=symbol,
            base_asset=info["baseAsset"],
            quote_asset=info["quoteAsset"],
            step_size=Decimal(lot_filter["stepSize"]),
            quote_precision=info["quoteAssetPrecision"],
            min_qty=Decimal(lot_filter.get("minQty", "0")),
            max_qty=raw_max_qty if raw_max_qty > 0 else Decimal("Infinity"),
            market_min_qty=market_min_qty,
            market_max_qty=market_max_qty,
            market_step_size=market_step_size,
            min_notional=min_notional,
            max_notional=max_notional,
            notional_avg_price_mins=notional_avg_price_mins,
        )
