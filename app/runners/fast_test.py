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
    scheduler = LoopScheduler(config=config)
    cex = ExchangeTradingService(config=config)
    rpc = rpcClient(config=config)
    trade_logger = TradeLogger(cex, rpc, config)

    bot = ArbBot(
        config=config,
        rpcClient=rpc,
        exchange_service=cex,
        price_stream=price_stream,
        vol_service=vol_service,
        TradeLogger=trade_logger,
        scheduler=scheduler,
        initial_reset=False
    )
    # rpc.MY_ADDRESS
    install_signal_handlers(bot)
    # rpc.approve_deposit_token()
    # bot.test_trade(bot.config.test_deposit_token_amount, 0)
    
    # deposit_token_amount_with_decimal = rpc.get_balance('deposit')
    # bot.real_trade(deposit_token_amount=deposit_token_amount_with_decimal) # int(0.07 * 10**rpc.deposit_token_decimals))
    # deposit_token_amount = deposit_token_amount_with_decimal / 10**rpc.deposit_token_decimals
    # print(deposit_token_amount)
    
    # rpc.deposit_to_binance() 

    # cex.withdraw_token_from_binance(
    #                 deposit_or_paired='deposit',
    #                 wallet_balance=deposit_token_amount,
    #                 max_deposit_amnt=1000
    #             )
    # print(price_stream.price_window)
    # res = bot.rebalance()
    # print(res)

    # cex.market_sell(quantity=round(27.24621, 4))
    # cex.deal_on_binance(symbol='ETHUSDT', quantity=6, asset_to_sell='USDT')
    # print(cex.determine_side(symbol='ETHUSDT', asset_to_sell='USDT'))
    # print(cex.get_price(), rpc.get_price())

    # bot.get_more_gas_if_needed()
    bot.run_forever()


if __name__ == "__main__":
    run_bot()
