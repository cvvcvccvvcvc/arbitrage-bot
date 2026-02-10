# CLAUDE.md

## What

Cryptocurrency arbitrage bot. Buys tokens cheap on-chain (ICHI vaults) and sells expensive on Binance (CEX). Profits from price discrepancy minus fees.

**Stack:** Python 3, web3.py, python-binance, numpy, loguru

## Structure

```
main.py / runner.py          # Entry point, component wiring
config.py                    # BotConfig dataclass, loads configs/params_{pair}.json
infra/bot.py                 # 99% of trading logic (ArbBot class)
infra/rpcClient.py           # On-chain vault interactions (Web3)
infra/BinanceClient.py       # Binance spot & futures operations
infra/TradeLogger.py         # Trade logging, PnL calculation
core/calculators.py          # Pure functions: discrepancy, volatility, PnL, order planning
core/types.py                # Frozen dataclasses: TradeInfo, DiscrepancyResult, etc.
core/price_stream.py         # Binance WebSocket aggTrade stream
core/volatility.py           # Annualized volatility & TWAP
core/scheduler.py            # Interruptible sleep, delay management
core/capital_policy.py       # Runtime capital limits from shared JSON file
configs/params_{pair}.json   # Per-pair trading parameters
scripts/                     # Utilities: capital_manager, vault simulation
tests/                       # pytest tests for calculators, nonce retry, etc.
abis/                        # Contract ABIs by address
```

## Commands

```bash
python main.py               # Run bot (pair set via `pair=THEUSDC` in .env)
pytest tests/                 # Run all tests
pytest tests/test_calculators.py  # Run specific test
pip install -r requirements.txt
docker build -t arbitrage-bot . && docker run arbitrage-bot
```

## Config

- `.env`: `pair`, `BINANCE_API_KEY`, `BINANCE_API_SECRET`, `PRIVATE_KEY`, `{NETWORK}_RPC`
- `configs/params_{pair}.json`: All trading parameters (amounts, thresholds, addresses)
- Active pairs: THEUSDC, THEUSDT, AVNTUSDC, SUSDC, THEETH
- Networks: BSC (Chain 56), SONIC (wS token handling)

## Detailed Documentation

See `agent_docs/` for component-specific details (read only when relevant to your task):

- **[architecture.md](agent_docs/architecture.md)** — Trading flow, capital placement, simulation-first approach
- **[trading_logic.md](agent_docs/trading_logic.md)** — bot.py internals: step(), simulate_trade(), real_trade(), pre-trade checks
- **[onchain.md](agent_docs/onchain.md)** — rpcClient.py: vault deposit/withdraw, storage slot discovery, nonce retry, wS handling
- **[exchange.md](agent_docs/exchange.md)** — BinanceClient.py: market orders, indirect pairs, futures hedging
- **[core_modules.md](agent_docs/core_modules.md)** — Pure calculators, types, volatility, price stream, scheduler, capital policy
- **[configuration.md](agent_docs/configuration.md)** — All config params explained, adding new pairs, capital policy system
- **[testing.md](agent_docs/testing.md)** — Test coverage, running tests, manual testing scripts
