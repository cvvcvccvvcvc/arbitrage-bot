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
    config = load_bot_config()
    price_window = PriceWindow(maxlen=5000)

    log_dir_path = config.log_dir_path

    price_stream = BinancePriceStream(
        price_window=price_window,
        config=config
    )
    vol_service = VolatilityService(price_window=price_window)
    scheduler = Scheduler(config=config)
    cex = BinanceClient(config=config)
    rpc = rpcClient(config=config)
    trade_logger = TradeLogger(cex, rpc, config)

    bot = ArbBot(
        config=config,
        rpcClient=rpc,
        BinanceClient=cex,
        price_stream=price_stream,
        vol_service=vol_service,
        TradeLogger=trade_logger,
        scheduler=scheduler,
        initial_reset=False
    )

    # bot.get_more_gas_if_needed()
    gas_token = 'BNB' if config.network == 'BSC' else 'ETH'
    bot.BinanceClient.deal_on_binance(symbol=f'{gas_token}USDT', quantity=0.0065, asset_to_sell='BNB')
run_bot()