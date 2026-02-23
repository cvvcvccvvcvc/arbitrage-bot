"""
Action service for wallet-minimum guard state transitions.
"""

from domain.models.pre_trade import WalletMinimumDecision, WalletMinimumExecutionResult


class WalletMinimumActionService:
    def execute(self, decision: WalletMinimumDecision) -> WalletMinimumExecutionResult:
        if decision.action == "continue":
            return WalletMinimumExecutionResult(
                action="continue",
                reason=decision.reason,
                should_stop=False,
                new_balance_state=None,
                set_no_wait=None,
                set_long_wait=None,
            )

        if decision.action == "force_reset_retry":
            return WalletMinimumExecutionResult(
                action="force_reset_retry",
                reason=decision.reason,
                should_stop=True,
                new_balance_state="changed",
                set_no_wait=True,
                set_long_wait=False,
            )

        if decision.action == "long_wait_skip":
            return WalletMinimumExecutionResult(
                action="long_wait_skip",
                reason=decision.reason,
                should_stop=True,
                new_balance_state=None,
                set_no_wait=None,
                set_long_wait=True,
            )

        raise ValueError(f"Unknown wallet minimum action: {decision.action}")
