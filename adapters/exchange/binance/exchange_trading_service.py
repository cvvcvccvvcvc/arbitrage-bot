"""
Canonical runtime exchange service import.

Current implementation delegates to BinanceTradingService.
"""

from adapters.exchange.binance.binance_trading_service import BinanceTradingService

ExchangeTradingService = BinanceTradingService

__all__ = ["ExchangeTradingService", "BinanceTradingService"]
