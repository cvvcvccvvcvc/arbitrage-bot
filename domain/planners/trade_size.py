"""Fast local sizing for the researched token1-deposit ICHI vault flow."""

from bisect import bisect_left
from dataclasses import replace
from decimal import Decimal, ROUND_DOWN
import math

from domain.models.exchange import MarketExitContext, MarketSellContext
from domain.models.trade_size import TradeSizePlan
from domain.planners.market_sell_quote import (
    effective_sell_commission_rate,
    normalize_market_sell_quantity,
    quote_market_exit,
)


def _to_base_units(amount: float, decimals: int) -> int:
    scaled = Decimal(str(amount)) * (Decimal(10) ** decimals)
    return int(scaled.to_integral_value(rounding=ROUND_DOWN))


def _quantity_at_gross_quote(
    *,
    target_gross: Decimal,
    cumulative_quantities: list[Decimal],
    cumulative_gross: list[Decimal],
    context: MarketSellContext,
) -> float | None:
    if target_gross <= 0 or not cumulative_gross:
        return None
    level_index = bisect_left(cumulative_gross, target_gross)
    if level_index >= len(cumulative_gross):
        return None
    prior_quantity = (
        cumulative_quantities[level_index - 1]
        if level_index > 0
        else Decimal("0")
    )
    prior_gross = (
        cumulative_gross[level_index - 1]
        if level_index > 0
        else Decimal("0")
    )
    remaining_quote = target_gross - prior_gross
    return float(
        prior_quantity + remaining_quote / context.bids[level_index].price
    )


def select_optimal_trade_size(
    *,
    wallet_amount_with_decimals: int,
    deposit_token_decimals: int,
    vault_deposit_amount: float,
    vault_paired_amount: float,
    valuation_price: float,
    deposit_price_usd: float,
    gas_usd: float,
    latency_risk_bps: float,
    context: MarketSellContext,
    discount_balance_safety_factor: Decimal,
) -> TradeSizePlan:
    """Choose the highest modeled PnL at book/reserve boundaries, with no I/O."""
    values = (
        vault_deposit_amount,
        vault_paired_amount,
        valuation_price,
        deposit_price_usd,
        gas_usd,
        latency_risk_bps,
    )
    if any(not math.isfinite(float(value)) for value in values):
        raise ValueError("Trade-size inputs must be finite")
    if vault_deposit_amount < 0 or vault_paired_amount <= 0 or valuation_price <= 0:
        raise ValueError("Vault amounts and valuation price must be positive")
    if deposit_price_usd <= 0 or gas_usd < 0 or latency_risk_bps < 0:
        raise ValueError("Trade-size cost inputs are invalid")

    wallet_units = max(int(wallet_amount_with_decimals) - 1, 0)
    wallet_amount = wallet_units / 10**deposit_token_decimals
    if wallet_amount <= 0:
        return TradeSizePlan("skip", "non_positive_amount", 0, 0.0, 0.0, 0.0, "wallet")

    vault_value = vault_deposit_amount + valuation_price * vault_paired_amount
    if vault_value <= 0:
        raise ValueError("Vault value must be positive")

    q_wallet = vault_paired_amount * wallet_amount / (vault_value + wallet_amount)
    buffer = 1.0 + float(context.inventory_buffer_rate)
    if buffer <= 0:
        raise ValueError("Inventory buffer must be positive")
    q_reserve = float(context.paired_available) / buffer
    cumulative_quantities: list[Decimal] = []
    cumulative_gross: list[Decimal] = []
    cumulative_quantity = Decimal("0")
    cumulative_quote = Decimal("0")
    previous_price: Decimal | None = None
    for level in context.bids:
        if (
            not level.price.is_finite()
            or not level.quantity.is_finite()
            or level.price <= 0
            or level.quantity <= 0
        ):
            raise ValueError("Order book bid price and quantity must be positive")
        if previous_price is not None and level.price > previous_price:
            raise ValueError("Order book bids must be sorted by descending price")
        previous_price = level.price
        cumulative_quantity += level.quantity
        cumulative_quote += level.price * level.quantity
        cumulative_quantities.append(cumulative_quantity)
        cumulative_gross.append(cumulative_quote)

    q_depth = float(cumulative_quantity)
    q_market = float(context.symbol_meta.market_max_qty)
    q_lot = float(context.symbol_meta.max_qty)
    q_cap, cap_label = min(
        (
            (q_reserve, "reserve"),
            (q_wallet, "wallet"),
            (q_depth, "depth"),
            (q_market, "exchange_limit"),
            (q_lot, "exchange_limit"),
        ),
        key=lambda item: item[0],
    )
    if q_cap <= 0:
        if q_reserve <= 0:
            reason = "insufficient_ready_reserve"
            limiting_factor = "reserve"
        else:
            reason = "no_executable_size"
            limiting_factor = "depth"
        return TradeSizePlan(
            "skip", reason, 0, 0.0, 0.0, 0.0, limiting_factor
        )

    boundaries: list[tuple[float, str]] = []
    for cumulative in cumulative_quantities:
        cumulative_float = float(cumulative)
        if cumulative_float >= q_cap:
            boundaries.append((q_cap, cap_label))
        else:
            boundaries.append((cumulative_float, "depth"))
        if cumulative_float >= q_cap:
            break
    if not boundaries or boundaries[-1][0] < q_cap:
        boundaries.append((q_cap, cap_label))

    reference_price = context.notional_reference_price
    if reference_price is not None and reference_price > 0:
        if context.symbol_meta.min_notional > 0:
            boundaries.append(
                (
                    float(context.symbol_meta.min_notional / reference_price),
                    "exchange_limit",
                )
            )
        if context.symbol_meta.max_notional.is_finite():
            boundaries.append(
                (
                    float(context.symbol_meta.max_notional / reference_price),
                    "exchange_limit",
                )
            )

    undiscounted_rate = effective_sell_commission_rate(
        context.commission_schedule,
        apply_standard_discount=False,
    )
    discounted_rate: Decimal | None = None
    if (
        context.commission_schedule.discount_enabled
        and context.discount_balance_quote_value is not None
    ):
        discounted_rate = effective_sell_commission_rate(
            context.commission_schedule,
            apply_standard_discount=True,
        )
        discount_gross_limit = (
            context.discount_balance_quote_value
            / discounted_rate
            / discount_balance_safety_factor
        ) if discounted_rate > 0 else cumulative_gross[-1]
        discount_quantity = _quantity_at_gross_quote(
            target_gross=discount_gross_limit,
            cumulative_quantities=cumulative_quantities,
            cumulative_gross=cumulative_gross,
            context=context,
        )
        if discount_quantity is not None:
            boundaries.append((discount_quantity, "fee_discount"))

    quantity_step = max(
        context.symbol_meta.step_size,
        context.symbol_meta.market_step_size,
    )
    candidate_targets: dict[float, str] = {}
    for boundary, boundary_label in boundaries:
        for offset in (-quantity_step, Decimal("0"), quantity_step):
            candidate = float(Decimal(str(boundary)) + offset)
            if 0 < candidate <= q_cap:
                candidate_targets.setdefault(candidate, boundary_label)

    best: TradeSizePlan | None = None
    for paired_target in sorted(candidate_targets):
        if paired_target <= 0 or paired_target >= vault_paired_amount:
            continue
        amount = vault_value * paired_target / (vault_paired_amount - paired_target)
        amount_units = min(_to_base_units(amount, deposit_token_decimals), wallet_units)
        if amount_units <= 0:
            continue
        amount_token = amount_units / 10**deposit_token_decimals
        modeled_paired = vault_paired_amount * amount_token / (vault_value + amount_token)
        try:
            quantity = normalize_market_sell_quantity(
                Decimal(str(modeled_paired)),
                context.symbol_meta,
            )
        except ValueError:
            continue
        level_index = bisect_left(cumulative_quantities, quantity)
        if level_index >= len(cumulative_quantities):
            continue
        prior_quantity = (
            cumulative_quantities[level_index - 1]
            if level_index > 0
            else Decimal("0")
        )
        prior_gross = (
            cumulative_gross[level_index - 1]
            if level_index > 0
            else Decimal("0")
        )
        gross_quote = prior_gross + (
            quantity - prior_quantity
        ) * context.bids[level_index].price
        filter_notional = gross_quote
        if reference_price is not None:
            filter_notional = quantity * reference_price
        if (
            filter_notional < context.symbol_meta.min_notional
            or filter_notional > context.symbol_meta.max_notional
        ):
            continue
        commission_rate = undiscounted_rate
        if discounted_rate is not None:
            required_discount_value = (
                gross_quote
                * discounted_rate
                * discount_balance_safety_factor
            )
            if context.discount_balance_quote_value >= required_discount_value:
                commission_rate = discounted_rate
        net_quote = gross_quote * (Decimal("1") - commission_rate)
        modeled_cost = valuation_price * modeled_paired
        risk_usd = (
            float(gross_quote)
            * deposit_price_usd
            * latency_risk_bps
            / 10_000
        )
        score = (
            (float(net_quote) - modeled_cost) * deposit_price_usd
            - gas_usd
            - risk_usd
        )
        limiting_factor = candidate_targets[paired_target]
        candidate = TradeSizePlan(
            "execute", "ok", amount_units, amount_token, modeled_paired, score,
            limiting_factor,
        )
        if best is None or score > best.modeled_pnl_after_costs_usd or (
            score == best.modeled_pnl_after_costs_usd
            and amount_units < best.amount_with_decimals
        ):
            best = candidate

    if best is None:
        reason = (
            "insufficient_ready_reserve"
            if cap_label == "reserve"
            else "no_executable_size"
        )
        return TradeSizePlan("skip", reason, 0, 0.0, 0.0, 0.0, cap_label)
    return best


def _select_optimal_routed_trade_size(
    *,
    wallet_amount_with_decimals: int,
    deposit_token_decimals: int,
    vault_deposit_amount: float,
    vault_paired_amount: float,
    valuation_price: float,
    deposit_price_usd: float,
    gas_usd: float,
    latency_risk_bps: float,
    context: MarketExitContext,
    discount_balance_safety_factor: Decimal,
) -> TradeSizePlan:
    """Select a routed size at every sell and conversion depth boundary."""
    if context.buy is None:
        raise ValueError("Routed size selection requires a buy context")
    sell_context = context.sell
    wallet_units = max(int(wallet_amount_with_decimals) - 1, 0)
    wallet_amount = wallet_units / 10**deposit_token_decimals
    vault_value = vault_deposit_amount + valuation_price * vault_paired_amount
    if wallet_amount <= 0:
        return TradeSizePlan("skip", "non_positive_amount", 0, 0.0, 0.0, 0.0, "wallet")
    if vault_value <= 0:
        raise ValueError("Vault value must be positive")

    q_wallet = vault_paired_amount * wallet_amount / (vault_value + wallet_amount)
    buffer = 1.0 + float(sell_context.inventory_buffer_rate)
    if buffer <= 0:
        raise ValueError("Inventory buffer must be positive")
    q_reserve = float(sell_context.paired_available) / buffer

    cumulative_quantities: list[Decimal] = []
    cumulative_gross: list[Decimal] = []
    cumulative_quantity = Decimal("0")
    cumulative_quote = Decimal("0")
    previous_price: Decimal | None = None
    for level in sell_context.bids:
        if (
            not level.price.is_finite()
            or not level.quantity.is_finite()
            or level.price <= 0
            or level.quantity <= 0
        ):
            raise ValueError("Order book bid price and quantity must be positive")
        if previous_price is not None and level.price > previous_price:
            raise ValueError("Order book bids must be sorted by descending price")
        previous_price = level.price
        cumulative_quantity += level.quantity
        cumulative_quote += level.price * level.quantity
        cumulative_quantities.append(cumulative_quantity)
        cumulative_gross.append(cumulative_quote)
    if not cumulative_quantities:
        return TradeSizePlan("skip", "no_executable_size", 0, 0.0, 0.0, 0.0, "depth")

    cumulative_ask_quote: list[Decimal] = []
    ask_quote = Decimal("0")
    previous_ask: Decimal | None = None
    for level in context.buy.asks:
        if (
            not level.price.is_finite()
            or not level.quantity.is_finite()
            or level.price <= 0
            or level.quantity <= 0
        ):
            raise ValueError("Order book ask price and quantity must be positive")
        if previous_ask is not None and level.price < previous_ask:
            raise ValueError("Order book asks must be sorted by ascending price")
        previous_ask = level.price
        ask_quote += level.price * level.quantity
        cumulative_ask_quote.append(ask_quote)
    if not cumulative_ask_quote:
        return TradeSizePlan("skip", "no_executable_size", 0, 0.0, 0.0, 0.0, "depth")

    sell_undiscounted_rate = effective_sell_commission_rate(
        sell_context.commission_schedule,
        apply_standard_discount=False,
    )
    quote_capacity_targets = [cumulative_ask_quote[-1]]
    if sell_undiscounted_rate < Decimal("1"):
        quote_capacity_targets.append(
            cumulative_ask_quote[-1] / (Decimal("1") - sell_undiscounted_rate)
        )
    route_depth_quantities = []
    for target in quote_capacity_targets:
        if target >= cumulative_gross[-1]:
            route_depth_quantities.append(float(cumulative_quantities[-1]))
            continue
        quantity = _quantity_at_gross_quote(
            target_gross=target,
            cumulative_quantities=cumulative_quantities,
            cumulative_gross=cumulative_gross,
            context=sell_context,
        )
        if quantity is not None:
            route_depth_quantities.append(quantity)
    q_depth = min(
        float(cumulative_quantities[-1]),
        max(route_depth_quantities, default=0.0),
    )
    q_cap, cap_label = min(
        (
            (q_reserve, "reserve"),
            (q_wallet, "wallet"),
            (q_depth, "depth"),
            (float(sell_context.symbol_meta.market_max_qty), "exchange_limit"),
            (float(sell_context.symbol_meta.max_qty), "exchange_limit"),
        ),
        key=lambda item: item[0],
    )
    if q_cap <= 0:
        reason = "insufficient_ready_reserve" if q_reserve <= 0 else "no_executable_size"
        factor = "reserve" if q_reserve <= 0 else "depth"
        return TradeSizePlan("skip", reason, 0, 0.0, 0.0, 0.0, factor)

    boundaries: list[tuple[float, str]] = [(q_cap, cap_label)]
    boundaries.extend(
        (min(float(quantity), q_cap), "depth")
        for quantity in cumulative_quantities
        if quantity > 0 and float(quantity) <= q_cap
    )
    conversion_targets = list(cumulative_ask_quote)
    if context.buy.symbol_meta.min_notional > 0:
        conversion_targets.append(context.buy.symbol_meta.min_notional)
    if context.buy.symbol_meta.max_notional.is_finite():
        conversion_targets.append(context.buy.symbol_meta.max_notional)
    for target in conversion_targets:
        gross_targets = [target]
        if sell_undiscounted_rate < Decimal("1"):
            gross_targets.append(target / (Decimal("1") - sell_undiscounted_rate))
        for gross_target in gross_targets:
            quantity = _quantity_at_gross_quote(
                target_gross=gross_target,
                cumulative_quantities=cumulative_quantities,
                cumulative_gross=cumulative_gross,
                context=sell_context,
            )
            if quantity is not None and 0 < quantity <= q_cap:
                boundaries.append((quantity, "conversion_depth"))

    reference_price = sell_context.notional_reference_price
    if reference_price is not None and reference_price > 0:
        if sell_context.symbol_meta.min_notional > 0:
            boundaries.append(
                (float(sell_context.symbol_meta.min_notional / reference_price), "exchange_limit")
            )
        if sell_context.symbol_meta.max_notional.is_finite():
            boundaries.append(
                (float(sell_context.symbol_meta.max_notional / reference_price), "exchange_limit")
            )

    quantity_step = max(
        sell_context.symbol_meta.step_size,
        sell_context.symbol_meta.market_step_size,
    )
    candidate_targets: dict[float, str] = {}
    for boundary, label in boundaries:
        for offset in (-quantity_step, Decimal("0"), quantity_step):
            candidate = float(Decimal(str(boundary)) + offset)
            if 0 < candidate <= q_cap:
                candidate_targets.setdefault(candidate, label)

    best: TradeSizePlan | None = None
    for paired_target in sorted(candidate_targets):
        if paired_target >= vault_paired_amount:
            continue
        amount = vault_value * paired_target / (vault_paired_amount - paired_target)
        amount_units = min(_to_base_units(amount, deposit_token_decimals), wallet_units)
        if amount_units <= 0:
            continue
        amount_token = amount_units / 10**deposit_token_decimals
        modeled_paired = vault_paired_amount * amount_token / (vault_value + amount_token)
        try:
            exit_quote = quote_market_exit(
                context=context,
                paired_amount=modeled_paired,
                discount_balance_safety_factor=discount_balance_safety_factor,
            )
        except ValueError:
            continue
        modeled_cost = valuation_price * modeled_paired
        risk_usd = (
            float(exit_quote.gross_quote)
            * deposit_price_usd
            * latency_risk_bps
            / 10_000
        )
        score = (
            (float(exit_quote.net_quote) - modeled_cost) * deposit_price_usd
            - gas_usd
            - risk_usd
        )
        candidate = TradeSizePlan(
            "execute",
            "ok",
            amount_units,
            amount_token,
            modeled_paired,
            score,
            candidate_targets[paired_target],
            sell_route=context.route,
            market_exit_quote=exit_quote,
        )
        if best is None or score > best.modeled_pnl_after_costs_usd or (
            score == best.modeled_pnl_after_costs_usd
            and amount_units < best.amount_with_decimals
        ):
            best = candidate
    if best is None:
        reason = "insufficient_ready_reserve" if cap_label == "reserve" else "no_executable_size"
        return TradeSizePlan("skip", reason, 0, 0.0, 0.0, 0.0, cap_label)
    return best


def select_optimal_trade_size_for_routes(
    *,
    wallet_amount_with_decimals: int,
    deposit_token_decimals: int,
    vault_deposit_amount: float,
    vault_paired_amount: float,
    valuation_price: float,
    deposit_price_usd: float,
    gas_usd: float,
    latency_risk_bps: float,
    contexts: tuple[MarketExitContext, ...],
    route_min_increment_usd: float,
    discount_balance_safety_factor: Decimal,
) -> TradeSizePlan:
    """Jointly size all exits and select a routed trade only for real uplift."""
    if not contexts:
        raise ValueError("At least one market exit context is required")
    if not math.isfinite(route_min_increment_usd) or route_min_increment_usd < 0:
        raise ValueError("Route minimum increment must be finite and non-negative")

    plans: dict[str, TradeSizePlan] = {}
    for context in contexts:
        if context.route.name in plans:
            raise ValueError(f"Duplicate market exit route name: {context.route.name}")
        if context.buy is None:
            plan = select_optimal_trade_size(
                wallet_amount_with_decimals=wallet_amount_with_decimals,
                deposit_token_decimals=deposit_token_decimals,
                vault_deposit_amount=vault_deposit_amount,
                vault_paired_amount=vault_paired_amount,
                valuation_price=valuation_price,
                deposit_price_usd=deposit_price_usd,
                gas_usd=gas_usd,
                latency_risk_bps=latency_risk_bps,
                context=context.sell,
                discount_balance_safety_factor=discount_balance_safety_factor,
            )
            if plan.action == "execute":
                exit_quote = quote_market_exit(
                    context=context,
                    paired_amount=plan.modeled_paired_returned,
                    discount_balance_safety_factor=discount_balance_safety_factor,
                )
                plan = replace(
                    plan,
                    sell_route=context.route,
                    market_exit_quote=exit_quote,
                )
        else:
            plan = _select_optimal_routed_trade_size(
                wallet_amount_with_decimals=wallet_amount_with_decimals,
                deposit_token_decimals=deposit_token_decimals,
                vault_deposit_amount=vault_deposit_amount,
                vault_paired_amount=vault_paired_amount,
                valuation_price=valuation_price,
                deposit_price_usd=deposit_price_usd,
                gas_usd=gas_usd,
                latency_risk_bps=latency_risk_bps,
                context=context,
                discount_balance_safety_factor=discount_balance_safety_factor,
            )
        plans[context.route.name] = plan

    executable = [plan for plan in plans.values() if plan.action == "execute"]
    if not executable:
        direct = plans.get("direct")
        return direct or next(iter(plans.values()))
    direct = plans.get("direct")
    best = max(executable, key=lambda plan: plan.modeled_pnl_after_costs_usd)
    if direct is not None and direct.action == "execute" and best is not direct:
        if (
            best.modeled_pnl_after_costs_usd
            < direct.modeled_pnl_after_costs_usd + route_min_increment_usd
        ):
            best = direct
    return replace(
        best,
        direct_modeled_pnl_after_costs_usd=(
            direct.modeled_pnl_after_costs_usd
            if direct is not None and direct.action == "execute"
            else None
        ),
        routed_modeled_pnl_after_costs_usd=max(
            (
                plan.modeled_pnl_after_costs_usd
                for name, plan in plans.items()
                if name != "direct" and plan.action == "execute"
            ),
            default=None,
        ),
    )
