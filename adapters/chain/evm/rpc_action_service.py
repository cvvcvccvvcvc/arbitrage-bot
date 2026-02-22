"""
Action-side RPC service composition.

This facade combines focused action modules:
- trade execution,
- wallet transfer flows,
- token approvals.
"""

from adapters.chain.evm.rpc_approval_executor import RpcApprovalExecutor
from adapters.chain.evm.rpc_trade_executor import RpcTradeExecutor
from adapters.chain.evm.rpc_wallet_transfer_executor import RpcWalletTransferExecutor


class RpcActionService(
    RpcTradeExecutor,
    RpcWalletTransferExecutor,
    RpcApprovalExecutor,
):
    pass
