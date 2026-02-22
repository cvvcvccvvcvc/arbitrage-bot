"""
Token-approval RPC actions.
"""

from loguru import logger
from web3 import Web3

from app.ports.rpc_models import ApproveDepositTokenExecutionResult


class RpcApprovalExecutor:
    def execute_approve_deposit_token(self, amount=None) -> ApproveDepositTokenExecutionResult:
        amount_with_decimals = 2**256 - 1 if amount is None else int(amount)

        func = self.deposit_token_contract.functions.approve(
            Web3.to_checksum_address(self.vault_address),
            amount_with_decimals,
        )

        receipt = self._build_sign_send(func)
        amount_token = amount_with_decimals / 10**self.deposit_token_decimals
        logger.info(
            f"Approved {self.deposit_token_name}: {amount_token:.4f} to vault"
        )
        return ApproveDepositTokenExecutionResult(
            action="approve",
            reason="ok",
            submitted=True,
            amount_with_decimals=amount_with_decimals,
            amount_token=float(amount_token),
            raw=receipt,
        )

    def approve_deposit_token(self, amount=None):  # compatibility method
        return self.execute_approve_deposit_token(amount=amount)
