#!/usr/bin/env python3
"""
Predict vault realized price vs spot/TWAP/Binance.

Computes the anti-arb tax from the vault's share pricing formula:
the vault uses min(spot, twap) for deposit valuation and max(spot, twap) for
pool valuation, creating a fixed-percentage markup on the realized price.

Usage:
    python scripts/simulate_price.py                         # single reading
    python scripts/simulate_price.py --loop --interval 30    # continuous
    python scripts/simulate_price.py --no-binance            # skip CEX price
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
logger.add(sys.stderr, level="WARNING")


def get_twap_price(rpc, twap_period):
    """Compute TWAP price from pool oracle."""
    tick_cumulatives, _, _, _ = rpc.pool_contract.functions.getTimepoints(
        [twap_period, 0]
    ).call()
    twap_tick = (tick_cumulatives[1] - tick_cumulatives[0]) / twap_period

    # tick -> price, same logic as rpcClient.get_price()
    raw_price = 1.0001 ** twap_tick
    decimal_adj = 10 ** (rpc.paired_token_decimals - rpc.deposit_token_decimals)
    if rpc.t0_deposit:
        return (1 / raw_price) * decimal_adj
    else:
        return raw_price * decimal_adj


def compute_realized_price(rpc, spot, twap):
    """
    Compute realized price from the vault's anti-arb share pricing.

    The vault uses min(spot, twap) to value deposits and max(spot, twap) to value
    existing pool assets. This creates a fixed-percentage tax independent of
    deposit size. The realized price is: spot * max(spot, twap) / min(spot, twap)
    scaled by the pool composition.
    """
    total0, total1 = rpc.vault_contract.functions.getTotalAmounts().call()
    total_supply = rpc.vault_contract.functions.totalSupply().call()

    if rpc.t0_deposit:
        total_deposit = total0
        total_paired = total1
    else:
        total_deposit = total1
        total_paired = total0

    total_deposit_h = total_deposit / 10 ** rpc.deposit_token_decimals
    total_paired_h = total_paired / 10 ** rpc.paired_token_decimals

    # The vault computes:
    #   depositValue = deposit_amount * min(spot, twap)  (in paired-token terms)
    #   poolValue    = total_deposit * max(spot, twap) + total_paired
    #   shares       = depositValue * totalSupply / poolValue
    #
    # "Fair" shares (at spot price):
    #   fairValue    = deposit_amount * spot
    #   fairPool     = total_deposit * spot + total_paired
    #   fair_shares  = fairValue * totalSupply / fairPool
    #
    # share_ratio = actual / fair = [min(s,t)/spot] * [fairPool / antiPool]
    # realized_price = spot / share_ratio

    min_price = min(spot, twap)
    max_price = max(spot, twap)

    # Pool value in paired-token terms (1/price = paired per deposit)
    fair_pool = total_deposit_h / spot + total_paired_h
    anti_pool = total_deposit_h / max_price + total_paired_h

    share_ratio = (min_price / spot) * (fair_pool / anti_pool)
    realized_price = spot / share_ratio

    vault_tax_pct = (1 - share_ratio) * 100

    return {
        'realized_price': realized_price,
        'share_ratio': share_ratio,
        'vault_tax_pct': vault_tax_pct,
        'total_deposit': total_deposit_h,
        'total_paired': total_paired_h,
    }


def print_reading(spot, twap, sim, binance):
    """Print one line of price comparison."""
    ts = datetime.now().strftime("%H:%M:%S")
    realized = sim['realized_price']
    vault_tax = sim['vault_tax_pct']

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
    parser = argparse.ArgumentParser(description="Simulate vault realized price")
    parser.add_argument("--loop", action="store_true", help="Run continuously")
    parser.add_argument("--interval", type=int, default=30,
                        help="Seconds between readings in loop mode (default: 30)")
    parser.add_argument("--no-binance", action="store_true",
                        help="Skip Binance price fetch")
    args = parser.parse_args()

    config = load_bot_config()

    print(f"Pair: {config.paired_token_name}/{config.deposit_token_name}  "
          f"Vault: {config.vault_address}")
    print()

    rpc = rpcClient(config)

    # Fetch Binance price once (or skip)
    binance_price = None
    cex = None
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
            sim = compute_realized_price(rpc, spot, twap)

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
