import signal
from loguru import logger
from config import load_bot_config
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
    bot_config = load_bot_config()
    price_window = PriceWindow(maxlen=5000)

    monitor_path = bot_config.monitor_path
    log_dir_path = bot_config.log_dir_path

    price_stream = BinancePriceStream(
        price_window=price_window,
        monitor_path=monitor_path
    )
    vol_service = VolatilityService(price_window)
    scheduler = Scheduler(config=bot_config)
    rpc = rpcClient(monitor_path=monitor_path, MY_ADDRESS=bot_config.MY_ADDRESS)
    cex = BinanceClient(monitor_path=monitor_path, MY_ADDRESS=bot_config.MY_ADDRESS)
    trade_logger = TradeLogger(cex, rpc, log_dir_path, monitor_path)

    bot = ArbBot(
        config=bot_config,
        rpcClient=rpc,
        BinanceClient=cex,
        price_stream=price_stream,
        vol_service=vol_service,
        TradeLogger=trade_logger,
        scheduler=scheduler
    )

    install_signal_handlers(bot)

    deposit_ratio = bot.get_current_deposit_ratio()
    if deposit_ratio > bot.config.deposit_ratio_thershold:
        bot.long_wait = True
    print(deposit_ratio, bot.config.deposit_ratio_thershold, bot.long_wait)

run_bot()