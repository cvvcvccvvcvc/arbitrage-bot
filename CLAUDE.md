# CLAUDE.md

## What

Cryptocurrency arbitrage bot. Buys tokens on-chain (ICHI vault flow) and sells on Binance spot. Profit is estimated from net price discrepancy minus fees and gas.

**Stack:** Python 3, web3.py, python-binance, numpy, loguru

## Core Philosophy

### Plan / Action Separation

The bot is organized around a strict trading-decision contract:

1. **Plan phase** computes and validates trade intent (pure math + simulation inputs/outputs).
2. **Action phase** executes capital-moving operations only after plan acceptance.

This separation is used for correctness and testability:
- Plan formulas live in pure modules (`domain/planners/trade.py`) and typed plan outputs (`domain/models/trade_plan.py`).
- Action code (`execute_trade`, `real_trade`) does not re-implement plan math.
- `step()` is thin orchestration: pre-checks -> build plan -> optional execute.

Note: `pre_trade_things()` may still run operational maintenance (`reset_state`, rebalance checks). The plan/action contract applies specifically to trade decisioning and execution.

## Structure

```text
main.py / runner.py          # Entry point, component wiring
config.py                    # BotConfig dataclass, loads configs/params_{pair}.json
infra/bot.py                 # ArbBot orchestration: pre-checks -> build_trade_plan -> execute_trade
infra/rpcClient.py           # On-chain vault interactions (Web3)
infra/BinanceClient.py       # Binance spot & futures operations
infra/TradeLogger.py         # Trade logging, PnL calculation
core/calculators.py          # Pure functions: discrepancy, volatility, legacy PnL/order helpers
domain/planners/trade.py     # Pure plan math (net sell, signed discrepancy, sim PnL scaling, gates)
domain/models/trade_plan.py  # Dataclasses for plan outputs (MarketSnapshot, SimulationResult, TradePlanDecision)
core/types.py                # Frozen dataclasses: TradeInfo, DiscrepancyResult, etc.
core/price_stream.py         # Binance WebSocket aggTrade stream
core/volatility.py           # Annualized volatility & TWAP
core/scheduler.py            # Interruptible sleep, delay management
core/capital_policy.py       # Runtime capital limits from shared JSON file
configs/params_{pair}.json   # Per-pair trading parameters
scripts/                     # Utilities: capital_manager, vault simulation, prediction checks
tests/                       # pytest tests for calculators, plan logic, bot guards, nonce retry, etc.
abis/                        # Contract ABIs by address
```

## Commands

```bash
python main.py                     # Run bot (pair set via `pair=THEUSDC` in .env)
pytest tests/                      # Run all tests
pytest tests/test_plan_logic.py    # Run plan math tests
pytest tests/test_calculators.py   # Run calculator tests
pip install -r requirements.txt
docker build -t arbitrage-bot . && docker run arbitrage-bot
```

## Config

- `.env`: `pair`, `BINANCE_API_KEY`, `BINANCE_API_SECRET`, `PRIVATE_KEY`, `{NETWORK}_RPC`
- `configs/params_{pair}.json`: trading parameters, thresholds, addresses, decimals
- Active pairs: THEUSDC, THEUSDT, AVNTUSDC, SUSDC, THEETH
- Networks: BSC (Chain 56), SONIC (wS token handling)

## Detailed Documentation

Read `agent_docs/` only as needed per task:

- **[architecture.md](agent_docs/architecture.md)** — trading flow and the plan/action execution model
- **[trading_logic.md](agent_docs/trading_logic.md)** — `ArbBot` internals: `step()`, `build_trade_plan()`, `simulate_trade()`, `execute_trade()`
- **[onchain.md](agent_docs/onchain.md)** — `rpcClient.py`: vault calls, slot discovery, nonce retry, wS handling
- **[exchange.md](agent_docs/exchange.md)** — `BinanceClient.py`: pricing, orders, balances, withdrawals
- **[core_modules.md](agent_docs/core_modules.md)** — pure calculators, plan logic/types, volatility, scheduler, capital policy
- **[configuration.md](agent_docs/configuration.md)** — config fields, pair setup, runtime capital policy
- **[testing.md](agent_docs/testing.md)** — automated tests and manual scripts
