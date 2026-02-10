# Architecture

## Trading Flow

The bot runs a continuous loop: `run_forever()` -> `step()`.

Each step:
1. **Periodic reserve adjustment** (hourly) — send excess deposit tokens from wallet to Binance
2. **Pre-trade checks** — price stream health, volatility, TWAP, deposit ratio, discrepancy
3. **Simulate trade** via `eth_call` (free, no gas) — predict exact PnL
4. **Execute real trade** if simulated PnL >= `min_expected_pnl`
5. **Log results** to CSV

## Capital Placement

Two locations hold capital:

| Location | Token | Purpose |
|----------|-------|---------|
| On-chain wallet | Deposit token (USDC/USDT/ETH) | Fund vault deposits |
| Binance spot | Paired token (THE/AVNT/S) | Instant selling inventory |

**Why split?** On-chain deposit+withdraw takes a block (~3s). Binance sell is instant. Pre-positioned inventory enables atomic arb without waiting.

## Arbitrage Mechanics

```
1. Deposit USDC into ICHI vault  →  vault converts part to THE (at pool price)
2. Withdraw LP tokens            →  get back: less USDC + some THE
3. Sell THE on Binance spot      →  at higher Binance price

Profit = (Binance sell price - pool buy price) * quantity - gas - fees
```

The "pool price" is implicit — it's the effective rate at which the vault converts deposit→paired tokens.

## Simulation-First Approach

Before every real trade, the bot simulates via `eth_call` with state overrides:
1. Simulate `deposit()` → get shares minted
2. Simulate `withdraw(shares)` with overridden vault balances → get returned amounts
3. Calculate expected PnL including Binance price, fees, and gas costs
4. Only execute if `sim_pnl_usd >= min_expected_pnl`

This replaces the old safe_mode/test_trade approach. No on-chain gas is spent on simulation.

## Futures Hedging

The bot maintains a futures SHORT position to reduce directional price risk:
- Hedge size ≈ total paired token exposure (spot + wallet)
- `sell_spot_if_needed()`: sells excess spot when `spot + wallet + futures_position > threshold`
- `futures_share` config controls spot/futures capital allocation (e.g., 0.5 = 50/50)

## Rebalancing

`reset_state()` handles:
- **Gas management**: Auto-buy gas token (BNB/S) if wallet balance < $1.50
- **LP cleanup**: Withdraw any lingering LP tokens from failed trades
- **Hedge maintenance**: Sell excess paired tokens to maintain futures short
- **Reserve validation**: Ensure both wallet and Binance have sufficient funds

`rebalance()` handles:
- Transfer paired tokens from wallet → Binance (replenish sell inventory)
- Withdraw deposit tokens from Binance → wallet (replenish deposit capital)

## Capital Policy

Runtime capital limits without bot restart:
- Policy file: `/shared/capital_targets.json` (or `CAPITAL_TARGETS_PATH` env var)
- Maps pair → max deposit amount in USD
- Setting target to 0 immediately disables trading
- Changes > 10% trigger update; checked every 60s
- Enforced in `send_excess_deposit_to_binance()` — excess beyond policy limit sent to Binance

## Component Wiring

```
main.py → runner.py:run_bot()
  ├── config.py:load_bot_config()     → BotConfig
  ├── PriceWindow(maxlen=5000)        → shared price storage
  ├── BinancePriceStream(config)      → WebSocket aggTrade feed
  ├── VolatilityService(price_window) → vol & TWAP computation
  ├── Scheduler(config)               → delay management
  ├── BinanceClient(config)           → CEX operations
  ├── rpcClient(config)               → on-chain operations
  ├── TradeLogger(cex, rpc, config)   → PnL logging
  └── ArbBot(all above)               → orchestrates everything
```

Signal handlers (SIGINT/SIGTERM) call `bot.stop()` for graceful shutdown.
