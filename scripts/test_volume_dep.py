#!/usr/bin/env python3
"""
Test volume-dependence of vault tax with real trades at different deposit sizes.

Executes one trade per amount, compares realized prices and vault tax %.

Usage:
    python scripts/test_volume_dep.py
    python scripts/test_volume_dep.py --amounts 0.000001 0.001 0.01 0.05
"""
import argparse
import sys
import os
import time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from settings.bot_config import load_bot_config
from adapters.chain.evm.rpcClient import rpcClient
from loguru import logger

logger.remove()
logger.add(sys.stderr, level="DEBUG", format="{time:HH:mm:ss} | {message}")

from scripts.simulate_price_v2 import (
    simulate_full, find_total_supply_slot, get_twap_price,
)


def main():
    parser = argparse.ArgumentParser(description="Test volume-dependence of vault tax")
    parser.add_argument("--amounts", type=float, nargs="+",
                        default=[1e-6, 1e-3, 1e-2],
                        help="Deposit amounts to test (default: 1e-6 1e-3 1e-2)")
    parser.add_argument("--interval", type=int, default=2,
                        help="Seconds between trades (default: 30)")
    args = parser.parse_args()

    config = load_bot_config()
    rpc = rpcClient(config)

    # v2 setup
    current_supply = rpc.vault_contract.functions.totalSupply().call()
    supply_slot = find_total_supply_slot(rpc.w3, rpc.vault_address, current_supply)
    balance_slot = (supply_slot - 2) if supply_slot is not None else None

    print(f"Pair: {config.paired_token_name}/{config.deposit_token_name}")
    print(f"Vault: {config.vault_address}")
    print(f"Amounts: {args.amounts}")
    print("=" * 110)

    results = []

    for i, amount in enumerate(args.amounts):
        print(f"\n--- Trade {i+1}/{len(args.amounts)}  amount={amount} {config.deposit_token_name} ---")

        spot = rpc.get_price()
        twap = get_twap_price(rpc, config.twap_period)

        # v2 prediction
        v2_price = None
        if balance_slot is not None:
            try:
                v2 = simulate_full(rpc, amount, balance_slot, supply_slot)
                v2_price = v2['realized_price']
            except Exception as e:
                print(f"  v2 sim failed: {e}")

        print(f"  spot={spot:.6f}  twap={twap:.6f}  v2_pred={v2_price:.6f}" if v2_price else
              f"  spot={spot:.6f}  twap={twap:.6f}  v2_pred=N/A")

        # Real trade
        print(f"  Executing trade...")
        try:
            trade = rpc.trade(amount)
        except Exception as e:
            print(f"  TRADE FAILED: {e}")
            if i < len(args.amounts) - 1:
                time.sleep(args.interval)
            continue

        actual = trade.realized_price
        tax_actual = (actual / spot - 1) * 100
        tax_v2 = (v2_price / spot - 1) * 100 if v2_price else None

        print(f"  ACTUAL realized={actual:.6f}  vault_tax={tax_actual:+.3f}%")
        if v2_price:
            print(f"  V2     realized={v2_price:.6f}  vault_tax={tax_v2:+.3f}%  "
                  f"error={((v2_price / actual - 1) * 100):+.4f}%")

        results.append({
            'amount': amount,
            'spot': spot,
            'twap': twap,
            'actual': actual,
            'v2': v2_price,
            'tax': tax_actual,
        })

        if i < len(args.amounts) - 1:
            print(f"  Waiting {args.interval}s...")
            time.sleep(args.interval)

    # Summary
    if results:
        print("\n" + "=" * 110)
        print("SUMMARY: Volume-dependence of vault tax")
        print("=" * 110)
        print(f"{'Amount':>12} {'Spot':>10} {'Actual':>10} {'V2 Pred':>10} {'Tax %':>10} {'V2 Err %':>10}")
        for r in results:
            v2_str = f"{r['v2']:.6f}" if r['v2'] else "N/A"
            v2_err = f"{((r['v2'] / r['actual'] - 1) * 100):+.4f}%" if r['v2'] else "N/A"
            print(f"{r['amount']:>12.6f} {r['spot']:>10.6f} {r['actual']:>10.6f} "
                  f"{v2_str:>10} {r['tax']:>+10.3f}% {v2_err:>10}")

        if len(results) > 1:
            print(f"\nTax range: {min(r['tax'] for r in results):+.3f}% .. {max(r['tax'] for r in results):+.3f}%")


if __name__ == "__main__":
    main()
