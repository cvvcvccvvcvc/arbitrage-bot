"""Typed contracts for sell execution planning."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class OrderPlan:
    """Sell execution plan produced by pure order planner."""

    order_type: Literal["single", "split", "wait_then_single"]
    quantities: tuple[float, ...]
    needs_rebalance_first: bool

