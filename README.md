# Arbitrage Bot

A Python trading bot for arbitrage between ICHI liquidity vaults and Binance Spot.

I found the opportunity in ICHI vaults on THENA, a decentralized exchange on
BNB Smart Chain. A vault takes a deposit in one token, then returns both pool
tokens when I redeem the shares.
When that cycle gets me THE for less than I can sell it for on Binance, I have
a trade. The bot simulates the exact deposit size and checks the expected
profit after fees and gas before it trades.

## Live trading

I started the project on October 29, 2025. I ran the bot live for roughly a year
and kept the code private during that time. Most of the trading was on THENA,
and a good month brought in about $1,500.
From January 1 to March 30, 2026, my reserves grew by about $3,900 after
adjusting for the deposits and withdrawals I recorded.

The bot also traded on Sonic. Here is the on-chain side of one trade from
September 10, 2026. [Vault deposit](https://sonicscan.org/tx/0x4ae7cd4ecae108987d9be9d7f170fd6a3d54c33db0ef715751f7de8cc1a3bbc0) · [Vault withdrawal](https://sonicscan.org/tx/0xe50f693ed25d3a4285dc665f12b4e26cf7ff56a7a3934366aa0dd4a8042df3bb)

## Local setup

Use Python 3.11.

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
pytest tests/
```

To run the bot, copy `.env.example` to `.env`, set `pair` to a pair from
`configs/`, and follow the [configuration guide](docs/configuration.md).
Start it with `python main.py` after completing the
[deployment preflight](docs/operations.md#preflight).

**Starting the bot can move real funds.** Disabling `enable_action_execution`
only blocks new vault trades. Capital sync and recovery can still move funds.
Use an unfunded wallet and isolated exchange credentials for a diagnostic run.
[Diagnostic startup](docs/operations.md#action-disabled-diagnostic-start)

## Documentation

- [Trading logic](docs/trading_logic.md) explains how the bot prices and executes trades.
- [Architecture](docs/architecture.md) covers planning, execution, and restart recovery.
- [Operations](docs/operations.md) covers deployment and rollback.
- [Testing](docs/testing.md) describes the verification process.
