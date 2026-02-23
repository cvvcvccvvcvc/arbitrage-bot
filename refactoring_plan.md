# Refactoring Plan (Current)

This document is the active high-level roadmap after Binance and RPC plan/action refactors.

Detailed status documents:

- `docs/binance_plan_action_refactor.md`
- `docs/rpc_plan_action_refactor.md`

## Completed Foundations

1. Exchange adapter split into read/action/planner/executor/gateway modules.
2. RPC adapter split into read/planner/action-executor/tx-sender/simulation modules.
3. `ArbBot` typed against `ExchangePort` and `RpcPort` contracts.
4. Typed DTOs introduced for exchange and RPC action results.
5. Significant planner and orchestrator test coverage added.

## Current Priority Backlog

1. Reduce orchestrator size in `app/bot.py` by extracting operational services:
- pre-trade checks service
- reserve/capital sync service
- gas top-up service

2. Remove compatibility shims after callers migrate:
- legacy alias modules and properties
- fallback branches for old method names

3. Tighten architectural boundaries:
- keep pure decision logic in planners
- keep transport logic in gateways/senders only
- keep app layer dependent on ports/protocols

4. Improve test contract quality:
- protocol conformance tests for `RpcPort` and `ExchangePort`
- scenario tests around edge operational flows (timeouts, partial balances, RPC lag)

## Constraints

- No behavior drift without explicit approval.
- Keep action code minimal and observable.
- Prefer typed contracts over ad-hoc dict payloads.
