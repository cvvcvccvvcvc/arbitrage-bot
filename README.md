# Arbitrage bot

Python service that opens paired exposure through an ICHI vault cycle
(`deposit -> withdraw`) and sells the paired token on Binance Spot. Entry is
not based on the displayed spread alone: the bot simulates the exact amount
planned for execution, values the paired output using Binance pricing (depth
and account commissions for direct pairs), subtracts gas and any configured
latency reserve, and only then decides whether to trade.

> **Capital-safety warning**
>
> This service can submit on-chain transactions, place Binance orders, and
> move assets between a wallet and Binance. Every tracked pair configuration
> currently has `enable_action_execution: true`. Disable it in the selected
> pair file before a diagnostic start, and re-enable it only after checking
> addresses, network, balances, allowances, deposit routing, and policy files.
> This flag blocks the main vault trade only: capital sync and pre-trade
> recovery can still move funds, including the initial reset during startup. A
> diagnostic environment must also use credentials, wallets, and policy state
> that cannot affect production capital.

## Current scope

The repository contains one bot runtime and six tracked pair configurations:

| Pair | Network | Deposit token | Paired token | Binance pricing route |
| --- | --- | --- | --- | --- |
| `AVNTUSDC` | Base | USDC | AVNT | direct |
| `SUSDC` | Sonic | USDC | S | best of `SUSDC` and `SUSDT` + `USDCUSDT` |
| `THEBNB` | BSC | BNB | THE | `THEUSDT` + `BNBUSDT` |
| `THEETH` | BSC | ETH | THE | `THEUSDT` + `ETHUSDT` |
| `THEUSDC` | BSC | USDC | THE | direct |
| `THEUSDT` | BSC | USDT | THE | direct |

All six configurations currently skip the volatility gate. The volatility and
TWAP components remain implemented and tested, but they are dormant unless a
pair sets `skip_vol_check` to `false`.

The capital manager lives in the sibling `capital-manager` repository with its
own dependencies, tests, and release lifecycle. The manager-owned interface is
documented in its
[capital policy contract](../capital-manager/docs/capital-policy-contract.md).

## How one iteration works

1. Reload the capital target and reconcile wallet capital when required.
2. Run pre-trade safety and state-recovery checks.
3. Read the pool price and a cheap Binance price prefilter.
4. Reject spreads below the configured discrepancy threshold.
5. For Sonic USDC→S, choose a size locally from vault inventory, current depth,
   free Spot S, and exchange limits; other pairs resolve their configured size.
6. Simulate the selected ICHI `deposit -> withdraw` cycle exactly once and
   value its output after Binance fees and depth,
   then subtract the last measured gas cost and configured latency reserve.
7. If the plan passes, deposit/withdraw on-chain and sell the paired output on
   Binance.
8. Record operational metrics and schedule the next iteration.

Planning and execution are separate by design. Domain planners are pure;
capital-moving effects live behind exchange and RPC ports. The detailed flow
is documented in [Trading runtime](docs/trading_logic.md).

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

Before the first run, set `ACTION_STATE_PATH` and `OPERATIONAL_JOURNAL_PATH` in
`.env` to absolute paths in an existing persistent directory. Bots sharing
funds must use the same action-state file and may share the SQLite journal.
See [action-state recovery](docs/operations.md#unresolved-action-recovery); a
missing setting intentionally prevents startup.

Configuration loading is strict: the selected file must exist at
`configs/params_${pair}.json`; missing required fields and unknown extra fields
fail startup. Environment variables and every field are described in
[Configuration reference](docs/configuration.md).

## Verification

Run the complete suite before deployment:

```bash
pytest tests/
```

The default `docker build` also runs this suite in a required Python 3.11 test
stage before it can produce the final runtime image.

For a faster check of entry planning and its economic calculations:

```bash
pytest tests/test_plan_logic.py tests/test_market_sell_quote_planner.py tests/test_volatility_metrics_planner.py tests/test_trade_plan_orchestrator.py
```

The test strategy and targeted suites are listed in
[Testing](docs/testing.md).

## Runtime files

Generated state does not belong in Git:

- `runtime/` — local logs and mutable process state;
- `trade_logs/` — optional per-trade CSV output;
- `artifacts/` — generated reports, charts, and research output;
- `/shared/capital_targets.json` — hot-reloaded capital policy in deployment;
- `/shared/deposit_ratio_checks.jsonl` — shared deposit-ratio observations.

See [Server operations](docs/operations.md) before restarting a live bot.

## Documentation

- [Architecture](docs/architecture.md) owns placement, dependencies, ports,
  typed boundaries, and compatibility rules.
- [Trading runtime](docs/trading_logic.md) owns loop order, gates, recovery,
  planning, and execution state transitions.
- [Configuration](docs/configuration.md), [Exchange](docs/exchange.md), and
  [On-chain](docs/onchain.md) own their respective external contracts.
- [Server operations](docs/operations.md) owns deployment, diagnostics,
  mutable files, stop/restart, and rollback; [Testing](docs/testing.md) owns
  verification strategy.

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

Coding-agent navigation and document ownership are in [AGENTS.md](AGENTS.md).
