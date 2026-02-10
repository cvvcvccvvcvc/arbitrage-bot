# Trading Logic — infra/bot.py

The `ArbBot` class (~780 lines) contains virtually all trading logic.

## step() — Main Trading Iteration

```python
def step(self):
    # 1. Hourly: send excess deposit to Binance (capital policy enforcement)
    # 2. pre_trade_things() → returns (stop: bool, discrepancy: float)
    # 3. Determine deposit amount ("full" = wallet balance, or fixed amount)
    # 4. simulate_trade() via eth_call → sim_pnl_usd
    # 5. Skip if sim_pnl_usd < min_expected_pnl
    # 6. real_trade() → TradeInfo + Binance sell result
    # 7. TradeLogger.log_trade() → logs CSV, returns no_wait flag
```

## pre_trade_things() — All Pre-trade Checks

Returns `(stop: bool, discrepancy: float)`. If `stop=True`, step() returns early.

1. `price_stream.ensure_running()` — restart WebSocket if needed
2. `capital_policy.check_for_updates()` — reload limits from JSON
3. First step: sleep `longest_twap` seconds to fill price window
4. Compute volatility & TWAP via `vol_service.compute()`
5. `evaluate_volatility_conditions()` — skip if high vol or downtrend
6. Check deposit ratio in vault < `deposit_ratio_thershold` (note: typo in config field name)
7. `reset_state()` — gas, LP cleanup, hedge rebalance
8. Check wallet has enough deposit tokens (`> min_deposit_wallet_to_rebalance`)
9. Get pool price via `rpcClient.get_price()`
10. Get Binance price via `BinanceClient.get_price()`
11. `calculate_discrepancy()` — skip if `<= discrepancy_global_threshold`

Sets flags: `long_wait`, `short_wait`, `no_wait` for scheduler delay after step.

## simulate_trade(deposit_amount, binance_price)

Free simulation via `eth_call` with state overrides (no gas spent):

1. **Simulate deposit**: `eth_call` on vault `deposit()` → get shares minted
2. **Compute state overrides**: Override vault's `_balances[bot]` and `_totalSupply` storage slots to include the minted shares
3. **Simulate withdraw**: `eth_call` on vault `withdraw(shares)` with overrides → get (deposit_returned, paired_returned)
4. **Calculate PnL**:
   - `net_cost = deposit_amount - deposit_returned`
   - `realized_price = net_cost / paired_returned`
   - `binance_proceeds = paired_returned * binance_price * (1 - taker_fee)`
   - `pnl = (deposit_returned + binance_proceeds) - deposit_amount`
   - Converted to USD, subtracts `TradeLogger.last_gas_total_cost`

**Storage slot discovery** (`_discover_vault_slots()`):
- Brute-force finds `_totalSupply` slot by comparing stored values
- Assumes OpenZeppelin ERC20 layout: `_balances` at `(supply_slot - 2)`
- Verified via test simulation at bot startup

## real_trade(deposit_token_amount) → (TradeInfo, dict)

1. Calls `rpcClient.trade(amount)` — on-chain deposit+withdraw cycle
2. Uses `plan_orders()` to decide order strategy:
   - **single**: enough Binance inventory, one market sell
   - **split**: partial inventory, sell what's available + rebalance + sell rest
   - **wait_then_single**: insufficient for either leg, rebalance first then sell all
3. Calls `BinanceClient.market_sell(quantity)`
4. Returns `TradeInfo` (amounts, receipts) and sell order details

## run_forever()

```python
def run_forever(self):
    while not self.stop_event.is_set():
        step()
        scheduler.regular_delay(no_wait, long_wait, short_wait, stop_event)
        # Reset wait flags
```

## Key State Variables

| Variable | Type | Purpose |
|----------|------|---------|
| `stop_event` | threading.Event | Graceful shutdown signal |
| `balance_state` | str/bool | 'ok', 'changed', or False (error) |
| `zero_discrep_counter` | int | Consecutive zero-discrepancy steps |
| `long_wait` / `short_wait` / `no_wait` | bool | Scheduler delay flags |
| `first_step` | bool | First iteration (triggers initial wait) |
| `last_vol` / `last_twap` | float | Cached volatility/TWAP values |
| `max_deposit_amnt` | property | From capital policy (runtime-updatable) |

## Discrepancy Calculation

Via `core.calculators.calculate_discrepancy()`:
```
net_binance_price = binance_price * (1 - taker_fee)
tradeable = net_binance_price > pool_price
discrepancy = (net_binance_price / pool_price - 1) * 100  # percentage
```

## Deposit Ratio Check

```python
deposit_ratio = deposit_amount / (paired_amount * price + deposit_amount)
```
High ratio (>= threshold) correlates with losses — vault is imbalanced, skip trading.
