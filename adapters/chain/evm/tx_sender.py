"""
Effectful transaction transport for EVM RPC.

Contains nonce retry, inclusion wait, and build+sign+send flow.
"""

import time

from loguru import logger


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
    ):
        self.w3 = w3
        self.private_key = private_key
        self.sender_address = sender_address
        self.chain_id = chain_id
        self.sleep_fn = sleep_fn
        self.time_fn = time_fn

    def wait_for_inclusion(self, tx_hash, timeout=600, poll=2):
        start = self.time_fn()

        while self.time_fn() - start < timeout:
            try:
                logger.debug("Waiting for TX inclusion")
                receipt = self.w3.eth.get_transaction_receipt(tx_hash)
                if receipt and receipt.blockNumber is not None:
                    return receipt
            except Exception:
                pass

            self.sleep_fn(poll)

        raise TimeoutError(f"TX not included in block: {tx_hash.hex()}")

    def send_with_nonce_retry(self, tx, max_retries=3, retry_delay=2):
        """Send transaction with retry on nonce conflicts."""
        for attempt in range(max_retries):
            try:
                signed = self.w3.eth.account.sign_transaction(tx, self.private_key)
                tx_hash = self.w3.eth.send_raw_transaction(signed.raw_transaction)
                logger.info(f"TX sent: {tx_hash.hex()}")
                return tx_hash
            except Exception as e:
                error_str = str(e).lower()

                # TX was broadcast but RPC returned error — treat as success
                if "already known" in error_str or "already exists" in error_str:
                    logger.warning(
                        f"TX already known despite error, returning hash: {signed.hash.hex()}"
                    )
                    return signed.hash

                error_data = getattr(e, "args", [{}])
                is_nonce_error = (
                    "nonce too low" in error_str
                    or (
                        isinstance(error_data[0], dict)
                        and error_data[0].get("code") == -32000
                        and "nonce" in error_data[0].get("message", "").lower()
                    )
                )
                if is_nonce_error and attempt < max_retries - 1:
                    # Check if the TX was actually broadcast despite the error
                    try:
                        self.w3.eth.get_transaction(signed.hash)
                        logger.warning(
                            "TX found in mempool despite error, returning hash: "
                            f"{signed.hash.hex()}"
                        )
                        return signed.hash
                    except Exception:
                        pass  # TX truly wasn't sent, safe to retry

                    logger.warning(
                        "Nonce too low error, retrying in "
                        f"{retry_delay}s... (attempt {attempt + 1}/{max_retries})"
                    )
                    self.sleep_fn(retry_delay)
                    new_nonce = self.w3.eth.get_transaction_count(
                        self.sender_address,
                        "pending",
                    )
                    logger.info(f"Refreshed nonce: {tx['nonce']} -> {new_nonce}")
                    tx["nonce"] = new_nonce
                else:
                    raise

    def build_sign_send(self, func_tx, *, tx_overrides=None):
        tx_dict = {
            "from": self.sender_address,
            "nonce": self.w3.eth.get_transaction_count(self.sender_address, "pending"),
            "value": 0,
            "chainId": self.chain_id,
            "gasPrice": self.w3.eth.generate_gas_price() or self.w3.eth.gas_price,
        }
        if tx_overrides:
            tx_dict.update(tx_overrides)

        tx = func_tx.build_transaction(tx_dict)

        panic_0x11_attempts = 3
        panic_0x11_retry_delay_sec = 1.0

        for attempt in range(panic_0x11_attempts):
            try:
                gas_est = self.w3.eth.estimate_gas(tx)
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
                break

        tx["gas"] = int(gas_est * 1.5)

        tx_hash = self.send_with_nonce_retry(tx)
        receipt = self.wait_for_inclusion(tx_hash)

        if receipt.status != 1:
            raise RuntimeError(f"TX reverted: {tx_hash.hex()}")

        logger.info(f"TX included: {tx_hash.hex()} | block={receipt.blockNumber}")
        return receipt
