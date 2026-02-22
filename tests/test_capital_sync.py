"""
Unit tests for hourly capital sync helpers.
"""
import os
import sys
import unittest
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from adapters.chain.evm.rpcClient import rpcClient
from adapters.exchange.binance.binance_trading_service import BinanceTradingService
from app.bot import ArbBot
from core.binance_types import RebalanceWithdrawDecision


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
        self.binance_balance = 500.0
        result = self.client.withdraw_token_from_binance(
            deposit_or_paired="deposit",
            wallet_balance=0.0,
            max_deposit_amnt=1000.0,
        )

        self.client.withdraw_asset.assert_called_once()
        kwargs = self.client.withdraw_asset.call_args.kwargs
        self.assertEqual(kwargs["coin"], "USDT")
        self.assertAlmostEqual(kwargs["amount"], 499.999998, places=6)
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
        self.binance_balance = 500.0
        decision = self.client.plan_rebalance_withdraw(
            deposit_or_paired="deposit",
            wallet_balance=0.0,
            max_deposit_amnt=1000.0,
        )

        self.assertEqual(decision.action, "withdraw")
        self.assertEqual(decision.reason, "ok")
        self.assertAlmostEqual(decision.token_amount, 499.999998, places=6)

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
        self.bot.BinanceClient = MagicMock()
        self.bot.BinanceClient.deposit_token_name = "USDT"

    def _set_wallet(self, amount_token):
        amount_with_decimals = int(amount_token * 10**self.bot.rpcClient.deposit_token_decimals)
        self.bot.rpcClient.get_balance.return_value = amount_with_decimals

    def test_hourly_sync_send_path(self):
        self._set_wallet(2000.0)
        self.bot.rpcClient.send_excess_deposit_to_binance.return_value = True

        self.bot._run_hourly_capital_sync()

        self.bot.rpcClient.send_excess_deposit_to_binance.assert_called_once()
        self.bot.BinanceClient.withdraw_token_for_policy_sync.assert_not_called()

    def test_hourly_sync_withdraw_path(self):
        self._set_wallet(0.0)
        self.bot.BinanceClient.withdraw_token_for_policy_sync.return_value = {
            "action": "withdraw",
            "reason": "ok",
            "token_amount": 1700.0,
            "usd_amount": 1700.0
        }

        self.bot._run_hourly_capital_sync()

        self.bot.BinanceClient.withdraw_token_for_policy_sync.assert_called_once()
        self.bot.rpcClient.send_excess_deposit_to_binance.assert_not_called()

    def test_hourly_sync_skip_within_deadband(self):
        self._set_wallet(1750.0)  # delta +50 < 100 deadband

        self.bot._run_hourly_capital_sync()

        self.bot.rpcClient.send_excess_deposit_to_binance.assert_not_called()
        self.bot.BinanceClient.withdraw_token_for_policy_sync.assert_not_called()

    def test_hourly_sync_policy_zero_flushes_even_below_deadband(self):
        self.bot.capital_policy.max_deposit_amnt = 0.0
        self._set_wallet(70.0)
        self.bot.rpcClient.send_excess_deposit_to_binance.return_value = True

        self.bot._run_hourly_capital_sync()

        self.bot.rpcClient.send_excess_deposit_to_binance.assert_called_once()
        self.bot.BinanceClient.withdraw_token_for_policy_sync.assert_not_called()


if __name__ == "__main__":
    unittest.main()
