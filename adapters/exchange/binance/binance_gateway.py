"""
Thin transport wrapper over python-binance client.
"""

from uuid import uuid4

from adapters.persistence.action_guard import FileActionGuard


class BinanceGateway:
    def __init__(self, client, action_guard=None):
        self.client = client
        self.action_guard = action_guard or FileActionGuard.from_env()

    def get_trade_fee(self, symbol):
        return self.client.get_trade_fee(symbol=symbol)

    def get_symbol_ticker(self, symbol):
        return self.client.get_symbol_ticker(symbol=symbol)

    def get_order_book(self, symbol, limit):
        return self.client.get_order_book(symbol=symbol, limit=limit)

    def get_account_commission(self, symbol):
        # python-binance 1.0.31 does not expose this Spot endpoint yet.
        return self.client._get(
            "account/commission",
            signed=True,
            version="v3",
            data={"symbol": symbol},
        )

    def get_klines(self, symbol, interval, limit):
        return self.client.get_klines(symbol=symbol, interval=interval, limit=limit)

    def get_asset_balance(self, asset):
        return self.client.get_asset_balance(asset=asset)

    def futures_position_information(self):
        return self.client.futures_position_information()

    def get_symbol_info(self, symbol):
        return self.client.get_symbol_info(symbol)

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
        operation_id = "arb-" + uuid4().hex
        parameters = dict(coin=coin, address=address, amount=amount, network=network, withdrawOrderId=operation_id)
        self.action_guard.begin("binance_withdrawal", operation_id, parameters)
        try:
            result = self.client.withdraw(**parameters)
            if not isinstance(result, dict) or not isinstance(result.get("id"), str) or not result["id"]:
                raise ValueError("Withdrawal response must contain its exchange identity")
            if not retain_until_destination:
                self.action_guard.complete(operation_id)
            return {**result, "action_operation_id": operation_id}
        finally:
            self.action_guard.release()

    def confirm_withdrawal(self, operation_id):
        self.action_guard.confirm(operation_id)
