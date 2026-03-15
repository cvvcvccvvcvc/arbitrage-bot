#!/usr/bin/env python3
"""
Read-only vault diagnostics for ICHI/Algebra vaults used by the bots.

What it does:
- loads bot config for one or more pairs
- prints current vault deposit limits and composition
- checks whether one-sided deposit simulation passes for test amounts
- optionally resolves historical blocks by timestamp via BscScan and prints
  the same state at those blocks
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from decimal import Decimal

from dotenv import load_dotenv
from web3 import Web3
from web3.middleware.proof_of_authority import ExtraDataToPOAMiddleware

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from settings.bot_config import load_bot_config


LOCAL_TZ = timezone(timedelta(hours=5))


class VaultClient:
    def __init__(self, config):
        self.config = config
        self.deposit_token_name = config.deposit_token_name
        self.paired_token_name = config.paired_token_name
        self.vault_address = Web3.to_checksum_address(config.vault_address)
        self.pool_address = Web3.to_checksum_address(config.pool_id)
        self.deposit_token_address = Web3.to_checksum_address(config.deposit_token_adress)
        self.paired_token_address = Web3.to_checksum_address(config.paired_token_adress)
        self.my_address = Web3.to_checksum_address(config.MY_ADDRESS)

        rpc_url = os.getenv(f"{config.network}_RPC")
        if not rpc_url:
            raise RuntimeError(f"Missing RPC URL for {config.network}")

        self.w3 = Web3(Web3.HTTPProvider(rpc_url, request_kwargs={"timeout": 20}))
        self.w3.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)

        with open(config.vault_abi_path, "r", encoding="utf-8") as fh:
            vault_abi = json.load(fh)
        with open(config.pool_abi_path, "r", encoding="utf-8") as fh:
            pool_abi = json.load(fh)
        with open(config.token_abi_path, "r", encoding="utf-8") as fh:
            erc20_abi = json.load(fh)

        self.vault_contract = self.w3.eth.contract(address=self.vault_address, abi=vault_abi)
        self.pool_contract = self.w3.eth.contract(address=self.pool_address, abi=pool_abi)
        self.deposit_token_contract = self.w3.eth.contract(
            address=self.deposit_token_address,
            abi=erc20_abi,
        )
        self.paired_token_contract = self.w3.eth.contract(
            address=self.paired_token_address,
            abi=erc20_abi,
        )

        self.deposit_token_decimals = self.deposit_token_contract.functions.decimals().call()
        self.paired_token_decimals = self.paired_token_contract.functions.decimals().call()
        self.t0_deposit = self.vault_contract.functions.allowToken0().call()

    def get_price(self, block: int | str = "latest") -> float:
        sqrt_price = self.pool_contract.functions.globalState().call(block_identifier=block)[0]
        if self.t0_deposit:
            return 1 / (sqrt_price / 2**96) ** 2 * 10 ** (
                self.paired_token_decimals - self.deposit_token_decimals
            )
        return (sqrt_price / 2**96) ** 2 * 10 ** (
            self.paired_token_decimals - self.deposit_token_decimals
        )

    def find_block_before_timestamp(self, target_ts: int) -> int:
        latest = self.w3.eth.block_number
        latest_ts = self.w3.eth.get_block(latest)["timestamp"]
        if target_ts >= latest_ts:
            return latest

        low = 1
        high = latest
        while low < high:
            mid = (low + high + 1) // 2
            mid_ts = self.w3.eth.get_block(mid)["timestamp"]
            if mid_ts <= target_ts:
                low = mid
            else:
                high = mid - 1
        return low


@dataclass(frozen=True)
class VaultSnapshot:
    pair: str
    block: int | str
    vault_address: str
    deposit_token_name: str
    paired_token_name: str
    token0: str
    token1: str
    allow_token0: bool
    allow_token1: bool
    t0_deposit: bool
    deposit0_max_h: Decimal
    deposit1_max_h: Decimal
    total0_h: Decimal
    total1_h: Decimal
    total_deposit_h: Decimal
    total_paired_h: Decimal
    spot_price: Decimal
    deposit_share_pct: Decimal


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Inspect ICHI vault deposit limits")
    parser.add_argument(
        "--pairs",
        nargs="+",
        default=["THEUSDT", "THEUSDC"],
        help="Pairs to inspect",
    )
    parser.add_argument(
        "--amounts",
        nargs="+",
        default=["0.01", "0.001", "0.0001", "0.00001", "0.000001"],
        help="Human deposit amounts to test with deposit().call()",
    )
    parser.add_argument(
        "--timestamps-local",
        nargs="*",
        default=[],
        help='Local timestamps in "YYYY-MM-DD HH:MM:SS" (Asia/Yekaterinburg, UTC+5)',
    )
    parser.add_argument(
        "--event-window-blocks",
        type=int,
        default=2500,
        help="How many blocks around historical block to scan for Rebalance/DepositMax events",
    )
    return parser.parse_args()


def to_decimal(value: int, decimals: int) -> Decimal:
    return Decimal(value) / (Decimal(10) ** decimals)


def parse_local_timestamp(value: str) -> datetime:
    dt = datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
    return dt.replace(tzinfo=LOCAL_TZ)


def load_config_for_pair(pair: str):
    os.environ["pair"] = pair
    return load_bot_config()


def take_snapshot(rpc: VaultClient, pair: str, block: int | str = "latest") -> VaultSnapshot:
    token0 = rpc.vault_contract.functions.token0().call(block_identifier=block)
    token1 = rpc.vault_contract.functions.token1().call(block_identifier=block)
    allow_token0 = rpc.vault_contract.functions.allowToken0().call(block_identifier=block)
    allow_token1 = rpc.vault_contract.functions.allowToken1().call(block_identifier=block)
    deposit0_max = rpc.vault_contract.functions.deposit0Max().call(block_identifier=block)
    deposit1_max = rpc.vault_contract.functions.deposit1Max().call(block_identifier=block)
    total0, total1 = rpc.vault_contract.functions.getTotalAmounts().call(block_identifier=block)

    spot_price = Decimal(str(rpc.get_price(block)))

    total0_h = to_decimal(total0, rpc.deposit_token_decimals if allow_token0 else rpc.paired_token_decimals)
    total1_h = to_decimal(total1, rpc.paired_token_decimals if allow_token0 else rpc.deposit_token_decimals)

    if allow_token0:
        total_deposit_h = to_decimal(total0, rpc.deposit_token_decimals)
        total_paired_h = to_decimal(total1, rpc.paired_token_decimals)
    else:
        total_deposit_h = to_decimal(total1, rpc.deposit_token_decimals)
        total_paired_h = to_decimal(total0, rpc.paired_token_decimals)

    total_value = total_deposit_h + (total_paired_h * spot_price)
    deposit_share_pct = Decimal("0")
    if total_value > 0:
        deposit_share_pct = (total_deposit_h / total_value) * Decimal("100")

    return VaultSnapshot(
        pair=pair,
        block=block,
        vault_address=rpc.vault_address,
        deposit_token_name=rpc.deposit_token_name,
        paired_token_name=rpc.paired_token_name,
        token0=token0,
        token1=token1,
        allow_token0=allow_token0,
        allow_token1=allow_token1,
        t0_deposit=rpc.t0_deposit,
        deposit0_max_h=to_decimal(deposit0_max, rpc.deposit_token_decimals if allow_token0 else rpc.paired_token_decimals),
        deposit1_max_h=to_decimal(deposit1_max, rpc.paired_token_decimals if allow_token0 else rpc.deposit_token_decimals),
        total0_h=total0_h,
        total1_h=total1_h,
        total_deposit_h=total_deposit_h,
        total_paired_h=total_paired_h,
        spot_price=spot_price,
        deposit_share_pct=deposit_share_pct,
    )

def check_amount(rpc: VaultClient, amount_h: Decimal, block: int | str = "latest") -> str:
    amount_raw = int(amount_h * (Decimal(10) ** rpc.deposit_token_decimals))
    if rpc.t0_deposit:
        fn = rpc.vault_contract.functions.deposit(amount_raw, 0, rpc.my_address)
    else:
        fn = rpc.vault_contract.functions.deposit(0, amount_raw, rpc.my_address)
    try:
        fn.call({"from": rpc.my_address}, block_identifier=block)
        return "ok"
    except Exception as exc:  # noqa: BLE001
        text = str(exc)
        if "deposits too large" in text:
            return "too_large"
        return f"error:{text}"


def print_snapshot(snapshot: VaultSnapshot) -> None:
    print(f"\n=== {snapshot.pair} @ block {snapshot.block} ===")
    print(f"vault={snapshot.vault_address}")
    print(
        "deposit_token="
        f"{snapshot.deposit_token_name} t0_deposit={snapshot.t0_deposit} "
        f"allowToken0={snapshot.allow_token0} allowToken1={snapshot.allow_token1}"
    )
    print(f"token0={snapshot.token0}")
    print(f"token1={snapshot.token1}")
    print(
        f"deposit0Max={snapshot.deposit0_max_h:.18f} "
        f"deposit1Max={snapshot.deposit1_max_h:.18f}"
    )
    print(
        f"totals token0={snapshot.total0_h:.18f} "
        f"token1={snapshot.total1_h:.18f}"
    )
    print(
        f"totals mapped deposit={snapshot.total_deposit_h:.18f} "
        f"paired={snapshot.total_paired_h:.18f}"
    )
    print(
        f"spot={snapshot.spot_price:.12f} "
        f"deposit_share_pct={snapshot.deposit_share_pct:.4f}%"
    )


def print_event_context(rpc: VaultClient, block: int, window: int) -> None:
    from_block = max(block - window, 1)
    to_block = block + window

    rebalance_logs = rpc.vault_contract.events.Rebalance().get_logs(
        from_block=from_block,
        to_block=to_block,
    )
    deposit_max_logs = rpc.vault_contract.events.DepositMax().get_logs(
        from_block=from_block,
        to_block=to_block,
    )

    print(f"rebalances_near_block={len(rebalance_logs)}")
    for log in rebalance_logs[-5:]:
        args = log["args"]
        print(
            "  Rebalance "
            f"block={log['blockNumber']} "
            f"tick={args['tick']} "
            f"total0={args['totalAmount0']} "
            f"total1={args['totalAmount1']}"
        )

    print(f"deposit_max_updates_near_block={len(deposit_max_logs)}")
    for log in deposit_max_logs[-5:]:
        args = log["args"]
        print(
            "  DepositMax "
            f"block={log['blockNumber']} "
            f"deposit0Max={args['deposit0Max']} "
            f"deposit1Max={args['deposit1Max']}"
        )


def main() -> None:
    args = parse_args()
    load_dotenv(".env")

    for pair in args.pairs:
        config = load_config_for_pair(pair)
        rpc = VaultClient(config)

        current = take_snapshot(rpc, pair, "latest")
        print_snapshot(current)

        print("amount_checks_latest:")
        for amount_str in args.amounts:
            amount = Decimal(amount_str)
            result = check_amount(rpc, amount, "latest")
            print(f"  amount={amount} -> {result}")

        for ts_str in args.timestamps_local:
            local_dt = parse_local_timestamp(ts_str)
            block = rpc.find_block_before_timestamp(int(local_dt.timestamp()))
            print(
                f"\nlocal_time={local_dt.strftime('%Y-%m-%d %H:%M:%S %z')} "
                f"utc={local_dt.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M:%S %z')} "
                f"block={block}"
            )
            historical = take_snapshot(rpc, pair, block)
            print_snapshot(historical)
            print("amount_checks_historical:")
            for amount_str in args.amounts:
                amount = Decimal(amount_str)
                result = check_amount(rpc, amount, block)
                print(f"  amount={amount} -> {result}")
            print_event_context(rpc, block, args.event_window_blocks)


if __name__ == "__main__":
    main()
