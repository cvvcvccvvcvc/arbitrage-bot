# Architecture

## Trading Flow

The bot runs a continuous loop: `run_forever()` -> `step()`.

Each iteration:
1. **Periodic reserve adjustment** (hourly) — send excess deposit tokens from wallet to Binance under capital policy.
2. **Pre-trade operational checks** (`pre_trade_things`) — volatility/TWAP gate, deposit ratio gate, reset/rebalance state, wallet minimum checks.
3. **Plan phase** (`build_trade_plan`) — market snapshot, signed discrepancy gate, simulation, scaled PnL gate.
4. **Action phase** (`execute_trade`) — real trade execution only if plan is accepted and action is enabled.
5. **Logging** — block-structured plan logs + post-trade CSV logging.

## Plan / Action Contract

The production bot follows the same semantic model as `scripts/test_predictions.py`:

- Use **net Binance sell price**: `binance_net_sell = binance_price * (1 - taker_fee)`.
- Use **pool spot** as entry gate base price.
- Use **signed discrepancy** (can be negative):
  `signed_discrepancy_pct = (binance_net_sell / pool_spot - 1) * 100`.
- Enter simulation only if `signed_discrepancy_pct > discrepancy_global_threshold`.
- Scale simulation PnL from test amount to full wallet deposit amount.
- Apply PnL gate: `scaled_pnl_after_gas_usd >= min_expected_pnl`.

This keeps decision math deterministic and isolated from execution side effects.

## Capital Placement

Two locations hold capital:

| Location | Token | Purpose |
|----------|-------|---------|
| On-chain wallet | Deposit token (USDC/USDT/ETH) | Fund vault deposits |
| Binance spot | Paired token (THE/AVNT/S) | Instant sell inventory |

Why split: on-chain deposit+withdraw takes a block; Binance sell is immediate. Pre-positioned inventory reduces execution latency.

## Simulation-First Decisioning

`build_trade_plan()` runs `simulate_trade()` (eth_call + state overrides) only after discrepancy gate passes:
1. Simulate `deposit()` -> get shares
2. Simulate `withdraw(shares)` with state overrides -> get returned amounts
3. Compute simulation PnL percent from returned amounts + `binance_net_sell`
4. Scale to full wallet target amount and subtract gas baseline
5. Accept/reject plan using configured PnL gate

No gas is spent during this simulation phase.

## Rebalancing and Recovery

`reset_state()` handles operational cleanup:
- gas top-up checks
- LP cleanup (withdraw lingering shares, attempt paired sell)
- hedge/spot maintenance
- reserve health check and optional rebalance

`rebalance()` moves assets between wallet and Binance to restore required reserves.

## Futures Hedging

The bot keeps futures short exposure aligned with spot + wallet paired holdings:
- `sell_spot_if_needed()` reduces excess spot exposure
- `futures_share` controls spot/futures split target

## Capital Policy

Runtime limits (no restart required):
- Source: `/shared/capital_targets.json` or `CAPITAL_TARGETS_PATH`
- Pair target set to `0` disables trading
- Changes >10% are applied by the bot while running

## Component Wiring

```text
main.py -> runner.py:run_bot()
  |- config.py:load_bot_config()     -> BotConfig
  |- PriceWindow(maxlen=5000)        -> shared price storage
  |- BinancePriceStream(config)      -> WebSocket aggTrade feed
  |- VolatilityService(price_window) -> volatility & TWAP
  |- Scheduler(config)               -> delay management
  |- BinanceClient(config)           -> CEX operations
  |- rpcClient(config)               -> on-chain operations
  |- TradeLogger(cex, rpc, config)   -> PnL/trade logging
  `- ArbBot(all above)               -> orchestration
```

Signal handlers (SIGINT/SIGTERM) call `bot.stop()` for graceful shutdown.
