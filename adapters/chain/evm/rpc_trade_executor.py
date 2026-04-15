"""
Trade-side RPC actions and TX transport helpers.
"""

import time

from loguru import logger
from web3 import Web3

from adapters.chain.evm.tx_sender import EvmTxSender
from adapters.chain.evm.planner import (
    compute_trade_outcome_metrics,
    normalize_trade_deposit_amount,
    resolve_withdraw_amounts,
)
from app.models.trade_runtime import TradeInfo


class RpcTradeExecutor:
    def _deposit(self, amount_with_decimals):
        if self.t0_deposit:
            func = self.vault_contract.functions.deposit(
                amount_with_decimals,
                0,
                Web3.to_checksum_address(self.MY_ADDRESS),
            )
        else:
            func = self.vault_contract.functions.deposit(
                0,
                amount_with_decimals,
                Web3.to_checksum_address(self.MY_ADDRESS),
            )
        receipt = self._build_sign_send(func)
        logger.info(
            f"deposit {amount_with_decimals / 10 ** self.deposit_token_decimals} "
            f"{self.deposit_token_name} to vault"
        )
        return receipt

    def _withdraw(self, lp_amount_with_decimals):
        func = self.vault_contract.functions.withdraw(
            lp_amount_with_decimals,
            Web3.to_checksum_address(self.MY_ADDRESS),
        )
        receipt = self._build_sign_send(func)
        logger.info(
            f"withdraw {lp_amount_with_decimals / 10 ** self.lp_token_decimals:.2f} LP tokens from vault"
        )
        return receipt

    def withdraw_lp(self, lp_amount_with_decimals):
        """Public action wrapper used by orchestrators."""
        return self._withdraw(lp_amount_with_decimals)

    def trade(self, deposit_token_amount, with_decimal=False):
        # deposit_token_amount - NO DECIMAL
        deposit_token_amount_with_decimals = normalize_trade_deposit_amount(
            deposit_token_amount,
            with_decimal=with_decimal,
            deposit_token_decimals=self.deposit_token_decimals,
        )
        deposit_receipt = self._deposit(deposit_token_amount_with_decimals)
        time.sleep(4)

        lp_balance_with_decimals = self.lp_contract.functions.balanceOf(self.MY_ADDRESS).call()
        if lp_balance_with_decimals <= 0:
            logger.warning("LP balance is zero after deposit. Let's wait a bit more.")
            for i in range(5):
                lp_balance_with_decimals = self.lp_contract.functions.balanceOf(self.MY_ADDRESS).call()
                logger.warning(f"{i} iteration. LP balance {lp_balance_with_decimals:.4f}")
                if lp_balance_with_decimals > 0:
                    break
                time.sleep(2)
        if lp_balance_with_decimals <= 0:
            raise RuntimeError(
                "LP balance is zero after deposit confirmation retries. "
                "Aborting trade to avoid zero-withdraw flow."
            )

        balance_deposit_before = self.get_balance("deposit")  # decimals included
        balance_paired_before = self.get_balance("paired")
        withdraw_receipt = self._withdraw(lp_balance_with_decimals)
        tokens_get = self.fetch_output(withdraw_receipt)
        event_deposit_returned = tokens_get.get(self.deposit_token_adress, 0)
        event_paired_returned = tokens_get.get(self.paired_token_adress, 0)
        resolution = resolve_withdraw_amounts(
            event_deposit_returned_with_decimals=event_deposit_returned,
            event_paired_returned_with_decimals=event_paired_returned,
            balance_deposit_before_with_decimals=balance_deposit_before,
            balance_paired_before_with_decimals=balance_paired_before,
            balance_deposit_after_with_decimals=balance_deposit_before,
            balance_paired_after_with_decimals=balance_paired_before,
        )
        if resolution.source == "none":
            logger.warning("Withdraw returned zero by events. Waiting for real balance update...")
            for i in range(5):
                balance_deposit_after = self.get_balance("deposit")
                balance_paired_after = self.get_balance("paired")
                resolution = resolve_withdraw_amounts(
                    event_deposit_returned_with_decimals=event_deposit_returned,
                    event_paired_returned_with_decimals=event_paired_returned,
                    balance_deposit_before_with_decimals=balance_deposit_before,
                    balance_paired_before_with_decimals=balance_paired_before,
                    balance_deposit_after_with_decimals=balance_deposit_after,
                    balance_paired_after_with_decimals=balance_paired_after,
                )

                logger.warning(
                    f"{i} iteration. "
                    f"Δdeposit={balance_deposit_after - balance_deposit_before:.4f} "
                    f"Δpaired={balance_paired_after - balance_paired_before:.4f}"
                )
                if resolution.source == "balances":
                    break
                time.sleep(2)
        if resolution.source == "none":
            raise RuntimeError(
                "Unable to resolve withdraw outputs from events or balance deltas "
                "after retries. Aborting trade."
            )

        deposit_amnt_returned_with_decimals = resolution.deposit_returned_with_decimals
        paired_amnt_returned_with_decimals = resolution.paired_returned_with_decimals

        price = self.get_price()
        metrics = compute_trade_outcome_metrics(
            deposit_in_with_decimals=deposit_token_amount_with_decimals,
            deposit_returned_with_decimals=deposit_amnt_returned_with_decimals,
            paired_returned_with_decimals=paired_amnt_returned_with_decimals,
            deposit_token_decimals=self.deposit_token_decimals,
            paired_token_decimals=self.paired_token_decimals,
            pool_price=price,
        )
        logger.debug(
            f"realized_price {metrics.realized_price:.4f} (true:{price:.4f}) "
            f"в {self.paired_token_name} вернулось {metrics.paired_returned_pct:.2f} %"
        )

        return TradeInfo(
            deposit_returned=deposit_amnt_returned_with_decimals,
            paired_returned=paired_amnt_returned_with_decimals,
            realized_price=metrics.realized_price,
            deposit_receipt=dict(deposit_receipt),
            withdraw_receipt=dict(withdraw_receipt),
        )

    def _create_tx_sender(self):
        return EvmTxSender(
            w3=self.w3,
            private_key=self.PRIVATE_KEY,
            sender_address=self.MY_ADDRESS,
            chain_id=getattr(self, "CHAIN_ID", 0),
        )

    def _get_tx_sender(self):
        # __new__-based tests can bypass __init__. Build sender lazily for compatibility.
        if not hasattr(self, "tx_sender") or self.tx_sender is None:
            self.tx_sender = self._create_tx_sender()
        return self.tx_sender

    def wait_for_inclusion(self, tx_hash, timeout=600, poll=2):
        return self._get_tx_sender().wait_for_inclusion(
            tx_hash,
            timeout=timeout,
            poll=poll,
        )

    def _send_with_nonce_retry(self, tx, max_retries=3, retry_delay=2):
        return self._get_tx_sender().send_with_nonce_retry(
            tx,
            max_retries=max_retries,
            retry_delay=retry_delay,
        )

    def _build_sign_send(self, func_tx, *, tx_overrides=None):
        return self._get_tx_sender().build_sign_send(
            func_tx,
            tx_overrides=tx_overrides,
        )
