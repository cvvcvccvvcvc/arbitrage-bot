"""
Effectful execution helpers for Binance orders.
"""

from domain.models.exchange import OrderFill, OrderRequest


class BinanceOrderExecutor:
    def __init__(self, client):
        self.client = client

    def execute_market_order(self, order_request: OrderRequest) -> OrderFill:
        order_params = {
            "symbol": order_request.symbol,
            "side": order_request.side,
            "type": "MARKET",
        }
        if order_request.quantity is not None:
            order_params["quantity"] = order_request.quantity
        else:
            order_params["quoteOrderQty"] = order_request.quote_order_qty

        order = self.client.create_order(**order_params)

        if order_request.side == "SELL":
            sold = float(order["origQty"])
            received = float(order["cummulativeQuoteQty"])
        else:
            sold = float(order["cummulativeQuoteQty"])
            received = float(order["origQty"])

        return OrderFill(
            sold=sold,
            received=received,
            sold_asset=order_request.sold_asset,
            received_asset=order_request.received_asset,
            raw=order,
        )
