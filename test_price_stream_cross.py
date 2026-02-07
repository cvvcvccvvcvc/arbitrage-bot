#!/usr/bin/env python3
"""Test script for single-pair and cross-pair price streams"""

import time
from dataclasses import dataclass
from loguru import logger
from core.price_stream import PriceWindow, BinancePriceStream

@dataclass
class TestConfig:
    symbol: str
    main_pair: str
    additional_pair: str

def test_single_pair():
    """Test single pair (THEUSDT) - no cross calculation"""
    logger.info("=" * 60)
    logger.info("TEST 1: Single Pair (THEUSDT)")
    logger.info("=" * 60)

    config = TestConfig(
        symbol="THEUSDT",
        main_pair="THEUSDT",
        additional_pair=""
    )

    price_window = PriceWindow(maxlen=100)
    stream = BinancePriceStream(price_window=price_window, config=config)

    try:
        stream.start()
        logger.info("Waiting 10 seconds for price data...")
        time.sleep(10)

        snapshot = price_window.snapshot()
        if snapshot:
            logger.success(f"✓ Single pair working! Got {len(snapshot)} price ticks")
            logger.info(f"  Latest price: {snapshot[-1][1]:.8f} USDT")
            logger.info(f"  First 5 prices: {[round(p[1], 6) for p in snapshot[:5]]}")
        else:
            logger.error("✗ No price data received!")
            return False

    finally:
        stream.stop()
        logger.info("Stream stopped\n")

    return True

def test_cross_pair():
    """Test cross pair (THEETH = THEUSDT / ETHUSDT)"""
    logger.info("=" * 60)
    logger.info("TEST 2: Cross Pair (THEETH = THEUSDT / ETHUSDT)")
    logger.info("=" * 60)

    config = TestConfig(
        symbol="THEETH",
        main_pair="THEUSDT",
        additional_pair="ETHUSDT"
    )

    price_window = PriceWindow(maxlen=100)
    stream = BinancePriceStream(price_window=price_window, config=config)

    try:
        stream.start()
        logger.info("Waiting 10 seconds for price data...")
        time.sleep(10)

        snapshot = price_window.snapshot()
        if snapshot:
            logger.success(f"✓ Cross pair working! Got {len(snapshot)} price ticks")
            logger.info(f"  Latest THEETH price: {snapshot[-1][1]:.8f}")
            logger.info(f"  First 5 prices: {[round(p[1], 8) for p in snapshot[:5]]}")

            # Verify the calculation makes sense
            # THE is typically ~0.001-0.01 USDT, ETH is ~3000 USDT
            # So THEETH should be ~0.000001 - 0.00001
            last_price = snapshot[-1][1]
            if 0.0000001 < last_price < 0.001:
                logger.success(f"✓ Cross price looks reasonable: {last_price:.8f}")
            else:
                logger.warning(f"⚠ Cross price may be incorrect: {last_price:.8f}")
                logger.info(f"  Main price (THEUSDT): {stream.latest_main_price}")
                logger.info(f"  Additional price (ETHUSDT): {stream.latest_additional_price}")
        else:
            logger.error("✗ No price data received!")
            return False

    finally:
        stream.stop()
        logger.info("Stream stopped\n")

    return True

def main():
    logger.info("Starting Price Stream Tests\n")

    # Test single pair
    test1_passed = test_single_pair()
    time.sleep(2)

    # Test cross pair
    test2_passed = test_cross_pair()

    # Summary
    logger.info("=" * 60)
    logger.info("TEST RESULTS")
    logger.info("=" * 60)
    logger.info(f"Single Pair Test: {'✓ PASSED' if test1_passed else '✗ FAILED'}")
    logger.info(f"Cross Pair Test:  {'✓ PASSED' if test2_passed else '✗ FAILED'}")

    if test1_passed and test2_passed:
        logger.success("\n🎉 All tests passed!")
        return 0
    else:
        logger.error("\n❌ Some tests failed!")
        return 1

if __name__ == "__main__":
    exit(main())
