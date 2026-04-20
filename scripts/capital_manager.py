#!/usr/bin/env python3
"""
Capital Manager - Manages capital allocation across arbitrage bots.

This script:
1. Discovers bots from configs/params_*.json files
2. Calculates capital targets (uniform distribution or from policy/config files)
3. Reads deposit token requirements from bot configs
4. Performs USDT/USDC conversions on Binance when imbalanced
5. Writes policy file atomically for bots to read

Usage:
    python scripts/capital_manager.py --total-capital 4000 [--dry-run]
    python scripts/capital_manager.py [--dry-run]  # Uses existing policy/config values

Docker volume mounting:
    docker run -v /host/shared:/shared arbitrage-bot

Run this manager periodically (cron or manual) before bots attempt withdrawals.
The bots read from the policy file and adjust their max_deposit_amnt accordingly.

Policy file format (JSON):
    {
        "THEUSDC": 1500,
        "THEUSDT": 1000,
        "SUSDC": 500,
        "AVNTUSDC": 0
    }

A target of 0 disables trading for that symbol.
"""

import argparse
import glob
import json
import os
import re
import sys
import tempfile
from pathlib import Path

from binance.client import Client
from dotenv import load_dotenv
from loguru import logger

# Minimum imbalance to trigger conversion (in deposit token units)
MIN_CONVERSION_AMOUNT = 50
BNB_MIN_USD_VALUE = 3
BNB_BUY_USD_AMOUNT = 7
AVNTUSDC_MIN_TARGET_USD = 3000
AVNTUSDC_MAX_DEPOSIT_RATIO = 0.8

DEFAULT_POLICY_PATH = "/shared/capital_targets.json"


###### RPC utils
from web3 import Web3
import json
import os
from dotenv import load_dotenv
from loguru import logger

# Get the project root directory (parent of scripts/)
PROJECT_ROOT = Path(__file__).parent.parent
ENV_PATH = PROJECT_ROOT / ".env"
load_dotenv(ENV_PATH)

# Add project root to path so we can import project modules
sys.path.insert(0, str(PROJECT_ROOT))
from adapters.exchange.binance.binance_trading_service import BinanceTradingService


class MinimalBinanceConfig:
    """Wrapper to expose config dict as attributes for BinanceTradingService."""
    def __init__(self, config: dict):
        self._config = config

    def __getattr__(self, name):
        if name.startswith('_'):
            return super().__getattribute__(name)
        return self._config.get(name)

class VaultReader:
    def __init__(self, network: str, vault_address: str, vault_abi_path: str):
        rpc_url = os.getenv(f"{network}_RPC")
        assert rpc_url, f"{network}_RPC is not set"

        self.w3 = Web3(Web3.HTTPProvider(rpc_url))
        assert self.w3.is_connected(), f"RPC {network} not connected"

        with open(vault_abi_path, "r") as f:
            abi = json.load(f)

        self.vault = self.w3.eth.contract(
            address=Web3.to_checksum_address(vault_address),
            abi=abi,
        )

        self.t0_deposit = self.vault.functions.allowToken0().call()


    def get_total_amounts(self) -> tuple[float, float]:
        if self.t0_deposit:
            total_deposit_amount, total_paired_amount = self.vault.functions.getTotalAmounts().call()
        else:
            total_paired_amount, total_deposit_amount = self.vault.functions.getTotalAmounts().call()
        return total_deposit_amount, total_paired_amount
    

def get_deposit_ratio_for_symbol(symbol: str) -> float | None:
    config = read_bot_config(symbol)
    if not config:
        return None

    try:
        reader = VaultReader(
            network=config["network"],
            vault_address=config["vault_address"],
            vault_abi_path=config["vault_abi_path"],
        )

        raw_deposit, raw_paired = reader.get_total_amounts()
        
        deposit_decimals = config["deposit_token_decimals"]
        paired_decimals = config["paired_token_decimals"]

        deposit_amt = raw_deposit / 10 ** deposit_decimals
        paired_amt = raw_paired / 10 ** paired_decimals

        # Get price from Binance instead of vault tick
        bc = BinanceTradingService(MinimalBinanceConfig(config))
        price = bc.get_price()

        denom = paired_amt * price + deposit_amt

        if denom <= 0:
            return 0.0

        logger.info(f'symbol {symbol}. binance_price {price}. ratio {deposit_amt / denom}')
        return deposit_amt / denom

    except Exception as e:
        logger.warning(f"Failed to read deposit ratio for {symbol}: {e}")
        return None

def collect_deposit_ratios(symbols: list[str]) -> dict[str, float]:
    ratios = {}
    for s in symbols:
        r = get_deposit_ratio_for_symbol(s)
        if r is not None:
            ratios[s] = r
            logger.info(f"{s}: deposit_ratio={r:.4f}")
        else:
            ratios[s] = 0.0
            logger.warning(f"{s}: deposit_ratio missing, fallback to 0")
    return ratios

####### RPC utils end

def discover_bot_symbols() -> list[str]:
    """
    Scan configs/params_*.json files and extract symbol names.

    Returns:
        Sorted list of symbol names (e.g., ["AVNTUSDC", "SUSDC", "THEUSDC", "THEUSDT"])
    """
    configs_dir = Path(__file__).parent.parent / "configs"
    pattern = str(configs_dir / "params_*.json")
    files = glob.glob(pattern)

    symbols = []
    for filepath in files:
        filename = os.path.basename(filepath)
        # Extract symbol from params_SYMBOL.json
        match = re.match(r"params_(.+)\.json$", filename)
        if match:
            symbols.append(match.group(1))

    symbols.sort()
    logger.info(f"Discovered bot symbols: {symbols}")
    return symbols


def read_policy_file(path: str) -> dict | None:
    """
    Read existing policy file if it exists.

    Returns:
        Dict of symbol -> capital target, or None if file doesn't exist/is malformed.
    """
    try:
        with open(path, 'r') as f:
            data = json.load(f)
            if isinstance(data, dict):
                logger.info(f"Read policy file from {path}: {data}")
                return data
            else:
                logger.warning(f"Policy file {path} has invalid format (not a dict)")
                return None
    except FileNotFoundError:
        logger.info(f"Policy file {path} does not exist")
        return None
    except json.JSONDecodeError as e:
        logger.warning(f"Policy file {path} is malformed: {e}")
        return None


def read_max_deposits_from_configs(symbols: list[str]) -> dict:
    """
    Read max_deposit_amnt from each bot's config file.

    Args:
        symbols: List of symbol names to read configs for.

    Returns:
        Dict mapping symbol -> max_deposit_amnt value.
    """
    targets = {}

    for symbol in symbols:
        config = read_bot_config(symbol)
        if config:
            max_deposit = config.get("max_deposit_amnt", 0)
            targets[symbol] = max_deposit
            logger.debug(f"Read max_deposit_amnt={max_deposit} from config for {symbol}")
        else:
            targets[symbol] = 0
            logger.warning(f"No config found for {symbol}, setting target to 0")

    logger.info(f"Capital targets from configs: {targets}")
    return targets


def calculate_capital_targets(
        total_capital: float,
        symbols: list[str],
        deposit_ratios: dict[str, float]
    ) -> dict[str, float]:
    alpha = 3

    def _calculate_weights(*, excluded_symbols: set[str] | None = None) -> dict[str, float]:
        excluded_symbols = excluded_symbols or set()
        weights = {}
        sum_dep_r = 0.0

        for s in symbols:
            if s in excluded_symbols:
                continue

            r = deposit_ratios.get(s, 0.0)
            if r >= 0.95:
                continue

            dep_r = 1 / r
            sum_dep_r += dep_r**alpha

        for s in symbols:
            r = deposit_ratios.get(s, 0.0)

            if s in excluded_symbols or r >= 0.95:
                weights[s] = 0
                continue

            dep_r = 1 / r
            weights[s] = dep_r**alpha / sum_dep_r

        return weights

    def _targets_from_weights(weights: dict[str, float]) -> dict[str, float]:
        total_weight = sum(weights.values())
        if total_weight <= 0:
            return {s: 0 for s in symbols}

        return {
            s: round(total_capital * weights[s] / total_weight, 2)
            for s in symbols
        }

    weights = _calculate_weights()
    targets = _targets_from_weights(weights)

    avnt_target = targets.get("AVNTUSDC", 0.0)
    avnt_ratio = deposit_ratios.get("AVNTUSDC", 0.0)
    should_skip_avnt = (
        avnt_target > 0
        and (
            avnt_target <= AVNTUSDC_MIN_TARGET_USD
            or avnt_ratio >= AVNTUSDC_MAX_DEPOSIT_RATIO
        )
    )
    if should_skip_avnt:
        logger.info(
            "Skipping AVNTUSDC capital allocation: "
            f"target={avnt_target:.2f}, deposit_ratio={avnt_ratio:.4f}, "
            f"requires target > {AVNTUSDC_MIN_TARGET_USD} and deposit_ratio < {AVNTUSDC_MAX_DEPOSIT_RATIO:.2f}"
        )
        weights = _calculate_weights(excluded_symbols={"AVNTUSDC"})
        targets = _targets_from_weights(weights)

    logger.info(f"Capital weights: {weights}")
    logger.info(f"Capital targets: {targets}")
    return targets

# print(calculate_capital_targets(
#         total_capital=4166,
#         symbols=['THEUSDT', "THEUSDC", "AVNTUSDC", "SUSDC"],
#         deposit_ratios={'THEUSDT':0.7, 'THEUSDC':0.7, 'AVNTUSDC':0.949, 'SUSDC':0.949}
#     ))


def get_initial_amounts(policy_path: str, symbols: list[str]) -> dict:
    """
    Get initial capital amounts from policy file or fallback to configs.

    Priority:
        1. Read from policy file if it exists
        2. Fallback to max_deposit_amnt from config files

    Args:
        policy_path: Path to policy file.
        symbols: List of discovered symbols.

    Returns:
        Dict mapping symbol -> capital target.
    """
    # Try policy file first
    policy_data = read_policy_file(policy_path)
    if policy_data:
        # Filter to only include discovered symbols
        targets = {s: policy_data.get(s, 0) for s in symbols}
        logger.info(f"Using capital targets from policy file: {targets}")
        return targets

    # Fallback to config files
    logger.info("No policy file found, falling back to config file values")
    return read_max_deposits_from_configs(symbols)


def load_binance_client() -> Client:
    """Load Binance client from environment."""
    load_dotenv()
    api_key = os.getenv("BINANCE_API_KEY")
    api_secret = os.getenv("BINANCE_API_SECRET")

    if not api_key or not api_secret:
        raise ValueError("BINANCE_API_KEY and BINANCE_API_SECRET must be set")

    return Client(api_key, api_secret)


def read_bot_config(symbol: str) -> dict:
    """Read bot config for a specific symbol."""
    config_path = Path(__file__).parent.parent / "configs" / f"params_{symbol}.json"

    if not config_path.exists():
        logger.warning(f"Config not found for {symbol}: {config_path}")
        return {}

    with open(config_path, 'r') as f:
        return json.load(f)


def get_deposit_token_requirements(targets: dict) -> dict:
    """
    Compute total deposit token requirements across all bots.

    Args:
        targets: Dict mapping symbol -> capital target amount.

    Returns:
        Dict mapping token name to total required amount.
        E.g., {"USDC": 2500, "USDT": 1000}
    """
    requirements = {}

    for symbol, target in targets.items():
        if target <= 0:
            continue

        config = read_bot_config(symbol)
        if not config:
            continue

        deposit_token = config.get("deposit_token_name", "").upper()
        if not deposit_token:
            logger.warning(f"No deposit_token_name in config for {symbol}")
            continue

        requirements[deposit_token] = requirements.get(deposit_token, 0) + target

    logger.info(f"Total requirements: {requirements}")
    return requirements


def get_binance_balances(client: Client, tokens: list) -> dict:
    """
    Get current spot balances for specified tokens.

    Returns:
        Dict mapping token name to free balance.
    """
    balances = {}

    for token in tokens:
        try:
            balance_info = client.get_asset_balance(asset=token)
            if balance_info:
                balances[token] = float(balance_info['free'])
            else:
                balances[token] = 0.0
        except Exception as e:
            logger.warning(f"Error getting balance for {token}: {e}")
            balances[token] = 0.0

    return balances


def execute_conversion(
    client: Client,
    from_token: str,
    to_token: str,
    amount: float,
    dry_run: bool
) -> bool:
    """
    Execute USDT<->USDC conversion on Binance.

    Returns:
        True if successful, False otherwise.
    """
    if dry_run:
        logger.info(f"[DRY-RUN] Would convert {amount:.2f} {from_token} -> {to_token}")
        return True

    try:
        # USDCUSDT pair: USDC is base, USDT is quote
        # BUY = buy USDC, spend USDT
        # SELL = sell USDC, get USDT
        symbol = "USDCUSDT"

        if from_token == "USDC" and to_token == "USDT":
            # Selling USDC for USDT
            side = "SELL"
            quantity = amount
        elif from_token == "USDT" and to_token == "USDC":
            # Buying USDC with USDT - need to specify quote order qty
            side = "BUY"
            quantity = amount
        else:
            logger.error(f"Unsupported conversion: {from_token} -> {to_token}")
            return False

        # Round to valid precision (USDC typically uses 2 decimals for lot size)
        quantity = round(quantity, 2)

        if quantity < 10:  # Min notional check
            logger.warning(f"Conversion amount too small: {quantity}")
            return False

        logger.info(f"Converting {quantity:.2f} {from_token} -> {to_token}")

        if side == "BUY":
            # For buy, use quoteOrderQty to specify USDT amount to spend
            order = client.create_order(
                symbol=symbol,
                side=side,
                type='MARKET',
                quoteOrderQty=quantity
            )
        else:
            order = client.create_order(
                symbol=symbol,
                side=side,
                type='MARKET',
                quantity=quantity
            )

        executed_qty = float(order.get('executedQty', 0))
        cumulative_quote = float(order.get('cummulativeQuoteQty', 0))
        logger.info(
            f"Conversion complete: {executed_qty:.2f} USDC, "
            f"{cumulative_quote:.2f} USDT"
        )
        return True

    except Exception as e:
        logger.error(f"Conversion failed: {e}")
        return False


def rebalance_stablecoins(
    client: Client,
    current_requirements: dict,
    new_requirements: dict,
    dry_run: bool
) -> None:
    """
    Rebalance USDC/USDT holdings based on change in allocation.

    Compares current vs new token requirements to determine conversion direction.
    Only performs conversion if delta > MIN_CONVERSION_AMOUNT.

    Args:
        client: Binance client.
        current_requirements: Current token requirements from policy/configs.
        new_requirements: New token requirements from calculated targets.
        dry_run: If True, don't execute trades.
    """
    # Calculate delta (new - current) per token
    usdc_current = current_requirements.get("USDC", 0)
    usdt_current = current_requirements.get("USDT", 0)
    usdc_new = new_requirements.get("USDC", 0)
    usdt_new = new_requirements.get("USDT", 0)

    usdc_delta = usdc_new - usdc_current
    usdt_delta = usdt_new - usdt_current

    logger.info(f"Current requirements: USDC={usdc_current:.2f}, USDT={usdt_current:.2f}")
    logger.info(f"New requirements: USDC={usdc_new:.2f}, USDT={usdt_new:.2f}")
    logger.info(f"Delta: USDC={usdc_delta:+.2f}, USDT={usdt_delta:+.2f}")

    # Get Binance balances for reference
    tokens = list(set(list(current_requirements.keys()) + list(new_requirements.keys())))
    if tokens:
        balances = get_binance_balances(client, tokens)
        logger.info(f"Binance balances: {balances}")

    # Determine conversion based on delta
    if usdc_delta < -MIN_CONVERSION_AMOUNT and usdt_delta > MIN_CONVERSION_AMOUNT:
        # Need less USDC, need more USDT → convert USDC to USDT
        convert_amount = min(abs(usdc_delta), usdt_delta)
        logger.info(f"Converting {convert_amount:.2f} USDC -> USDT (delta-based)")
        execute_conversion(client, "USDC", "USDT", convert_amount, dry_run)

    elif usdt_delta < -MIN_CONVERSION_AMOUNT and usdc_delta > MIN_CONVERSION_AMOUNT:
        # Need less USDT, need more USDC → convert USDT to USDC
        convert_amount = min(abs(usdt_delta), usdc_delta)
        logger.info(f"Converting {convert_amount:.2f} USDT -> USDC (delta-based)")
        execute_conversion(client, "USDT", "USDC", convert_amount, dry_run)

    else:
        logger.info("No rebalancing needed (delta within threshold)")


def ensure_min_bnb_balance(client: Client, dry_run: bool) -> None:
    """
    Ensure Binance spot BNB balance is at least BNB_MIN_USD_VALUE in USDT terms.

    If balance is below threshold, buy BNB for a fixed BNB_BUY_USD_AMOUNT using
    exactly one quote asset (USDT preferred, then USDC). No split orders.
    """
    try:
        bnb_balance_info = client.get_asset_balance(asset="BNB")
        bnb_balance = float(bnb_balance_info["free"]) if bnb_balance_info else 0.0
        bnb_price_usdt = float(client.get_symbol_ticker(symbol="BNBUSDT")["price"])
        bnb_value_usdt = bnb_balance * bnb_price_usdt

        logger.info(
            f"BNB spot balance: {bnb_balance:.6f} (~${bnb_value_usdt:.2f} USDT)"
        )

        if bnb_value_usdt >= BNB_MIN_USD_VALUE:
            logger.info("BNB balance is sufficient, no top-up needed")
            return

        # Keep one order only: pick one quote asset with enough balance.
        selected_quote = None
        for quote_asset, symbol in [("USDT", "BNBUSDT"), ("USDC", "BNBUSDC")]:
            quote_balance_info = client.get_asset_balance(asset=quote_asset)
            quote_balance = float(quote_balance_info["free"]) if quote_balance_info else 0.0
            if quote_balance >= BNB_BUY_USD_AMOUNT:
                selected_quote = (quote_asset, symbol)
                break

        if selected_quote is None:
            logger.warning(
                f"BNB below ${BNB_MIN_USD_VALUE}, but no single quote balance has "
                f"${BNB_BUY_USD_AMOUNT} available (split orders disabled)"
            )
            return

        quote_asset, symbol = selected_quote
        if dry_run:
            logger.info(
                f"[DRY-RUN] Would buy BNB for ${BNB_BUY_USD_AMOUNT:.2f} via {symbol}"
            )
            return

        logger.info(f"Buying BNB for ${BNB_BUY_USD_AMOUNT:.2f} via {symbol}")
        order = client.create_order(
            symbol=symbol,
            side="BUY",
            type="MARKET",
            quoteOrderQty=round(BNB_BUY_USD_AMOUNT, 2),
        )

        executed_qty = float(order.get("executedQty", 0))
        spent_quote = float(order.get("cummulativeQuoteQty", 0))
        logger.info(
            f"BNB top-up complete: bought {executed_qty:.6f} BNB for {spent_quote:.2f} {quote_asset}"
        )
    except Exception as e:
        logger.warning(f"BNB top-up check failed: {e}")


def write_policy_file_atomic(targets: dict, path: str) -> None:
    """
    Write policy file atomically using temp file + rename.

    This prevents bots from reading partial files.
    """
    # Ensure parent directory exists
    parent_dir = os.path.dirname(path)
    if parent_dir:
        os.makedirs(parent_dir, exist_ok=True)

    # Write to temp file in same directory (for atomic rename)
    fd, temp_path = tempfile.mkstemp(
        suffix='.tmp',
        prefix='capital_targets_',
        dir=parent_dir or '.'
    )

    try:
        with os.fdopen(fd, 'w') as f:
            json.dump(targets, f, indent=2)

        # Atomic rename
        os.rename(temp_path, path)
        logger.info(f"Policy file written atomically to {path}")

    except Exception as e:
        # Clean up temp file on error
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise e


def main():
    parser = argparse.ArgumentParser(
        description="Manage capital allocation across arbitrage bots"
    )
    parser.add_argument(
        "--total-capital",
        type=float,
        default=None,
        help="Total capital to distribute uniformly across all bots"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Don't execute trades, just log what would happen"
    )
    parser.add_argument(
        "--policy-path",
        default=os.getenv("CAPITAL_TARGETS_PATH", DEFAULT_POLICY_PATH),
        help=f"Path to write policy file (default: {DEFAULT_POLICY_PATH})"
    )

    args = parser.parse_args()
    if args.dry_run:
        logger.info("=== DRY RUN MODE ===")

    try:
        # Step 1: Discover bot symbols from config files
        logger.info("Discovering bot symbols...")
        symbols = discover_bot_symbols()

        if not symbols:
            logger.error("No bot configs found in configs/params_*.json")
            sys.exit(1)

        # Step 2: Get current allocations (from policy file or configs)
        logger.info("Reading current allocations...")
        current_targets = get_initial_amounts(args.policy_path, symbols)
        logger.info(f"Current targets: {current_targets}")

        deposit_ratios = collect_deposit_ratios(symbols)

        # Step 3: Calculate new capital targets
        if args.total_capital is not None:
            logger.info(f"Calculating uniform distribution for {args.total_capital} total capital...")
            new_targets = calculate_capital_targets(args.total_capital, symbols, deposit_ratios)
        else:
            logger.info("No --total-capital provided, keeping current allocations...")
            new_targets = current_targets

        logger.info(f"New targets: {new_targets}")

        # Step 4: Load Binance client
        logger.info("Loading Binance client...")
        client = load_binance_client()

        # Step 5: Ensure minimal BNB balance for fees
        logger.info("Checking BNB reserve...")
        ensure_min_bnb_balance(client, args.dry_run)

        # Step 6: Compute deposit token requirements (current and new)
        logger.info("Computing deposit token requirements...")
        current_requirements = get_deposit_token_requirements(current_targets)
        new_requirements = get_deposit_token_requirements(new_targets)

        # Step 7: Rebalance stablecoins based on delta
        logger.info("Checking stablecoin rebalancing needs...")
        rebalance_stablecoins(client, current_requirements, new_requirements, args.dry_run)

        # Step 8: Write policy file
        logger.info("Writing policy file...")
        if not args.dry_run:
            write_policy_file_atomic(new_targets, args.policy_path)
        else:
            logger.info(f"[DRY-RUN] Would write to {args.policy_path}:")
            logger.info(json.dumps(new_targets, indent=2))

        logger.info("Capital manager completed successfully")

    except Exception as e:
        logger.error(f"Capital manager failed: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
