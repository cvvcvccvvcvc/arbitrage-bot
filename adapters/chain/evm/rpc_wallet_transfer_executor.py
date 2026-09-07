"""
Wallet-transfer RPC actions: wallet->exchange transfer flows.
"""

import time
from collections.abc import Callable

from loguru import logger

from adapters.chain.evm.planner import (
    plan_excess_deposit_transfer,
    plan_native_token_transfer_to_exchange,
    plan_wrap_native_surplus,
    plan_wallet_token_transfer_to_exchange,
)
from app.ports.rpc_models import (
    DepositToBinanceExecutionResult,
    ExcessDepositTransferExecutionResult,
    WrappedNativeDepositSyncExecutionResult,
)


class RpcWalletTransferExecutor:
    STABLE_DEPOSIT_TOKENS = {"USDT", "USDC"}
    MIN_TRANSFER_NOTIONAL_USD = 2.0
    NATIVE_PAIRED_RESERVE_IN_DEPOSIT = 3.0
    NATIVE_PAIRED_MIN_TRANSFER_TOKEN = 1.0

    def _send_native_to_exchange(self, amount_with_decimals: int):
        tx = {
            "from": self.MY_ADDRESS,
            "to": self.DEPOSIT_ADDRESS,
            "value": int(amount_with_decimals),
            "nonce": self.w3.eth.get_transaction_count(self.MY_ADDRESS, "pending"),
            "chainId": self.CHAIN_ID,
            "gasPrice": self.w3.eth.gas_price,
        }

        gas_est = self.w3.eth.estimate_gas(tx)
        tx["gas"] = int(gas_est * 1.5)

        tx_hash = self._send_with_nonce_retry(tx)
        return self.wait_for_inclusion(tx_hash)

    def _wait_for_incoming_native_balance(
        self,
        *,
        native_balance_before_with_decimals: int,
        timeout_sec: int,
        poll_sec: int,
    ) -> tuple[int, bool]:
        native_balance_after = self.get_native_gas_balance()
        if native_balance_after > native_balance_before_with_decimals:
            return native_balance_after, True

        deadline = time.time() + max(timeout_sec, 0)
        while time.time() < deadline:
            time.sleep(max(poll_sec, 0))
            native_balance_after = self.get_native_gas_balance()
            if native_balance_after > native_balance_before_with_decimals:
                return native_balance_after, True

        return native_balance_after, False

    def _resolve_min_notional_in_deposit(self, deposit_token_price_usd: float | None) -> float:
        deposit_token_name = str(self.deposit_token_name).upper()
        if deposit_token_name in self.STABLE_DEPOSIT_TOKENS:
            return float(self.MIN_TRANSFER_NOTIONAL_USD)

        if deposit_token_price_usd is None:
            raise ValueError(
                "deposit_token_price_usd required for non-stablecoin deposit token "
                f"{self.deposit_token_name}"
            )

        price_usd = float(deposit_token_price_usd)
        if price_usd <= 0:
            raise ValueError(
                "deposit_token_price_usd must be > 0 for non-stablecoin deposit token "
                f"{self.deposit_token_name}"
            )

        # Planner threshold is in deposit-token units, so convert target USD notional to deposit units.
        return float(self.MIN_TRANSFER_NOTIONAL_USD / price_usd)

    def _plan_native_paired_transfer(
        self,
        *,
        native_balance_with_decimals: int,
        paired_token_price_in_deposit: float,
    ):
        return plan_native_token_transfer_to_exchange(
            native_balance_with_decimals=native_balance_with_decimals,
            token_decimals=self.paired_token_decimals,
            token_price_in_deposit=paired_token_price_in_deposit,
            reserve_in_deposit=self.NATIVE_PAIRED_RESERVE_IN_DEPOSIT,
            min_transfer_token=self.NATIVE_PAIRED_MIN_TRANSFER_TOKEN,
        )

    def get_transferable_native_paired_balance(
        self,
        paired_token_price_in_deposit: float,
    ) -> float:
        """Return native paired inventory that the transfer action can actually send."""
        if not self.is_wrapped_native_paired_token():
            return 0.0
        plan = self._plan_native_paired_transfer(
            native_balance_with_decimals=self.get_native_gas_balance(),
            paired_token_price_in_deposit=paired_token_price_in_deposit,
        )
        return float(plan.amount_token) if plan.action == "send" else 0.0

    def execute_sync_wrapped_native_deposit(
        self,
        *,
        native_balance_before_with_decimals: int | None = None,
        wait_for_incoming: bool = False,
        timeout_sec: int = 120,
        poll_sec: int = 2,
        on_incoming_observed: Callable[[], None] | None = None,
    ) -> WrappedNativeDepositSyncExecutionResult:
        if not self.is_wrapped_native_deposit_token():
            return WrappedNativeDepositSyncExecutionResult(
                action="skip",
                reason="unsupported_asset",
                submitted=False,
                amount_with_decimals=0,
                amount_token=0.0,
                waited_for_incoming=False,
                raw=None,
            )

        waited_for_incoming = False
        incoming_observed = False
        native_balance_with_decimals = self.get_native_gas_balance()
        if wait_for_incoming and native_balance_before_with_decimals is not None:
            waited_for_incoming = True
            native_balance_with_decimals, incoming_observed = self._wait_for_incoming_native_balance(
                native_balance_before_with_decimals=native_balance_before_with_decimals,
                timeout_sec=timeout_sec,
                poll_sec=poll_sec,
            )
            if incoming_observed and on_incoming_observed is not None:
                on_incoming_observed()

        plan = plan_wrap_native_surplus(
            native_balance_with_decimals=native_balance_with_decimals,
            token_decimals=self.deposit_token_decimals,
            reserve_token=self.native_gas_reserve,
        )
        if plan.action != "wrap":
            reason = plan.reason
            if (
                waited_for_incoming
                and not incoming_observed
                and native_balance_before_with_decimals is not None
                and native_balance_with_decimals <= native_balance_before_with_decimals
            ):
                reason = "incoming_not_observed"
            return WrappedNativeDepositSyncExecutionResult(
                action=plan.action,
                reason=reason,
                submitted=False,
                amount_with_decimals=0,
                amount_token=0.0,
                waited_for_incoming=waited_for_incoming,
                raw=None,
            )

        func = self.deposit_token_contract.functions.deposit()
        receipt = self._build_sign_send(
            func,
            tx_overrides={"value": int(plan.amount_with_decimals)},
        )
        logger.info(
            f"Wrapped {plan.amount_token:.6f} native {self.deposit_token_name} into deposit token"
        )
        return WrappedNativeDepositSyncExecutionResult(
            action="wrap",
            reason=plan.reason,
            submitted=True,
            amount_with_decimals=int(plan.amount_with_decimals),
            amount_token=float(plan.amount_token),
            waited_for_incoming=waited_for_incoming,
            raw=receipt,
        )

    def execute_deposit_to_binance(
        self,
        deposit_or_paired,
        deposit_token_price_usd: float | None = None,
        paired_token_price_in_deposit: float | None = None,
    ) -> DepositToBinanceExecutionResult:
        if deposit_or_paired not in ["deposit", "paired"]:
            raise ValueError("deposit_or_paired должен быть deposit или paired")

        # Special wrapped-native flow (wS -> S on Sonic)
        if self.is_wrapped_native_paired_token() and deposit_or_paired == "paired":
            native_balance_before = self.get_native_gas_balance()
            wrapped_balance_with_decimals = self.get_balance("paired")
            unwrap_submitted = False

            if wrapped_balance_with_decimals > 0:
                logger.info(
                    f"Unwrapping {wrapped_balance_with_decimals / 10 ** self.paired_token_decimals:.6f} wS to S"
                )
                func = self.paired_token_contract.functions.withdraw(wrapped_balance_with_decimals)
                _ = self._build_sign_send(func)
                unwrap_submitted = True

            native_balance_after = self.get_native_gas_balance()
            if unwrap_submitted and native_balance_before >= native_balance_after:
                for i in range(5):
                    logger.info(
                        f"{i} iteration. S balance "
                        f"{native_balance_after / 10 ** self.paired_token_decimals:.6f}. "
                        f"was balance {native_balance_before / 10 ** self.paired_token_decimals:.6f}"
                    )
                    native_balance_after = self.get_native_gas_balance()
                    if native_balance_after > native_balance_before:
                        break
                    time.sleep(5)

            logger.debug(
                f"S balance after unwrap: {native_balance_after / 10 ** self.paired_token_decimals:.6f} S"
            )
            s_price = (
                float(paired_token_price_in_deposit)
                if paired_token_price_in_deposit is not None
                else self.get_price()
            )
            native_plan = self._plan_native_paired_transfer(
                native_balance_with_decimals=native_balance_after,
                paired_token_price_in_deposit=s_price,
            )

            if native_plan.action != "send":
                logger.info(
                    f"S balance is {native_plan.balance_in_deposit:.6f}$, "
                    "too small to send (need > 2$ after keeping)"
                )
                return DepositToBinanceExecutionResult(
                    action=native_plan.action,
                    reason=native_plan.reason,
                    submitted=False,
                    deposit_or_paired="paired",
                    token_name=self.paired_token_name,
                    amount_with_decimals=0,
                    amount_token=0.0,
                    notional_in_deposit=0.0,
                    unwrap_submitted=unwrap_submitted,
                    raw=None,
                )

            time.sleep(2)
            receipt = self._send_native_to_exchange(native_plan.amount_with_decimals)

            logger.info(f"Sent {native_plan.amount_token:.6f} S to Binance")
            return DepositToBinanceExecutionResult(
                action="send",
                reason=native_plan.reason,
                submitted=True,
                deposit_or_paired="paired",
                token_name=self.paired_token_name,
                amount_with_decimals=int(native_plan.amount_with_decimals),
                amount_token=float(native_plan.amount_token),
                notional_in_deposit=float(native_plan.amount_token * s_price),
                unwrap_submitted=unwrap_submitted,
                raw=receipt,
            )

        token_name = self.paired_token_name if deposit_or_paired == "paired" else self.deposit_token_name
        token_decimals = self.paired_token_decimals if deposit_or_paired == "paired" else self.deposit_token_decimals
        token_balance_with_decimals = self.get_balance(deposit_or_paired)
        if deposit_or_paired == "deposit":
            token_price_in_deposit = 1.0
        else:
            try:
                token_price_in_deposit = float(self.get_price())
            except Exception as e:
                token_price_in_deposit = float(getattr(self, "last_price", 0.0) or 0.0)
                logger.warning(
                    "Failed to refresh paired token price before Binance transfer. "
                    f"Using last cached price {token_price_in_deposit:.8f}: {e}"
                )
        min_notional_in_deposit = self._resolve_min_notional_in_deposit(deposit_token_price_usd)

        transfer_plan = plan_wallet_token_transfer_to_exchange(
            token_balance_with_decimals=token_balance_with_decimals,
            token_decimals=token_decimals,
            token_price_in_deposit=token_price_in_deposit,
            min_notional_in_deposit=min_notional_in_deposit,
        )

        if transfer_plan.action != "send":
            logger.info("Нет токенов. Нечего заводить")
            return DepositToBinanceExecutionResult(
                action=transfer_plan.action,
                reason=transfer_plan.reason,
                submitted=False,
                deposit_or_paired=deposit_or_paired,
                token_name=token_name,
                amount_with_decimals=0,
                amount_token=0.0,
                notional_in_deposit=float(transfer_plan.notional_in_deposit),
                unwrap_submitted=False,
                raw=None,
            )

        if deposit_or_paired == "paired":
            transfer_func = self.paired_token_contract.functions.transfer(
                self.DEPOSIT_ADDRESS,
                transfer_plan.amount_with_decimals,
            )
        else:
            transfer_func = self.deposit_token_contract.functions.transfer(
                self.DEPOSIT_ADDRESS,
                transfer_plan.amount_with_decimals,
            )
        receipt = self._build_sign_send(transfer_func)
        logger.info(f"{transfer_plan.amount_token:.4f} {token_name} отправлен на Binance")
        return DepositToBinanceExecutionResult(
            action=transfer_plan.action,
            reason=transfer_plan.reason,
            submitted=True,
            deposit_or_paired=deposit_or_paired,
            token_name=token_name,
            amount_with_decimals=int(transfer_plan.amount_with_decimals),
            amount_token=float(transfer_plan.amount_token),
            notional_in_deposit=float(transfer_plan.notional_in_deposit),
            unwrap_submitted=False,
            raw=receipt,
        )

    def deposit_to_binance(
        self,
        deposit_or_paired,
        deposit_token_price_usd: float | None = None,
        paired_token_price_in_deposit: float | None = None,
    ):
        """Compatibility wrapper preserving legacy method name."""
        return self.execute_deposit_to_binance(
            deposit_or_paired,
            deposit_token_price_usd=deposit_token_price_usd,
            paired_token_price_in_deposit=paired_token_price_in_deposit,
        )

    def execute_excess_deposit_transfer(
        self,
        max_deposit_amnt,
        deposit_token_price_usd=None,
        threshold_usd=50,
        flush_tail_below_threshold=False,
    ) -> ExcessDepositTransferExecutionResult:
        """
        Execute wallet->exchange excess deposit transfer according to capital policy.

        Args:
            max_deposit_amnt: Maximum deposit token amount per capital policy (in USD)
            deposit_token_price_usd: Price of deposit token in USD (required for non-stablecoin deposits)
            threshold_usd: Minimum USD excess required to trigger transfer
            flush_tail_below_threshold: If True, also send leftover if post-transfer
                wallet remainder is below threshold_usd.

        Returns:
            ExcessDepositTransferExecutionResult with decision + submission status.
        """
        wallet_balance_with_decimals = self.get_balance("deposit")
        plan = plan_excess_deposit_transfer(
            wallet_balance_with_decimals=wallet_balance_with_decimals,
            deposit_token_decimals=self.deposit_token_decimals,
            deposit_token_name=self.deposit_token_name,
            max_deposit_amnt=max_deposit_amnt,
            deposit_token_price_usd=deposit_token_price_usd,
            threshold_usd=threshold_usd,
            flush_tail_below_threshold=flush_tail_below_threshold,
        )

        if plan.action != "send":
            logger.debug(
                f"[Capital Policy] No excess to send "
                f"(wallet: {plan.wallet_usd:.2f}, policy: {plan.effective_max_usd:.2f}, "
                f"threshold: {plan.threshold_usd:.2f}, reason: {plan.reason})"
            )
            return ExcessDepositTransferExecutionResult(
                action=plan.action,
                reason=plan.reason,
                submitted=False,
                amount_with_decimals=plan.amount_with_decimals,
                sent_usd=plan.sent_usd,
                wallet_usd=plan.wallet_usd,
                effective_max_usd=plan.effective_max_usd,
                threshold_usd=plan.threshold_usd,
                token_price_usd=plan.token_price_usd,
            )

        if self.is_wrapped_native_deposit_token():
            unwrap_func = self.deposit_token_contract.functions.withdraw(plan.amount_with_decimals)
            _ = self._build_sign_send(unwrap_func)
            _ = self._send_native_to_exchange(plan.amount_with_decimals)
            logger.info(
                f"[Capital Policy] Sent {plan.sent_usd:.2f} native {self.deposit_token_name} excess to Binance "
                f"(wallet: {plan.wallet_usd:.2f}, policy: {plan.effective_max_usd:.2f}, "
                f"threshold: {threshold_usd:.2f}, flush_tail={flush_tail_below_threshold})"
            )
            return ExcessDepositTransferExecutionResult(
                action=plan.action,
                reason=plan.reason,
                submitted=True,
                amount_with_decimals=plan.amount_with_decimals,
                sent_usd=plan.sent_usd,
                wallet_usd=plan.wallet_usd,
                effective_max_usd=plan.effective_max_usd,
                threshold_usd=plan.threshold_usd,
                token_price_usd=plan.token_price_usd,
            )

        transfer_func = self.deposit_token_contract.functions.transfer(
            self.DEPOSIT_ADDRESS,
            plan.amount_with_decimals,
        )
        _ = self._build_sign_send(transfer_func)
        logger.info(
            f"[Capital Policy] Sent {plan.sent_usd:.2f} {self.deposit_token_name} excess to Binance "
            f"(wallet: {plan.wallet_usd:.2f}, policy: {plan.effective_max_usd:.2f}, "
            f"threshold: {threshold_usd:.2f}, flush_tail={flush_tail_below_threshold})"
        )
        return ExcessDepositTransferExecutionResult(
            action=plan.action,
            reason=plan.reason,
            submitted=True,
            amount_with_decimals=plan.amount_with_decimals,
            sent_usd=plan.sent_usd,
            wallet_usd=plan.wallet_usd,
            effective_max_usd=plan.effective_max_usd,
            threshold_usd=plan.threshold_usd,
            token_price_usd=plan.token_price_usd,
        )

    def send_excess_deposit_to_binance(
        self,
        max_deposit_amnt,
        deposit_token_price_usd=None,
        threshold_usd=50,
        flush_tail_below_threshold=False,
    ) -> bool:
        """
        Legacy compatibility wrapper returning bool sent/not sent.
        """
        result = self.execute_excess_deposit_transfer(
            max_deposit_amnt=max_deposit_amnt,
            deposit_token_price_usd=deposit_token_price_usd,
            threshold_usd=threshold_usd,
            flush_tail_below_threshold=flush_tail_below_threshold,
        )
        return result.submitted
