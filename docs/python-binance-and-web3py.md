# python-binance and Web3.py notes (historical supplement)

> These notes capture vendor-library usage at the time of the plan/action
> refactor. They are retained for implementation history. Current contracts and
> failure semantics live in [Exchange adapter](../agent_docs/exchange.md) and
> [On-chain adapter](../agent_docs/onchain.md).

This repository uses both libraries through adapter wrappers rather than directly from `app/bot.py`.

## How This Repo Uses `python-binance`

### Wrapper Layers

- Transport wrapper: `adapters/exchange/binance/binance_gateway.py`
- Effectful order execution: `adapters/exchange/binance/binance_executor.py`
- Read/action orchestration: `adapters/exchange/binance/binance_read_service.py`, `adapters/exchange/binance/binance_action_service.py`

### Main API Calls Used

- `get_trade_fee`
- `get_symbol_ticker`
- `get_asset_balance`
- `futures_position_information`
- `get_symbol_info`
- `create_order`
- `withdraw`

### Order Semantics in Current Code

- SELL base asset: market order uses `quantity`
- BUY base with quote asset: market order uses `quoteOrderQty`
- Request shape is planned in pure module: `adapters/exchange/binance/planner.py`

## How This Repo Uses `web3.py`

### Wrapper Layers

- Read side: `adapters/chain/evm/rpc_read_service.py`
- Trade execution: `adapters/chain/evm/rpc_trade_executor.py`
- Wallet transfer execution: `adapters/chain/evm/rpc_wallet_transfer_executor.py`
- Tx transport: `adapters/chain/evm/tx_sender.py`
- Simulation: `adapters/chain/evm/rpc_simulation_service.py`

### Main RPC Patterns Used

- Contract reads: `.functions.<fn>().call()`
- State-changing tx: build -> estimate gas -> sign -> send raw tx -> wait for receipt
- Pool price derivation from `globalState().call()[0]` (`sqrtPriceX96` style)
- Event decoding from receipt logs (`Transfer(address,address,uint256)`)

### Tx Safety in Current Code

- Retries nonce conflicts with mempool check
- Treats `already known` / `already exists` as already-broadcast success path
- Uses fallback gas only for non-revert estimation failures
- Raises on explicit contract revert and failed receipt status

## Quick Snippets

### Python-Binance Client

```python
from binance import Client
client = Client(api_key, api_secret)
order = client.create_order(symbol="THEUSDC", side="SELL", type="MARKET", quantity="10")
```

### Web3 Provider + Contract

```python
from web3 import Web3
w3 = Web3(Web3.HTTPProvider(rpc_url))
contract = w3.eth.contract(address=address, abi=abi)
value = contract.functions.someView().call()
```

### Build/Sign/Send (Conceptual)

```python
tx = func.build_transaction({
    "from": sender,
    "nonce": w3.eth.get_transaction_count(sender, "pending"),
    "chainId": chain_id,
    "gasPrice": w3.eth.gas_price,
})
```

In this repository, this logic is centralized in `adapters/chain/evm/tx_sender.py`.

## Why Wrappers Matter

The wrappers isolate vendor API details and keep plan/action boundaries testable:

- planners stay pure and deterministic
- executors remain thin and effectful
- app orchestration depends on ports instead of vendor SDK calls
