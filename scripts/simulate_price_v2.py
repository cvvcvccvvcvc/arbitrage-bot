#!/usr/bin/env python3
"""
Simulate vault deposit→withdraw using eth_call to get true realized price.

Strategy:
  1. deposit().call()  → get shares (simulated, no TX)
  2. withdraw(shares).call() with state overrides  → get (amount0, amount1)

The withdraw needs state overrides because we don't actually hold the shares.
We inject _balances[address] = shares and _totalSupply += shares via stateDiff.

Usage:
    python scripts/simulate_price_v2.py
    python scripts/simulate_price_v2.py --loop --interval 30
    python scripts/simulate_price_v2.py --no-binance
"""
import argparse
import sys
import os
import time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from web3 import Web3
from eth_abi import encode as abi_encode
from settings.bot_config import load_bot_config
from adapters.chain.evm.rpcClient import rpcClient
from loguru import logger

logger.remove()
logger.add(sys.stderr, level="WARNING")


def find_balance_slot(w3, vault_address, known_holder, known_balance, max_slot=20):
    """
    Brute-force find which slot the ERC20 _balances mapping lives at.
    Tries slots 0..max_slot, computes keccak(abi.encode(holder, slot)),
    reads storage, and checks if it matches known_balance.
    """
    for slot in range(max_slot):
        key = abi_encode(['address', 'uint256'], [known_holder, slot])
        storage_slot = Web3.keccak(key)
        value = w3.eth.get_storage_at(vault_address, storage_slot)
        stored = int.from_bytes(value, 'big')
        if stored == known_balance:
            return slot
    return None


def find_total_supply_slot(w3, vault_address, known_supply, max_slot=20):
    """
    Brute-force find which slot totalSupply lives at.
    """
    for slot in range(max_slot):
        value = w3.eth.get_storage_at(vault_address, slot)
        stored = int.from_bytes(value, 'big')
        if stored == known_supply and stored > 0:
            return slot
    return None


def compute_balance_storage_key(address, mapping_slot):
    """Compute storage key for _balances[address] given the mapping slot."""
    key = abi_encode(['address', 'uint256'], [address, mapping_slot])
    return Web3.keccak(key)


def get_twap_price(rpc, twap_period):
    """Compute TWAP price from pool oracle."""
    tick_cumulatives, _, _, _ = rpc.pool_contract.functions.getTimepoints(
        [twap_period, 0]
    ).call()
    twap_tick = (tick_cumulatives[1] - tick_cumulatives[0]) / twap_period
    raw_price = 1.0001 ** twap_tick
    decimal_adj = 10 ** (rpc.paired_token_decimals - rpc.deposit_token_decimals)
    if rpc.t0_deposit:
        return (1 / raw_price) * decimal_adj
    else:
        return raw_price * decimal_adj


def simulate_full(rpc, deposit_amount, balance_slot, supply_slot, deposit_state_override=None):
    """
    Full deposit→withdraw simulation via two eth_calls.
    Returns realized price from actual contract withdrawal math.
    """
    amount_wei = int(deposit_amount * 10 ** rpc.deposit_token_decimals)

    # Step 1: simulate deposit → shares
    if rpc.t0_deposit:
        deposit_fn = rpc.vault_contract.functions.deposit(
            amount_wei, 0, rpc.MY_ADDRESS
        )
    else:
        deposit_fn = rpc.vault_contract.functions.deposit(
            0, amount_wei, rpc.MY_ADDRESS
        )

    if deposit_state_override:
        shares = deposit_fn.call({'from': rpc.MY_ADDRESS}, state_override=deposit_state_override)
    else:
        shares = deposit_fn.call({'from': rpc.MY_ADDRESS})

    # Step 2: simulate withdraw with state overrides
    current_supply = rpc.vault_contract.functions.totalSupply().call()
    new_supply = current_supply + shares

    balance_key = compute_balance_storage_key(rpc.MY_ADDRESS, balance_slot)

    # Keys and values must be 0x-prefixed 32-byte hex
    balance_key_hex = '0x' + balance_key.hex()
    shares_hex = '0x' + shares.to_bytes(32, 'big').hex()
    supply_slot_hex = '0x' + supply_slot.to_bytes(32, 'big').hex()
    supply_hex = '0x' + new_supply.to_bytes(32, 'big').hex()

    state_override = {
        rpc.vault_address: {
            'stateDiff': {
                balance_key_hex: shares_hex,
                supply_slot_hex: supply_hex,
            }
        }
    }

    amount0, amount1 = rpc.vault_contract.functions.withdraw(
        shares, rpc.MY_ADDRESS
    ).call(
        {'from': rpc.MY_ADDRESS},
        state_override=state_override,
    )

    if rpc.t0_deposit:
        deposit_returned = amount0
        paired_returned = amount1
    else:
        deposit_returned = amount1
        paired_returned = amount0

    deposit_returned_h = deposit_returned / 10 ** rpc.deposit_token_decimals
    paired_returned_h = paired_returned / 10 ** rpc.paired_token_decimals

    net_cost = deposit_amount - deposit_returned_h
    realized_price = net_cost / paired_returned_h if paired_returned_h > 0 else float('inf')

    return {
        'realized_price': realized_price,
        'shares': shares,
        'deposit_returned': deposit_returned_h,
        'paired_returned': paired_returned_h,
    }


def print_reading(spot, twap, sim, binance):
    ts = datetime.now().strftime("%H:%M:%S")
    realized = sim['realized_price']
    vault_tax = (realized / spot - 1) * 100 if spot else 0

    parts = [
        f"[{ts}]",
        f"spot={spot:.6f}",
        f"twap={twap:.6f}",
        f"realized={realized:.6f}",
    ]

    if binance is not None:
        disc_spot = (binance / spot - 1) * 100 if spot else 0
        disc_realized = (binance / realized - 1) * 100 if realized else 0
        parts.append(f"binance={binance:.6f}")
        parts.append(
            f"| vault_tax={vault_tax:+.3f}%"
            f"  disc_vs_spot={disc_spot:+.3f}%"
            f"  disc_vs_realized={disc_realized:+.3f}%"
        )
    else:
        parts.append(f"| vault_tax={vault_tax:+.3f}%")

    print(" ".join(parts))


def main():
    parser = argparse.ArgumentParser(description="Simulate vault realized price (v2: full deposit+withdraw)")
    parser.add_argument("--amount", type=float, default=None,
                        help="Deposit amount (default: config test_deposit_token_amount)")
    parser.add_argument("--loop", action="store_true", help="Run continuously")
    parser.add_argument("--interval", type=int, default=30,
                        help="Seconds between readings in loop mode (default: 30)")
    parser.add_argument("--no-binance", action="store_true",
                        help="Skip Binance price fetch")
    args = parser.parse_args()

    config = load_bot_config()
    deposit_amount = args.amount or config.test_deposit_token_amount

    rpc = rpcClient(config)

    # Discover storage layout
    print("Discovering vault storage layout...")
    current_supply = rpc.vault_contract.functions.totalSupply().call()

    supply_slot = find_total_supply_slot(rpc.w3, rpc.vault_address, current_supply)
    if supply_slot is None:
        print("ERROR: Could not find totalSupply storage slot", file=sys.stderr)
        sys.exit(1)
    print(f"  totalSupply at slot {supply_slot} (value: {current_supply})")

    # For balance slot: we need a known holder with non-zero balance.
    # Try finding one from vault events, or use a heuristic.
    # Common layout: _balances is at (supply_slot - 2) for OZ ERC20
    balance_slot = supply_slot - 2
    print(f"  _balances mapping assumed at slot {balance_slot}")

    # Verify by doing a test withdraw call
    print(f"\nPair: {config.paired_token_name}/{config.deposit_token_name}  "
          f"Vault: {config.vault_address}  "
          f"Deposit: {deposit_amount} {config.deposit_token_name}")

    try:
        sim = simulate_full(rpc, deposit_amount, balance_slot, supply_slot)
        print(f"  Test simulation OK: realized={sim['realized_price']:.6f}")
    except Exception as e:
        print(f"  Test simulation FAILED: {e}", file=sys.stderr)
        print(f"  Trying other balance slots...", file=sys.stderr)
        found = False
        for try_slot in range(20):
            if try_slot == balance_slot:
                continue
            try:
                sim = simulate_full(rpc, deposit_amount, try_slot, supply_slot)
                balance_slot = try_slot
                print(f"  Found working balance slot: {try_slot}")
                found = True
                break
            except Exception:
                continue
        if not found:
            print("ERROR: Could not find working storage layout for state override", file=sys.stderr)
            sys.exit(1)

    print()

    # Binance setup
    cex = None
    binance_price = None
    if not args.no_binance:
        try:
            from adapters.exchange.binance.binance_trading_service import BinanceTradingService
            cex = BinanceTradingService(config, timeout=10)
            binance_price = cex.get_price()
        except Exception as e:
            print(f"  [warn] Binance init failed: {e}", file=sys.stderr)

    while True:
        try:
            spot = rpc.get_price()
            twap = get_twap_price(rpc, config.twap_period)
            sim = simulate_full(rpc, deposit_amount, balance_slot, supply_slot)

            if cex is not None:
                try:
                    binance_price = cex.get_price()
                except Exception:
                    pass

            print_reading(spot, twap, sim, binance_price)

        except Exception as e:
            print(f"  [error] {e}", file=sys.stderr)

        if not args.loop:
            break
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
