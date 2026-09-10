"""
Effectful execution helpers for Binance orders.
"""

import math
from uuid import uuid4

from binance.exceptions import BinanceAPIException

from adapters.persistence.action_guard import FileActionGuard

from domain.models.exchange import ExchangeFee, OrderFill, OrderRequest


class BinanceOrderExecutor:
    def __init__(self, client, action_guard=None):
        self.client = client
        self.action_guard = action_guard or getattr(client, "action_guard", None) or FileActionGuard.from_env()

    def execute_market_order(self, order_request: OrderRequest) -> OrderFill:
        order_params = {
            "symbol": order_request.symbol,
            "side": order_request.side,
            "type": "MARKET",
            "newOrderRespType": "FULL",
            "newClientOrderId": "arb-" + uuid4().hex,
        }
        if order_request.quantity is not None:
            order_params["quantity"] = order_request.quantity
        else:
            order_params["quoteOrderQty"] = order_request.quote_order_qty

        operation_id = order_params["newClientOrderId"]
        self.action_guard.begin("binance_order", operation_id, order_params)
        try:
            try:
                order = self.client.create_order(**order_params)
            except BinanceAPIException as error:
                # A duplicate identity can refer to an already accepted order.
                if error.status_code == 400 and (
                    error.code == -1013
                    or (error.code == -2010 and "duplicate" not in str(error).lower())
                ):
                    self.action_guard.complete(
                        operation_id,
                        status="rejected",
                        details={
                            "http_status": error.status_code,
                            "exchange_code": error.code,
                            "message": str(error),
                        },
                    )
                else:
                    self.action_guard.observe(
                        operation_id,
                        "submission_unknown",
                        {
                            "http_status": error.status_code,
                            "exchange_code": error.code,
                            "message": str(error),
                        },
                    )
                raise
            except Exception as error:
                self.action_guard.observe(
                    operation_id,
                    "submission_unknown",
                    {"error_type": type(error).__name__, "message": str(error)},
                )
                raise
            try:
                if (
                    order.get("clientOrderId") != operation_id
                    or order.get("symbol") != order_request.symbol
                    or order.get("side") != order_request.side
                ):
                    raise ValueError("Market order response does not match the submitted identity")
                fill = self._parse_fill(order_request, order)
            except Exception as error:
                self.action_guard.observe(
                    operation_id,
                    "response_invalid",
                    {
                        "error_type": type(error).__name__,
                        "message": str(error),
                        "response": order,
                    },
                )
                raise
            if order["status"] in {"FILLED", "CANCELED", "REJECTED", "EXPIRED", "EXPIRED_IN_MATCH"}:
                self.action_guard.complete(
                    operation_id,
                    status=str(order["status"]).lower(),
                    details={"response": order},
                )
            else:
                self.action_guard.observe(
                    operation_id,
                    "response_observed",
                    {"response": order},
                )
            return fill
        finally:
            self.action_guard.release()

    @staticmethod
    def _parse_fill(order_request, order):
        base_filled = float(order["executedQty"])
        quote_filled = float(order["cummulativeQuoteQty"])
        if not all(math.isfinite(amount) and amount >= 0 for amount in (base_filled, quote_filled)):
            raise ValueError("Market order fill amounts must be finite and non-negative")
        completed = order["status"] == "FILLED"
        if completed and (base_filled <= 0 or quote_filled <= 0):
            raise ValueError("FILLED market order must contain positive executed amounts")

        fees = []
        if base_filled > 0:
            fills = order.get("fills")
            if not isinstance(fills, list) or not fills:
                raise ValueError("Executed market order response is missing FULL fill commissions")
            for raw_fill in fills:
                if not isinstance(raw_fill, dict):
                    raise ValueError("Market order fill commission must be an object")
                fee_asset = str(raw_fill.get("commissionAsset") or "").upper()
                try:
                    fee_amount = float(raw_fill["commission"])
                except (KeyError, TypeError, ValueError) as error:
                    raise ValueError("Market order fill commission is invalid") from error
                if not fee_asset or not math.isfinite(fee_amount) or fee_amount < 0:
                    raise ValueError("Market order fill commission is invalid")
                fees.append(ExchangeFee(asset=fee_asset, amount=fee_amount))

        if order_request.side == "SELL":
            sold, received = base_filled, quote_filled
        else:
            sold, received = quote_filled, base_filled

        return OrderFill(
            sold=sold,
            received=received,
            sold_asset=order_request.sold_asset,
            received_asset=order_request.received_asset,
            raw=order,
            completed=completed,
            fees=tuple(fees),
        )
