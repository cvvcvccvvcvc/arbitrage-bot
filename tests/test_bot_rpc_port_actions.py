from types import SimpleNamespace
from unittest.mock import MagicMock

from app.bot import ArbBot


def test_spot_hedge_wallet_balance_includes_transferable_native_paired():
    bot = ArbBot.__new__(ArbBot)
    bot.exchange = SimpleNamespace(symbol="SUSDC", get_price=lambda: 0.03)
    bot.rpcClient = MagicMock()
    bot.rpcClient.paired_token_decimals = 18
    bot.rpcClient.get_balance.return_value = 5 * 10**18
    bot.rpcClient.is_wrapped_native_paired_token.return_value = True
    bot.rpcClient.get_transferable_native_paired_balance.return_value = 100.0

    balance = bot._get_total_wallet_paired_balance_for_spot_hedge()

    assert balance == 105.0
    bot.rpcClient.get_transferable_native_paired_balance.assert_called_once_with(0.03)


def test_reset_state_uses_rpc_port_methods_for_lp_unwind():
    bot = ArbBot.__new__(ArbBot)
    bot.config = SimpleNamespace(
        symbol="THEUSDC",
        min_deposit_wallet_to_rebalance=1.0,
        min_paired_pct_binance=0.01,
    )
    bot.scheduler = SimpleNamespace(sleep_stepped=lambda *_args, **_kwargs: None)
    bot.stop_event = object()

    bot.exchange = MagicMock()
    bot.exchange.symbol = "THEUSDC"
    bot.exchange.deposit_token_name = "USDT"
    bot.exchange.paired_token_name = "THE"

    def _exchange_balance(deposit_or_paired, spot_or_futures="spot", specific_symbol=None):
        if deposit_or_paired == "deposit":
            return 100.0
        if deposit_or_paired == "paired":
            return 20.0
        return 0.0

    bot.exchange.get_balance.side_effect = _exchange_balance
    bot.exchange.get_price.return_value = 1.0

    bot.rpcClient = MagicMock()
    bot.rpcClient.is_wrapped_native_paired_token.return_value = True
    bot.rpcClient.lp_token_decimals = 18
    bot.rpcClient.deposit_token_decimals = 18
    bot.rpcClient.paired_token_decimals = 18
    bot.rpcClient.paired_token_name = "THE"
    bot.rpcClient.paired_token_adress = "0xpaired"
    bot.rpcClient.get_secondary_paired_balance.return_value = 0

    def _rpc_balance(deposit_or_paired):
        if deposit_or_paired == "lp":
            return 1 * 10**18
        if deposit_or_paired == "deposit":
            return 100 * 10**18
        if deposit_or_paired == "paired":
            return 0
        return 0

    bot.rpcClient.get_balance.side_effect = _rpc_balance
    bot.rpcClient.fetch_output.return_value = {"0xpaired": 5 * 10**18}
    bot.rpcClient.withdraw_lp.return_value = SimpleNamespace(logs=[])

    # Must not be called for wrapped-native path.
    bot.get_more_gas_if_needed = lambda: (_ for _ in ()).throw(
        AssertionError("get_more_gas_if_needed should not be called")
    )

    result = bot.reset_state()

    assert result == "ok"
    bot.rpcClient.withdraw_lp.assert_called_once_with(1 * 10**18)
    bot.exchange.market_sell.assert_not_called()


def test_get_more_gas_if_needed_uses_rpc_native_gas_balance_and_withdraws():
    bot = ArbBot.__new__(ArbBot)
    bot.config = SimpleNamespace(network="BSC")
    sleep_mock = MagicMock()
    bot.scheduler = SimpleNamespace(sleep_stepped=sleep_mock)
    bot.stop_event = object()

    bot.rpcClient = MagicMock()
    bot.rpcClient.get_native_gas_balance.return_value = 0

    bot.exchange = MagicMock()

    def _get_price(specific_symbol=None):
        if specific_symbol == "BNBUSDT":
            return 300.0
        return 1.0

    def _get_balance(deposit_or_paired=None, specific_symbol=None, spot_or_futures="spot"):
        if specific_symbol == "BNB":
            return 1.0
        if specific_symbol == "USDT":
            return 0.0
        if specific_symbol == "USDC":
            return 0.0
        return 0.0

    bot.exchange.get_price.side_effect = _get_price
    bot.exchange.get_balance.side_effect = _get_balance

    bot.get_more_gas_if_needed()

    bot.rpcClient.get_native_gas_balance.assert_called_once()
    bot.exchange.withdraw_asset.assert_called_once_with(coin="BNB", amount=0.0284)
    sleep_mock.assert_called_once()
