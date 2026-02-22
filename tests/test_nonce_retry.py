"""Tests for _send_with_nonce_retry fix against duplicate TX broadcasts."""

import unittest
from unittest.mock import MagicMock, patch, PropertyMock
from web3 import Web3


class MockSigned:
    def __init__(self, raw=b"raw", hash_val=b"\x01" * 32):
        self.raw_transaction = raw
        self.hash = hash_val


class TestSendWithNonceRetry(unittest.TestCase):
    def setUp(self):
        """Set up a minimal rpcClient with mocked web3."""
        # Avoid __init__ — just create the object and set what we need
        from adapters.chain.evm.rpcClient import rpcClient
        self.client = object.__new__(rpcClient)
        self.client.w3 = MagicMock()
        self.client.PRIVATE_KEY = "0x" + "ab" * 32
        self.client.MY_ADDRESS = "0x" + "00" * 20

    def test_normal_send_succeeds(self):
        """send_raw_transaction succeeds on first try — no retry needed."""
        expected_hash = b"\xaa" * 32
        self.client.w3.eth.account.sign_transaction.return_value = MockSigned()
        self.client.w3.eth.send_raw_transaction.return_value = expected_hash

        tx = {"nonce": 5, "gas": 100000}
        result = self.client._send_with_nonce_retry(tx)

        self.assertEqual(result, expected_hash)
        self.client.w3.eth.send_raw_transaction.assert_called_once()

    def test_already_known_returns_hash(self):
        """TX broadcast but RPC says 'already known' — return hash, don't retry."""
        signed = MockSigned(hash_val=b"\xbb" * 32)
        self.client.w3.eth.account.sign_transaction.return_value = signed
        self.client.w3.eth.send_raw_transaction.side_effect = Exception("transaction already known")

        tx = {"nonce": 5, "gas": 100000}
        result = self.client._send_with_nonce_retry(tx)

        self.assertEqual(result, signed.hash)
        # Must NOT retry — only 1 call to send_raw_transaction
        self.assertEqual(self.client.w3.eth.send_raw_transaction.call_count, 1)

    def test_already_exists_returns_hash(self):
        """TX broadcast but RPC says 'already exists' — return hash, don't retry."""
        signed = MockSigned(hash_val=b"\xcc" * 32)
        self.client.w3.eth.account.sign_transaction.return_value = signed
        self.client.w3.eth.send_raw_transaction.side_effect = Exception("tx already exists in mempool")

        tx = {"nonce": 5, "gas": 100000}
        result = self.client._send_with_nonce_retry(tx)

        self.assertEqual(result, signed.hash)
        self.assertEqual(self.client.w3.eth.send_raw_transaction.call_count, 1)

    def test_nonce_error_tx_in_mempool_returns_hash(self):
        """Nonce error but TX is found in mempool — return hash, don't retry."""
        signed = MockSigned(hash_val=b"\xdd" * 32)
        self.client.w3.eth.account.sign_transaction.return_value = signed
        self.client.w3.eth.send_raw_transaction.side_effect = Exception("nonce too low")
        # TX exists in mempool
        self.client.w3.eth.get_transaction.return_value = {"hash": signed.hash}

        tx = {"nonce": 5, "gas": 100000}
        result = self.client._send_with_nonce_retry(tx)

        self.assertEqual(result, signed.hash)
        # Only 1 send attempt, no retry
        self.assertEqual(self.client.w3.eth.send_raw_transaction.call_count, 1)
        self.client.w3.eth.get_transaction.assert_called_once_with(signed.hash)

    def test_nonce_error_tx_not_in_mempool_retries(self):
        """Nonce error and TX is NOT in mempool — retry with new nonce."""
        signed = MockSigned(hash_val=b"\xee" * 32)
        expected_hash = b"\xff" * 32
        self.client.w3.eth.account.sign_transaction.return_value = signed

        # First call: nonce error. Second call: success.
        self.client.w3.eth.send_raw_transaction.side_effect = [
            Exception("nonce too low"),
            expected_hash,
        ]
        # TX not in mempool
        self.client.w3.eth.get_transaction.side_effect = Exception("tx not found")
        self.client.w3.eth.get_transaction_count.return_value = 6

        tx = {"nonce": 5, "gas": 100000}
        result = self.client._send_with_nonce_retry(tx)

        self.assertEqual(result, expected_hash)
        # 2 send attempts
        self.assertEqual(self.client.w3.eth.send_raw_transaction.call_count, 2)
        # Nonce was updated
        self.assertEqual(tx["nonce"], 6)

    def test_non_nonce_error_raises(self):
        """Non-nonce errors are raised immediately, no retry."""
        signed = MockSigned()
        self.client.w3.eth.account.sign_transaction.return_value = signed
        self.client.w3.eth.send_raw_transaction.side_effect = Exception("insufficient funds")

        tx = {"nonce": 5, "gas": 100000}
        with self.assertRaises(Exception) as ctx:
            self.client._send_with_nonce_retry(tx)
        self.assertIn("insufficient funds", str(ctx.exception))
        self.assertEqual(self.client.w3.eth.send_raw_transaction.call_count, 1)

    def test_sonic_rpc_code_32000_with_nonce_in_message(self):
        """Sonic-style error: code -32000 with 'nonce' in message, TX in mempool."""
        signed = MockSigned(hash_val=b"\xab" * 32)
        self.client.w3.eth.account.sign_transaction.return_value = signed

        error = Exception({"code": -32000, "message": "invalid nonce"})
        self.client.w3.eth.send_raw_transaction.side_effect = error
        # TX IS in mempool
        self.client.w3.eth.get_transaction.return_value = {"hash": signed.hash}

        tx = {"nonce": 5, "gas": 100000}
        result = self.client._send_with_nonce_retry(tx)

        self.assertEqual(result, signed.hash)
        # No retry — caught by mempool check
        self.assertEqual(self.client.w3.eth.send_raw_transaction.call_count, 1)

    def test_duplicate_scenario_prevented(self):
        """
        Reproduces the exact Sonic bug: send_raw_transaction broadcasts TX
        but raises error. Without the fix, a second TX with nonce+1 would be sent.
        With the fix, the mempool check catches it.
        """
        signed = MockSigned(hash_val=b"\x99" * 32)
        self.client.w3.eth.account.sign_transaction.return_value = signed

        # Simulate: TX was broadcast but RPC returned nonce error
        self.client.w3.eth.send_raw_transaction.side_effect = Exception("nonce too low")
        # Mempool check finds the TX (it WAS broadcast)
        self.client.w3.eth.get_transaction.return_value = {"hash": signed.hash, "nonce": 23794}
        # This would be the NEW nonce if retry happened (the bug)
        self.client.w3.eth.get_transaction_count.return_value = 23795

        tx = {"nonce": 23794, "gas": 300000}
        result = self.client._send_with_nonce_retry(tx)

        # Should return original TX hash, not retry
        self.assertEqual(result, signed.hash)
        self.assertEqual(self.client.w3.eth.send_raw_transaction.call_count, 1)
        # get_transaction_count should NOT be called (no retry happened)
        self.client.w3.eth.get_transaction_count.assert_not_called()


if __name__ == "__main__":
    unittest.main()
