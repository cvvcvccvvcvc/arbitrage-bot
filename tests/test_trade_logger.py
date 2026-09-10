from types import SimpleNamespace

import pytest

from adapters.observability.TradeLogger import TradeLogger
from adapters.exchange.binance.binance_read_service import BinanceReadService
from domain.models.exchange import ExchangeFee, ExchangeResidual, SellExecutionResult
from app.models.trade_runtime import BalanceSnapshot, TradeInfo


def _make_logger(
    network="BSC",
    deposit_token_name="USDT",
    gas_price_usd=300.0,
    mark_price=10.0,
    fail_mark_price=False,
    enable_trade_csv_logging=False,
    log_dir_path="trade_logs/test.csv",
):
    config = SimpleNamespace(
        network=network,
        log_dir_path=log_dir_path,
        enable_trade_csv_logging=enable_trade_csv_logging,
    )
    rpc = SimpleNamespace(
        deposit_token_decimals=18,
        paired_token_decimals=18,
    )
    def _get_price(specific_symbol=None):
        if specific_symbol is None:
            if fail_mark_price:
                raise RuntimeError("mark price unavailable")
            return mark_price
        return gas_price_usd

    exchange = BinanceReadService()
    exchange.deposit_token_name = deposit_token_name
    exchange.get_price = _get_price
    return TradeLogger(exchange, rpc, config)


def _trade_info(*, gas_receipt):
    return TradeInfo(
        deposit_returned=900 * 10**18,
        paired_returned=10 * 10**18,
        realized_price=10.0,
        deposit_receipt=dict(gas_receipt),
        withdraw_receipt=dict(gas_receipt),
    )


def _snapshot():
    return BalanceSnapshot(
        paired_futures=0.0,
        paired_spot=10.0,
        deposit_spot=1000.0,
        wallet_paired=0.0,
    )


def test_prepare_data_does_not_crash_when_gas_price_fields_are_missing():
    logger = _make_logger()
    trade_info = _trade_info(gas_receipt={"gasUsed": 120_000})
    sell_order = SellExecutionResult(
        sold=10.0,
        received=100.0,
        sold_asset="THE",
        received_asset="USDT",
        raw=None,
    )

    trade_details, no_wait = logger.prepare_data(
        deposit_amount=1000.0,
        sell_order=sell_order,
        trade_info=trade_info,
        expected_discrepancy_pct=0.0,
        balance_snapshot=_snapshot(),
    )

    assert len(trade_details) == 24
    assert logger.last_gas_total_cost == pytest.approx(0.0)
    assert no_wait is True


def test_prepare_data_calculates_gas_cost_from_receipts():
    logger = _make_logger(gas_price_usd=300.0)
    trade_info = _trade_info(
        gas_receipt={"gasUsed": 100_000, "effectiveGasPrice": 2_000_000_000}
    )
    sell_order = SellExecutionResult(
        sold=10.0,
        received=100.0,
        sold_asset="THE",
        received_asset="USDT",
        raw={"transactTime": 1_700_000_000_000},
    )

    trade_details, _ = logger.prepare_data(
        deposit_amount=1000.0,
        sell_order=sell_order,
        trade_info=trade_info,
        expected_discrepancy_pct=0.0,
        balance_snapshot=_snapshot(),
    )

    # (100k * 2 gwei * 2 tx) / 1e18 = 0.0004 gas token; * $300 = $0.12
    assert logger.last_gas_total_cost == pytest.approx(0.12)
    assert trade_details[13] == pytest.approx(0.12)


def test_prepare_data_subtracts_actual_binance_commissions_from_net_pnl():
    logger = _make_logger(gas_price_usd=300.0)
    sell_order = SellExecutionResult(
        sold=10.0,
        received=100.0,
        sold_asset="THE",
        received_asset="USDT",
        raw=None,
        fees=(ExchangeFee("BNB", 0.001), ExchangeFee("USDT", 0.05)),
    )

    trade_details, no_wait = logger.prepare_data(
        deposit_amount=1000.0,
        sell_order=sell_order,
        trade_info=_trade_info(gas_receipt={"gasUsed": 0, "gasPrice": 0}),
        expected_discrepancy_pct=0.0,
        balance_snapshot=_snapshot(),
    )

    assert trade_details[20] == pytest.approx(0.35)
    assert trade_details[21] == pytest.approx(-0.35)
    assert trade_details[22] < 0
    assert trade_details[23] == (
        '[{"asset":"BNB","amount":0.001},{"asset":"USDT","amount":0.05}]'
    )
    assert logger.last_exchange_fee_usd == pytest.approx(0.35)
    assert logger.last_pnl_after_costs == pytest.approx(-0.35)
    assert no_wait is False


def test_routed_pnl_counts_residual_inventory_and_each_commission_once():
    logger = _make_logger(deposit_token_name="USDC")
    fee = ExchangeFee("USDT", 0.05)
    result = SellExecutionResult(
        sold=10, received=99, sold_asset="THE", received_asset="USDC", raw=None,
        fees=(fee,), fees_in_proceeds=(fee,),
        intermediate_residuals=(ExchangeResidual("USDT", 0.95, 0.95),),
    )
    details, _ = logger.prepare_data(
        deposit_amount=1000, sell_order=result,
        trade_info=_trade_info(gas_receipt={}), expected_discrepancy_pct=0,
        balance_snapshot=_snapshot(),
    )
    assert details[20] == pytest.approx(0.05)
    assert details[21] == pytest.approx(-0.05)


def test_prepare_data_requires_balance_snapshot():
    logger = _make_logger()
    trade_info = _trade_info(gas_receipt={"gasUsed": 120_000, "gasPrice": 1})
    sell_order = SellExecutionResult(
        sold=10.0,
        received=100.0,
        sold_asset="THE",
        received_asset="USDT",
        raw=None,
    )

    with pytest.raises(ValueError, match="balance_snapshot is required"):
        logger.prepare_data(
            deposit_amount=1000.0,
            sell_order=sell_order,
            trade_info=trade_info,
            expected_discrepancy_pct=0.0,
            balance_snapshot=None,
        )


def test_prepare_data_raises_when_sell_quantity_is_zero():
    logger = _make_logger(mark_price=12.0)
    trade_info = _trade_info(gas_receipt={"gasUsed": 0, "gasPrice": 0})
    sell_order = SellExecutionResult(
        sold=0.0,
        received=0.0,
        sold_asset="THE",
        received_asset="USDT",
        raw=None,
    )

    with pytest.raises(ValueError, match="Sell quantity is zero"):
        logger.prepare_data(
            deposit_amount=1000.0,
            sell_order=sell_order,
            trade_info=trade_info,
            expected_discrepancy_pct=0.0,
            balance_snapshot=_snapshot(),
        )


def test_prepare_data_non_stable_uses_usdc_fallback_for_deposit_price():
    config = SimpleNamespace(network="BSC", log_dir_path="trade_logs/test.csv")
    rpc = SimpleNamespace(
        deposit_token_decimals=18,
        paired_token_decimals=18,
    )
    price_calls = []

    def _get_price(specific_symbol=None):
        price_calls.append(specific_symbol)
        if specific_symbol is None:
            return 10.0
        if specific_symbol == "BNBUSDT":
            return 300.0
        if specific_symbol == "ETHUSDT":
            raise RuntimeError("ETHUSDT unavailable")
        if specific_symbol == "ETHUSDC":
            return 2000.0
        return 0.0

    exchange = BinanceReadService()
    exchange.deposit_token_name = "ETH"
    exchange.get_price = _get_price
    logger = TradeLogger(exchange, rpc, config)
    trade_info = _trade_info(gas_receipt={"gasUsed": 120_000})
    sell_order = SellExecutionResult(
        sold=10.0,
        received=110.0,
        sold_asset="THE",
        received_asset="ETH",
        raw=None,
    )

    trade_details, _ = logger.prepare_data(
        deposit_amount=1000.0,
        sell_order=sell_order,
        trade_info=trade_info,
        expected_discrepancy_pct=0.0,
        balance_snapshot=_snapshot(),
    )

    # pnl column is in USD; with +10 ETH pnl and ETHUSD=2000 -> +20000 USD
    assert trade_details[14] == pytest.approx(20000.0)
    assert "ETHUSDT" in price_calls
    assert "ETHUSDC" in price_calls


def test_log_trade_does_not_create_csv_when_disabled(tmp_path):
    logger = _make_logger(
        enable_trade_csv_logging=False,
        log_dir_path=str(tmp_path / "trades.csv"),
    )
    trade_info = _trade_info(
        gas_receipt={"gasUsed": 100_000, "effectiveGasPrice": 2_000_000_000}
    )
    sell_order = SellExecutionResult(
        sold=10.0,
        received=100.0,
        sold_asset="THE",
        received_asset="USDT",
        raw=None,
    )

    no_wait = logger.log_trade(
        deposit_amount=1000.0,
        sell_order=sell_order,
        trade_info=trade_info,
        expected_discrepancy_pct=0.0,
        balance_snapshot=_snapshot(),
    )

    assert no_wait is False
    assert logger.last_gas_total_cost == pytest.approx(0.12)
    assert logger.last_trade_record["sold_amount"] == 10.0
    assert logger.last_trade_record["received_asset"] == "USDT"
    assert logger.last_trade_record["pnl_after_costs"] == pytest.approx(-0.12)
    assert not (tmp_path / "trades.csv").exists()


def test_log_trade_creates_csv_when_enabled(tmp_path):
    logger = _make_logger(
        enable_trade_csv_logging=True,
        log_dir_path=str(tmp_path / "trades.csv"),
    )
    trade_info = _trade_info(gas_receipt={"gasUsed": 120_000})
    sell_order = SellExecutionResult(
        sold=10.0,
        received=100.0,
        sold_asset="THE",
        received_asset="USDT",
        raw=None,
    )

    logger.log_trade(
        deposit_amount=1000.0,
        sell_order=sell_order,
        trade_info=trade_info,
        expected_discrepancy_pct=0.0,
        balance_snapshot=_snapshot(),
    )

    csv_path = tmp_path / "trades.csv"
    assert csv_path.exists()
    rows = csv_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(rows) == 2
