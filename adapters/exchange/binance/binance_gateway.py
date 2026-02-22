"""
Thin transport wrapper over python-binance client.
"""


class BinanceGateway:
    def __init__(self, client):
        self.client = client

    def get_trade_fee(self, symbol):
        return self.client.get_trade_fee(symbol=symbol)

    def get_symbol_ticker(self, symbol):
        return self.client.get_symbol_ticker(symbol=symbol)

    def get_asset_balance(self, asset):
        return self.client.get_asset_balance(asset=asset)

    def futures_position_information(self):
        return self.client.futures_position_information()

    def get_symbol_info(self, symbol):
        return self.client.get_symbol_info(symbol)

    def create_order(self, **kwargs):
        return self.client.create_order(**kwargs)

    def withdraw(self, *, coin, address, amount, network):
        return self.client.withdraw(
            coin=coin,
            address=address,
            amount=amount,
            network=network,
        )
