# Trading Logic (`app/bot.py`)

`ArbBot` is now a runtime shell that delegates most workflow logic to dedicated orchestrators and action services.

## Constructor and Dependencies

Required collaborators:

- `rpcClient: RpcPort`
- `exchange_service: ExchangePort` (or legacy aliases)
- `price_stream`
- `vol_service`
- `TradeLogger`
- `scheduler`

Initialization sequence:

- Resolve exchange dependency aliases (`exchange_service`, `binance_service`, `BinanceClient`)
- Validate required runtime dependencies
- Build `FileCapitalPolicyReader` (file adapter over pure capital-policy planner)
- Build `ExchangeSellPlanExecutor`
- Initialize runtime state (`balance_state`, wait flags, slot metadata)
- Wire app services via `app/composition/bot_runtime_wiring.py`
- Discover vault slots for simulation
- Run optional initial `reset_state()`

## `step()` Flow

`ArbBot.step()` delegates to `TradingStepOrchestrator`:

1. Maybe run hourly capital sync.
2. Run pre-trade orchestration.
3. Build trade plan from wallet deposit balance.
4. Handle plan rejection or planning failure with safe wait behavior.
5. Execute trade only if plan accepted and action execution enabled.

If planning throws, `TradingStepOrchestrator` returns `planning_failed` and requests `long_wait=True`.

## Pre-Trade Pipeline (`pre_trade_things`)

`pre_trade_things()` delegates to `PreTradeOrchestrator`, which runs:

1. Capital policy update check
2. Volatility gate (`VolatilityGateOrchestrator`)
3. `reset_state()` when state is `None` or `"changed"`
4. Deposit-ratio gate (`deposit_ratio_thershold`)
5. Wallet-minimum guard (`plan_wallet_minimum_guard` + `WalletMinimumActionService`)
6. Recovery path for unhealthy state (`plan_unhealthy_balance_recovery` + `UnhealthyBalanceRecoveryActionService`)

Returns `True` to stop current iteration; otherwise trading can continue.

## Plan Phase: `build_trade_plan(...)`

Plan phase is delegated to `TradePlanOrchestrator`. No capital-moving operations occur here.

### Inputs

- On-chain pool spot price via `rpcClient.get_price()`
- Binance spot via `exchange.get_price()`
- Taker fee via `exchange.taker_fee`
- Last gas baseline via `TradeLogger.last_gas_total_cost`

### Decision sequence

1. Build `MarketSnapshot` (spot/twap/binance/taker fee/discrepancy)
2. Discrepancy gate (`passes_discrepancy_gate`)
3. Simulate trade via `simulate_trade(...)`
4. Compute simulation PnL percent (`compute_sim_pnl_pct`)
5. Scale to wallet target in USD (`scale_pnl_usd`)
6. PnL gate (`passes_pnl_gate`)
7. Return `TradePlanDecision`

### Deposit token USD pricing

`TokenPriceResolver` resolves non-stable deposit token price with fallback:

- `{TOKEN}USDT`
- `{TOKEN}USDC`

This avoids false assumptions that deposit token is always USD-stable.

## Action Phase: `execute_trade(plan)`

`execute_trade(...)` delegates to `TradeExecutionOrchestrator`:

1. Build action-phase amount plan (`domain/planners/trade_execution.py`)
2. Skip safely on non-positive execution amount
3. Execute chain+sell flow through `TradeExecutionActionService`
4. Collect explicit `BalanceSnapshot`
5. Log trade through `TradeLogger.log_trade(...)`
6. Return state updates (`new_balance_state`, `new_no_wait`)

Action phase does not recompute entry-decision math.

## `real_trade(...)`

`real_trade(...)` calls `TradeExecutionActionService.execute_chain_and_sell(...)`:

1. On-chain trade: `rpcClient.trade(...)`
2. Sell planning: `ExchangeSellPlanExecutor.plan_sell_execution(...)`
3. Sell execution: `ExchangeSellPlanExecutor.execute_sell_plan(...)`
4. Return `(TradeInfo, SellExecutionResult)`

## Sell Plan Executor Modes

`ExchangeSellPlanExecutor` supports three execution modes:

- `single`
- `split`
- `wait_then_single`

`wait_then_single` waits for reserve top-up and has a bounded timeout (default 3600s).

## Reset / Recovery Flows

`reset_state()` is split:

- Pure decision: `plan_reset_state(...)`
- Action flow: `ResetStateActionService.execute(...)`
- Internal steps:
  1. optional gas top-up (`GasTopUpOrchestrator`)
  2. LP unwind (`LpUnwindOrchestrator`)
  3. spot hedge (`SpotHedgeOrchestrator`)
  4. reserve-state check/recovery (`ReserveStateOrchestrator`)

## State and Delay Flags

- `balance_state`: reserve health marker (`ok`, `changed`, `False`)
- `long_wait`, `short_wait`, `no_wait`: scheduler branch flags
- `first_step`: initial volatility warmup control
- `last_vol`, `last_twap`: cached guard metrics

## Capital Sync (`_run_hourly_capital_sync`)

Once per hour:

- `CapitalSyncOrchestrator` builds pure plan (`plan_capital_sync`)
- `CapitalSyncActionService` executes plan:
  - send excess from wallet (`rpcClient.execute_excess_deposit_transfer(...)`)
  - or withdraw from exchange (`exchange.withdraw_for_policy_sync(...)`)
- Logs action/reason for observability

## Gas Top-Up (`get_more_gas_if_needed`)

- `GasTopUpOrchestrator` builds pure gas plan (`plan_gas_top_up`)
- `GasTopUpActionService` executes `withdraw_only` or `buy_then_withdraw`
- Uses network-aware gas token mapping with disabled Sonic path (`resolve_gas_token`)

This path is operational and effectful; it is separate from entry decision planning.

## Simulation Helpers

- `_discover_vault_slots()` delegates to `VaultSimulationOrchestrator.discover_slots(...)`
- `_ensure_vault_slots_ready()` uses pure planner `plan_vault_slot_readiness(...)`
- `simulate_trade(...)` delegates to `VaultSimulationOrchestrator.simulate_trade(...)`

If slots are unavailable, plan-phase simulation is rejected safely.

## Compatibility Aliases Kept in `ArbBot`

For legacy tests/scripts:

- `BinanceClient` property alias -> `exchange`
- `binance` property alias -> `exchange`
- `sell_executor` alias -> `sell_plan_executor`
