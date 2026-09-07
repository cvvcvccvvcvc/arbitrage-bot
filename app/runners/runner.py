import signal
from loguru import logger
from settings.bot_config import load_bot_config
from app.bot import ArbBot
from adapters.exchange.binance.exchange_trading_service import ExchangeTradingService
from adapters.chain.evm.rpcClient import rpcClient
from adapters.market_data.price_window import PriceWindow
from adapters.market_data.binance_price_stream import BinancePriceStream
from adapters.market_data.volatility_service import VolatilityService
from app.services.loop_scheduler import LoopScheduler
from adapters.observability.TradeLogger import TradeLogger
from adapters.persistence.action_guard import FileActionGuard

def install_signal_handlers(bot):
    def _handler(signum, frame):
        logger.info(f"Received signal {signum}, stopping...")
        bot.stop()
    signal.signal(signal.SIGINT, _handler)
    signal.signal(signal.SIGTERM, _handler)

def run_bot():
    config = load_bot_config()
    action_guard = FileActionGuard.from_env()
    action_guard.ensure_clear()
    price_window = PriceWindow(maxlen=5000)

    price_stream = BinancePriceStream(
        price_window=price_window,
        config=config
    )
    vol_service = VolatilityService(price_window=price_window)
    scheduler = LoopScheduler(config=config)
    cex = ExchangeTradingService(config=config, action_guard=action_guard)
    rpc = rpcClient(config=config, action_guard=action_guard)
    trade_logger = TradeLogger(cex, rpc, config)

    bot = ArbBot(
        config=config,
        rpcClient=rpc,
        exchange_service=cex,
        price_stream=price_stream,
        vol_service=vol_service,
        TradeLogger=trade_logger,
        scheduler=scheduler,
        action_guard=action_guard,
    )

    install_signal_handlers(bot)

    bot.run_forever()
