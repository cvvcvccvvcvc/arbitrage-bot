# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

This is a cryptocurrency arbitrage bot that exploits price discrepancies between ICHI vaults (on-chain) and Binance (CEX). The bot profits when the on-chain pool price is lower than the Binance price (after fees).

## Commands

```bash
# Run the bot
python main.py

# Run with specific trading pair (configured via .env)
# Set `pair=THEUSDC` in .env, then run main.py

# Install dependencies
pip install -r requirements.txt

# Docker
docker build -t arbitrage-bot .
docker run arbitrage-bot
```

## Configuration

The bot is configured via:
- `.env` file: API keys, RPC URLs, private keys, and `pair` variable (e.g., `pair=THEUSDC`)
- `configs/params_{pair}.json`: Trading parameters for each pair

Required environment variables:
- `BINANCE_API_KEY`, `BINANCE_API_SECRET`
- `PRIVATE_KEY` (wallet private key)
- `{NETWORK}_RPC` (e.g., `BSC_RPC`, `SONIC_RPC`)
- `pair` (trading pair name matching config file)

## Architecture

**99% of trading logic lives in [infra/bot.py](infra/bot.py)**. Other modules are supporting infrastructure.

### Entry Point
[main.py](main.py) -> [runner.py](runner.py): Initializes all components and starts the bot

### Core Trading Logic (infra/bot.py - ArbBot)

The bot runs a continuous loop (`run_forever()` -> `step()`).

**Trading Flow:**

1. **Capital Placement**: Deposit token (e.g., USDT/USDC) is kept primarily on the on-chain wallet. Paired token (e.g., THE) inventory is kept on Binance for instant selling.

2. **On-chain Leg** (`rpcClient.trade()`):
   - Deposit stablecoin into ICHI vault
   - Immediately withdraw LP tokens
   - Vault mechanics convert part of deposit into paired token
   - This is effectively "buying" the paired token at the pool price

3. **CEX Leg** (`BinanceClient.market_sell()`):
   - Sell the exact amount of paired token received from vault on Binance Spot
   - Uses pre-existing paired token inventory on Binance
   - Profit = Binance sell price - pool buy price (minus fees)

4. **Rebalancing** (`rebalance()`, `reset_state()`):
   - Transfer paired tokens from wallet to Binance to replenish sell-side inventory
   - Withdraw deposit tokens from Binance to wallet when needed
   - Critical to keep both locations funded for uninterrupted operation

5. **Futures Hedging** (`sell_spot_if_needed()`, `rebalance_spot_futures()`):
   - Bot maintains a futures SHORT position in the paired token
   - Hedge size ≈ total paired token exposure (spot + wallet)
   - Reduces directional price risk during arbitrage cycles
   - When `spot_balance + wallet_balance + futures_position > threshold`, excess is sold on spot to maintain hedge balance
   - `futures_share` config controls spot/futures capital allocation (e.g., 0.5 = 50% each)

**State Machine:**

- `safe_mode`: Bot starts in safe mode, only executing test trades
- `test_trade()`: Executes small trade to calculate real PnL before committing
- If `pnl_with_gas >= min_expected_pnl`: Exit safe mode, execute real trade immediately
- `time_since_trade_safe_mode`: Re-enter safe mode after N seconds of inactivity

**Pre-trade Checks** (`pre_trade_things()`):
1. Ensure price stream is running
2. Check volatility < threshold (skip during high vol)
3. Check TWAP condition (skip during downtrend: `(price - twap) / price < twap_drawdown_limit`)
4. Check deposit ratio in vault < threshold (high ratio correlates with losses)
5. Reset balance state if needed (gas, LP withdrawal, hedge rebalancing)
6. Calculate discrepancy between pool and Binance prices
7. Skip if discrepancy <= `discrepancy_global_threshold`

**Discrepancy Calculation** (`check_trading_possibility()`):
```
tradeable = binance_price * (1 - taker_fee) > pool_price
discrepancy = (binance_price * (1 - fee) / pool_price - 1) * 100
```

### Supporting Modules

- **[infra/rpcClient.py](infra/rpcClient.py)**: On-chain vault interactions via web3
  - `trade()`: deposit -> withdraw cycle
  - `get_price()`: Read pool price from sqrtPrice (Algebra/Uniswap V3 style)
  - `deposit_to_binance()`: Transfer tokens to Binance deposit address
  - Special handling for wrapped S (wS) on Sonic

- **[infra/BinanceClient.py](infra/BinanceClient.py)**: CEX operations
  - `market_sell()`: Handles direct pairs and indirect pairs via `additional_pair` (e.g., THE->USDT->USDC)
  - `sell_spot_if_needed()`: Sells excess spot to maintain futures hedge
  - `get_balance()`: Queries spot and futures positions

- **[core/price_stream.py](core/price_stream.py)**: Real-time Binance WebSocket feed
  - `BinancePriceStream`: Consumes aggTrade stream, stores in `PriceWindow`
  - Thread-safe deque of (timestamp, price) tuples

- **[core/volatility.py](core/volatility.py)**: Market condition analysis
  - `compute()`: Returns annualized volatility and TWAP
  - Interpolates prices to 1-second grid, calculates log returns

- **[core/scheduler.py](core/scheduler.py)**: Delay management
  - `short_interval`, `interval`, `long_interval` based on market conditions
  - `sleep_steped()`: Interruptible sleep respecting stop_event

- **[infra/TradeLogger.py](infra/TradeLogger.py)**: Logs trades to CSV in `trade_logs/`
  - Calculates realized PnL including gas costs
  - Returns `safe_mode` flag based on trade profitability

### Key Concepts

- **Discrepancy**: `(binance_price_after_fee / pool_price - 1) * 100%` — the arbitrage opportunity
- **Safe mode**: Conservative mode, only test trades execute until profitable opportunity confirmed
- **Deposit ratio**: `deposit_amount / (paired_amount * price + deposit_amount)` in vault — high ratio correlates with losses
- **t0_deposit**: Boolean from vault's `allowToken0()` — determines price calculation direction

### ABIs

Contract ABIs in `abis/` directory, named by contract address. `get_abi.py` fetches new ABIs.

## Supported Networks

- BSC (BNB Chain) - Chain ID 56, gas token BNB
- SONIC - Chain ID varies, special wS token handling, gas token S
