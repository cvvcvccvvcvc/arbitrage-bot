#!/usr/bin/env python3
"""
Execute 3 real test trades and compare actual realized price against
the two prediction methods:
  v1 (analytical): share-pricing math from spot/twap gap
  v2 (eth_call):   simulated deposit+withdraw via state overrides

Usage:
    python scripts/test_predictions.py
    python scripts/test_predictions.py --amount 0.0001
    python scripts/test_predictions.py --trades 5 --interval 60
"""
import argparse
import sys
import os
import time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import load_bot_config
from infra.rpcClient import rpcClient
from loguru import logger

# Keep rpcClient logs visible (trade receipts, etc.)
logger.remove()
logger.add(sys.stderr, level="DEBUG", format="{time:HH:mm:ss} | {message}")

# Import prediction functions from our scripts
from scripts.simulate_price import get_twap_price, compute_realized_price
from scripts.simulate_price_v2 import (
    simulate_full, find_total_supply_slot,
)


def main():
    parser = argparse.ArgumentParser(description="Test trade predictions vs reality")
    parser.add_argument("--amount", type=float, default=None,
                        help="Deposit amount (default: config test_deposit_token_amount)")
    parser.add_argument("--trades", type=int, default=3,
                        help="Number of trades (default: 3)")
    parser.add_argument("--interval", type=int, default=30,
                        help="Seconds between trades (default: 30)")
    args = parser.parse_args()

    config = load_bot_config()
    deposit_amount = args.amount or config.test_deposit_token_amount

    rpc = rpcClient(config)

    # Discover v2 storage layout once
    print("Discovering vault storage layout for v2 simulation...")
    current_supply = rpc.vault_contract.functions.totalSupply().call()
    supply_slot = find_total_supply_slot(rpc.w3, rpc.vault_address, current_supply)
    if supply_slot is None:
        print("WARN: Could not find totalSupply slot, v2 predictions will be skipped")
    balance_slot = (supply_slot - 2) if supply_slot is not None else None
    if supply_slot is not None:
        print(f"  totalSupply slot={supply_slot}, _balances slot={balance_slot}")

    # Verify v2 works
    v2_ok = False
    if supply_slot is not None:
        try:
            simulate_full(rpc, deposit_amount, balance_slot, supply_slot)
            v2_ok = True
            print("  v2 simulation OK")
        except Exception as e:
            print(f"  v2 simulation failed: {e}")

    print(f"\nPair: {config.paired_token_name}/{config.deposit_token_name}")
    print(f"Vault: {config.vault_address}")
    print(f"Deposit: {deposit_amount} {config.deposit_token_name}")
    print(f"Trades: {args.trades}, interval: {args.interval}s")
    print("=" * 100)

    results = []

    for i in range(args.trades):
        print(f"\n--- Trade {i+1}/{args.trades} ---")
        ts = datetime.now().strftime("%H:%M:%S")

        # 1. Pre-trade readings
        spot = rpc.get_price()
        twap = get_twap_price(rpc, config.twap_period)

        # v1: analytical
        v1 = compute_realized_price(rpc, spot, twap)
        v1_price = v1['realized_price']

        # v2: eth_call simulation
        v2_price = None
        if v2_ok:
            try:
                v2 = simulate_full(rpc, deposit_amount, balance_slot, supply_slot)
                v2_price = v2['realized_price']
            except Exception as e:
                print(f"  v2 failed: {e}")

        print(f"[{ts}] PRE-TRADE  spot={spot:.6f}  twap={twap:.6f}")
        print(f"  predictions:  v1_analytical={v1_price:.6f}  ", end="")
        if v2_price is not None:
            print(f"v2_ethcall={v2_price:.6f}")
        else:
            print("v2_ethcall=N/A")

        # 2. Execute real trade
        print(f"  Executing trade ({deposit_amount} {config.deposit_token_name})...")
        try:
            trade_result = rpc.trade(deposit_amount)
        except Exception as e:
            print(f"  TRADE FAILED: {e}")
            if i < args.trades - 1:
                print(f"  Waiting {args.interval}s before next attempt...")
                time.sleep(args.interval)
            continue

        actual_price = trade_result.realized_price

        # 3. Compare
        v1_err = (v1_price / actual_price - 1) * 100
        v2_err = (v2_price / actual_price - 1) * 100 if v2_price else None

        print(f"  ACTUAL realized={actual_price:.6f}")
        print(f"  v1 error: {v1_err:+.4f}%  ", end="")
        if v2_err is not None:
            print(f"v2 error: {v2_err:+.4f}%")
        else:
            print("v2 error: N/A")

        results.append({
            'spot': spot,
            'twap': twap,
            'v1': v1_price,
            'v2': v2_price,
            'actual': actual_price,
            'v1_err': v1_err,
            'v2_err': v2_err,
        })

        if i < args.trades - 1:
            print(f"  Waiting {args.interval}s...")
            time.sleep(args.interval)

    # Summary
    if results:
        print("\n" + "=" * 100)
        print("SUMMARY")
        print("=" * 100)
        print(f"{'#':>3} {'spot':>10} {'twap':>10} {'v1_pred':>10} {'v2_pred':>10} {'actual':>10} {'v1_err':>10} {'v2_err':>10}")
        for j, r in enumerate(results):
            v2_str = f"{r['v2']:.6f}" if r['v2'] else "N/A"
            v2_err_str = f"{r['v2_err']:+.4f}%" if r['v2_err'] is not None else "N/A"
            print(f"{j+1:>3} {r['spot']:>10.6f} {r['twap']:>10.6f} {r['v1']:.6f} "
                  f"{v2_str:>10} {r['actual']:>10.6f} {r['v1_err']:>+10.4f}% {v2_err_str:>10}")

        v1_errs = [r['v1_err'] for r in results]
        v2_errs = [r['v2_err'] for r in results if r['v2_err'] is not None]
        print(f"\nv1 avg error: {sum(v1_errs)/len(v1_errs):+.4f}%  "
              f"max: {max(v1_errs, key=abs):+.4f}%")
        if v2_errs:
            print(f"v2 avg error: {sum(v2_errs)/len(v2_errs):+.4f}%  "
                  f"max: {max(v2_errs, key=abs):+.4f}%")


if __name__ == "__main__":
    main()
