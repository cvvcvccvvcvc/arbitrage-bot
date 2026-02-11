# Python-Binance & Web3.py Reference

Documentation retrieved from Context7 on 2026-02-10.

- **python-binance**: `/sammchardy/python-binance` — Benchmark Score 82.3, 188 snippets
- **web3.py**: `/ethereum/web3.py` — Benchmark Score 92.2, 687 snippets

---

## Python-Binance

### Client Initialization

```python
from binance import Client, ThreadedWebsocketManager, ThreadedDepthCacheManager
client = Client(api_key, api_secret)
```

### Async Client

```python
from binance import AsyncClient, BinanceSocketManager

async def main():
    client = await AsyncClient.create('<api_key>', '<api_secret>')
    # ... do work ...
    await client.close_connection()
```

### Market Orders

```python
# Market buy
order = client.order_market_buy(symbol='BNBBTC', quantity=100)

# Market sell
order = client.order_market_sell(symbol='BNBBTC', quantity=100)

# Test order (does not execute)
order = client.create_test_order(
    symbol='BNBBTC',
    side=Client.SIDE_BUY,
    type=Client.ORDER_TYPE_MARKET,
    quantity=100)

# Create order through websockets (async)
order_ws = await client.ws_create_order(
    symbol="LTCUSDT", side="BUY", type="MARKET", quantity=0.1)
```

### Account & Balance

```python
# Get all symbol prices
prices = client.get_all_tickers()

# Get market depth / order book
depth = client.get_order_book(symbol='BNBBTC')

# Daily account snapshot (SPOT, MARGIN, or FUTURES)
# GET /sapi/v1/account/accountSnapshot?type=SPOT&limit=10
snapshot = client.get_account_snapshot(type='SPOT')
```

### Withdrawals & Deposits

```python
from binance.exceptions import BinanceAPIException

# Withdraw
try:
    result = client.withdraw(asset='ETH', address='<eth_address>', amount=100)
except BinanceAPIException as e:
    print(e)

# Fetch withdrawal history
withdraws = client.get_withdraw_history()
eth_withdraws = client.get_withdraw_history(coin='ETH')

# Get deposit address
address = client.get_deposit_address(coin='BTC')
```

### Transfers (Spot <-> Margin)

```python
# Spot to cross-margin
transaction = client.transfer_spot_to_margin(asset='BTC', amount='1.1')

# Cross-margin to spot
transaction = client.transfer_margin_to_spot(asset='BTC', amount='1.1')

# Spot to isolated margin
transaction = client.transfer_spot_to_isolated_margin(
    asset='BTC', symbol='ETHBTC', amount='1.1')

# Isolated margin to spot
transaction = client.transfer_isolated_margin_to_spot(
    asset='BTC', symbol='ETHBTC', amount='1.1')
```

### Futures

```
GET /fapi/v2/balance (HMAC SHA256) — Futures Account Balance V2
Note: python-binance may use v1 endpoint internally.
```

### WebSocket Streams

```python
import asyncio
from binance import AsyncClient, BinanceSocketManager

async def main():
    client = await AsyncClient.create('<api_key>', '<api_secret>')
    bm = BinanceSocketManager(client)

    # Trade socket
    ts = bm.trade_socket('BNBBTC')
    async with ts as tscm:
        while True:
            res = await tscm.recv()
            print(res)

    await client.close_connection()

asyncio.run(main())
```

#### User Data Stream (Spot)

```
POST /api/v3/userDataStream
Returns: { "listenKey": "someListenKeyGenerated" }
```

Establishes WebSocket for real-time user data: account updates, order updates, trade updates.

---

## Web3.py

### Provider Setup

```python
from web3 import Web3

# HTTP Provider
w3 = Web3(Web3.HTTPProvider('http://127.0.0.1:8545'))

# WebSocket Provider (async)
from web3 import AsyncWeb3, WebSocketProvider

async with AsyncWeb3(WebSocketProvider("wss://...")) as w3:
    # use w3
    pass
```

### Contract Interaction

```python
# Create contract object
contract = w3.eth.contract(address=contract_address, abi=contract_abi)

# Read (call) — no gas, no transaction
result = contract.functions.myFunction(42).call()

# Write (transact) — sends transaction
tx_hash = contract.functions.transfer(recipient, amount).transact({
    'from': sender
})
```

### Build, Sign & Send Transaction

```python
# Build transaction dict from contract function
tx = contract.functions.increment(5).build_transaction({
    'nonce': w3.eth.get_transaction_count('0xF5...'),
    'maxFeePerGas': 2000000000,
    'maxPriorityFeePerGas': 1000000000,
})

# Sign transaction
signed_tx = account.sign_transaction(tx)

# Send raw signed transaction
tx_hash = w3.eth.send_raw_transaction(signed_tx.raw_transaction)
print(f"Transaction sent: {tx_hash.hex()}")

# Wait for receipt
receipt = w3.eth.wait_for_transaction_receipt(tx_hash)
print(f"Effective gas price: {w3.from_wei(receipt['effectiveGasPrice'], 'gwei')} Gwei")
```

### Gas Estimation

```python
# Estimate gas for a contract function call
gas_estimate = contract.functions.transfer(recipient, amount).estimate_gas({
    'from': sender
})
print(f"Estimated gas: {gas_estimate}")

# Calculate cost in ETH
gas_price = w3.eth.gas_price
cost = gas_estimate * gas_price
print(f"Estimated cost: {w3.from_wei(cost, 'ether')} ETH")

# Send with 10% buffer
tx_hash = contract.functions.transfer(recipient, amount).transact({
    'from': sender,
    'gas': int(gas_estimate * 1.1)
})
```

#### Plain ETH Transfer Gas Estimation

```python
tx = {
    'from': sender,
    'to': recipient,
    'value': w3.to_wei(1, 'ether')
}
gas_estimate = w3.eth.estimate_gas(tx)
safe_gas = int(gas_estimate * 1.1)

tx['gas'] = safe_gas
tx['gasPrice'] = w3.eth.gas_price
tx['nonce'] = w3.eth.get_transaction_count(sender)
tx_hash = w3.eth.send_transaction(tx)
```

### Contract Events

#### From Transaction Receipt

```python
tx_hash = contract.functions.transfer(recipient, amount).transact({'from': sender})
receipt = w3.eth.wait_for_transaction_receipt(tx_hash)

transfer_events = contract.events.Transfer.process_receipt(receipt)
for event in transfer_events:
    print(f"From: {event['args']['from']}")
    print(f"To: {event['args']['to']}")
    print(f"Value: {event['args']['value']}")
```

#### Event Filters

```python
# Create filter for Transfer events from a specific address
transfer_filter = contract.events.Transfer.create_filter(
    from_block="0x0",
    argument_filters={'from': alice}
)
new_transfers = transfer_filter.get_new_entries()
```

### Async WebSocket Subscriptions

```python
import asyncio
from web3 import AsyncWeb3, WebSocketProvider
from eth_abi.abi import decode

async def subscribe_to_transfer_events():
    async with AsyncWeb3(WebSocketProvider("wss://...")) as w3:
        transfer_event_topic = w3.keccak(text="Transfer(address,address,uint256)")
        filter_params = {
            "address": WETH_ADDRESS,
            "topics": [transfer_event_topic],
        }
        subscription_id = await w3.eth.subscribe("logs", filter_params)

        async for payload in w3.socket.process_subscriptions():
            if payload['id'] == subscription_id:
                result = payload["result"]
                from_addr = decode(["address"], result["topics"][1])[0]
                to_addr = decode(["address"], result["topics"][2])[0]
                amount = decode(["uint256"], result["data"])[0]
                print(f"{w3.from_wei(amount, 'ether')} WETH: {from_addr} -> {to_addr}")
```

### Subscription Manager (Multiple Subscriptions)

```python
from web3 import AsyncWeb3, AsyncIPCProvider
from web3.utils.subscriptions import (
    NewHeadsSubscription, PendingTxSubscription, LogsSubscription
)

async def new_heads_handler(handler_context):
    header = handler_context.result
    print(f"New block: {header}")

async def sub_manager():
    w3 = await AsyncWeb3(AsyncIPCProvider(LOCAL_IPC))

    weth_contract = w3.eth.contract(address=WETH_ADDRESS, abi=WETH_ABI)
    transfer_event = weth_contract.events.Transfer()

    await w3.subscription_manager.subscribe([
        NewHeadsSubscription(label="new-heads", handler=new_heads_handler),
        PendingTxSubscription(label="pending-tx", full_transactions=True, handler=...),
        LogsSubscription(
            label="WETH transfers",
            address=weth_contract.address,
            topics=[transfer_event.topic],
            handler=log_handler,
            handler_context={"transfer_event": transfer_event},
        ),
    ])
```

### Deploy Contract

```python
ExampleContract = w3.eth.contract(abi=abi, bytecode=bytecode)
tx_hash = ExampleContract.constructor().transact()
tx_receipt = w3.eth.wait_for_transaction_receipt(tx_hash)
contract_address = tx_receipt.contractAddress
```
