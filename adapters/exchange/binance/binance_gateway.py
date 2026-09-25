"""
Thin transport wrapper over python-binance client.
"""

from concurrent.futures import ThreadPoolExecutor
import json
import requests
import time
from uuid import uuid4

from binance.exceptions import BinanceAPIException

from adapters.persistence.action_guard import FileActionGuard


WITHDRAWAL_RETRY_DELAY_SECONDS = 120


class WithdrawalRetryCooldown(RuntimeError):
    """A confirmed temporary Binance rejection deferred the next withdrawal."""


class BinanceGateway:
    def __init__(self, client, action_guard=None):
        self.client = client
        self.action_guard = action_guard or FileActionGuard.from_env()
        self._parallel_sessions = {}
        self._withdraw_retry_at = 0.0

    def get_trade_fee(self, symbol):
        return self.client.get_trade_fee(symbol=symbol)

    def get_symbol_ticker(self, symbol):
        return self.client.get_symbol_ticker(symbol=symbol)

    def get_order_book(self, symbol, limit):
        return self.client.get_order_book(symbol=symbol, limit=limit)

    def get_orderbook_tickers(self, symbols):
        symbols = tuple(dict.fromkeys(str(symbol).upper() for symbol in symbols))
        payload = self._direct_request(
            key="book_tickers",
            path="ticker/bookTicker",
            signed=False,
            data={"symbols": json.dumps(symbols, separators=(",", ":"))},
        )
        if not isinstance(payload, list):
            raise ValueError("Invalid Binance book-ticker response")
        return payload

    def get_avg_price(self, symbol):
        return self.client.get_avg_price(symbol=symbol)

    def get_account_commission(self, symbol):
        # python-binance 1.0.31 does not expose this Spot endpoint yet.
        return self.client._get(
            "account/commission",
            signed=True,
            version="v3",
            data={"symbol": symbol},
        )

    def get_account_commissions(self, symbols):
        """Read independent signed commission endpoints concurrently."""
        unique_symbols = tuple(dict.fromkeys(str(symbol).upper() for symbol in symbols))
        with ThreadPoolExecutor(max_workers=len(unique_symbols)) as executor:
            results = executor.map(
                lambda symbol: (
                    symbol,
                    self._direct_request(
                        key=f"commission:{symbol}",
                        path="account/commission",
                        signed=True,
                        data={"symbol": symbol},
                    ),
                ),
                unique_symbols,
            )
            return dict(results)

    def get_parallel_market_data(self, reference_periods, *, limit):
        """Read each symbol on its own session so books arrive in parallel."""
        items = tuple(reference_periods.items())
        requests_to_make = []
        for symbol, avg_price_mins in items:
            requests_to_make.append(
                (symbol, "book", "depth", {"symbol": symbol, "limit": limit})
            )
            reference_path = "avgPrice" if avg_price_mins else "ticker/price"
            requests_to_make.append(
                (symbol, "reference", reference_path, {"symbol": symbol})
            )

        def read_endpoint(spec):
            symbol, value_name, path, data = spec
            value = self._direct_request(
                key=f"market:{symbol}:{value_name}",
                path=path,
                signed=False,
                data=data,
            )
            return symbol, value_name, value

        result = {symbol: {} for symbol, _ in items}
        with ThreadPoolExecutor(max_workers=len(requests_to_make)) as executor:
            for symbol, value_name, value in executor.map(
                read_endpoint,
                requests_to_make,
            ):
                result[symbol][value_name] = value
        return result

    def _direct_request(self, *, key, path, signed, data):
        """Use a dedicated requests session for safe concurrent client reads."""
        session = self._parallel_sessions.get(key)
        if session is None:
            session = requests.Session()
            session.headers.update(dict(self.client.session.headers))
            self._parallel_sessions[key] = session
        kwargs = self.client._get_request_kwargs(
            "get",
            signed,
            data=dict(data),
        )
        uri = self.client._create_api_uri(path, signed=signed, version="v3")
        response = session.get(uri, **kwargs)
        return self.client._handle_response(response)

    def get_klines(self, symbol, interval, limit):
        return self.client.get_klines(symbol=symbol, interval=interval, limit=limit)

    def get_asset_balance(self, asset):
        return self.client.get_asset_balance(asset=asset)

    def futures_position_information(self):
        return self.client.futures_position_information()

    def get_symbol_info(self, symbol):
        return self.client.get_symbol_info(symbol)

    def get_exchange_info(self):
        return self.client.get_exchange_info()

    def get_account(self):
        return self.client.get_account()

    def create_order(self, **kwargs):
        return self.client.create_order(**kwargs)

    def withdraw(
        self,
        *,
        coin,
        address,
        amount,
        network,
        retain_until_destination=False,
    ):
        retry_after = self._withdraw_retry_at - time.monotonic()
        if retry_after > 0:
            self.action_guard.ensure_clear()
            raise WithdrawalRetryCooldown(
                f"Binance withdrawal cooldown: retry in {retry_after:.0f}s after pending-deposit rejection"
            )
        operation_id = "arb-" + uuid4().hex
        parameters = dict(coin=coin, address=address, amount=amount, network=network, withdrawOrderId=operation_id)
        self.action_guard.begin("binance_withdrawal", operation_id, parameters)
        try:
            try:
                result = self.client.withdraw(**parameters)
            except Exception as error:
                error_details = {
                    "error_type": type(error).__name__,
                    "message": str(error),
                }
                pending_deposit_rejection = (
                    isinstance(error, BinanceAPIException)
                    and error.code == -9000
                    and error.message.startswith("[RW00441]")
                )
                if isinstance(error, BinanceAPIException) and (
                    error.code == -4026 or pending_deposit_rejection
                ):
                    error_details["code"] = error.code
                    self.action_guard.complete(
                        operation_id,
                        status="rejected",
                        details=error_details,
                    )
                    if pending_deposit_rejection:
                        self._withdraw_retry_at = time.monotonic() + WITHDRAWAL_RETRY_DELAY_SECONDS
                else:
                    self.action_guard.observe(
                        operation_id,
                        "submission_unknown",
                        error_details,
                    )
                raise
            if not isinstance(result, dict) or not isinstance(result.get("id"), str) or not result["id"]:
                self.action_guard.observe(
                    operation_id,
                    "response_invalid",
                    {"response": result},
                )
                raise ValueError("Withdrawal response must contain its exchange identity")
            if not retain_until_destination:
                self.action_guard.complete(
                    operation_id,
                    status="accepted",
                    details={"response": result},
                )
            else:
                self.action_guard.observe(
                    operation_id,
                    "accepted_waiting_for_destination",
                    {"response": result},
                )
            return {**result, "action_operation_id": operation_id}
        finally:
            self.action_guard.release()

    def confirm_withdrawal(self, operation_id):
        self.action_guard.confirm(operation_id, status="destination_confirmed")
