import os
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from adapters.observability.TradeLogger import TradeLogger
from domain.models.exchange import SellExecutionResult
from app.models.trade_runtime import BalanceSnapshot, TradeInfo


def _make_logger(
    network="BSC",
    deposit_token_name="USDT",
    gas_price_usd=300.0,
    mark_price=10.0,
    fail_mark_price=False,
):
    config = SimpleNamespace(network=network, log_dir_path="trade_logs/test.csv")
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

    exchange = SimpleNamespace(
        deposit_token_name=deposit_token_name,
        get_price=_get_price,
    )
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

    assert len(trade_details) == 20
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


def test_prepare_data_marks_remainder_to_market_when_sell_quantity_is_zero():
    logger = _make_logger(mark_price=12.0)
    trade_info = _trade_info(gas_receipt={"gasUsed": 0, "gasPrice": 0})
    sell_order = SellExecutionResult(
        sold=0.0,
        received=0.0,
        sold_asset="THE",
        received_asset="USDT",
        raw=None,
    )

    trade_details, _ = logger.prepare_data(
        deposit_amount=1000.0,
        sell_order=sell_order,
        trade_info=trade_info,
        expected_discrepancy_pct=0.0,
        balance_snapshot=_snapshot(),
    )

    # realized_sell_price column
    assert trade_details[7] == pytest.approx(12.0)
    # total_value_left = 900 + 10 * 12
    assert trade_details[12] == pytest.approx(1020.0)


def test_prepare_data_falls_back_to_buy_price_when_mark_price_unavailable():
    logger = _make_logger(fail_mark_price=True)
    trade_info = _trade_info(gas_receipt={"gasUsed": 0, "gasPrice": 0})
    sell_order = SellExecutionResult(
        sold=0.0,
        received=0.0,
        sold_asset="THE",
        received_asset="USDT",
        raw=None,
    )

    trade_details, _ = logger.prepare_data(
        deposit_amount=1000.0,
        sell_order=sell_order,
        trade_info=trade_info,
        expected_discrepancy_pct=0.0,
        balance_snapshot=_snapshot(),
    )

    # fallback to realized_buy_price from TradeInfo
    assert trade_details[7] == pytest.approx(10.0)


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

    exchange = SimpleNamespace(
        deposit_token_name="ETH",
        get_price=_get_price,
    )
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
