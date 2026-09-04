# Testing

Read this when adding tests, choosing evidence for a change, or updating a
legacy characterization contract. Test collection owns the suite count.

## Baseline

```bash
pytest tests/
```

The normal suite is isolated from live Binance and RPC systems. Runtime behavior
changes require the focused tests from the `AGENTS.md` task map and then the
complete suite. Documentation-only changes require link and formatting checks,
not runtime tests.

## Test layers

- **Planner:** pass immutable inputs and assert the exact action, reason,
  quantities, thresholds, equality boundary, and invalid/zero behavior.
- **Orchestrator:** inject strict callbacks or fakes and assert order,
  short-circuiting, state transitions, and whether an action was reached.
- **Action/adapter:** use fake gateways, contracts, clients, senders, and typed
  results to assert effect order and failure mapping without live systems.
- **Characterization:** preserve intentional legacy behavior around `ArbBot`,
  wiring, caches, and aliases. For an intentional change, replace the old
  assertion with the desired documented contract.

Test doubles must fail on unexpected effects. A permissive mock can hide a
plan/action boundary regression.

## Minimum evidence

| Change | Assert |
| --- | --- |
| planner rule | accept/skip, exact reason, equality and both sides, invalid input |
| orchestrator order | call sequence, early return, action not reached, state flags |
| Binance order | side, route, step-size floor, minimum notional, typed fills |
| withdrawal or transfer | address, network, amount, reserve, no-op, failure |
| EVM transaction | base units, nonce retry, revert, receipt status, timeout |
| vault simulation | slot readiness, failure rejection, decoded outputs |
| configuration | loader result and every tracked pair affected |
| logging | schema, disabled mode, concurrent append, failure isolation |
| compatibility removal | `rg` for consumers plus focused characterization tests |

## Conventions

- `tests/conftest.py` configures the project import path for pytest; individual
  pytest modules do not repeat it. Standalone unittest entry points retain
  their own bootstrap.
- Prefer small explicit fakes over patching vendor internals.
- Use production dataclasses in fixtures so contract changes fail loudly.
- Assert action and reason, not only truthiness.
- Inject clocks, waits, and stop callbacks; do not sleep in tests.
- Use integer base units in RPC-facing fixtures and show human conversions.
- Never require `.env`, keys, funded accounts, or network access in the suite.
- Keep live-capital scripts outside pytest.

## Before deployment

Tests cannot verify live addresses, chain identity, Binance routing, balances,
or allowances. After a green suite, follow the read-only and action-disabled
preflight in [Server operations](operations.md).
