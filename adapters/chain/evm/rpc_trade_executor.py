"""
Trade-side RPC actions and TX transport helpers.
"""

import time

from loguru import logger
from web3 import Web3
from web3.logs import DISCARD

from adapters.chain.evm.tx_sender import EvmTxSender
from adapters.chain.evm.planner import (
    compute_trade_outcome_metrics,
    normalize_trade_deposit_amount,
    resolve_withdraw_amounts,
)
from app.models.trade_runtime import TradeInfo


class RpcTradeExecutor:
    def _vault_event_for_wallet(self, event_name, receipt):
        try:
            decoded = getattr(self.vault_contract.events, event_name)().process_receipt(
                receipt,
                errors=DISCARD,
            )
        except Exception as error:
            logger.warning(f"Unable to decode confirmed vault {event_name} event: {error}")
            return None

        wallet = self.MY_ADDRESS.lower()
        vault = self.vault_address.lower()
        matching = [
            event
            for event in decoded
            if str(event.get("address", "")).lower() == vault
            and str(event["args"].get("sender", "")).lower() == wallet
            and str(event["args"].get("to", "")).lower() == wallet
            and not event.get("removed", False)
        ]
        if len(matching) > 1:
            raise RuntimeError(
                f"Confirmed vault receipt contains multiple matching {event_name} events"
            )
        return matching[0] if matching else None

    def _deposit_shares_from_receipt(self, receipt, expected_amount):
        event = self._vault_event_for_wallet("Deposit", receipt)
        if event is None:
            return None
        amount0 = int(event["args"]["amount0"])
        amount1 = int(event["args"]["amount1"])
        expected_amounts = (expected_amount, 0) if self.t0_deposit else (0, expected_amount)
        if (amount0, amount1) != expected_amounts:
            raise RuntimeError(
                "Confirmed vault Deposit event amounts do not match the submitted deposit"
            )
        shares = int(event["args"]["shares"])
        if shares <= 0:
            raise RuntimeError("Confirmed vault Deposit event returned non-positive shares")
        return shares

    def _withdraw_amounts_from_receipt(self, receipt, expected_shares):
        event = self._vault_event_for_wallet("Withdraw", receipt)
        if event is None:
            return None

        withdrawn_shares = int(event["args"]["shares"])
        if withdrawn_shares != expected_shares:
            raise RuntimeError(
                "Confirmed vault Withdraw event shares do not match the submitted withdrawal"
            )
        amount0 = int(event["args"]["amount0"])
        amount1 = int(event["args"]["amount1"])
        if self.t0_deposit:
            return amount0, amount1
        return amount1, amount0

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

        lp_balance_with_decimals = self._deposit_shares_from_receipt(
            deposit_receipt,
            deposit_token_amount_with_decimals,
        )
        receipt_event_path = lp_balance_with_decimals is not None
        if not receipt_event_path:
            logger.warning(
                "Confirmed deposit receipt has no matching Deposit event; "
                "falling back to LP balance checks"
            )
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

        balance_deposit_before = None
        balance_paired_before = None
        if not receipt_event_path:
            balance_deposit_before = self.get_balance("deposit")  # decimals included
            balance_paired_before = self.get_balance("paired")
        withdraw_receipt = self._withdraw(lp_balance_with_decimals)
        withdraw_amounts = self._withdraw_amounts_from_receipt(
            withdraw_receipt,
            lp_balance_with_decimals,
        )
        if withdraw_amounts is None:
            tokens_get = self.fetch_output(withdraw_receipt)
            event_deposit_returned = tokens_get.get(self.deposit_token_adress, 0)
            event_paired_returned = tokens_get.get(self.paired_token_adress, 0)
        else:
            event_deposit_returned, event_paired_returned = withdraw_amounts
        resolution = resolve_withdraw_amounts(
            event_deposit_returned_with_decimals=event_deposit_returned,
            event_paired_returned_with_decimals=event_paired_returned,
            balance_deposit_before_with_decimals=balance_deposit_before or 0,
            balance_paired_before_with_decimals=balance_paired_before or 0,
            balance_deposit_after_with_decimals=balance_deposit_before or 0,
            balance_paired_after_with_decimals=balance_paired_before or 0,
        )
        if resolution.source == "none" and receipt_event_path:
            raise RuntimeError(
                "Unable to resolve withdraw outputs from the confirmed receipt events. "
                "Aborting trade for inventory recovery."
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
            action_guard=getattr(self, "action_guard", None),
        )

    def _get_tx_sender(self):
        # __new__-based tests can bypass __init__. Build sender lazily for compatibility.
        if not hasattr(self, "tx_sender") or self.tx_sender is None:
            self.tx_sender = self._create_tx_sender()
        return self.tx_sender

    def wait_for_inclusion(self, tx_hash, timeout=600, poll=0.5):
        return self._get_tx_sender().wait_for_inclusion(
            tx_hash,
            timeout=timeout,
            poll=poll,
        )

    def _send_with_nonce_retry(self, tx):
        return self._get_tx_sender().send_with_nonce_retry(tx)

    def _build_sign_send(self, func_tx, *, tx_overrides=None):
        return self._get_tx_sender().build_sign_send(
            func_tx,
            tx_overrides=tx_overrides,
        )
