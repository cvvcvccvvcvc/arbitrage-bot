# Capital manager boundary

## Decision

`capital_manager` is a separate operational service, not a bot feature and not a
long-lived branch of this repository. Its preferred destination is a separate
repository with its own release, credentials, tests, deployment, monitoring,
and rollback lifecycle.

The bot and manager communicate only through explicit files in a shared runtime
volume. They must not share Python imports, in-memory state, database internals,
or release cadence.

## Current transition state

`scripts/capital_manager.py` and its tests remain in this repository as legacy
transition/reference material. The bot does not import the script, and the
Docker build context excludes `scripts/`. Do not grow new manager behavior in
the bot codebase. Changes required for extraction should preserve the file
contract first, then happen in the future manager repository.

This separation is intentionally not represented by another branch. A branch
would keep ownership, deployment, and history coupled and would eventually
drift from the running bot.

## Ownership

| Concern | Capital manager | Bot |
| --- | --- | --- |
| calculate portfolio allocation | owns | does not know how |
| write capital target policy | single writer | read-only consumer |
| validate global portfolio limits | owns | does not infer them |
| reconcile one bot wallet with its target | does not execute | owns through capital sync |
| submit strategy trades | never | owns |
| append deposit-ratio observations | may consume | owns producer side |
| handle malformed/missing policy | publish/alert | retain last valid target and warn |

The manager chooses desired allocation. Each bot remains responsible for the
actual transfer mechanics, chain/exchange reserves, deadband, and local failure
state.

## Outbound policy contract

Default path:

```text
/shared/capital_targets.json
```

Bot override:

```text
CAPITAL_TARGETS_PATH=/another/path/capital_targets.json
```

Current schema:

```json
{
  "AVNTUSDC": 1000,
  "SUSDC": 750,
  "THEBNB": 4000,
  "THEETH": 4000,
  "THEUSDC": 1083,
  "THEUSDT": 1083
}
```

Contract rules:

- the root is one JSON object;
- keys are exact `BotConfig.symbol` strings;
- values are finite, non-negative JSON numbers expressed as target USD;
- omitted symbol means “no new value for this bot”, not zero;
- any different numeric value is applied; there is no minimum percentage
  change;
- zero is an explicit target and causes the bot to reconcile positive wallet
  deposit balance back toward Binance;
- unknown keys are ignored by bots that do not use them;
- the bot retains its last valid in-memory target when the file/key/value is
  invalid or unavailable.

The JSON object has no embedded schema version today. An incompatible future
format should use a new path or a coordinated versioned contract rather than
silently changing the root shape.

## Publication protocol

There must be one active writer. The manager should:

1. calculate the complete next object in memory;
2. validate keys and finite non-negative values;
3. write a temporary file in the same filesystem/directory;
4. flush file data and, where supported, sync it;
5. atomically replace `capital_targets.json`;
6. retain/log the previous and new policy plus a calculation timestamp;
7. alert when publication or freshness checks fail.

Writing in place is not allowed because readers can observe truncated or
partially serialized JSON. A rename across filesystems is not guaranteed
atomic, so the temporary file must live beside the target.

File permissions should allow the manager to replace the policy and bots to
read it, without granting bots write access. Backup/restore tooling must also
preserve ownership.

## Bot read and reconciliation behavior

Each `ArbBot` constructs `FileCapitalPolicyReader` with the pair symbol,
configured `max_deposit_amnt` as fallback, and an internal check interval of
zero. The top-level step therefore checks file modification on every iteration.

When a changed target is applied, capital reconciliation runs immediately.
Without a change it runs no more often than once per 1,200 seconds. The local
planner compares wallet deposit-token value with the target and configured
deadband:

- above target plus deadband: send excess to Binance;
- below target minus deadband: withdraw the deficit from Binance;
- inside the band: skip;
- zero target and positive wallet balance: send the balance to Binance.

This split is important: the manager never decides transaction quantities in
token base units and never submits the transfer. It supplies a USD target; the
bot resolves token price, reserves, and executable action locally.

## Optional inbound telemetry

Bots can append deposit-ratio observations to:

```text
/shared/deposit_ratio_checks.jsonl
```

or `DEPOSIT_RATIO_CHECKS_PATH`. Each line is a standalone JSON object containing
timestamp, symbol, ratio, threshold, vault values, relevant price, and the
current local capital target.

The manager may consume this as input, but the file is telemetry rather than a
command channel:

- multiple bots append under file locking;
- a logging failure does not stop a bot;
- records may therefore be delayed or missing;
- consumers must tolerate an incomplete final line after a host/filesystem
  failure;
- allocation logic must enforce freshness limits before trusting a record.

If this telemetry becomes business-critical or high-volume, it should move to a
proper store/queue under a versioned contract rather than expanding the JSONL
format indefinitely.

## Failure semantics

| Failure | Bot behavior | Manager/operator responsibility |
| --- | --- | --- |
| policy file absent at bot start | configured `max_deposit_amnt` remains target | publish/restore correct policy before live start |
| malformed/partial JSON | last valid target remains | atomic republish and alert |
| selected symbol absent | existing target remains | verify symbol inventory and policy completeness |
| invalid or negative value | update rejected | validation bug; do not retry unchanged data blindly |
| manager unavailable | bots continue with last valid targets | alert on policy age; decide whether to stop bots |
| bot unavailable | manager may still publish | allocation must account for stale/offline bot state |
| target zero | bot attempts wallet drain toward Binance | use only intentionally; stop process for a no-action emergency |
| shared volume unavailable | policy update and ratio telemetry stop | restore mount; reconcile before restart |

Failing to read a new policy is fail-static, not fail-closed: a bot can continue
with the previous target. External monitoring of policy age and bot activity is
therefore required.

## Extraction acceptance criteria

The separate manager repository is ready when it has:

- a documented copy of this contract and compatibility tests using bot-like
  fixtures;
- atomic publication with one-writer enforcement;
- strict validation of symbols, numeric finiteness, non-negativity, and total
  portfolio limits;
- dry-run output that does not publish;
- independent secrets and least-privilege accounts;
- image/version identification, health reporting, alerts, and rollback;
- tests for missing/stale telemetry and partially failed data sources;
- an operator runbook for restore and emergency stop;
- no import dependency on this repository.

Until those criteria are met, treat `scripts/capital_manager.py` as transitional
and avoid coupling new bot behavior to it.
