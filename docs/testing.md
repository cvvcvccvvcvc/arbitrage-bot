# Testing

Read this before changing runtime code, configuration, dependencies, or tests.
This document owns test design and interpretation of release evidence;
[server operations](operations.md#preflight) owns deployment and live checks.
Use the [task map](../AGENTS.md#task-map) for the production owner and focused
tests. Test collection owns the suite count.

## Baseline and current limits

```bash
pytest tests/
```

Run the affected focused tests and this complete suite after runtime changes.
Documentation-only changes require checking local links/anchors, referenced
paths and symbols, and `git diff --check`; run runtime tests only when resolving
a disputed behavior or explicitly auditing the suite.

Use Python 3.11 and install `requirements-dev.txt` as described in
[local setup](../README.md#local-setup). Vendor modules are the installed real
packages; shared setup no longer replaces them. Missing dependencies must fail
collection, not activate substitutes.

The normal suite includes these connected checks without an opt-in flag:

| Check | Evidence and boundary |
| --- | --- |
| [Runtime startup](../tests/test_runtime_startup.py) | Every tracked pair, real config/dotenv/Web3/Binance constructors and ABI reads, initial reset, loop entry and signal-driven shutdown. Controlled unfunded responses deliberately defer storage discovery; no funded vault execution or live configuration validity is established. |
| [Trade workflow](../tests/test_trade_workflow.py) | Real `ArbBot` glue and trade/rebalance/sell services: delayed credit, absent credit, insufficient credit and stop. Checks exact base units, asset/effect order, remaining balances and success logging. A terminal partial `THEUSDC` fill preserves the residual, then a fresh real `THEUSDT` cleanup owner observes and sells it through another real order executor. RPC and HTTP responses remain controlled external boundaries. |
| [Vault workflow](../tests/test_vault_workflow.py) | Real RPC construction, tracked ABIs, signed transactions, inclusion waits and output decoding. Checks token orientation, exact base units, delayed LP/balances, reverted transactions, missing receipts and nonce conflicts after external execution. Fresh RPC plus real LP recovery preserves external balances and avoids a second unwind. Synthetic RPC responses do not execute contract bytecode or establish full-bot restart safety. |
| [Order transport](../tests/test_binance_executor.py) | Real Binance SDK builds and signs the order request; the adapter parses complete BUY/SELL fills and propagates rejection/unknown-status errors. Separate parser regressions distinguish requested and executed quantities. HTTP responses are synthetic. |
| [Routed recovery](../tests/test_binance_market_sell_route.py) | A terminal partial second leg leaves confirmed BNB and residual USDT. A fresh Binance action owner plus real capital-sync planning buys the missing BNB from that USDT, withdraws it and requests wrapped-native synchronization. Vendor responses and destination credit remain controlled. |
| [Price stream](../tests/test_binance_price_stream.py) | Real queue, callback consumer and thread cleanup; installed SDK interface constrains the substitute manager. No actual WebSocket connection is made. |
| [Isolation](../tests/test_test_isolation.py) | Fresh pytest processes prove synthetic environment values, real library imports, disabled ambient dotenv loading and failure on caught network attempts during collection or tests. |
| [Durable action barrier](../tests/test_action_guard.py) | Real SDK requests with persisted identities before effects; lost responses, pending fills, rejection and mismatched identity; fresh owners cannot sell, withdraw, broadcast or start the bot while unresolved. An accepted wrapped-native withdrawal stays blocked until destination confirmation. Separate processes exercise crash persistence and live locks. Storage failure prevents submission. Operator resolution verifies identity/locking, not external financial truth. |
| [Release artifact](../tests/test_release_artifact.py) | The default final Docker target structurally depends on the complete test stage, while tests and test dependencies remain outside the runtime stage. A real image build is still required to execute and validate that stage. |

[conftest.py](../tests/conftest.py) denies Python Internet socket connections,
datagram sends and DNS lookups from collection through test teardown. A caught
attempt still fails the session. Local socket creation/binding and asyncio's
Unix socketpair remain available. This is an accident guard, not an OS firewall:
native extensions and non-pytest subprocesses need their own isolation. Never
launch an external live-capital command from an offline test.

[pytest.ini](../pytest.ini) requires `pytest-timeout` and bounds each test to
30 seconds of wall time, including setup/cleanup. This catches a stuck real
loop; virtual time still governs workflow deadlines. A timeout is a failed check,
not permission to rerun until green or increase the limit without diagnosis.

Keep these limits accurate when extending the suite. A documented requirement
for a test is not evidence that the test or an automated release gate exists.

## Choosing evidence for a change

Before implementation, state the observable behavior, the failure that matters,
and the smallest boundary where it is visible. Derive expected results from the
requirement, owning contract, or a small independent calculation; do not compute
expectations by calling the production planner under test.

| Change | Required evidence |
| --- | --- |
| Bug fix | Reproduce the triggering state; demonstrate failure on the defective behavior for the intended assertion, then success after the fix. An import/setup error is not a reproduced regression. |
| New or changed decision | Acceptance, refusal, equality and adjacent meaningful boundaries; relevant invalid/empty inputs. Include the resulting effect or prohibited effect when the decision controls money. |
| Behavior-preserving refactor | Preserve observable amounts, assets, effect order and results. Exercise real producer and consumer together when a component boundary changes. Compare old/new behavior on fixed inputs where existing assertions cannot establish preservation. |
| Monetary workflow or recovery | Successful completion, relevant failure stage, residual inventory and next permitted action. Cover partial or unknown execution separately from confirmed rejection. |
| Adapter, ABI, SDK or dependency | Exact requests and parsed results with realistic payloads; real-library checks for affected encoding, signatures or SDK contracts. Replacing the changed library cannot validate it. |
| Configuration, composition or entry point | Load affected tracked configurations and connect changed constructors/callbacks. Cover invalid wiring before effects. A loader-only test does not validate composition. |
| Time, streams, files or logging | Relevant deadline/stop behavior, malformed/stale input, cleanup and failure propagation. Assert metrics/schema and disabled output behavior, not only file presence; exercise concurrent append when changing shared logging. |
| Compatibility removal | Find consumers with `rg`; exercise intentional retained behavior and changed wiring. Do not preserve an accidental behavior merely because an old test records it. |

Use existing tests when they prove the property; do not add a test for every
method or duplicate a timeout test under a new name. A narrow fix normally needs
a regression at its owner; add connected coverage if the defect crosses a
boundary. Parameterize meaningful variants rather than all combinations. Review
related pair families when shared code changes: direct/routed trading,
stable/non-stable deposits, and native/wrapped flows.

When code and intended contract disagree, identify the discrepancy. Do not weaken
assertions, mock failures away, or declare unsafe behavior correct to retain a
green suite. Fixing newly exposed behavior is a distinct scope decision; do not
silently change trading policy during a test-only task.

## Test boundaries

- **Planner:** immutable inputs and real calculations; assert action, reason and
  quantities. Keep these independent of network/runtime setup.
- **Component:** real owner with strict collaborators outside the tested boundary.
  Callback substitution suits an orchestrator unit test, but does not prove the
  actual callback implementation works with that owner.
- **Connected workflow:** real collaborating services with controlled external
  responses. For trade execution, connect `TradeExecutionOrchestrator`,
  `TradeExecutionActionService`, `ExchangeSellPlanExecutor` and
  `RebalanceActionService`; include `ArbBot` glue when checking callback wiring
  or application of returned state. Do not stub collaborators inside the
  interaction the test claims to cover.
- **Adapter contract:** actual adapter and real relevant libraries against a
  controlled provider/transport. Check request arguments, encoding, decoding and
  error mapping. Small sanitized response fixtures retain relevant IDs,
  statuses, fills, fees and missing-field cases, with their source recorded.
- **Startup:** real configuration loading and runtime composition in a clean
  process with installed production dependencies and controlled external I/O.
  Include initial reset, bounded loop entry and shutdown at the claimed boundary.
  A patched reset or `ArbBot.__new__` test is not startup evidence.

State the boundary in a test/module description when it could be misleading.
A workflow test substituting `RpcPort.trade` proves application coordination,
not `deposit -> LP confirmation -> withdraw`, signing, receipts or ABI behavior.
Those belong to the [on-chain adapter](onchain.md). Likewise, substituting
`market_sell` leaves the [exchange adapter](exchange.md) untested. Keep adapter
cases separate rather than building a universal exchange or chain simulator.

Retain adapter checks for units, nonce retry, revert/status, slot readiness,
decoded outputs, routing, step-size/min-notional and reserve boundaries where
affected. Useful examples include [exact RPC amounts](../tests/test_rpc_amount_conversion.py),
[prohibited sends](../tests/test_tx_sender.py), and
[virtual-time waits](../tests/test_bot_sell_execution_plan.py). Reuse relevant
patterns without inheriting permissive mocks or incidental call order.

## Assertions for monetary behavior

Check exact asset, destination, network, side, amount, operation count and
financially significant order at the effect boundary. Use integer base units
for chain amounts and exact decimal expectations for exchange precision. Use
float tolerances only where justified by the unit/rounding contract; a broad
tolerance can hide a fee or rounding error.

Also assert terminal state, reason, residual inventory and prohibited actions.
Individual `assert_called_once_with` checks do not establish cross-component
ordering; use a small shared effect log when ordering matters. Do not constrain
harmless read counts or private helper ordering.

| External outcome | What the test must distinguish |
| --- | --- |
| Rejected before execution | No completed effect; any retry follows the documented policy. |
| Submitted but pending | A receipt/withdrawal ID or submission flag alone does not establish credited funds or a completed sale. |
| Partial fill or later-leg failure | Requested and executed amounts differ; track the remaining asset and completed portion. Specify allowed dust/rounding before declaring the whole operation successful. |
| Executed but response lost | Model both the completed effect and the client error. Do not assume nothing happened or invent confirmation unavailable through the real API. |
| Stop or restart between effects | Preserve completed external effects. A stop cannot undo submission; a new runtime has lost the old in-memory state. |

Binance documents that timeout/5xx responses can leave execution status unknown;
see its [REST API error contract](https://developers.binance.com/en/docs/products/spot/rest-api).
Test confirmed rejection and unknown execution separately when checking retries.

Distinguish the sell executor's split sale from the exchange adapter's route
through an intermediate asset. A failure after the first action needs a separate
residual-asset assertion in each owner.

For recovery, `balance_state="changed"` proves a state transition, not recovery.
Exercise the next relevant orchestration with external balances reflecting prior
actions. A restart test constructs a fresh runtime while preserving external
effects. Do not claim duplicate-action prevention without exercising actual
reconciliation; current restart limitations belong to
[operations](operations.md#stop-restart-and-rollback).

## Fixtures, time and isolation

- Use production result dataclasses and small explicit fakes. Constrain mock
  interfaces and configure results explicitly; default truthy/mock attributes
  must not stand in for financial success.
- A connected fixture needs only relevant balances, submitted effects, credit
  time and an effect log. Drive balances by actions or simulated time; extra
  reads must not consume a future credit. Use ordered response scripts only when
  successive responses are themselves the behavior under test.
- Reject unexpected effects and assert recorded fixture violations after
  execution too: production error handlers can catch exceptions from a fake.
  Verify the expected terminal outcome and required effects were reached.
- Advance virtual time in injected waits; retain polling/deadline logic. Cover
  arrival, timeout and stop where relevant, plus policy heartbeats where required
  by the workflow. Bound steps/process lifetime so a broken clock cannot hang
  the test. Do not combine no-op sleeps with a real-time deadline.
- Reuse existing scheduler/clock injection first. Change production seams only
  for a specific test; do not refactor every clock or add runtime testing flags
  in advance. Test real stream/thread shutdown separately with bounded
  synchronization rather than arbitrary sleeps.
- Use temporary policy/log paths and synthetic credentials. Prevent production
  `.env` discovery, inherited credentials and shared-state access before adapter
  construction. Stop threads and restore patches even after failure.
- New real-library/process tests must deny unintended outbound access before
  imports/constructors can perform I/O; allow only controlled test endpoints
  where needed. Apply isolation in child processes too. A requests-only patch
  does not cover every RPC/WebSocket transport; pytest's
  [scoped patching guidance](https://docs.pytest.org/en/stable/how-to/monkeypatch.html)
  describes the narrower mechanism. Do not rely on `enable_action_execution`.
- Keep substitutions at the tested boundary: patch a provider response or
  transport, not `sys.modules`. The startup test uses only its explicit temporary
  dotenv file when checking real dotenv loading. Never enable ambient discovery
  or reuse live credentials to make a constructor pass.

Keep ordinary tests under `tests/` and reuse its import-path setup; standalone
unittest entry points retain their own bootstrap. Do not reorganize the suite,
create a scenario language or add a large dependency merely to add a test layer.
Keep live-capital scripts outside pytest. Small reviewed synthetic/sanitized
fixtures may be versioned; raw logs, secrets, mutable state, recordings and
generated reports stay out of Git.

## Checking test strength

For a regression, failure on the original defect is primary sensitivity evidence.
For a new critical assertion without a reproducer, selectively try a plausible
defect in an isolated disposable copy: wrong amount/asset, removed wait or
duplicate send. Require the intended financial assertion to fail, not setup.
Do not mutate a shared checkout or require a project-wide mutation framework.

Coverage can locate unexecuted branches; it does not validate expected results,
real libraries or all state sequences. Do not use a percentage, test count,
repeated green runs or a long-running bot as the release criterion. Use generated
cases for a specific invariant, such as rounding or thresholds; start with
readable boundary examples. Each incident should leave a minimal regression at
the layer that can reproduce it.

## Release evidence

### Release boundary

The connected checks close the identified startup, partial-fill and
transfer-wait safety gaps at controlled external boundaries. The default
`runtime` Docker target depends on `pytest tests/` under Python 3.11 and cannot
be produced when the suite fails; test dependencies/files stay in the test
stage. Build the exact candidate image on the release host before deployment.

Automatic continuation after a retained withdrawal or another unknown external
outcome is intentionally unsupported. The safe behavior is a blocked restart
and the [operator procedure](operations.md#unresolved-action-recovery); tests
prove the block and exact-identity confirmation, not remote financial truth.

Unknown-outcome recovery intentionally stops for operator reconciliation rather
than guessing from balances or automatically replacing an order. If automatic
reconciliation becomes necessary, test original-identity lookup, pending and
missing/failed lookups, concurrent ownership and accounting exactly once before
allowing it to clear the barrier. Current tests do not claim that behavior.

These are focused contract/workflow checks, not a request for an exchange
simulator or week-long soak test. Add cases for a concrete failure boundary;
do not multiply all scenarios across every pair or build a scenario framework.

### Interpreting a run

Report candidate revision/worktree state, commands, exit results and runtime
environment. Separate execution from inspection. A local interpreter or
substituted-library run does not validate the production image.

For release-relevant changes, address affected decision rules, cross-component
behavior, external contracts and startup as applicable. If a necessary check
does not exist or cannot run, report the gap; do not translate the remaining
green checks into a claim that deployment was validated.

The deployment runtime is defined by [Dockerfile](../Dockerfile) and pinned
[requirements](../requirements.txt). Its final target inherits the same runtime
base as the mandatory test stage and copies only a passed marker from that stage,
forcing the suite without adding test tools to production. Build the identified
artifact and deploy that immutable image; changed dependencies, source or a
rebuild afterward invalidate the evidence.
The [operations preflight](operations.md#preflight) owns release procedure.
Additional acceptance checks must enter the release command/pipeline when
implemented; prose or an optional command does not create an automatic blocker.
Failed, skipped or unexecuted required checks must not become release success;
rerunning until green is not a fix for a nondeterministic test.

Offline tests cannot establish current live permissions, addresses, allowances,
liquidity, network behavior or external contract changes, nor guarantee profit.
Use operator checks for those facts. This does not justify testing ordinary code
regressions with production funds or calling the action-disabled runtime safe.
