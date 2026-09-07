from types import SimpleNamespace
from domain.models.exchange import WithdrawDecision

from adapters.chain.evm.planner import plan_wrap_native_surplus
from adapters.chain.evm.rpc_read_service import RpcReadService
from adapters.chain.evm.rpc_trade_executor import RpcTradeExecutor
from adapters.chain.evm.rpc_wallet_transfer_executor import RpcWalletTransferExecutor
from adapters.exchange.binance.binance_read_service import BinanceReadService
from app.bot import ArbBot
from app.ports.rpc_models import WrappedNativeDepositSyncExecutionResult
from app.services.capital_sync_action_service import CapitalSyncActionService
from app.services.rebalance_action_service import RebalanceActionService
from app.services.reset_state_action_service import ResetStateActionService
from domain.models.capital_sync import CapitalSyncPlan
from domain.models.rebalance import RebalancePlan
from domain.models.reset_state import ResetStatePlan, ResetStateSnapshot
from domain.planners.reset_state import plan_reset_state


class FakeFunctions:
    def __init__(self):
        self.calls = []

    def deposit(self):
        func = SimpleNamespace(kind="deposit")
        self.calls.append(("deposit",))
        return func

    def withdraw(self, amount):
        func = SimpleNamespace(kind="withdraw", amount=amount)
        self.calls.append(("withdraw", amount))
        return func

    def transfer(self, to, amount):
        func = SimpleNamespace(kind="transfer", to=to, amount=amount)
        self.calls.append(("transfer", to, amount))
        return func


class FakeContract:
    def __init__(self):
        self.functions = FakeFunctions()


class DummyWalletTransferExecutor(RpcWalletTransferExecutor):
    pass


class DummyTradeExecutor(RpcTradeExecutor):
    pass


def _sync_result(*, submitted=True, reason="ok"):
    return WrappedNativeDepositSyncExecutionResult(
        action="wrap" if submitted else "skip",
        reason=reason,
        submitted=submitted,
        amount_with_decimals=10,
        amount_token=0.01,
        waited_for_incoming=True,
        raw={"ok": True} if submitted else None,
    )


def test_plan_wrap_native_surplus_keeps_reserve():
    plan = plan_wrap_native_surplus(
        native_balance_with_decimals=15_000_000_000_000_000,
        token_decimals=18,
        reserve_token=0.005,
    )

    assert plan.action == "wrap"
    assert plan.amount_with_decimals == 10_000_000_000_000_000
    assert plan.amount_token == 0.01


def test_plan_wrap_native_surplus_skips_within_reserve():
    plan = plan_wrap_native_surplus(
        native_balance_with_decimals=4_000_000_000_000_000,
        token_decimals=18,
        reserve_token=0.005,
    )

    assert plan.action == "skip"
    assert plan.reason == "within_reserve"


def test_should_skip_gas_topup_supports_old_and_new_cases():
    rpc = RpcReadService()
    rpc.paired_token_adress = "0x039e2fB66102314Ce7b64Ce5Ce3E5183bc94aD38"
    rpc.wrapped_native_deposit = False
    assert rpc.should_skip_gas_topup() is True

    rpc = RpcReadService()
    rpc.paired_token_adress = "0x1111111111111111111111111111111111111111"
    rpc.wrapped_native_deposit = True
    assert rpc.should_skip_gas_topup() is True

    rpc = RpcReadService()
    rpc.paired_token_adress = "0x1111111111111111111111111111111111111111"
    rpc.wrapped_native_deposit = False
    assert rpc.should_skip_gas_topup() is False


def test_plan_reset_state_uses_generic_capabilities():
    plan = plan_reset_state(
        ResetStateSnapshot(
            should_skip_gas_topup=True,
            should_sync_wrapped_native_deposit=True,
        )
    )

    assert plan.should_top_up_gas is False
    assert plan.should_sync_wrapped_native_deposit is True


def test_reset_state_action_service_syncs_before_unwind():
    calls = []
    service = ResetStateActionService(
        top_up_gas_fn=lambda: calls.append("top_up"),
        sync_wrapped_native_deposit_fn=lambda: calls.append("sync"),
        unwind_lp_fn=lambda: calls.append("unwind") or True,
        hedge_spot_fn=lambda: calls.append("hedge") or False,
        ensure_reserves_state_fn=lambda: calls.append("reserve") or "ok",
    )

    result = service.execute(
        ResetStatePlan(
            action="run",
            reason="ok",
            should_top_up_gas=True,
            should_sync_wrapped_native_deposit=True,
        )
    )

    assert calls == ["sync", "top_up", "unwind", "hedge", "reserve"]
    assert result.state == "ok"


def test_execute_sync_wrapped_native_deposit_wraps_surplus():
    rpc = DummyWalletTransferExecutor()
    rpc.deposit_token_decimals = 18
    rpc.deposit_token_name = "BNB"
    rpc.native_gas_reserve = 0.005
    rpc.deposit_token_contract = FakeContract()
    sent = []

    rpc.is_wrapped_native_deposit_token = lambda: True
    rpc.get_native_gas_balance = lambda: 15_000_000_000_000_000
    rpc._build_sign_send = lambda func, tx_overrides=None: sent.append((func, tx_overrides)) or {"ok": True}

    result = rpc.execute_sync_wrapped_native_deposit()

    assert result.action == "wrap"
    assert result.submitted is True
    assert sent[0][0].kind == "deposit"
    assert sent[0][1] == {"value": 10_000_000_000_000_000}


def test_incoming_confirmation_runs_before_wrapped_transaction():
    rpc = DummyWalletTransferExecutor()
    rpc.deposit_token_decimals = 18
    rpc.deposit_token_name = "BNB"
    rpc.native_gas_reserve = 0.005
    rpc.deposit_token_contract = FakeContract()
    balances = iter([0, 15_000_000_000_000_000])
    events = []

    rpc.is_wrapped_native_deposit_token = lambda: True
    rpc.get_native_gas_balance = lambda: next(balances)
    rpc._build_sign_send = lambda func, tx_overrides=None: events.append("wrap") or {"ok": True}

    result = rpc.execute_sync_wrapped_native_deposit(
        native_balance_before_with_decimals=0,
        wait_for_incoming=True,
        on_incoming_observed=lambda: events.append("confirm"),
    )

    assert result.submitted is True
    assert events == ["confirm", "wrap"]


def test_rpc_trade_executor_forwards_tx_overrides_to_sender():
    rpc = DummyTradeExecutor()
    seen = []
    rpc.tx_sender = SimpleNamespace(
        build_sign_send=lambda func, tx_overrides=None: seen.append((func, tx_overrides)) or {"ok": True}
    )

    result = rpc._build_sign_send("func", tx_overrides={"value": 7})

    assert result == {"ok": True}
    assert seen == [("func", {"value": 7})]


def test_wallet_deposit_getter_is_pure_and_does_not_trigger_sync():
    bot = ArbBot.__new__(ArbBot)
    bot.rpcClient = SimpleNamespace(get_balance=lambda deposit_or_paired: 123)
    bot._sync_wrapped_native_deposit_if_needed = lambda *args, **kwargs: (_ for _ in ()).throw(
        AssertionError("sync should not be called from getter")
    )

    result = bot._get_wallet_deposit_balance_with_decimals()

    assert result == 123


def test_binance_read_service_applies_exchange_deposit_reserve_only_to_deposit_spot():
    client = BinanceReadService.__new__(BinanceReadService)
    client.gateway = SimpleNamespace(
        get_asset_balance=lambda asset: {"free": "1.5"},
        futures_position_information=lambda: [],
    )
    client.deposit_token_name = "BNB"
    client.paired_token_name = "THE"
    client.futures_symbol = "THEUSDT"
    client.exchange_deposit_token_reserve = 0.1

    deposit_spot = client.get_balance("deposit", spot_or_futures="spot")
    paired_spot = client.get_balance("paired", spot_or_futures="spot")

    assert deposit_spot == 1.4
    assert paired_spot == 1.5


def test_execute_excess_deposit_transfer_uses_native_path_for_wrapped_deposit():
    rpc = DummyWalletTransferExecutor()
    rpc.deposit_token_decimals = 18
    rpc.deposit_token_name = "BNB"
    rpc.deposit_token_contract = FakeContract()
    rpc.native_gas_reserve = 0.005
    build_calls = []
    send_calls = []

    rpc.is_wrapped_native_deposit_token = lambda: True
    rpc.get_balance = lambda deposit_or_paired: 2_000_000_000_000_000_000
    rpc._build_sign_send = lambda func, tx_overrides=None: build_calls.append((func, tx_overrides)) or {"ok": True}
    rpc._send_native_to_exchange = lambda amount: send_calls.append(amount) or {"ok": True}

    result = rpc.execute_excess_deposit_transfer(
        max_deposit_amnt=1000,
        deposit_token_price_usd=1000,
        threshold_usd=50,
    )

    assert result.submitted is True
    assert result.amount_with_decimals == 1_000_000_000_000_000_000
    assert build_calls[0][0].kind == "withdraw"
    assert build_calls[0][0].amount == 1_000_000_000_000_000_000
    assert send_calls == [1_000_000_000_000_000_000]


def test_execute_excess_deposit_transfer_keeps_erc20_path_for_regular_tokens():
    rpc = DummyWalletTransferExecutor()
    rpc.deposit_token_decimals = 6
    rpc.deposit_token_name = "USDC"
    rpc.deposit_token_contract = FakeContract()
    build_calls = []

    rpc.is_wrapped_native_deposit_token = lambda: False
    rpc.get_balance = lambda deposit_or_paired: 2_000_000_000
    rpc._build_sign_send = lambda func, tx_overrides=None: build_calls.append((func, tx_overrides)) or {"ok": True}
    rpc.DEPOSIT_ADDRESS = "0xdeposit"

    result = rpc.execute_excess_deposit_transfer(
        max_deposit_amnt=1000,
        threshold_usd=50,
    )

    assert result.submitted is True
    assert build_calls[0][0].kind == "transfer"
    assert build_calls[0][1] is None


def test_capital_sync_action_service_wraps_after_exchange_withdraw():
    class Rpc:
        def __init__(self):
            self.sync_calls = []

        def is_wrapped_native_deposit_token(self):
            return True

        def get_native_gas_balance(self):
            return 123

        def execute_sync_wrapped_native_deposit(self, **kwargs):
            confirm_destination = kwargs.pop("on_incoming_observed")
            self.sync_calls.append(kwargs)
            confirm_destination()
            return _sync_result()

    class Exchange:
        def __init__(self):
            self.confirmed = []

        def plan_policy_sync_withdraw(self, **kwargs):
            return WithdrawDecision("withdraw", "below_target", 1.2, 700.0)

        def execute_policy_sync_withdraw(self, decision, retain_until_destination=False):
            assert retain_until_destination is True
            return {
                "action": "withdraw",
                "reason": "below_target",
                "token_amount": 1.2,
                "usd_amount": 700.0,
                "raw": {"action_operation_id": "withdraw-guard-1"},
            }

        def confirm_withdrawal_action(self, operation_id):
            self.confirmed.append(operation_id)

    service = CapitalSyncActionService(rpc=Rpc(), exchange=Exchange())
    result = service.execute(
        CapitalSyncPlan(
            action="withdraw_from_exchange",
            reason="below_target",
            target_usd=1500,
            wallet_balance_token=0.1,
            wallet_usd=100.0,
            delta_usd=-1400.0,
            deadband_usd=500.0,
            deposit_price_usd=1000.0,
            is_stable_deposit_token=False,
        )
    )

    assert result.submitted is True
    assert service.rpc.sync_calls == [
        {
            "native_balance_before_with_decimals": 123,
            "wait_for_incoming": True,
        }
    ]
    assert service.exchange.confirmed == ["withdraw-guard-1"]


def test_capital_sync_action_service_preserves_withdraw_action_when_wrap_fails():
    class Rpc:
        def is_wrapped_native_deposit_token(self):
            return True

        def get_native_gas_balance(self):
            return 123

        def execute_sync_wrapped_native_deposit(self, **kwargs):
            return _sync_result(submitted=False, reason="incoming_not_observed")

    class Exchange:
        def __init__(self):
            self.confirmed = []

        def plan_policy_sync_withdraw(self, **kwargs):
            return WithdrawDecision("withdraw", "below_target", 1.2, 700.0)

        def execute_policy_sync_withdraw(self, decision, retain_until_destination=False):
            assert retain_until_destination is True
            return {
                "action": "withdraw",
                "reason": "below_target",
                "token_amount": 1.2,
                "usd_amount": 700.0,
                "raw": {"action_operation_id": "withdraw-guard-2"},
            }

        def confirm_withdrawal_action(self, operation_id):
            self.confirmed.append(operation_id)

    service = CapitalSyncActionService(rpc=Rpc(), exchange=Exchange())
    result = service.execute(
        CapitalSyncPlan(
            action="withdraw_from_exchange",
            reason="below_target",
            target_usd=1500,
            wallet_balance_token=0.1,
            wallet_usd=100.0,
            delta_usd=-1400.0,
            deadband_usd=500.0,
            deposit_price_usd=1000.0,
            is_stable_deposit_token=False,
        )
    )

    assert result.action == "withdraw"
    assert result.submitted is False
    assert result.reason == "deposit_sync_failed:incoming_not_observed"
    assert service.exchange.confirmed == []


def test_rebalance_action_service_wraps_after_exchange_withdraw():
    class Rpc:
        def __init__(self):
            self.sync_calls = []

        def is_wrapped_native_deposit_token(self):
            return True

        def get_native_gas_balance(self):
            return 456

        def execute_deposit_to_binance(self, **kwargs):
            return None

        def execute_sync_wrapped_native_deposit(self, **kwargs):
            confirm_destination = kwargs.pop("on_incoming_observed")
            self.sync_calls.append(kwargs)
            confirm_destination()
            return _sync_result()

    class Exchange:
        def __init__(self):
            self.confirmed = []

        def withdraw_for_rebalance(self, **kwargs):
            assert kwargs["retain_until_destination"] is True
            return SimpleNamespace(
                submitted=True,
                raw={"action_operation_id": "withdraw-guard-3"},
            )

        def confirm_withdrawal_action(self, operation_id):
            self.confirmed.append(operation_id)

    service = RebalanceActionService(
        rpc=Rpc(),
        exchange=Exchange(),
        resolve_deposit_token_price_usd_fn=lambda: 1000.0,
    )
    result = service.execute(
        RebalancePlan(
            action="paired_and_deposit",
            reason="run",
            requires_deposit_price_usd=True,
            wallet_balance_token=0.0,
            max_deposit_amnt=1500.0,
        )
    )

    assert result.submitted is True
    assert service.rpc.sync_calls == [
        {
            "native_balance_before_with_decimals": 456,
            "wait_for_incoming": True,
        }
    ]
    assert service.exchange.confirmed == ["withdraw-guard-3"]
