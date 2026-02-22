# Trading Logic — infra/bot.py

`ArbBot` is the orchestration layer for pre-checks, planning, and execution.

## step() — Thin Orchestration

```python
def step(self):
    # 1) Periodic reserve adjustment (hourly)
    # 2) pre_trade_things() -> stop: bool
    # 3) build_trade_plan(wallet_deposit_with_decimals) -> TradePlanDecision
    # 4) if rejected: long_wait
    # 5) if accepted and action enabled: execute_trade(plan)
```

Key behavior:
- Planning errors are handled as safe rejects (`long_wait=True`).
- If `enable_action_execution` is absent/false, accepted plans are logged but not executed.

## pre_trade_things() — Operational Guards

Returns `True` to stop current step early.

Checks sequence:
1. Capital policy hot-reload check
2. Volatility/TWAP gate (unless `skip_vol_check=true`)
3. Deposit-ratio gate (`deposit_ratio_thershold`)
4. `reset_state()` when balances changed/unknown
5. Wallet minimum check (`wallet_deposit >= test_deposit_token_amount`)
6. Reserve recovery path when rebalance state is bad

This method performs maintenance side effects; trade decision formulas are not here.

## build_trade_plan(wallet_deposit_with_decimals) -> TradePlanDecision

Plan-phase method (decision only, no real trade execution).

### 1) Market snapshot
- `pool_spot_price = rpc.get_price()`
- `binance_price = cex.get_price()`
- `binance_net_sell = binance_price * (1 - taker_fee)`
- `signed_discrepancy_vs_spot = (binance_net_sell / pool_spot - 1) * 100`

### 2) Entry gate
- Gate condition: `signed_discrepancy_vs_spot > discrepancy_global_threshold`
- Negative discrepancy is preserved and logged (not clamped to zero).

### 3) Simulation (v2)
- Simulation amount is `config.test_deposit_token_amount` (converted to base units).
- Calls `simulate_trade(sim_amount_with_decimals)`.
- Uses returned values to compute simulation percent PnL:
  `sim_pnl_pct = (deposit_returned + paired_returned * binance_net_sell) / sim_amount - 1`

### 4) Scale to wallet target
- `wallet_target_amount` = full wallet deposit balance (decimals-aware conversion).
- USD scaling:
  - `gross_usd = sim_pnl_pct * wallet_target_amount * deposit_price_usd`
  - `after_gas_usd = gross_usd - TradeLogger.last_gas_total_cost`

### 5) PnL gate
- Accept iff `after_gas_usd >= min_expected_pnl`.

### 6) Plan output
Returns `TradePlanDecision` with:
- `accepted`
- `skip_reason` (`below_discrepancy_threshold`, `simulation_failed`, `below_min_expected_pnl`, ...)
- `market: MarketSnapshot`
- `simulation: SimulationResult | None`

## Plan Log Contract

`build_trade_plan()` logs readable blocks:
- `[MARKET]`
- `[ENTRY GATE]`
- `[SIMULATION]`
- `[PLAN PNL]`
- `[PLAN RESULT]`

This avoids raw/net ambiguity in decision logs.

## simulate_trade(deposit_amount_with_decimals)

Pure simulation of vault cycle via `eth_call` and state overrides.

Returns:
- `realized_price`
- `deposit_returned_h`
- `paired_returned_h`

No scaling and no gating in this method; those are plan-phase responsibilities.

## execute_trade(plan)

Action-phase execution only:
1. Select amount:
   - `'full'` -> full wallet base units
   - fixed amount -> convert to base units
2. Run `real_trade(amount_with_decimals)`
3. Log via `TradeLogger.log_trade(...)` using expected discrepancy from plan

No plan math is recomputed here.

## real_trade(deposit_token_amount_with_decimals)

Executes deposit->withdraw->Binance sell path with balance-aware order handling:
- single sell
- split sell with interim rebalance
- wait-for-rebalance then single sell

Returns `(TradeInfo, deal_result)`.

## State & Delay Flags

| Variable | Purpose |
|----------|---------|
| `balance_state` | reserve state (`ok`, `changed`, `False`) |
| `long_wait` / `short_wait` / `no_wait` | scheduler delays |
| `first_step` | warmup gating for volatility window |
| `last_vol` / `last_twap` | cached market metrics |

## Helper: check_trading_possibility()

Uses `core.calculators.calculate_discrepancy()` and returns signed discrepancy percent.
