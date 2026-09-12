"""
Effectful transaction transport for EVM RPC.

Contains submission confirmation, inclusion wait, and build+sign+send flow.
"""

import time

from loguru import logger

from adapters.persistence.action_guard import FileActionGuard
from app.ports.action_guard import ActionBlockedError


class EvmTxSender:
    def __init__(
        self,
        *,
        w3,
        private_key,
        sender_address,
        chain_id,
        sleep_fn=time.sleep,
        time_fn=time.time,
        action_guard=None,
    ):
        self.w3 = w3
        self.private_key = private_key
        self.sender_address = sender_address
        self.chain_id = chain_id
        self.sleep_fn = sleep_fn
        self.time_fn = time_fn
        self.action_guard = action_guard or FileActionGuard.from_env()
        self._pending_hash = None
        self._pending_nonce = None
        self._confirmed_next_nonce = None

    def next_nonce(self) -> int:
        """Return a nonce that never regresses behind this sender's receipts.

        RPC endpoints can briefly disagree immediately after inclusion. The
        sender's own confirmed receipt is stronger evidence than a later stale
        ``eth_getTransactionCount(..., "pending")`` response.
        """
        rpc_nonce = int(
            self.w3.eth.get_transaction_count(self.sender_address, "pending")
        )
        if rpc_nonce < 0:
            raise ValueError(f"RPC returned a negative transaction nonce: {rpc_nonce}")
        if self._confirmed_next_nonce is None or rpc_nonce >= self._confirmed_next_nonce:
            return rpc_nonce

        logger.warning(
            "[RPC] stale transaction count ignored "
            f"rpc_nonce={rpc_nonce} confirmed_next_nonce={self._confirmed_next_nonce}"
        )
        return self._confirmed_next_nonce

    def _mark_nonce_consumed(self, nonce: int) -> None:
        next_nonce = int(nonce) + 1
        if self._confirmed_next_nonce is None:
            self._confirmed_next_nonce = next_nonce
        else:
            self._confirmed_next_nonce = max(self._confirmed_next_nonce, next_nonce)

    def wait_for_inclusion(self, tx_hash, timeout=600, poll=0.5):
        start = self.time_fn()
        confirmed_receipt = None

        try:
            try:
                while self.time_fn() - start < timeout:
                    try:
                        logger.debug("Waiting for TX inclusion")
                        receipt = self.w3.eth.get_transaction_receipt(tx_hash)
                    except Exception:
                        receipt = None
                    if receipt and receipt.blockNumber is not None:
                        confirmed_receipt = receipt
                        if self._pending_hash is not None:
                            if receipt.transactionHash != self._pending_hash or receipt.status not in (0, 1):
                                raise ActionBlockedError("Receipt does not confirm the pending transaction identity/status")
                            if self._pending_nonce is None:
                                raise ActionBlockedError(
                                    "Pending transaction nonce is unavailable after inclusion"
                                )
                            self._mark_nonce_consumed(self._pending_nonce)
                            self.action_guard.complete(
                                "0x" + self._pending_hash.hex(),
                                status="included_success" if receipt.status == 1 else "included_revert",
                                details={"receipt": receipt},
                            )
                        return receipt
                    elapsed = self.time_fn() - start
                    poll_interval = poll if elapsed < 4 else max(poll, 2)
                    self.sleep_fn(poll_interval)
                raise TimeoutError(f"TX not included in block: {tx_hash.hex()}")
            except BaseException as error:
                if self._pending_hash is not None and confirmed_receipt is None:
                    self.action_guard.observe(
                        "0x" + self._pending_hash.hex(),
                        "inclusion_unknown",
                        {"error_type": type(error).__name__, "message": str(error)},
                    )
                raise
        finally:
            self.action_guard.release()
            self._pending_hash = None
            self._pending_nonce = None

    def send_with_nonce_retry(self, tx):
        """Keep the existing entry point, but never resend at a new nonce.

        A nonce conflict can follow a successful broadcast. Even a not-found
        lookup does not establish that the original transaction had no effect.
        """
        signed = self.w3.eth.account.sign_transaction(tx, self.private_key)
        self.action_guard.begin("evm_transaction", "0x" + signed.hash.hex(), {
            "chain_id": self.chain_id, "sender": self.sender_address,
            "nonce": tx["nonce"], "to": tx.get("to"), "value": str(tx.get("value", 0)),
            "gas": str(tx.get("gas", 0)),
            "gas_price": str(tx.get("gasPrice", 0)),
            "data": tx.get("data", "0x"),
        })
        self._pending_hash = signed.hash
        self._pending_nonce = int(tx["nonce"])
        try:
            tx_hash = self._broadcast_signed(signed)
            self.action_guard.observe(
                "0x" + signed.hash.hex(),
                "submitted",
                {"transaction_hash": "0x" + tx_hash.hex()},
            )
            return tx_hash
        except BaseException as error:
            try:
                self.action_guard.observe(
                    "0x" + signed.hash.hex(),
                    "submission_unknown",
                    {"error_type": type(error).__name__, "message": str(error)},
                )
            finally:
                self.action_guard.release()
                self._pending_hash = None
                self._pending_nonce = None
            raise

    def _broadcast_signed(self, signed):
        try:
            tx_hash = self.w3.eth.send_raw_transaction(signed.raw_transaction)
        except Exception as error:
            error_str = str(error).lower()
            if "already known" in error_str or "already exists" in error_str:
                logger.warning(f"TX already known; confirming original hash: {signed.hash.hex()}")
                return signed.hash

            error_data = error.args[0] if error.args else None
            is_nonce_error = "nonce too low" in error_str or (
                isinstance(error_data, dict)
                and error_data.get("code") == -32000
                and "nonce" in str(error_data.get("message", "")).lower()
            )
            if not is_nonce_error:
                raise

            unresolved = (
                f"TX submission unresolved: {signed.hash.hex()}. "
                "Refusing to resend with a new nonce; reconcile the original transaction."
            )
            try:
                found = self.w3.eth.get_transaction(signed.hash)
            except Exception as lookup_error:
                raise RuntimeError(unresolved) from lookup_error
            if not found or found.get("hash") != signed.hash:
                raise RuntimeError(unresolved) from error
            logger.warning(f"TX found after nonce error; confirming original hash: {signed.hash.hex()}")
            return signed.hash

        if tx_hash != signed.hash:
            raise ActionBlockedError("RPC returned a different transaction hash; original submission is unresolved")
        logger.info(f"TX sent: {tx_hash.hex()}")
        return tx_hash

    def build_sign_send(self, func_tx, *, tx_overrides=None):
        tx_dict = {
            "from": self.sender_address,
            "nonce": self.next_nonce(),
            "value": 0,
            "chainId": self.chain_id,
            "gasPrice": self.w3.eth.generate_gas_price() or self.w3.eth.gas_price,
        }
        if tx_overrides:
            if "nonce" in tx_overrides:
                raise ValueError("Transaction nonce is owned by EvmTxSender")
            tx_dict.update(tx_overrides)

        panic_0x11_attempts = 3
        panic_0x11_retry_delay_sec = 1.0

        for attempt in range(panic_0x11_attempts):
            try:
                # Web3's build_transaction performs eth_estimateGas when gas is
                # absent. Reuse that result instead of issuing a second estimate.
                tx = func_tx.build_transaction(tx_dict)
                gas_est = int(tx["gas"])
                if gas_est <= 0:
                    raise ValueError(f"Invalid gas estimate: {gas_est}")
                break
            except Exception as e:
                error_str = str(e).lower()
                # If the contract itself reverts, don't send the TX — it will fail on-chain.
                if "execution reverted" in error_str or "revert" in error_str:
                    raise
                # Retry only the exact panic observed in production logs.
                if "panic error 0x11" in error_str:
                    if attempt < panic_0x11_attempts - 1:
                        logger.warning(
                            "Gas estimation failed with panic error 0x11, retrying in "
                            f"{panic_0x11_retry_delay_sec}s... "
                            f"(attempt {attempt + 1}/{panic_0x11_attempts})"
                        )
                        self.sleep_fn(panic_0x11_retry_delay_sec)
                        continue
                    raise
                # Non-revert failures (RPC timeout, etc.) — use fallback gas.
                logger.warning(f"Gas estimation failed (non-revert), using fallback: {e}")
                gas_est = 600_000
                # Supplying gas prevents build_transaction from estimating again.
                tx = func_tx.build_transaction(
                    {**tx_dict, "gas": int(gas_est * 1.5)}
                )
                break

        tx["gas"] = int(gas_est * 1.5)

        tx_hash = self.send_with_nonce_retry(tx)
        receipt = self.wait_for_inclusion(tx_hash)

        if receipt.status != 1:
            raise RuntimeError(f"TX reverted: {tx_hash.hex()}")

        logger.info(f"TX included: {tx_hash.hex()} | block={receipt.blockNumber}")
        return receipt
