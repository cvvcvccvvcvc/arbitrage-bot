# Arbitrage bot

Python service that opens paired exposure through an ICHI vault cycle
(`deposit -> withdraw`) and sells the paired token on Binance Spot. Entry is
not based on the displayed spread alone: the bot simulates the vault cycle,
scales the simulated result to the available wallet balance, subtracts the
last observed gas cost, and only then decides whether to trade.

> **Capital-safety warning**
>
> This service can submit on-chain transactions, place Binance orders, and
> move assets between a wallet and Binance. Every tracked pair configuration
> currently has `enable_action_execution: true`. Disable it in the selected
> pair file before a diagnostic start, and re-enable it only after checking
> addresses, network, balances, allowances, deposit routing, and policy files.

## Current scope

The repository contains one bot runtime and six tracked pair configurations:

| Pair | Network | Deposit token | Paired token | Binance pricing route |
| --- | --- | --- | --- | --- |
| `AVNTUSDC` | Base | USDC | AVNT | direct |
| `SUSDC` | Sonic | USDC | S | direct |
| `THEBNB` | BSC | BNB | THE | `THEUSDT` + `BNBUSDT` |
| `THEETH` | BSC | ETH | THE | `THEUSDT` + `ETHUSDT` |
| `THEUSDC` | BSC | USDC | THE | direct |
| `THEUSDT` | BSC | USDT | THE | direct |

All six configurations currently skip the volatility gate. The volatility and
TWAP components remain implemented and tested, but they are dormant unless a
pair sets `skip_vol_check` to `false`.

The capital manager is intentionally outside the bot's runtime boundary and
lives in a separate sibling repository. It has its own dependencies, tests,
configuration, and release lifecycle. The only shared contract is a small JSON
policy file. See
[Capital manager boundary](docs/capital-manager.md).

## How one iteration works

1. Reload the capital target and reconcile wallet capital when required.
2. Run pre-trade safety and state-recovery checks.
3. Read the pool price and Binance executable sell price.
4. Reject spreads below the configured discrepancy threshold.
5. Simulate the ICHI `deposit -> withdraw` cycle with a fixed test amount.
6. Scale the simulated PnL to the current wallet amount and subtract the last
   measured gas cost.
7. If the plan passes, deposit/withdraw on-chain and sell the paired output on
   Binance.
8. Record operational metrics and schedule the next iteration.

Planning and execution are separate by design. Domain planners are pure;
capital-moving effects live behind exchange and RPC ports. The detailed flow
is documented in [Trading runtime](docs/engineering/trading_logic.md).

## Local setup

Deployment uses Python 3.11. Create an isolated environment and install the
pinned dependencies:

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env
```

Fill `.env`, select a tracked configuration with the lowercase `pair` variable,
and verify that action execution is disabled for the first start:

```dotenv
pair=THEUSDT
```

Then run:

```bash
python main.py
```

Configuration loading is strict: the selected file must exist at
`configs/params_${pair}.json`; missing required fields and unknown extra fields
fail startup. Environment variables and every field are described in
[Configuration reference](docs/engineering/configuration.md).

## Verification

Run the complete suite before deployment:

```bash
pytest tests/
```

For a faster check of the pure entry and adapter planners:

```bash
pytest tests/test_plan_logic.py tests/test_binance_planner.py tests/test_rpc_planner.py
```

The test strategy and targeted suites are listed in
[Testing](docs/engineering/testing.md).

## Runtime files

Generated state does not belong in Git:

- `runtime/` — local logs and mutable process state;
- `trade_logs/` — optional per-trade CSV output;
- `artifacts/` — generated reports, charts, and research output;
- `/shared/capital_targets.json` — hot-reloaded capital policy in deployment;
- `/shared/deposit_ratio_checks.jsonl` — shared deposit-ratio observations.

See [Server operations](docs/operations.md) before restarting a live bot.

## Repository map

```text
main.py                 entry point
settings/               strict pair configuration loader
app/                    runtime shell, ports, orchestration, DTOs
domain/                 pure planners and immutable decision models
adapters/               Binance, EVM, market-data, config, observability
configs/                tracked per-pair runtime parameters
tests/                  unit and orchestration tests
scripts/                read-only operator utilities, not bot runtime
docs/                   operator and engineering documentation
```

Start with the [documentation index](docs/README.md).
