# Documentation index

This directory contains the current operating and engineering guidance for the
bot. If a guide conflicts with executable behavior, code and tests are
authoritative and the guide should be corrected in the same change.

## Start here

| Need | Document |
| --- | --- |
| Understand what the service does and run it locally | [Project README](../README.md) |
| Restart or deploy a live bot | [Server operations](operations.md) |
| Choose and validate configuration | [Configuration reference](engineering/configuration.md) |
| Understand module ownership and dependency direction | [Architecture](engineering/architecture.md) |
| Follow one iteration from checks to execution | [Trading runtime](engineering/trading_logic.md) |
| Work on Binance integration | [Exchange adapter](engineering/exchange.md) |
| Work on EVM integration and transaction safety | [On-chain adapter](engineering/onchain.md) |
| Add or select tests | [Testing](engineering/testing.md) |
| Decide where a new module belongs | [Architecture § Module placement](engineering/architecture.md#module-placement) |
| Integrate with the external capital manager | [Capital policy contract](../../capital-manager/docs/capital-policy-contract.md) |

## Sources of truth

Documentation has one owner per subject:

- `README.md` — product scope, first run, top-level warnings;
- `docs/operations.md` — live deployment, mutable files, preflight, rollback;
- `docs/engineering/configuration.md` — environment variables and every configuration
  group;
- `docs/engineering/architecture.md` — layers, dependencies, ownership;
- `docs/engineering/trading_logic.md` — runtime ordering and state transitions;
- `docs/engineering/exchange.md` and `docs/engineering/onchain.md` — adapter contracts and
  failure semantics;
- `docs/engineering/testing.md` — verification strategy and commands;
- `../capital-manager/docs/capital-policy-contract.md` — manager-owned shared-file contract.

Other documents should link to these rather than restating them.

## Maintenance rules

- Update docs in the same change when an interface, configuration field,
  workflow order, failure policy, or operator action changes.
- Use concrete module paths and exact commands; avoid aspirational descriptions.
- State dangerous defaults and pair-specific exceptions explicitly.
- Remove superseded design notes after their durable decisions are reflected in
  the canonical guide and Git history preserves the old record.
