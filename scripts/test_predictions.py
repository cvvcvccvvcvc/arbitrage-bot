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

from settings.bot_config import load_bot_config
from adapters.chain.evm.rpcClient import rpcClient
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


def _effective_sell_price(binance_price, taker_fee):
    return binance_price * (1 - taker_fee)


def _compute_trade_pnl(deposit_returned, paired_returned, trade_amount, sell_price):
    """
    Compute test-trade PnL in deposit-token units at a provided sell price.
    """
    sell_value = paired_returned * sell_price
    total_value_left = deposit_returned + sell_value
    pnl = total_value_left - trade_amount
    pnl_pct = pnl / trade_amount if trade_amount > 0 else 0.0
    return pnl, pnl_pct


def _scale_pnl_to_usd(pnl_pct, target_amount, deposit_price_usd, gas_usd):
    pnl_usd_before_gas = pnl_pct * target_amount * deposit_price_usd
    pnl_usd_after_gas = pnl_usd_before_gas - gas_usd
    return pnl_usd_before_gas, pnl_usd_after_gas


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


def _discrepancy_pct(base_price, compare_price):
    if base_price <= 0:
        return 0.0
    return (compare_price / base_price - 1) * 100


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
            from adapters.exchange.binance.binance_trading_service import BinanceTradingService
            cex = BinanceTradingService(config, timeout=10)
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
        stop_after_iteration = False
        ts = datetime.now().strftime("%H:%M:%S")
        if args.loop:
            print(f"\n=== CHECK {checks} [{ts}] ===")
        else:
            print(f"\n=== CHECK {checks} [{ts}] (executed {executed_trades}/{args.trades}) ===")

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

        binance_sell_price_net = None
        if cex is not None and binance_price is not None:
            binance_sell_price_net = _effective_sell_price(binance_price, cex.taker_fee)

        deposit_token_price_usd = None
        if cex is not None:
            try:
                deposit_token_price_usd = _get_deposit_token_price_usd(cex)
            except Exception as e:
                print(f"  WARN: failed to fetch deposit token USD price: {e}")

        print("[MARKET]")
        print(f"  spot={spot:.6f}  twap={twap:.6f}")
        if binance_price is not None and binance_sell_price_net is not None:
            print(
                f"  binance_net_sell={binance_sell_price_net:.6f}  "
                f"taker_fee={cex.taker_fee:.6%}"
            )
        else:
            print("  binance=unavailable")

        # Entry gate: run expensive simulation + test trade only on sufficient
        # profitable discrepancy between pool and Binance (after taker fee).
        if args.entry_threshold_pct > 0:
            print("[ENTRY GATE]")
            if cex is None or binance_sell_price_net is None:
                print("  SKIP: entry gate enabled but Binance net sell price is unavailable")
                if args.loop or executed_trades < args.trades:
                    print(f"  Waiting {args.interval}s...")
                    time.sleep(args.interval)
                continue

            entry_net_discrepancy = _discrepancy_pct(spot, binance_sell_price_net)
            print(
                f"  net_discrepancy_vs_spot={entry_net_discrepancy:+.4f}%  "
                f"threshold={args.entry_threshold_pct:.4f}%"
            )
            if entry_net_discrepancy < args.entry_threshold_pct:
                print("  SKIP: net discrepancy below threshold, no simulation/trade")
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

        print("[PREDICTIONS]")
        print(f"  v1_analytical={v1_price:.6f}", end="")
        if v2_price is not None:
            print(f"  v2_ethcall={v2_price:.6f}")
        else:
            print("  v2_ethcall=N/A")

        if binance_sell_price_net is not None:
            disc_spot = _discrepancy_pct(spot, binance_sell_price_net)
            disc_v1 = _discrepancy_pct(v1_price, binance_sell_price_net)
            if v2_price is not None:
                disc_v2 = _discrepancy_pct(v2_price, binance_sell_price_net)
                print(
                    f"  net_discrepancy: vs_spot={disc_spot:+.4f}%  "
                    f"vs_v1={disc_v1:+.4f}%  vs_v2={disc_v2:+.4f}%"
                )
            else:
                print(
                    f"  net_discrepancy: vs_spot={disc_spot:+.4f}%  "
                    f"vs_v1={disc_v1:+.4f}%  vs_v2=N/A"
                )

        # V2 diagnostics: calculate potential P&L in main-bot style:
        # test-trade pnl_pct -> scaled to target notional.
        sim_discrepancy_pct = None
        sim_pnl_usd_before_gas = None
        sim_pnl_usd_after_gas = None
        sim_pnl_pct = None
        if cex is not None and binance_sell_price_net is not None:
            print("[SIMULATION PNL]")
            if v2_sim is None:
                print("  N/A: v2 simulation unavailable")
            else:
                sim_discrepancy_pct = _discrepancy_pct(
                    v2_price,
                    binance_sell_price_net
                )
                _, sim_pnl_pct = _compute_trade_pnl(
                    deposit_returned=v2_sim['deposit_returned'],
                    paired_returned=v2_sim['paired_returned'],
                    trade_amount=trade_amount,
                    sell_price=binance_sell_price_net
                )
                print(
                    f"  net_discrepancy_vs_binance={sim_discrepancy_pct:+.4f}%  "
                    f"sim_pnl_pct={sim_pnl_pct:+.6%}"
                )
                if deposit_token_price_usd is not None:
                    sim_pnl_usd_before_gas, sim_pnl_usd_after_gas = _scale_pnl_to_usd(
                        pnl_pct=sim_pnl_pct,
                        target_amount=pnl_amount,
                        deposit_price_usd=deposit_token_price_usd,
                        gas_usd=last_gas_total_cost_usd
                    )
                    print(
                        f"  scaled_pnl(amount={pnl_amount}): "
                        f"gross=${_format_signed_usd(sim_pnl_usd_before_gas)}  "
                        f"after_gas=${_format_signed_usd(sim_pnl_usd_after_gas)}  "
                        f"(gas baseline ${last_gas_total_cost_usd:.4f})"
                    )
                else:
                    print("  scaled_pnl: N/A (deposit token USD price unavailable)")
                if trade_amount != pnl_amount:
                    print(
                        "  note: scaled from test-size simulation; full-size trade not simulated"
                    )

        # 2. Execute real trade
        print("[EXECUTION]")
        print(f"  executing trade ({trade_amount} {config.deposit_token_name})")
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

        actual_gas_trade_usd = None
        if cex is not None:
            try:
                actual_gas_trade_usd = _compute_observed_trade_gas_usd(
                    trade_result=trade_result,
                    cex=cex,
                    network=config.network
                )
                last_gas_total_cost_usd = actual_gas_trade_usd
            except Exception as e:
                print(f"  WARN: failed to update gas baseline: {e}")

        disc_actual_net = None
        actual_pnl_usd_before_gas = None
        actual_pnl_usd_after_gas = None
        actual_pnl_pct = None
        if binance_sell_price_net is not None:
            disc_actual_net = _discrepancy_pct(actual_price, binance_sell_price_net)
            actual_deposit_returned = trade_result.deposit_returned / 10**rpc.deposit_token_decimals
            actual_paired_returned = trade_result.paired_returned / 10**rpc.paired_token_decimals
            _, actual_pnl_pct = _compute_trade_pnl(
                deposit_returned=actual_deposit_returned,
                paired_returned=actual_paired_returned,
                trade_amount=trade_amount,
                sell_price=binance_sell_price_net
            )
            if deposit_token_price_usd is not None:
                actual_pnl_usd_before_gas, actual_pnl_usd_after_gas = _scale_pnl_to_usd(
                    pnl_pct=actual_pnl_pct,
                    target_amount=pnl_amount,
                    deposit_price_usd=deposit_token_price_usd,
                    gas_usd=actual_gas_trade_usd or 0.0
                )

        print("[RESULT]")
        print(f"  actual_realized={actual_price:.6f}")
        print(f"  model_error: v1={v1_err:+.4f}%  ", end="")
        if v2_err is not None:
            print(f"v2={v2_err:+.4f}%")
        else:
            print("v2=N/A")
        if disc_actual_net is not None:
            print(f"  net_discrepancy_vs_actual={disc_actual_net:+.4f}%")
        if actual_pnl_pct is not None:
            print(f"  actual_pnl_pct(test_amount={trade_amount})={actual_pnl_pct:+.6%}")
        if actual_pnl_usd_before_gas is not None and actual_pnl_usd_after_gas is not None:
            print(
                f"  actual_scaled_pnl(amount={pnl_amount}): "
                f"gross=${_format_signed_usd(actual_pnl_usd_before_gas)}  "
                f"after_gas=${_format_signed_usd(actual_pnl_usd_after_gas)}"
            )
        if actual_gas_trade_usd is not None:
            print(f"  observed_gas_this_trade=${actual_gas_trade_usd:.4f}")
            print(f"  gas_baseline_for_next_checks=${last_gas_total_cost_usd:.4f}")

        if disc_actual_net is not None and disc_actual_net > 0:
            print("  STOP: net discrepancy vs ACTUAL is positive; stopping after this iteration")
            stop_after_iteration = True

        results.append({
            'spot': spot,
            'twap': twap,
            'binance_net': binance_sell_price_net,
            'v1': v1_price,
            'v2': v2_price,
            'actual': actual_price,
            'v1_err': v1_err,
            'v2_err': v2_err,
            'sim_discrepancy': sim_discrepancy_pct,
            'sim_pnl_usd_after_gas': sim_pnl_usd_after_gas,
            'actual_discrepancy_net': disc_actual_net,
            'actual_pnl_usd_after_gas': actual_pnl_usd_after_gas,
        })
        executed_trades += 1

        if stop_after_iteration:
            break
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
        print(
            f"{'#':>3} {'spot':>10} {'twap':>10} {'bin_net':>10} "
            f"{'v1_pred':>10} {'v2_pred':>10} {'actual':>10} "
            f"{'net_d%':>10} {'v1_err':>10} {'v2_err':>10} "
            f"{'sim_pnl$':>10} {'act_pnl$':>10}"
        )
        for j, r in enumerate(results):
            v2_str = f"{r['v2']:.6f}" if r['v2'] else "N/A"
            v2_err_str = f"{r['v2_err']:+.4f}%" if r['v2_err'] is not None else "N/A"
            binance_str = f"{r['binance_net']:.6f}" if r['binance_net'] is not None else "N/A"
            net_d_str = f"{r['actual_discrepancy_net']:+.4f}%" if r['actual_discrepancy_net'] is not None else "N/A"
            sim_pnl_str = _format_signed_usd(r['sim_pnl_usd_after_gas'])
            actual_pnl_str = _format_signed_usd(r['actual_pnl_usd_after_gas'])
            print(
                f"{j+1:>3} {r['spot']:>10.6f} {r['twap']:>10.6f} {binance_str:>10} {r['v1']:.6f} "
                f"{v2_str:>10} {r['actual']:>10.6f} {net_d_str:>10} "
                f"{r['v1_err']:>+10.4f}% {v2_err_str:>10} {sim_pnl_str:>10} {actual_pnl_str:>10}"
            )

        v1_errs = [r['v1_err'] for r in results]
        v2_errs = [r['v2_err'] for r in results if r['v2_err'] is not None]
        print(f"\nv1 avg error: {sum(v1_errs)/len(v1_errs):+.4f}%  "
              f"max: {max(v1_errs, key=abs):+.4f}%")
        if v2_errs:
            print(f"v2 avg error: {sum(v2_errs)/len(v2_errs):+.4f}%  "
                  f"max: {max(v2_errs, key=abs):+.4f}%")


if __name__ == "__main__":
    main()
