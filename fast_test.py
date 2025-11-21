import signal
from loguru import logger
from config import BotConfig
from infra.bot import ArbBot
from infra.BinanceClient import BinanceClient
from infra.rpcClient import rpcClient
from core.price_stream import PriceWindow, BinancePriceStream
from core.volatility import VolatilityService
from core.scheduler import Scheduler
from infra.TradeLogger import TradeLogger
from loguru import logger

def install_signal_handlers(bot):
    def _handler(signum, frame):
        logger.info(f"Received signal {signum}, stopping...")
        bot.stop()
    signal.signal(signal.SIGINT, _handler)
    signal.signal(signal.SIGTERM, _handler)

def run_bot():
    price_window = PriceWindow(maxlen=5000)

    monitor_path = BotConfig.monitor_path
    log_dir_path = BotConfig.log_dir_path

    price_stream = BinancePriceStream(
        price_window=price_window,
        monitor_path=monitor_path
    )
    vol_service = VolatilityService(price_window)
    scheduler = Scheduler()
    rpc = rpcClient(monitor_path=monitor_path, MY_ADDRESS=BotConfig.MY_ADDRESS)
    cex = BinanceClient(monitor_path=monitor_path, MY_ADDRESS=BotConfig.MY_ADDRESS)
    trade_logger = TradeLogger(cex, rpc, log_dir_path, monitor_path)

    bot = ArbBot(
        config=BotConfig,
        rpcClient=rpc,
        BinanceClient=cex,
        price_stream=price_stream,
        vol_service=vol_service,
        TradeLogger=trade_logger,
        scheduler=scheduler
    )

    install_signal_handlers(bot)

    discrepancy = 0.5
    logger.info("---НАСТОЯЩАЯ СДЕЛКА---")
    deposit_token_amount = 50
    trade_info, sell_order = bot.real_trade(deposit_token_amount)
    safe_mode, no_wait = trade_logger.log_trade(deposit_amount=deposit_token_amount, sell_order=sell_order, trade_info=trade_info, expected_discrepancy_pct=discrepancy)

    print(safe_mode, no_wait)
# print(BotConfig.log_dir_path[0], BotConfig.log_dir_path.__class__, BotConfig.monitor_path, BotConfig.monitor_path.__class__)
run_bot()