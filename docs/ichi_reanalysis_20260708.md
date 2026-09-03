# ICHI / Algebra ALM reanalysis - 2026-07-08

> Dated research record, not a live vault ranking or runtime configuration.
> Generated inputs/outputs referenced below belong under ignored
> `artifacts/research/ichi/`. Re-run the collection process before making a
> present-day allocation decision.

## Short conclusion

The old `artifacts/research/ichi/ichi_all_vaultinfo.*` and
`artifacts/research/ichi/ichi_candidate_universe.csv` files are useful as
historical discovery data, but they are not reliable live ranking sources
anymore. These generated files are intentionally kept outside Git.

Main reasons:

- The current ICHI app no longer uses the old AppSync-only model from `scripts/scrape_ichi_vaultinfo.py`.
- The current app bundle uses `https://app.ichi.org/api/graphql` and combines `listFarms` with newer `listAmplifiVaults`.
- `artifacts/research/ichi/ichi_candidate_universe.csv` contains obvious price-anchor pollution: it sums to roughly `$525m`, while DefiLlama currently shows ICHI TVL around `$9.8m`.
- The live GraphQL POST is not reachable from the current Codex environment, so the current full row dump still needs to be run locally/manual.

Saved outputs from this reanalysis:

- `artifacts/research/ichi/ichi_reanalysis_high_fee_baseline_20260708.csv` - high-fee baseline from old broad `ichi_all_vaultinfo`.
- `artifacts/research/ichi/ichi_reanalysis_candidate_universe_high_fee_20260708.csv` - high-fee rows from old on-chain candidate universe.
- `scripts/scrape_ichi_vaultinfo_current.py` - new scraper for the current ICHI app GraphQL schema.
- `artifacts/research/ichi/ichi_vaultinfo_dom_current_20260708.csv` - live table scraped from the rendered ICHI app DOM.
- `artifacts/research/ichi/ichi_vaultinfo_dom_current_joined_baseline_fee_20260708.csv` - live DOM TVL joined with old baseline fee/dex metadata by pool/pair.

## Live retry result

Direct raw POST behavior after retry:

- Sandbox run failed at DNS resolution, as expected for restricted network.
- Escalated Python `requests.post("https://app.ichi.org/api/graphql")` reached Cloudflare but returned `403 {"error":403}`.
- Adding browser-like `User-Agent`, `Origin`, `Referer`, and `Sec-Fetch-*` headers did not remove the `403`.
- The real in-app browser could load `https://app.ichi.org/vaultinfo/`; the React app itself fetched/rendered the data.
- Browser automation cannot call `fetch`/`XMLHttpRequest` directly from its read-only evaluate scope, so I extracted the rendered table from DOM instead.

Live DOM extraction result:

- `166` vault rows.
- live DOM TVL sum: about `$2.97m`.
- current largest rows:
  - Celo `WBTC-USDT`, `$187,406`
  - Arbitrum One `WETH-QMFT`, `$179,885`
  - Celo `USDT-WETH (Celo Bridge)`, `$116,896`
  - Celo `cUSD-cEUR`, `$103,882`
  - Celo `WETH (Celo Bridge)-USDT`, `$99,248`
  - Celo `USDT-WBTC`, `$95,938`
- Joining DOM rows to old metadata by pool/pair matched `166/166` rows.
- With fee taken from old metadata, current high-fee rows `fee >= 3000 bps`: `53` rows, about `$695k` total TVL.
- Current high-fee TVL by network:
  - Celo: about `$286k`
  - Arbitrum One: about `$183k`
  - Ethereum: about `$102k`
  - Nibiru: about `$58k`
  - BNB Smart Chain: about `$35k`
  - Base: about `$18k`

## Source quality

### Best current source

`https://app.ichi.org/vaultinfo/` is still the best public discovery UI. The static HTML currently lists Ethereum, Polygon, Arbitrum, Base, Blast, BNB Smart Chain, Celo, Hemi, Nibiru, Rootstock Mainnet, and Skale Europa.

The downloaded current app bundle contains:

- `ListFarmsAll` over `listFarms(filter: { isLegacy: false, isHidden: false })`.
- `ListAmplifiVaults` over `listAmplifiVaults(chainId, dex, networkType: "evm")`.
- Amplifi coverage mapping:
  - Ethereum: Uniswap V3, PancakeSwap
  - Polygon: Uniswap V3
  - Arbitrum: Uniswap V3
  - Base: Uniswap V3
  - BSC: Uniswap V3, PancakeSwap
  - Celo: Uniswap V3
  - Hemi: Uniswap V3
  - Nibiru: Uniswap V3
  - Skale Europa: SushiSwap

This means the old AppSync scraper is obsolete for current data.

### Cross-check sources

- ICHI docs say ICHI is integrated across `40+ AMMs`, but docs are broad and not a live vault registry.
- ICHI contract-address docs are explicitly old-style registry data: factory contracts are listed "as of 07/25/2024".
- DefiLlama currently shows ICHI total TVL around `$9.8m`, concentrated mostly in Hedera, Base, Celo, Ethereum, BSC, and Sonic. This is the best sanity-check against local TVL outliers.
- Public Medium/X/Discord-indexed search did not reveal a reliable official dated feed of new vault launches after the April snapshot. Discord/X still need manual checking for launch announcements.

## How to find ICHI vaults over Uniswap

Uniswap UI will not show ICHI vaults as "vaults". It only shows pools/positions. ICHI vaults are external ALM contracts that manage positions on top of Uniswap V3 pools.

Practical discovery path:

1. Pull ICHI app GraphQL:
   - farms: `listFarms`
   - newer single-sided vaults: `listAmplifiVaults`
2. Filter rows where `exchange/dex == "Uniswap V3"`.
3. Verify each candidate on-chain:
   - vault tokens: `token0`, `token1`, `allowToken0`, `allowToken1`
   - pool address and fee tier
   - pool factory equals canonical Uniswap V3 factory for that chain
4. Cross-check TVL against DefiLlama and raw token balances before ranking.

## Current scraper

New script:

```bash
python3 scripts/scrape_ichi_vaultinfo_current.py \
  --csv-out artifacts/research/ichi/ichi_vaultinfo_current_20260708.csv \
  --json-out artifacts/research/ichi/ichi_vaultinfo_current_20260708.json
```

High-fee only:

```bash
python3 scripts/scrape_ichi_vaultinfo_current.py \
  --min-fee-bps 3000 \
  --csv-out artifacts/research/ichi/ichi_vaultinfo_current_high_fee_20260708.csv \
  --json-out artifacts/research/ichi/ichi_vaultinfo_current_high_fee_20260708.json
```

I could compile the script locally, but could not run the live network POST from this environment.

## Baseline candidate read

Filter used for the main baseline CSV:

- fee >= 3000 bps
- not retired
- position row
- TVL quality in `aligned/near/wide`
- farm TVL >= `$500`

Old broad `ichi_all_vaultinfo` result:

- 1737 total rows
- 312 rows marked Uniswap V3
- 257 non-retired high-fee rows after quality filter
- sum of filtered `farm_tvl` around `$3.22m` in the April snapshot

High-priority candidates to re-check live:

- Celo / Uniswap V3 / `USDt-WBTC`, fee `0.3%`, old TVL about `$119.6k`. Good fee and visible row. Needs Celo network deposit/withdraw check for USDT/WBTC path.
- Sonic / SwapX / `USDC.e-WETH`, fee `0.5%`, old TVL about `$41.2k`. Operationally interesting if Sonic deposits and WETH unwrap/bridge path are clean.
- Sonic / SwapX / `USDC.e-stS`, fee `0.5%`, old TVL about `$27.0k`. Better fee, but `stS` is not a clean Binance asset path.
- Base / Thirdfy / `VIRTUAL-TFY`, fee about `0.4076%`, old TVL about `$70.1k`. `VIRTUAL` has Binance spot/futures pages, but TFY side needs CEX/deposit check.
- Base / Thirdfy / `VIRTUAL-CEO`, fee about `0.4605%`, old TVL about `$31.7k`. Same operational caveat as above.
- Ethereum / Uniswap V3 / `1INCH-ICHI`, fee `0.3%`, old TVL about `$12.1k`. 1INCH side is CEX-friendly, ICHI side likely needs non-Binance or on-chain handling.
- BSC / Uniswap V3 / `USDC-ICHI`, fee `1%`, old TVL about `$8.6k`. Small but fee is good; CEX side depends on ICHI availability.
- Base / Equalizer / `USDC-ZRO`, fee `1%`, old TVL about `$1.4k`. Very small, but ZRO has Binance spot/futures pages and is a useful pilot shape.

Potentially attractive but operationally hard:

- BSC / PancakeSwap / `USDT-MSVP` and `MSVP-USDT`, fee `1%`, old TVL over `$1.4m` combined. MSVP needs CEX listing/deposit discovery.
- Hedera / Bonzo/SaucerSwap HBAR-side pools, fee `0.3%-1%`, multiple old rows with decent TVL. HBAR is CEX-friendly, but DOVU/BONZO/SAUCE routing is not.
- Flow / FlowSwap PYUSD0/USDF/WFLOW/WETH pools, fee `0.3%`, old rows look large. FLOW is CEX-friendly, but PYUSD0/USDF/WFLOW operational path is non-trivial.
- HyperEVM WHYPE pools, fee `0.3%-2%`, old rows look interesting, but Binance/network path is likely weak.

## Binance / CEX checks

Confirmed via public Binance pages during this pass:

- THE spot and THEUSDT futures pages exist.
- VIRTUAL spot and VIRTUALUSDT futures pages exist.
- ZRO spot and ZROUSDT futures pages exist.
- HBAR spot and HBARUSDT futures pages exist.
- FLOW spot and FLOWUSDT futures pages exist.
- CELO spot and CELOUSDT futures pages exist.
- 1INCH spot page exists.

Still not solved publicly:

- Exact deposit/withdraw availability by asset and network. This needs either Binance authenticated capital config API or manual deposit UI checks.
- Small-token CEX availability for MSVP, TFY, CEO, DOVU, BONZO, SAUCE, WFLOW, PYUSD0, USDF, stNIBI, LYNX, etc.

## Algebra ALM status

Algebra A-ALM exists as a product/codebase, but I did not find a public production registry of launched ALM vaults with TVL/fees.

Evidence:

- Algebra docs have an A-ALM page updated about 3 months ago.
- `cryptoalgebra/AlmVault` repo exists and describes `AlgebraVault`, `AlgebraVaultFactory`, `AlgebraVaultDepositGuard`, and farming distribution.
- Algebra site lists many Algebra-based DEXs including Blackhole, Camelot, Hydrex, THENA, QuickSwap, Nest, StellaSwap, SwapX, SparkDEX, KittenSwap, and Yaka.

Important bot implication:

- A-ALM rebalances through the `afterSwap` hook. Docs say a rebalance swap can cost about `+1M` gas, while non-rebalance plugin overhead is around `100k` gas. Simulation must account for this before trading A-ALM pools.

Conclusion: Algebra ALM is not ready as a plug-and-play candidate source yet. It needs separate factory/event discovery per DEX/chain.

## Bot work needed before scaling candidates

1. Replace or supplement `scripts/scrape_ichi_vaultinfo.py` with the new current scraper.
2. Add an on-chain verifier for vault rows:
   - detect vault type
   - read deposit side
   - read pool address/factory/fee
   - compute raw token balances and USD TVL
3. Build a CEX capability matrix:
   - spot pair exists
   - futures pair exists
   - bridge pair path exists via `additional_pair`
   - deposit/withdraw network is enabled
4. Generalize pool price reads:
   - current code assumes Algebra `globalState()`
   - Uniswap V3 needs `slot0()`
   - other DEX forks may differ
5. Generalize wrapped-native handling:
   - current special case is only Sonic `wS -> S`
   - WETH/WBNB/WFLOW/WHBAR style assets need explicit per-network policy
6. Add candidate config generator:
   - input: verified vault row + CEX matrix
   - output: `configs/params_*.json` draft plus required ABI/RPC checks
7. Keep capital manager runtime logic separate:
   - current allocation uses `weight ~ (1 / deposit_ratio)^3`
   - `deposit_ratio >= 0.95` gets zero allocation
   - this is useful at runtime, but should not be used as a static discovery metric.
