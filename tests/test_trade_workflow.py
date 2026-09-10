"""Connected application execution with scripted RPC/exchange port responses.

ArbBot's execution/rebalance glue, planners and collaborating services are real.
The on-chain trade, wallet transfer and market order stop at external ports. The
partial-fill case also connects the next THEUSDT orphan-cleanup owner to the
residual exchange balance; this does not prove startup or contract execution.
"""

from dataclasses import dataclass, field, replace
from decimal import Decimal
import sqlite3
from threading import Event
from types import SimpleNamespace

import pytest

from adapters.exchange.binance.exchange_sell_plan_executor import ExchangeSellPlanExecutor
from adapters.exchange.binance.binance_action_service import BinanceActionService
from adapters.exchange.binance.binance_executor import BinanceOrderExecutor
from adapters.persistence.operational_journal import SqliteOperationalJournal
from app.bot import ArbBot
from app.models.trade_runtime import BalanceSnapshot, TradeInfo
from app.ports.rpc_models import DepositToBinanceExecutionResult
from app.services.orphan_spot_cleanup_orchestrator import OrphanSpotCleanupOrchestrator
from domain.models.exchange import (
    SellExecutionResult,
    SellRouteLeg,
    SellRoutePlan,
    SymbolMeta,
)
from domain.models.trade_plan import MarketSnapshot, SimulationResult, TradePlanDecision


DEPOSIT_BASE_UNITS = 10 * 10**18 + 123
PAIRED_BASE_UNITS = 100_123_400
PAIRED_AMOUNT = Decimal("100.1234")


def _planned_simulation() -> SimulationResult:
    return SimulationResult(
        target_amount_with_decimals=DEPOSIT_BASE_UNITS,
        sim_amount=DEPOSIT_BASE_UNITS / 10**18,
        realized_price=2.0,
        deposit_returned=0.0,
        paired_returned=float(PAIRED_AMOUNT),
        sim_pnl_pct=0.0,
        expected_pnl_gross_usd=0.0,
        latency_risk_bps=0.0,
        latency_risk_usd=0.0,
        expected_pnl_after_costs_usd=0.0,
        trade_amount=DEPOSIT_BASE_UNITS / 10**18,
        market_sell_quote=None,
    )


@dataclass
class _ExternalState:
    credit_amount: Decimal | None
    stop_at: float | None
    now: float = 0.0
    wallet_deposit: int = DEPOSIT_BASE_UNITS
    wallet_paired: int = 0
    spot_paired: Decimal = Decimal("0")
    spot_deposit: Decimal = Decimal("0")
    transferred_at: float | None = None
    credited: bool = False
    balance_reads: int = 0
    effects: list = field(default_factory=list)
    violations: list[str] = field(default_factory=list)
    logged_trades: list[dict] = field(default_factory=list)
    selected_route_name: str | None = None

    def require(self, condition, message):
        if not condition:
            # Production catches some collaborator exceptions. Retain violations
            # for a post-run assertion even when that happens.
            self.violations.append(message)
            raise AssertionError(message)

    def apply_due_credit(self):
        if (
            self.transferred_at is not None
            and self.credit_amount is not None
            and not self.credited
            and self.now >= self.transferred_at + 6
        ):
            self.spot_paired += self.credit_amount
            self.credited = True
            self.effects.append(("credit", "THE", self.credit_amount, self.now))


class _StrictPort:
    def __init__(self, state):
        self.state = state

    def __getattr__(self, name):
        self.state.require(False, f"Unexpected external capability: {name}")


class _Rpc(_StrictPort):
    deposit_token_decimals = 18
    paired_token_decimals = 6
    paired_last = 0.0

    def get_balance(self, deposit_or_paired):
        self.state.require(deposit_or_paired == "deposit", "Unexpected wallet balance read")
        return self.state.wallet_deposit

    def is_wrapped_native_deposit_token(self):
        return False

    def is_wrapped_native_paired_token(self):
        return False

    def trade(self, deposit_token_amount, with_decimal=False):
        state = self.state
        state.require(with_decimal is True, "Chain amount must use integer base units")
        state.require(type(deposit_token_amount) is int, "Non-integer chain amount")
        state.require(deposit_token_amount == DEPOSIT_BASE_UNITS, "Wrong chain deposit amount")
        state.require(not state.effects, "Duplicate or out-of-order chain trade")
        state.effects.append(("chain_trade", "USDC", deposit_token_amount, state.now))
        state.wallet_deposit = 9 * 10**18
        state.wallet_paired = PAIRED_BASE_UNITS
        return TradeInfo(
            deposit_returned=9 * 10**18,
            paired_returned=PAIRED_BASE_UNITS,
            realized_price=2.0,
            deposit_receipt={"status": 1},
            withdraw_receipt={"status": 1},
        )

    def execute_deposit_to_binance(self, deposit_or_paired, deposit_token_price_usd=None):
        state = self.state
        state.require(deposit_or_paired == "paired", "Wrong transferred asset")
        state.require(deposit_token_price_usd is None, "Unexpected stable-token valuation")
        state.require(state.transferred_at is None, "Duplicate wallet transfer")
        state.require(state.wallet_paired == PAIRED_BASE_UNITS, "Transfer before chain output")
        state.effects.append(("transfer", "THE", state.wallet_paired, state.now))
        state.wallet_paired = 0
        state.transferred_at = state.now
        return DepositToBinanceExecutionResult(
            action="transfer",
            reason="sent",
            submitted=True,
            deposit_or_paired="paired",
            token_name="THE",
            amount_with_decimals=PAIRED_BASE_UNITS,
            amount_token=float(PAIRED_AMOUNT),
            notional_in_deposit=200.2468,
            unwrap_submitted=False,
            raw={"transactionHash": "synthetic-transfer-1"},
        )

    def refresh_paired_cache(self):
        self.paired_last = self.state.wallet_paired / 10**self.paired_token_decimals


class _Exchange(_StrictPort):
    paired_token_name = "THE"
    deposit_token_name = "USDC"
    taker_fee = 0.001
    paired_futures_last = 0.0
    paired_spot_last = 0.0
    deposit_spot_last = 0.0

    def get_price(self, specific_symbol=None):
        self.state.require(specific_symbol is None, "Unexpected price route")
        return 2.0

    def get_balance(self, deposit_or_paired, spot_or_futures="spot", specific_symbol=None):
        state = self.state
        state.require(
            (deposit_or_paired, spot_or_futures, specific_symbol) == ("paired", "spot", None),
            "Unexpected exchange balance request",
        )
        state.balance_reads += 1
        state.require(state.balance_reads <= 100, "Balance wait did not terminate")
        state.apply_due_credit()
        return float(state.spot_paired)

    def market_sell(self, quantity, route_plan=None):
        state = self.state
        amount = Decimal(str(quantity))
        state.require(state.credited, "Sell before confirmed credit")
        state.require(state.stop_at is None or state.now < state.stop_at, "Sell after stop")
        state.require(amount == PAIRED_AMOUNT, "Wrong sell amount")
        state.require(state.spot_paired >= amount, "Sell exceeds available paired balance")
        state.selected_route_name = route_plan.name if route_plan is not None else None
        state.effects.append(("sell", "THE", "USDC", amount, state.now))
        state.spot_paired -= amount
        state.spot_deposit += amount * 2
        return SellExecutionResult(
            sold=float(amount),
            received=float(amount * 2),
            sold_asset="THE",
            received_asset="USDC",
            raw={"orderId": "synthetic-order-1"},
        )

    def refresh_balance_cache(self):
        self.paired_spot_last = float(self.state.spot_paired)
        self.deposit_spot_last = float(self.state.spot_deposit)


class _Scheduler:
    def __init__(self, state):
        self.state = state

    def sleep_stepped(self, seconds, stop_event):
        state = self.state
        state.require(0 < seconds <= 2, "Unexpected or non-progressing wait")
        state.now += seconds
        state.require(state.now <= 10, "Wait exceeded its configured deadline")
        if state.stop_at is not None and state.now >= state.stop_at:
            stop_event.set()


class _TradeLog:
    def __init__(self, state):
        self.state = state

    def log_trade(self, **kwargs):
        state = self.state
        state.require(state.spot_deposit > 0, "Success logged without proceeds")
        state.logged_trades.append(kwargs)
        state.effects.append(("log_trade", state.now))
        return False


def _execution_bot(state):
    # Constructor discovery/reset are intentionally outside this application's
    # execution boundary. The actual bot methods create and connect their owners.
    bot = ArbBot.__new__(ArbBot)
    bot.config = SimpleNamespace(deposit_token_amount="full")
    bot.capital_policy = SimpleNamespace(max_deposit_amnt=1000.0)
    bot.rpcClient = _Rpc(state)
    bot.exchange = _Exchange(state)
    bot.scheduler = _Scheduler(state)
    bot.stop_event = Event()
    bot.TradeLogger = _TradeLog(state)
    bot.balance_state = "ok"
    bot.no_wait = False
    bot.last_vol = 0.1
    bot.last_twap = 2.0
    bot.sell_plan_executor = ExchangeSellPlanExecutor(
        exchange_client=bot.exchange,
        scheduler=bot.scheduler,
        stop_event=bot.stop_event,
        rebalance_fn=bot.rebalance_with_result,
        balance_poll_sec=2,
        balance_wait_timeout_sec=10,
        time_fn=lambda: state.now,
    )
    return bot


@pytest.mark.parametrize(
    "credit_amount,stop_at,expected_time,expected_no_wait",
    [
        pytest.param(PAIRED_AMOUNT, None, 6, False, id="delayed-credit-sold"),
        pytest.param(None, None, 10, True, id="missing-credit-timeout"),
        pytest.param(Decimal("96"), None, 6, True, id="confirmed-insufficient-credit"),
        pytest.param(PAIRED_AMOUNT, 4, 4, True, id="stop-before-credit"),
    ],
)
def test_trade_rebalance_wait_and_sell_work_together(
    credit_amount, stop_at, expected_time, expected_no_wait
):
    state = _ExternalState(credit_amount=credit_amount, stop_at=stop_at)
    bot = _execution_bot(state)
    plan = TradePlanDecision(
        accepted=True,
        skip_reason=None,
        market=MarketSnapshot(2.0, 2.0, 2.1, 2.09, 0.001, 4.5, 1.0),
        simulation=_planned_simulation(),
    )

    bot.execute_trade(plan)

    assert state.violations == []
    assert bot.balance_state == "changed"
    assert bot.no_wait is expected_no_wait
    assert bot.stop_event.is_set() is (stop_at is not None)
    assert state.now == expected_time
    assert state.wallet_deposit == 9 * 10**18
    assert state.wallet_paired == 0
    expected_effects = [
        ("chain_trade", "USDC", DEPOSIT_BASE_UNITS, 0.0),
        ("transfer", "THE", PAIRED_BASE_UNITS, 0.0),
    ]
    if credit_amount is not None and stop_at is None:
        expected_effects.append(("credit", "THE", credit_amount, 6.0))
    if credit_amount == PAIRED_AMOUNT and stop_at is None:
        expected_effects.extend([
            ("sell", "THE", "USDC", Decimal("100.1234"), 6.0),
            ("log_trade", 6.0),
        ])
        assert state.spot_paired == Decimal("0")
        assert state.spot_deposit == Decimal("200.2468")
        assert len(state.logged_trades) == 1
        logged = state.logged_trades[0]
        assert logged["balance_snapshot"] == BalanceSnapshot(0.0, 0.0, 200.2468, 0.0)
        assert logged["trade_info"].paired_returned == PAIRED_BASE_UNITS
        assert logged["sell_order"].sold == 100.1234
        assert logged["expected_discrepancy_pct"] == 4.5
    else:
        assert state.spot_paired == (Decimal("96") if state.credited else Decimal("0"))
        assert state.spot_deposit == Decimal("0")
        assert state.logged_trades == []
    assert state.effects == expected_effects


def test_partial_order_residual_is_recovered_by_theusdt_cleanup_owner():
    state = _ExternalState(credit_amount=PAIRED_AMOUNT, stop_at=None)
    bot = _execution_bot(state)
    route = BinanceActionService.__new__(BinanceActionService)
    route.symbol = "THEUSDC"
    route.paired_token_name = "THE"
    route.deposit_token_name = "USDC"
    route.main_pair = False
    route.additional_pair = False
    route.get_symbol_meta = lambda symbol: SymbolMeta(
        "THEUSDC", "THE", "USDC", Decimal("0.0001"), 8,
    )

    def partial_order(**parameters):
        state.require(state.credited, "Order before confirmed credit")
        operation_id = parameters.pop("newClientOrderId")
        state.require(operation_id.startswith("arb-"), "Missing durable order identity")
        state.require(parameters == {
            "symbol": "THEUSDC", "side": "SELL", "type": "MARKET",
            "newOrderRespType": "FULL", "quantity": "100.1234",
        }, "Incorrect partial-order request")
        state.spot_paired -= Decimal("3")
        state.spot_deposit += Decimal("6")
        state.effects.append(("partial_sell", "THE", "USDC", Decimal("3"), state.now))
        return {
            "origQty": "100.1234", "executedQty": "3", "cummulativeQuoteQty": "6",
            "status": "EXPIRED", "orderId": 17,
            "clientOrderId": operation_id, "symbol": "THEUSDC", "side": "SELL",
            "fills": [{"commission": "0.001", "commissionAsset": "BNB"}],
        }

    route.order_executor = BinanceOrderExecutor(SimpleNamespace(create_order=partial_order))
    bot.exchange.market_sell = route.market_sell
    plan = TradePlanDecision(
        accepted=True, skip_reason=None,
        market=MarketSnapshot(2.0, 2.0, 2.1, 2.09, 0.001, 4.5, 1.0),
        simulation=_planned_simulation(),
    )

    bot.execute_trade(plan)

    assert state.violations == []
    assert state.now == 6
    assert state.spot_paired == Decimal("97.1234")
    assert state.spot_deposit == Decimal("6")
    assert state.logged_trades == []
    assert bot.balance_state == "changed"
    assert bot.no_wait is True
    assert [effect[0] for effect in state.effects] == ["chain_trade", "transfer", "credit", "partial_sell"]

    cleanup_route = BinanceActionService.__new__(BinanceActionService)
    cleanup_route.symbol = "THEUSDT"
    cleanup_route.paired_token_name = "THE"
    cleanup_route.deposit_token_name = "USDT"
    cleanup_route.main_pair = False
    cleanup_route.additional_pair = False
    cleanup_route.get_symbol_meta = lambda symbol: SymbolMeta(
        "THEUSDT", "THE", "USDT", Decimal("0.0001"), 8,
    )

    def cleanup_order(**parameters):
        operation_id = parameters.pop("newClientOrderId")
        state.require(operation_id.startswith("arb-"), "Missing cleanup order identity")
        state.require(parameters == {
            "symbol": "THEUSDT", "side": "SELL", "type": "MARKET",
            "newOrderRespType": "FULL", "quantity": "97.1234",
        }, "Incorrect cleanup-order request")
        state.require(state.spot_paired == Decimal("97.1234"), "Cleanup sold wrong residual")
        state.spot_paired = Decimal("0")
        state.effects.append(("cleanup_sell", "THE", "USDT", Decimal("97.1234"), state.now))
        return {
            "origQty": "97.1234", "executedQty": "97.1234",
            "cummulativeQuoteQty": "194.2468", "status": "FILLED", "orderId": 18,
            "clientOrderId": operation_id, "symbol": "THEUSDT", "side": "SELL",
            "fills": [{"commission": "0.001", "commissionAsset": "BNB"}],
        }

    cleanup_route.order_executor = BinanceOrderExecutor(
        SimpleNamespace(create_order=cleanup_order)
    )

    def cleanup_balance(asset, spot_or_futures="spot"):
        state.require(asset == "paired", "Cleanup read wrong asset")
        if spot_or_futures == "spot":
            return float(state.spot_paired)
        state.require(spot_or_futures == "futures", "Cleanup read wrong balance type")
        return 0.0

    cleanup = OrphanSpotCleanupOrchestrator(
        exchange=SimpleNamespace(
            get_balance=cleanup_balance,
            get_price=lambda: 2.0,
            market_sell=cleanup_route.market_sell,
        ),
        get_wallet_paired_balance_fn=lambda: 0.0,
        time_fn=lambda: state.now,
    )

    first_cleanup = cleanup.run(enabled=True)
    assert first_cleanup.action == "track"
    assert first_cleanup.quantity == pytest.approx(97.1234)
    assert state.spot_paired == Decimal("97.1234")

    state.now += 59
    recovered = cleanup.run(enabled=True)

    assert recovered.action == "sold"
    assert recovered.quantity == pytest.approx(97.1234)
    assert state.spot_paired == Decimal("0")
    assert state.violations == []
    assert [effect[0] for effect in state.effects] == [
        "chain_trade", "transfer", "credit", "partial_sell", "cleanup_sell",
    ]


def test_selected_route_reaches_the_connected_exchange_effect_boundary():
    state = _ExternalState(credit_amount=PAIRED_AMOUNT, stop_at=None)
    bot = _execution_bot(state)
    route = SellRoutePlan(
        (
            SellRouteLeg("SUSDT", "S", "input", 1.0),
            SellRouteLeg("USDCUSDT", "USDT", "previous_received", 1.0),
        ),
        name="via_usdt",
    )
    plan = TradePlanDecision(
        accepted=True,
        skip_reason=None,
        market=MarketSnapshot(2.0, 2.0, 2.1, 2.09, 0.001, 4.5, 1.0),
        simulation=replace(_planned_simulation(), sell_route=route),
    )

    bot.execute_trade(plan)

    assert state.violations == []
    assert state.selected_route_name == "via_usdt"


def test_unhandled_trade_failure_is_terminal_in_operational_history(tmp_path):
    bot = ArbBot.__new__(ArbBot)
    bot.rpcClient = SimpleNamespace(deposit_token_decimals=18)
    bot.exchange = SimpleNamespace(deposit_token_name="USDC")
    bot.last_vol = 0.0
    bot.last_twap = 0.0
    bot.operational_journal = SqliteOperationalJournal(
        tmp_path / "operational.sqlite3",
        run_id="run-1",
        symbol="SUSDC",
    )
    bot._get_trade_execution_orchestrator = lambda: SimpleNamespace(
        run=lambda _input: (_ for _ in ()).throw(AssertionError("invariant"))
    )
    plan = TradePlanDecision(
        accepted=True,
        skip_reason=None,
        market=MarketSnapshot(2.0, 2.0, 2.1, 2.09, 0.001, 4.5, 1.0),
        simulation=_planned_simulation(),
        attempt_id="attempt-1",
    )

    with pytest.raises(AssertionError, match="invariant"):
        bot.execute_trade(plan)

    connection = sqlite3.connect(bot.operational_journal.path)
    try:
        row = connection.execute(
            "SELECT event_type, payload_json FROM journal_events ORDER BY event_id DESC LIMIT 1"
        ).fetchone()
    finally:
        connection.close()
    assert row[0] == "trade_execution_finished"
    assert '"error_type":"AssertionError"' in row[1]
