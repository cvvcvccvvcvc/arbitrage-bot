"""
Unit tests for hourly capital sync helpers.
"""
import os
import sys
import unittest
from decimal import Decimal
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from adapters.chain.evm.rpcClient import rpcClient
from adapters.exchange.binance.binance_trading_service import BinanceTradingService
from app.bot import ArbBot
from domain.models.exchange import OrderFill, RebalanceWithdrawDecision, SymbolMeta, WithdrawDecision
from app.ports.rpc_models import ExcessDepositTransferExecutionResult


class _TransferFunctions:
    def __init__(self, calls):
        self._calls = calls

    def transfer(self, address, amount):
        self._calls.append((address, amount))
        return ("transfer", address, amount)


class _TokenContract:
    def __init__(self, calls):
        self.functions = _TransferFunctions(calls)


class TestSendExcessDepositToBinance(unittest.TestCase):
    def setUp(self):
        self.rpc = object.__new__(rpcClient)
        self.rpc.deposit_token_name = "USDT"
        self.rpc.deposit_token_decimals = 18
        self.rpc.DEPOSIT_ADDRESS = "0xdeposit"
        self.rpc._build_sign_send = lambda _: {"status": 1}
        self.transfer_calls = []
        self.rpc.deposit_token_contract = _TokenContract(self.transfer_calls)
        self.wallet_balance_with_decimals = 0
        self.rpc.get_balance = lambda asset: self.wallet_balance_with_decimals if asset == "deposit" else 0

    def _set_wallet(self, amount_token):
        self.wallet_balance_with_decimals = int(amount_token * 10**self.rpc.deposit_token_decimals)

    def _last_sent_tokens(self):
        if not self.transfer_calls:
            return 0.0
        return self.transfer_calls[-1][1] / 10**self.rpc.deposit_token_decimals

    def test_send_when_wallet_above_target_by_250(self):
        self._set_wallet(1250.0)
        sent = self.rpc.send_excess_deposit_to_binance(
            max_deposit_amnt=1000.0,
            threshold_usd=100.0,
            flush_tail_below_threshold=True
        )
        self.assertTrue(sent)
        self.assertAlmostEqual(self._last_sent_tokens(), 250.0, places=6)

    def test_flush_tail_when_remainder_below_deadband(self):
        # wallet = target + 120, target=60 => base send 120, remainder 60 < 100 => send all 180
        self._set_wallet(180.0)
        sent = self.rpc.send_excess_deposit_to_binance(
            max_deposit_amnt=60.0,
            threshold_usd=100.0,
            flush_tail_below_threshold=True
        )
        self.assertTrue(sent)
        self.assertAlmostEqual(self._last_sent_tokens(), 180.0, places=6)

    def test_skip_when_excess_below_deadband(self):
        self._set_wallet(1070.0)
        sent = self.rpc.send_excess_deposit_to_binance(
            max_deposit_amnt=1000.0,
            threshold_usd=100.0,
            flush_tail_below_threshold=True
        )
        self.assertFalse(sent)
        self.assertEqual(len(self.transfer_calls), 0)

    def test_policy_zero_flushes_all_wallet_balance(self):
        self._set_wallet(70.0)
        sent = self.rpc.send_excess_deposit_to_binance(
            max_deposit_amnt=0.0,
            threshold_usd=100.0,
            flush_tail_below_threshold=True
        )
        self.assertTrue(sent)
        self.assertAlmostEqual(self._last_sent_tokens(), 70.0, places=6)

    def test_execute_excess_transfer_returns_typed_result_when_sent(self):
        self._set_wallet(1250.0)
        result = self.rpc.execute_excess_deposit_transfer(
            max_deposit_amnt=1000.0,
            threshold_usd=100.0,
            flush_tail_below_threshold=True,
        )
        self.assertIsInstance(result, ExcessDepositTransferExecutionResult)
        self.assertEqual(result.action, "send")
        self.assertTrue(result.submitted)
        self.assertAlmostEqual(result.sent_usd, 250.0, places=6)

    def test_execute_excess_transfer_returns_typed_result_when_skipped(self):
        self._set_wallet(1070.0)
        result = self.rpc.execute_excess_deposit_transfer(
            max_deposit_amnt=1000.0,
            threshold_usd=100.0,
            flush_tail_below_threshold=True,
        )
        self.assertIsInstance(result, ExcessDepositTransferExecutionResult)
        self.assertEqual(result.action, "skip")
        self.assertFalse(result.submitted)
        self.assertEqual(result.reason, "below_threshold")


class TestWithdrawForPolicySync(unittest.TestCase):
    def setUp(self):
        self.client = object.__new__(BinanceTradingService)
        self.client.deposit_token_name = "USDT"
        self.client.network = "BSC"
        self.client.MY_ADDRESS = "0xwallet"
        self.client.gateway = MagicMock()
        self.binance_balance = 0.0
        self.client.get_balance = lambda _: self.binance_balance

    def test_withdraw_when_binance_balance_is_enough(self):
        self.binance_balance = 2000.0
        result = self.client.withdraw_token_for_policy_sync(
            deposit_or_paired="deposit",
            wallet_balance=0.0,
            target_usd=1700.0,
            deadband_usd=100.0,
            min_withdraw_usd=100.0
        )
        self.assertEqual(result["action"], "withdraw")
        self.assertGreater(result["token_amount"], 1699.99)
        self.client.gateway.withdraw.assert_called_once()

    def test_withdraw_partial_when_binance_balance_is_low(self):
        self.binance_balance = 500.0
        result = self.client.withdraw_token_for_policy_sync(
            deposit_or_paired="deposit",
            wallet_balance=0.0,
            target_usd=1700.0,
            deadband_usd=100.0,
            min_withdraw_usd=100.0
        )
        self.assertEqual(result["action"], "withdraw")
        self.assertGreater(result["token_amount"], 499.99)
        self.assertLess(result["token_amount"], 500.01)

    def test_skip_when_available_withdraw_below_min_threshold(self):
        self.binance_balance = 50.0
        result = self.client.withdraw_token_for_policy_sync(
            deposit_or_paired="deposit",
            wallet_balance=0.0,
            target_usd=1700.0,
            deadband_usd=100.0,
            min_withdraw_usd=100.0
        )
        self.assertEqual(result["action"], "skip")
        self.assertEqual(result["reason"], "below_min_withdraw")

    def test_withdraw_for_policy_sync_non_stable_uses_usdc_fallback(self):
        self.client.deposit_token_name = "ETH"
        self.binance_balance = 1.0
        price_calls = []

        def _get_price(specific_symbol=None):
            price_calls.append(specific_symbol)
            if specific_symbol == "ETHUSDT":
                raise RuntimeError("ETHUSDT unavailable")
            if specific_symbol == "ETHUSDC":
                return 2000.0
            return 0.0

        self.client.get_price = _get_price

        result = self.client.withdraw_token_for_policy_sync(
            deposit_or_paired="deposit",
            wallet_balance=0.0,
            target_usd=1700.0,
            deadband_usd=100.0,
            min_withdraw_usd=100.0
        )

        self.assertEqual(result["action"], "withdraw")
        self.assertIn("ETHUSDT", price_calls)
        self.assertIn("ETHUSDC", price_calls)
        self.client.gateway.withdraw.assert_called_once()


class TestPolicySyncDepositFunding(unittest.TestCase):
    def test_incomplete_funding_does_not_submit_another_quote_order(self):
        client, calls = self._make_client(balances={"USDT": 2000, "USDC": 2000})

        def partial_buy(symbol, quantity, asset_to_sell):
            calls.append(symbol)
            return OrderFill(300, 0.15, "USDT", "ETH", {"orderId": 1}, completed=False)

        client.deal_on_exchange = partial_buy
        result = client.fund_deposit_token_for_policy_sync(amount_usd=1200)

        self.assertEqual(calls, ["ETHUSDT"])
        self.assertEqual((result.usd_amount, result.token_amount), (300, 0.15))
        self.assertEqual(result.reason, "order_incomplete")

    def test_lost_funding_response_does_not_fall_through_to_another_quote(self):
        client, calls = self._make_client(balances={"USDT": 2000, "USDC": 2000})

        def response_lost(symbol, quantity, asset_to_sell):
            calls.append(symbol)
            raise TimeoutError("buy response lost")

        client.deal_on_exchange = response_lost
        result = client.fund_deposit_token_for_policy_sync(amount_usd=1200)

        self.assertEqual(calls, ["ETHUSDT"])
        self.assertFalse(result.submitted)  # No confirmed fill, not proof of rejection.
        self.assertIn("buy response lost", result.reason)

    def _make_client(self, deposit_token="ETH", balances=None, price=2000.0):
        balances = balances or {}
        client = object.__new__(BinanceTradingService)
        client.deposit_token_name = deposit_token
        calls = []

        def get_balance(deposit_or_paired=None, spot_or_futures="spot", specific_symbol=None):
            del deposit_or_paired, spot_or_futures
            return float(balances.get(specific_symbol, 0.0))

        def get_symbol_meta(symbol):
            quote_asset = symbol.removeprefix(deposit_token)
            return SymbolMeta(
                symbol=symbol,
                base_asset=deposit_token,
                quote_asset=quote_asset,
                step_size=Decimal("0.000001"),
                quote_precision=2,
            )

        def deal_on_exchange(symbol, quantity, asset_to_sell):
            calls.append((symbol, quantity, asset_to_sell))
            return OrderFill(
                sold=float(quantity),
                received=float(quantity) / price,
                sold_asset=asset_to_sell,
                received_asset=deposit_token,
                raw={"symbol": symbol, "quote": asset_to_sell},
            )

        client.get_balance = get_balance
        client.get_symbol_meta = get_symbol_meta
        client.deal_on_exchange = deal_on_exchange
        return client, calls

    def test_fund_deposit_token_for_policy_sync_uses_usdt_first(self):
        client, calls = self._make_client(balances={"USDT": 2000.0, "USDC": 2000.0})

        result = client.fund_deposit_token_for_policy_sync(amount_usd=1200.0)

        self.assertEqual(result.action, "buy")
        self.assertTrue(result.submitted)
        self.assertAlmostEqual(result.usd_amount, 1200.0)
        self.assertEqual(result.quote_asset, "USDT")
        self.assertEqual(calls, [("ETHUSDT", 1200.0, "USDT")])

    def test_fund_deposit_token_for_policy_sync_falls_back_to_usdc(self):
        client, calls = self._make_client(balances={"USDT": 0.0, "USDC": 2000.0})

        result = client.fund_deposit_token_for_policy_sync(amount_usd=1200.0)

        self.assertEqual(result.action, "buy")
        self.assertTrue(result.submitted)
        self.assertAlmostEqual(result.usd_amount, 1200.0)
        self.assertEqual(result.quote_asset, "USDC")
        self.assertEqual(calls, [("ETHUSDC", 1200.0, "USDC")])

    def test_fund_deposit_token_for_policy_sync_splits_available_quotes(self):
        client, calls = self._make_client(balances={"USDT": 900.0, "USDC": 1000.0})

        result = client.fund_deposit_token_for_policy_sync(amount_usd=1200.0)

        self.assertEqual(result.action, "buy")
        self.assertTrue(result.submitted)
        self.assertAlmostEqual(result.usd_amount, 1200.0)
        self.assertEqual(result.quote_asset, "USDT+USDC")
        self.assertEqual(
            calls,
            [
                ("ETHUSDT", 899.09, "USDT"),
                ("ETHUSDC", 300.91, "USDC"),
            ],
        )

    def test_fund_deposit_token_for_policy_sync_skips_without_quotes(self):
        client, calls = self._make_client(balances={"USDT": 0.0, "USDC": 0.0})

        result = client.fund_deposit_token_for_policy_sync(amount_usd=1200.0)

        self.assertEqual(result.action, "skip")
        self.assertEqual(result.reason, "insufficient_quote_balance")
        self.assertFalse(result.submitted)
        self.assertEqual(calls, [])


class TestLegacyWithdrawFromBinance(unittest.TestCase):
    def setUp(self):
        self.client = object.__new__(BinanceTradingService)
        self.client.deposit_token_name = "USDT"
        self.client.paired_token_name = "THE"
        self.client.config = type("Cfg", (), {"max_deposit_amnt": 1000.0})()
        self.client.withdraw_asset = MagicMock()
        self.binance_balance = 0.0
        self.client.get_balance = lambda _asset: self.binance_balance
        self.client.get_price = lambda specific_symbol=None: 1.0

    def test_withdraw_token_from_binance_executes_withdraw_when_amount_is_large(self):
        self.binance_balance = 700.0
        result = self.client.withdraw_token_from_binance(
            deposit_or_paired="deposit",
            wallet_balance=0.0,
            max_deposit_amnt=1000.0,
        )

        self.client.withdraw_asset.assert_called_once()
        kwargs = self.client.withdraw_asset.call_args.kwargs
        self.assertEqual(kwargs["coin"], "USDT")
        self.assertAlmostEqual(kwargs["amount"], 699.999998, places=6)
        self.assertEqual(result.action, "withdraw")
        self.assertTrue(result.submitted)

    def test_withdraw_token_from_binance_flushes_small_exchange_tail(self):
        self.binance_balance = 700.0
        result = self.client.withdraw_token_from_binance(
            deposit_or_paired="deposit",
            wallet_balance=400.0,
            max_deposit_amnt=1000.0,
        )

        self.client.withdraw_asset.assert_called_once()
        kwargs = self.client.withdraw_asset.call_args.kwargs
        self.assertEqual(kwargs["coin"], "USDT")
        self.assertAlmostEqual(kwargs["amount"], 699.999998, places=6)
        self.assertLess(kwargs["amount"], 700.0)
        self.assertEqual(result.action, "withdraw")
        self.assertTrue(result.submitted)

    def test_withdraw_token_from_binance_skips_when_below_minimum(self):
        self.binance_balance = 500.0
        result = self.client.withdraw_token_from_binance(
            deposit_or_paired="deposit",
            wallet_balance=999.0,
            max_deposit_amnt=1000.0,
        )

        self.client.withdraw_asset.assert_not_called()
        self.assertEqual(result.action, "skip")
        self.assertFalse(result.submitted)

    def test_withdraw_token_from_binance_converts_target_for_non_stable_deposit(self):
        self.client.deposit_token_name = "ETH"
        self.client.get_price = lambda specific_symbol=None: 2000.0
        self.binance_balance = 2.0
        self.client.withdraw_token_from_binance(
            deposit_or_paired="deposit",
            wallet_balance=0.0,
            max_deposit_amnt=1000.0,
        )

        self.client.withdraw_asset.assert_called_once()
        kwargs = self.client.withdraw_asset.call_args.kwargs
        self.assertEqual(kwargs["coin"], "ETH")
        self.assertAlmostEqual(kwargs["amount"], 0.499999, places=6)

    def test_plan_rebalance_withdraw_returns_decision(self):
        self.binance_balance = 700.0
        decision = self.client.plan_rebalance_withdraw(
            deposit_or_paired="deposit",
            wallet_balance=0.0,
            max_deposit_amnt=1000.0,
        )

        self.assertEqual(decision.action, "withdraw")
        self.assertEqual(decision.reason, "ok")
        self.assertAlmostEqual(decision.token_amount, 699.999998, places=6)

    def test_plan_rebalance_withdraw_skips_on_invalid_price_for_non_stable(self):
        self.client.deposit_token_name = "ETH"
        self.client.get_price = lambda specific_symbol=None: 0.0
        decision = self.client.plan_rebalance_withdraw(
            deposit_or_paired="deposit",
            wallet_balance=0.0,
            max_deposit_amnt=1000.0,
        )

        self.assertEqual(decision.action, "skip")
        self.assertEqual(decision.reason, "invalid_price")

    def test_plan_rebalance_withdraw_non_stable_uses_usdc_fallback(self):
        self.client.deposit_token_name = "ETH"
        self.binance_balance = 2.0
        price_calls = []

        def _get_price(specific_symbol=None):
            price_calls.append(specific_symbol)
            if specific_symbol == "ETHUSDT":
                raise RuntimeError("ETHUSDT unavailable")
            if specific_symbol == "ETHUSDC":
                return 2000.0
            return 0.0

        self.client.get_price = _get_price

        decision = self.client.plan_rebalance_withdraw(
            deposit_or_paired="deposit",
            wallet_balance=0.0,
            max_deposit_amnt=1000.0,
        )

        self.assertEqual(decision.action, "withdraw")
        self.assertAlmostEqual(decision.token_amount, 0.499999, places=6)
        self.assertIn("ETHUSDT", price_calls)
        self.assertIn("ETHUSDC", price_calls)

    def test_execute_rebalance_withdraw_skip_returns_typed_result(self):
        decision = RebalanceWithdrawDecision(
            action="skip",
            reason="below_min_withdraw",
            token_amount=1.0,
            usd_amount=1.0,
            need_withdraw=1.0,
            balance_binance=1.0,
        )
        result = self.client.execute_rebalance_withdraw(
            deposit_or_paired="deposit",
            decision=decision,
        )

        self.client.withdraw_asset.assert_not_called()
        self.assertEqual(result.action, "skip")
        self.assertFalse(result.submitted)


class TestHourlyCapitalSyncDecision(unittest.TestCase):
    def setUp(self):
        self.bot = object.__new__(ArbBot)
        self.bot.capital_policy = type("Policy", (), {"max_deposit_amnt": 1700.0})()
        self.bot.rpcClient = MagicMock()
        self.bot.rpcClient.deposit_token_decimals = 18
        self.bot.rpcClient.is_wrapped_native_deposit_token.return_value = False
        self.bot.BinanceClient = MagicMock()
        self.bot.BinanceClient.deposit_token_name = "USDT"
        self.bot.exchange.get_token_price_usd.return_value = 1.0
        self.bot.exchange.plan_policy_sync_withdraw.return_value = WithdrawDecision(
            "withdraw", "ok", 1700.0, 1700.0
        )

    def _set_wallet(self, amount_token):
        amount_with_decimals = int(amount_token * 10**self.bot.rpcClient.deposit_token_decimals)
        self.bot.rpcClient.get_balance.return_value = amount_with_decimals

    def test_hourly_sync_send_path(self):
        self._set_wallet(2300.0)
        self.bot.rpcClient.execute_excess_deposit_transfer.return_value = (
            ExcessDepositTransferExecutionResult(
                action="send",
                reason="ok",
                submitted=True,
                amount_with_decimals=1,
                sent_usd=1.0,
                wallet_usd=2300.0,
                effective_max_usd=1700.0,
                threshold_usd=100.0,
                token_price_usd=1.0,
            )
        )

        self.bot._run_hourly_capital_sync()

        self.bot.rpcClient.execute_excess_deposit_transfer.assert_called_once()
        self.bot.BinanceClient.execute_policy_sync_withdraw.assert_not_called()

    def test_hourly_sync_withdraw_path(self):
        self._set_wallet(0.0)
        self.bot.BinanceClient.execute_policy_sync_withdraw.return_value = {
            "action": "withdraw",
            "reason": "ok",
            "token_amount": 1700.0,
            "usd_amount": 1700.0
        }

        self.bot._run_hourly_capital_sync()

        self.bot.BinanceClient.execute_policy_sync_withdraw.assert_called_once()
        self.bot.rpcClient.execute_excess_deposit_transfer.assert_not_called()

    def test_hourly_sync_skip_within_deadband(self):
        self._set_wallet(1750.0)  # delta +50 < 100 deadband

        self.bot._run_hourly_capital_sync()

        self.bot.rpcClient.execute_excess_deposit_transfer.assert_not_called()
        self.bot.BinanceClient.execute_policy_sync_withdraw.assert_not_called()

    def test_hourly_sync_policy_zero_flushes_even_below_deadband(self):
        self.bot.capital_policy.max_deposit_amnt = 0.0
        self._set_wallet(70.0)
        self.bot.rpcClient.execute_excess_deposit_transfer.return_value = (
            ExcessDepositTransferExecutionResult(
                action="send",
                reason="policy_zero_flush",
                submitted=True,
                amount_with_decimals=1,
                sent_usd=1.0,
                wallet_usd=70.0,
                effective_max_usd=0.0,
                threshold_usd=100.0,
                token_price_usd=1.0,
            )
        )

        self.bot._run_hourly_capital_sync()

        self.bot.rpcClient.execute_excess_deposit_transfer.assert_called_once()
        self.bot.BinanceClient.execute_policy_sync_withdraw.assert_not_called()

    def test_get_deposit_token_price_usd_delegates_to_exchange(self):
        self.bot.exchange.deposit_token_name = "ETH"
        self.bot.exchange.get_token_price_usd.return_value = 1800.0
        price = self.bot._get_deposit_token_price_usd()
        self.assertEqual(price, 1800.0)
        self.bot.exchange.get_token_price_usd.assert_called_once_with("ETH")

    def test_get_deposit_token_price_usd_handles_lowercase_stable(self):
        self.bot.BinanceClient.deposit_token_name = "usdt"
        self.bot.BinanceClient.get_price = MagicMock(
            side_effect=AssertionError("stable token should not query ticker")
        )

        price = self.bot._get_deposit_token_price_usd()
        self.assertEqual(price, 1.0)
        self.bot.exchange.get_token_price_usd.assert_called_once_with("usdt")
        self.bot.BinanceClient.get_price.assert_not_called()

    def test_hourly_sync_non_stable_passes_resolved_price_to_rpc_transfer(self):
        self.bot.BinanceClient.deposit_token_name = "ETH"
        self.bot.capital_policy.max_deposit_amnt = 1700.0
        self._set_wallet(2.0)
        self.bot.rpcClient.execute_excess_deposit_transfer.return_value = (
            ExcessDepositTransferExecutionResult(
                action="send",
                reason="ok",
                submitted=True,
                amount_with_decimals=1,
                sent_usd=1.0,
                wallet_usd=3600.0,
                effective_max_usd=1700.0,
                threshold_usd=100.0,
                token_price_usd=1800.0,
            )
        )

        self.bot.exchange.get_token_price_usd.return_value = 1800.0

        self.bot._run_hourly_capital_sync()

        kwargs = self.bot.rpcClient.execute_excess_deposit_transfer.call_args.kwargs
        self.assertEqual(kwargs["deposit_token_price_usd"], 1800.0)


if __name__ == "__main__":
    unittest.main()
