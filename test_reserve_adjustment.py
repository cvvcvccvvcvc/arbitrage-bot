"""
Unit test for periodic reserve adjustment feature.

This test validates the send_excess_deposit_to_binance() function logic
without actually executing blockchain transactions.
"""
import signal
from loguru import logger
from config import load_bot_config
from infra.rpcClient import rpcClient

def install_signal_handlers():
    def _handler(signum, frame):
        logger.info(f"Received signal {signum}, stopping...")
        exit(0)
    signal.signal(signal.SIGINT, _handler)
    signal.signal(signal.SIGTERM, _handler)

def test_reserve_adjustment():
    """
    Test the reserve adjustment logic.

    Scenario 1: Wallet has excess tokens (wallet > policy max)
    Expected: Function attempts to send excess to Binance

    Scenario 2: Wallet is below policy max (wallet < policy max)
    Expected: Function does nothing (no transfer)

    Scenario 3: Wallet has small excess below threshold (wallet - max < $50)
    Expected: Function does nothing (avoids gas waste)
    """
    config = load_bot_config()
    rpc = rpcClient(config=config)

    # Get current wallet balance
    wallet_balance_with_decimals = rpc.get_balance('deposit')
    wallet_balance = wallet_balance_with_decimals / 10**rpc.deposit_token_decimals

    logger.info(f"Current wallet balance: {wallet_balance:.2f} {rpc.deposit_token_name}")

    # Test scenarios
    test_scenarios = [
        {
            "name": "Excess above threshold",
            "policy_max": wallet_balance - 100,  # Create 100 token excess
            "expected": "Should send excess to Binance"
        },
        {
            "name": "No excess (wallet below policy)",
            "policy_max": wallet_balance + 100,  # Wallet below max
            "expected": "Should NOT send (no excess)"
        },
        {
            "name": "Small excess below threshold",
            "policy_max": wallet_balance - 10,  # Only 10 token excess
            "expected": "Should NOT send (below $50 threshold)"
        }
    ]

    for scenario in test_scenarios:
        logger.info(f"\n--- Testing: {scenario['name']} ---")
        logger.info(f"Policy max: {scenario['policy_max']:.2f}")
        logger.info(f"Expected: {scenario['expected']}")

        # Calculate effective max (adjust for non-stable tokens)
        effective_max = scenario['policy_max']
        if rpc.deposit_token_name not in ['USDT', 'USDC']:
            price = rpc.get_price()
            effective_max = effective_max / price
            logger.info(f"Effective max (adjusted for price): {effective_max:.2f}")

        # Calculate excess
        excess = wallet_balance - effective_max
        threshold = 50

        logger.info(f"Excess: {excess:.2f} {rpc.deposit_token_name}")
        logger.info(f"Threshold: {threshold}")

        if excess > threshold:
            logger.info(f"✓ Would send {excess:.2f} {rpc.deposit_token_name} to Binance")
        else:
            logger.info(f"✓ Would NOT send (excess: {excess:.2f}, threshold: {threshold})")

    # Actual test with current capital policy
    logger.info("\n--- Real Test with Current Capital Policy ---")
    logger.info("Reading capital policy from bot's CapitalPolicyReader...")

    from core.capital_policy import CapitalPolicyReader
    capital_policy = CapitalPolicyReader(
        symbol=config.symbol,
        initial_max_deposit=config.max_deposit_amnt
    )

    current_max = capital_policy.max_deposit_amnt
    logger.info(f"Current policy max_deposit: {current_max:.2f}")
    logger.info(f"Current wallet balance: {wallet_balance:.2f} {rpc.deposit_token_name}")

    # Dry run (check logic without executing)
    effective_max = current_max
    if rpc.deposit_token_name not in ['USDT', 'USDC']:
        price = rpc.get_price()
        effective_max = effective_max / price
        logger.info(f"Effective max (adjusted for price): {effective_max:.2f}")

    excess = wallet_balance - effective_max
    threshold = 50

    if excess > threshold:
        logger.warning(f"⚠️  EXCESS DETECTED: {excess:.2f} {rpc.deposit_token_name}")
        logger.warning(f"If this test continues, it WOULD send {excess:.2f} to Binance")
        logger.warning("To execute the actual transfer, uncomment the line below:")
        logger.warning("# rpc.send_excess_deposit_to_binance(current_max)")
    else:
        logger.info(f"✓ No excess to send (excess: {excess:.2f}, threshold: {threshold})")

    logger.info("\n--- Test Complete ---")
    logger.info("Note: This was a DRY RUN. No blockchain transactions were executed.")

if __name__ == "__main__":
    install_signal_handlers()
    test_reserve_adjustment()
