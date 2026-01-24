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
    # rpc.MY_ADDRESS
    install_signal_handlers(bot)
    rpc.approve_deposit_token()
    # gas_balance = rpc.w3.eth.get_balance(rpc.MY_ADDRESS) / 10**18
    # gas_token = 'BNB'
    # gas_token_price = cex.get_price(specific_symbol=f'{gas_token}USDT')
    # gas_balance_in_usdt = gas_balance * gas_token_price
    # print(gas_balance, gas_token_price, gas_balance_in_usdt)
run_bot()