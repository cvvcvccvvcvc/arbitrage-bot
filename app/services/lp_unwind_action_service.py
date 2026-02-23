"""
Action service for executing LP unwind plan.
"""

from domain.models.lp_unwind import LpUnwindExecutionResult, LpUnwindPlan


class LpUnwindActionService:
    def __init__(self, *, rpc, exchange):
        self.rpc = rpc
        self.exchange = exchange

    def execute(self, plan: LpUnwindPlan) -> LpUnwindExecutionResult:
        if plan.action == "skip":
            return LpUnwindExecutionResult(
                action="skip",
                reason=plan.reason,
                submitted=False,
                paired_returned_with_decimals=0,
                sell_attempted=False,
            )

        if plan.action != "withdraw_and_sell":
            raise ValueError(f"Unknown LP unwind action: {plan.action}")

        try:
            receipt = self.rpc.withdraw_lp(plan.lp_balance_with_decimals)
            amounts_dict = self.rpc.fetch_output(receipt)
            paired_returned = int(amounts_dict.get(self.rpc.paired_token_adress, 0))
        except Exception as e:
            return LpUnwindExecutionResult(
                action="withdraw_and_sell",
                reason=f"withdraw_failed:{e}",
                submitted=False,
                paired_returned_with_decimals=0,
                sell_attempted=False,
            )

        sell_attempted = False
        try:
            sell_attempted = True
            self.exchange.market_sell(
                quantity=round(
                    paired_returned / 10**self.rpc.paired_token_decimals,
                    4,
                )
            )
        except Exception as e:
            return LpUnwindExecutionResult(
                action="withdraw_and_sell",
                reason=f"sell_failed:{e}",
                submitted=True,
                paired_returned_with_decimals=paired_returned,
                sell_attempted=sell_attempted,
            )

        return LpUnwindExecutionResult(
            action="withdraw_and_sell",
            reason="ok",
            submitted=True,
            paired_returned_with_decimals=paired_returned,
            sell_attempted=sell_attempted,
        )
