# Documentation index

This page separates current operating and engineering guidance from migration
history and research. If a historical note conflicts with a current guide, the
current guide wins. If a guide conflicts with executable behavior, code and
tests are authoritative and the guide should be corrected.

## Start here

| Need | Document |
| --- | --- |
| Understand what the service does and run it locally | [Project README](../README.md) |
| Restart or deploy a live bot | [Server operations](operations.md) |
| Choose and validate configuration | [Configuration reference](../agent_docs/configuration.md) |
| Understand module ownership and dependency direction | [Architecture](../agent_docs/architecture.md) |
| Follow one iteration from checks to execution | [Trading runtime](../agent_docs/trading_logic.md) |
| Work on Binance integration | [Exchange adapter](../agent_docs/exchange.md) |
| Work on EVM integration and transaction safety | [On-chain adapter](../agent_docs/onchain.md) |
| Add or select tests | [Testing](../agent_docs/testing.md) |
| Decide where a new module belongs | [Module placement](../agent_docs/module_placement.md) |
| Integrate with the external capital manager | [Capital manager boundary](capital-manager.md) |

## Sources of truth

Documentation has one owner per subject:

- `README.md` — product scope, first run, top-level warnings;
- `docs/operations.md` — live deployment, mutable files, preflight, rollback;
- `agent_docs/configuration.md` — environment variables and every configuration
  group;
- `agent_docs/architecture.md` — layers, dependencies, ownership;
- `agent_docs/trading_logic.md` — runtime ordering and state transitions;
- `agent_docs/exchange.md` and `agent_docs/onchain.md` — adapter contracts and
  failure semantics;
- `agent_docs/testing.md` — verification strategy and commands;
- `docs/capital-manager.md` — cross-service contract and repository boundary.

Other documents should link to these rather than restating them.

## Historical implementation records

These files explain completed refactors. They are useful when tracing old names
or design decisions, but they do not define the current architecture:

- [Binance plan/action refactor](binance_plan_action_refactor.md)
- [RPC plan/action refactor](rpc_plan_action_refactor.md)
- [python-binance and web3.py notes](python-binance-and-web3py.md)

## Research

Research documents describe a dataset and methodology at a point in time. They
must not be treated as live configuration or runtime guarantees:

- [ICHI ALM re-analysis, 2026-07-08](ichi_reanalysis_20260708.md)

Generated inputs and outputs belong under ignored `artifacts/`; exploratory
notebooks belong under `notebooks/` with outputs cleared before commit.

## Maintenance rules

- Update docs in the same change when an interface, configuration field,
  workflow order, failure policy, or operator action changes.
- Use concrete module paths and exact commands; avoid aspirational descriptions.
- State dangerous defaults and pair-specific exceptions explicitly.
- Add a date to snapshots and research findings, not to timeless architecture.
- Archive a superseded design note instead of letting it compete with the
  current guide.
