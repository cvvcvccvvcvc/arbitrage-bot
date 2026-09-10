import hashlib
import os
import signal
from dataclasses import asdict, is_dataclass
from uuid import uuid4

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
from adapters.persistence.operational_journal import (
    SqliteOperationalJournal,
    canonical_json,
)

def install_signal_handlers(bot):
    def _handler(signum, frame):
        logger.info(f"Received signal {signum}, stopping...")
        bot.stop()
    signal.signal(signal.SIGINT, _handler)
    signal.signal(signal.SIGTERM, _handler)

def run_bot():
    config = load_bot_config()
    run_id = uuid4().hex
    journal = SqliteOperationalJournal.from_env(
        run_id=run_id,
        symbol=str(config.symbol),
    )
    config_values = asdict(config) if is_dataclass(config) else vars(config)
    config_json = canonical_json(config_values)
    journal.append(
        "runtime_run_started",
        {
            "network": str(config.network),
            "code_revision": os.getenv("APP_REVISION", "unknown"),
            "config_sha256": hashlib.sha256(config_json.encode()).hexdigest(),
            "config": config_values,
        },
        event_key=f"run:{run_id}:started",
        workflow="runtime",
    )

    run_status = "failed"
    run_error_type = None
    try:
        action_guard = FileActionGuard.from_env(journal=journal)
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
            operational_journal=journal,
        )

        install_signal_handlers(bot)
        bot.run_forever()
        run_status = "stopped"
    except BaseException as error:
        run_error_type = type(error).__name__
        raise
    finally:
        try:
            journal.append(
                "runtime_run_finished",
                {"status": run_status, "error_type": run_error_type},
                event_key=f"run:{run_id}:finished",
                workflow="runtime",
            )
        except Exception as journal_error:
            if run_status == "failed":
                logger.error(
                    f"Failed to record runtime termination in operational journal: {journal_error}"
                )
            else:
                raise
