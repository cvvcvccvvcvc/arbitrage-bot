# import signal
# from loguru import logger
# from config import load_bot_config
# from infra.bot import ArbBot
# from infra.BinanceClientTHEUSDC import BinanceClient
# from infra.rpcClient import rpcClient
# from core.price_stream import PriceWindow, BinancePriceStream
# from core.volatility import VolatilityService
# from core.scheduler import Scheduler
# from infra.TradeLogger import TradeLogger
# from loguru import logger

# def install_signal_handlers(bot):
#     def _handler(signum, frame):
#         logger.info(f"Received signal {signum}, stopping...")
#         bot.stop()
#     signal.signal(signal.SIGINT, _handler)
#     signal.signal(signal.SIGTERM, _handler)

# def run_bot():
#     config = load_bot_config()
#     price_window = PriceWindow(maxlen=5000)

#     log_dir_path = config.log_dir_path

#     price_stream = BinancePriceStream(
#         price_window=price_window,
#         config=config
#     )
#     vol_service = VolatilityService(price_window=price_window)
#     scheduler = Scheduler(config=config)
#     cex = BinanceClient(config=config)
#     rpc = rpcClient(config=config)
#     trade_logger = TradeLogger(cex, rpc, config)

#     bot = ArbBot(
#         config=config,
#         rpcClient=rpc,
#         BinanceClient=cex,
#         price_stream=price_stream,
#         vol_service=vol_service,
#         TradeLogger=trade_logger,
#         scheduler=scheduler,
#         initial_reset=False
#     )
#     install_signal_handlers(bot)
#     rpc.approve_deposit_token()


# run_bot()

# import requests
# import json

# quote = requests.get(
#     "https://li.quest/v1/quote",
#     params={
#         'fromAddress': '0x70204BA44F7f36735A7c7156bA30C064633a7901',
#         "fromChain": 146,
#         "toChain": 8453,
#         "fromToken": "WETH",
#         "toToken": "ETH",
#         "fromAmount": str(10**17),  # 0.1 WETH
#         "slippage": 0.01
#     }
# ).json()

# print(json.dumps(quote, indent=2))
