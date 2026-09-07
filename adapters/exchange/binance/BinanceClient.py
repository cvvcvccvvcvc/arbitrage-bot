"""
Facade over Binance read/action services.

Compatibility note:
- Keep this module/path and `BinanceClient` alias for legacy imports.
"""

import os

from binance.client import Client
from dotenv import load_dotenv

from adapters.exchange.binance.binance_action_service import BinanceActionService
from adapters.exchange.binance.binance_executor import BinanceOrderExecutor
from adapters.exchange.binance.binance_gateway import BinanceGateway
from adapters.exchange.binance.binance_read_service import BinanceReadService


class BinanceTradingService(BinanceReadService, BinanceActionService):
    def __init__(self, config, timeout=30, action_guard=None):
        self.MY_ADDRESS = config.MY_ADDRESS

        load_dotenv()
        api_key = os.getenv("BINANCE_API_KEY")
        api_secret = os.getenv("BINANCE_API_SECRET")

        self.client = Client(api_key, api_secret, requests_params={"timeout": timeout})
        self.gateway = BinanceGateway(self.client, action_guard=action_guard)
        self.order_executor = BinanceOrderExecutor(self.gateway, action_guard=self.gateway.action_guard)

        self._init_read_service(config=config, gateway=self.gateway)
        self._init_action_service(gateway=self.gateway, order_executor=self.order_executor)


# Backward-compatible alias. Prefer BinanceTradingService in new code.
BinanceClient = BinanceTradingService
