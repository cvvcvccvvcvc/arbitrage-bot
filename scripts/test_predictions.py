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
    python scripts/test_predictions.py --amount 100 --loop --interval 30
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


def _get_deposit_token_price_usd(cex):
    if cex.deposit_token_name in ['USDT', 'USDC']:
        return 1.0
    return cex.get_price(specific_symbol=f'{cex.deposit_token_name}USDT')


def _get_gas_token_price_usd(cex, network):
    if network == 'BSC':
        return cex.get_price(specific_symbol='BNBUSDT')
    if network == 'SONIC':
        return cex.get_price(specific_symbol='SUSDT')
    return cex.get_price(specific_symbol='ETHUSDT')


def _compute_scaled_pnl_usd_from_test_sim(
    sim_v2_test,
    test_amount,
    target_amount,
    binance_price,
    cex,
    gas_baseline_usd
):
    """
    Match the main-bot formula:
    1) compute pnl_pct on test amount
    2) scale pnl_pct to target amount (USD)
    """
    sell_paired_binance = sim_v2_test['paired_returned']
    get_deposit_binance = sell_paired_binance * binance_price
    deposit_left = sim_v2_test['deposit_returned'] + get_deposit_binance
    paired_left = sim_v2_test['paired_returned'] - sell_paired_binance
    total_value_left = deposit_left + paired_left * binance_price
    pnl = total_value_left - test_amount
    pnl_pct = pnl / test_amount if test_amount > 0 else 0.0

    deposit_price_usd = _get_deposit_token_price_usd(cex)
    pnl_usd_before_gas = pnl_pct * target_amount * deposit_price_usd
    pnl_usd_after_gas = pnl_usd_before_gas - gas_baseline_usd
    return pnl_usd_before_gas, pnl_usd_after_gas, pnl_pct


def _compute_observed_trade_gas_usd(trade_result, cex, network):
    """
    Compute gas total cost in USD from deposit+withdraw receipts (same idea as TradeLogger).
    """
    gas_deposit_used = trade_result.deposit_receipt["gasUsed"]
    gas_deposit_price = trade_result.deposit_receipt.get(
        "effectiveGasPrice", trade_result.deposit_receipt.get("gasPrice")
    )
    gas_withdraw_used = trade_result.withdraw_receipt["gasUsed"]
    gas_withdraw_price = trade_result.withdraw_receipt.get(
        "effectiveGasPrice", trade_result.withdraw_receipt.get("gasPrice")
    )
    gas_fee_total = (gas_deposit_used * gas_deposit_price + gas_withdraw_used * gas_withdraw_price) / 10**18
    gas_token_price = _get_gas_token_price_usd(cex, network)
    return gas_fee_total * gas_token_price


def _format_signed_usd(value):
    if value is None:
        return "N/A"
    abs_v = abs(value)
    if abs_v >= 100:
        return f"{value:+.2f}"
    if abs_v >= 1:
        return f"{value:+.4f}"
    if abs_v >= 0.01:
        return f"{value:+.6f}"
    return f"{value:+.8f}"


def _raw_discrepancy_pct(pool_price, binance_price):
    if pool_price <= 0:
        return 0.0
    return (binance_price / pool_price - 1) * 100


def _net_discrepancy_pct(pool_price, binance_price, taker_fee):
    if pool_price <= 0:
        return 0.0
    return (binance_price * (1 - taker_fee) / pool_price - 1) * 100


def main():
    parser = argparse.ArgumentParser(description="Test trade predictions vs reality")
    parser.add_argument("--amount", type=float, default=None,
                        help="Deposit amount (default: config test_deposit_token_amount)")
    parser.add_argument("--trades", type=int, default=3,
                        help="Number of trades (default: 3)")
    parser.add_argument("--interval", type=int, default=30,
                        help="Seconds between trades (default: 30)")
    parser.add_argument("--pnl-amount", type=float, default=None,
                        help="Notional amount in deposit token for potential P&L scaling (default: same as --amount)")
    parser.add_argument("--entry-threshold-pct", type=float, default=0.2,
                        help="Run simulations/trade only if profitable pool->Binance discrepancy (after fee) >= threshold in percent (default: 0.2)")
    parser.add_argument("--loop", action="store_true",
                        help="Run continuously (ignores --trades)")
    parser.add_argument("--no-binance", action="store_true",
                        help="Skip Binance price fetch")
    args = parser.parse_args()

    config = load_bot_config()
    trade_amount = args.amount or config.test_deposit_token_amount
    pnl_amount = args.pnl_amount if args.pnl_amount is not None else trade_amount

    rpc = rpcClient(config)

    # Binance setup (optional)
    cex = None
    if not args.no_binance:
        try:
            from infra.BinanceClient import BinanceClient
            cex = BinanceClient(config, timeout=10)
        except Exception as e:
            print(f"WARN: Binance init failed, continuing without Binance: {e}")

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
            simulate_full(rpc, trade_amount, balance_slot, supply_slot)
            v2_ok = True
            print("  v2 simulation OK")
        except Exception as e:
            print(f"  v2 simulation failed: {e}")

    print(f"\nPair: {config.paired_token_name}/{config.deposit_token_name}")
    print(f"Vault: {config.vault_address}")
    print(f"Trade amount: {trade_amount} {config.deposit_token_name}")
    print(f"P&L amount: {pnl_amount} {config.deposit_token_name}")
    if args.loop:
        print(f"Trades: loop mode, interval: {args.interval}s")
    else:
        print(f"Trades: {args.trades} successful executions, interval: {args.interval}s")
    print(f"Binance: {'on' if cex is not None else 'off'}")
    print(f"Entry threshold: {args.entry_threshold_pct:.4f}%")
    print("=" * 100)
    if args.entry_threshold_pct > 0 and cex is None:
        print(
            "ERROR: entry threshold check requires Binance price. "
            "Disable --no-binance or set --entry-threshold-pct 0."
        )
        return

    results = []
    last_gas_total_cost_usd = 0.0
    checks = 0
    executed_trades = 0
    while True:
        checks += 1
        if args.loop:
            print(f"\n--- Check {checks} ---")
        else:
            print(f"\n--- Check {checks} (executed {executed_trades}/{args.trades}) ---")
        ts = datetime.now().strftime("%H:%M:%S")

        # 1. Pre-trade readings
        spot = rpc.get_price()
        twap = get_twap_price(rpc, config.twap_period)
        binance_price = None
        if cex is not None:
            try:
                binance_price = cex.get_price()
            except Exception as e:
                print(f"  Binance price fetch failed: {e}")
                binance_price = None

        # Entry gate: run expensive simulation + test trade only on sufficient
        # profitable discrepancy between pool and Binance (after taker fee).
        if args.entry_threshold_pct > 0:
            if cex is None or binance_price is None:
                print("  SKIP: entry gate enabled but Binance price is unavailable")
                if args.loop or executed_trades < args.trades:
                    print(f"  Waiting {args.interval}s...")
                    time.sleep(args.interval)
                continue

            entry_raw_discrepancy = _raw_discrepancy_pct(spot, binance_price)
            entry_net_discrepancy = _net_discrepancy_pct(spot, binance_price, cex.taker_fee)
            print(
                f"[{ts}] ENTRY-CHECK  spot={spot:.6f}  "
                f"binance={binance_price:.6f}  "
                f"raw_discrepancy={entry_raw_discrepancy:+.4f}%  "
                f"net_discrepancy={entry_net_discrepancy:+.4f}%  "
                f"threshold={args.entry_threshold_pct:.4f}%"
            )
            if entry_net_discrepancy < args.entry_threshold_pct:
                print("  SKIP: discrepancy below threshold, no simulations/tx")
                if args.loop or executed_trades < args.trades:
                    print(f"  Waiting {args.interval}s...")
                    time.sleep(args.interval)
                continue

        # v1: analytical
        v1 = compute_realized_price(rpc, spot, twap)
        v1_price = v1['realized_price']

        # v2: eth_call simulation
        v2_price = None
        v2_sim = None
        if v2_ok:
            try:
                v2_sim = simulate_full(rpc, trade_amount, balance_slot, supply_slot)
                v2_price = v2_sim['realized_price']
            except Exception as e:
                print(f"  v2 failed: {e}")

        print(f"[{ts}] PRE-TRADE  spot={spot:.6f}  twap={twap:.6f}", end="")
        if binance_price is not None:
            print(f"  binance={binance_price:.6f}")
        else:
            print()
        print(f"  predictions:  v1_analytical={v1_price:.6f}  ", end="")
        if v2_price is not None:
            print(f"v2_ethcall={v2_price:.6f}")
        else:
            print("v2_ethcall=N/A")
        if binance_price is not None:
            disc_spot = (binance_price / spot - 1) * 100 if spot else 0.0
            disc_v1 = (binance_price / v1_price - 1) * 100 if v1_price else 0.0
            if v2_price is not None:
                disc_v2 = (binance_price / v2_price - 1) * 100 if v2_price else 0.0
                print(
                    f"  binance disc: vs_spot={disc_spot:+.4f}%  "
                    f"vs_v1={disc_v1:+.4f}%  vs_v2={disc_v2:+.4f}%"
                )
            else:
                print(
                    f"  binance disc: vs_spot={disc_spot:+.4f}%  "
                    f"vs_v1={disc_v1:+.4f}%  vs_v2=N/A"
                )

        # V2 diagnostics: calculate potential P&L in main-bot style:
        # test-trade pnl_pct -> scaled to target notional.
        sim_discrepancy_pct = None
        sim_pnl_usd_before_gas = None
        sim_pnl_usd_after_gas = None
        if cex is not None and binance_price is not None:
            if v2_sim is None:
                print("  potential P&L (v2): N/A (v2 simulation unavailable)")
            else:
                sim_raw_discrepancy_pct = _raw_discrepancy_pct(
                    v2_price,
                    binance_price
                )
                sim_discrepancy_pct = _net_discrepancy_pct(
                    v2_price,
                    binance_price,
                    cex.taker_fee
                )
                sim_pnl_usd_before_gas, sim_pnl_usd_after_gas, sim_pnl_pct = _compute_scaled_pnl_usd_from_test_sim(
                    sim_v2_test=v2_sim,
                    test_amount=trade_amount,
                    target_amount=pnl_amount,
                    binance_price=binance_price,
                    cex=cex,
                    gas_baseline_usd=last_gas_total_cost_usd
                )
                print(
                    f"  potential P&L (scaled): test_amount={trade_amount}  "
                    f"target_amount={pnl_amount}  pnl_pct={sim_pnl_pct:+.6%}"
                )
                print(
                    f"  potential P&L (v2, amount={pnl_amount}): "
                    f"gross=${_format_signed_usd(sim_pnl_usd_before_gas)}  "
                    f"after_gas=${_format_signed_usd(sim_pnl_usd_after_gas)}  "
                    f"(gas baseline ${last_gas_total_cost_usd:.4f})"
                )
                print(
                    f"  v2 simulated discrepancy vs Binance: "
                    f"raw={sim_raw_discrepancy_pct:+.4f}%  "
                    f"net={sim_discrepancy_pct:+.4f}%"
                )
                if sim_discrepancy_pct < 0:
                    print(
                        "  note: net discrepancy is negative for simulated test trade, "
                        "so expected P&L is negative"
                    )
                if trade_amount != pnl_amount:
                    print(
                        "  note: P&L is scaled from test-trade simulation "
                        "(main-bot style), without second full-size simulation"
                    )

        # 2. Execute real trade
        print(f"  Executing trade ({trade_amount} {config.deposit_token_name})...")
        try:
            trade_result = rpc.trade(trade_amount)
        except Exception as e:
            print(f"  TRADE FAILED: {e}")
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
        if binance_price is not None:
            disc_actual_raw = (binance_price / actual_price - 1) * 100 if actual_price else 0.0
            disc_actual_net = (
                (binance_price * (1 - cex.taker_fee) / actual_price - 1) * 100
                if actual_price else 0.0
            )
            print(
                f"  binance disc vs ACTUAL: raw={disc_actual_raw:+.4f}%  "
                f"net={disc_actual_net:+.4f}%"
            )
        if cex is not None:
            try:
                last_gas_total_cost_usd = _compute_observed_trade_gas_usd(
                    trade_result=trade_result,
                    cex=cex,
                    network=config.network
                )
                print(
                    f"  observed gas baseline for next checks: "
                    f"${last_gas_total_cost_usd:.4f}"
                )
            except Exception as e:
                print(f"  WARN: failed to update gas baseline: {e}")

        results.append({
            'spot': spot,
            'twap': twap,
            'binance': binance_price,
            'v1': v1_price,
            'v2': v2_price,
            'actual': actual_price,
            'v1_err': v1_err,
            'v2_err': v2_err,
            'sim_discrepancy': sim_discrepancy_pct,
            'sim_pnl_usd_after_gas': sim_pnl_usd_after_gas,
        })
        executed_trades += 1

        if not args.loop and executed_trades >= args.trades:
            break
        if args.loop or executed_trades < args.trades:
            print(f"  Waiting {args.interval}s...")
            time.sleep(args.interval)

    # Summary
    if results and not args.loop:
        print("\n" + "=" * 100)
        print("SUMMARY")
        print("=" * 100)
        print(f"{'#':>3} {'spot':>10} {'twap':>10} {'binance':>10} {'v1_pred':>10} {'v2_pred':>10} {'actual':>10} {'v1_err':>10} {'v2_err':>10} {'sim_pnl$':>10}")
        for j, r in enumerate(results):
            v2_str = f"{r['v2']:.6f}" if r['v2'] else "N/A"
            v2_err_str = f"{r['v2_err']:+.4f}%" if r['v2_err'] is not None else "N/A"
            binance_str = f"{r['binance']:.6f}" if r['binance'] is not None else "N/A"
            sim_pnl_str = _format_signed_usd(r['sim_pnl_usd_after_gas'])
            print(f"{j+1:>3} {r['spot']:>10.6f} {r['twap']:>10.6f} {binance_str:>10} {r['v1']:.6f} "
                  f"{v2_str:>10} {r['actual']:>10.6f} {r['v1_err']:>+10.4f}% {v2_err_str:>10} {sim_pnl_str:>10}")

        v1_errs = [r['v1_err'] for r in results]
        v2_errs = [r['v2_err'] for r in results if r['v2_err'] is not None]
        print(f"\nv1 avg error: {sum(v1_errs)/len(v1_errs):+.4f}%  "
              f"max: {max(v1_errs, key=abs):+.4f}%")
        if v2_errs:
            print(f"v2 avg error: {sum(v2_errs)/len(v2_errs):+.4f}%  "
                  f"max: {max(v2_errs, key=abs):+.4f}%")


if __name__ == "__main__":
    main()
