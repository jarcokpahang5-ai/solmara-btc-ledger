# Strategy: Solmara BTC Ledger

## What the bot does

The bot trades ETH and SOL against BTC on 15-minute candles, starting from
1 BTC of paper money. It never trades RAY.

1. **Start fully invested.** On the first candles it buys 50% of total
   holdings in ETH and 50% in SOL. Over a three-day window the drift of alts
   against BTC is what pays; sitting in BTC earns exactly nothing, and the
   practice window (1–4 Dec 2026) rose 7–10% for every asset. A bot that
   waits for confirmation gives up the first hours of any move for no benefit.
2. **Per-asset breakdown exit.** A position is sold in full when the asset's
   8-candle (2-hour) return falls below −2%. Eight candles is long enough
   that one noisy 15-minute print cannot trigger it, and short enough that a
   real breakdown is caught within two hours.
3. **Re-entry.** After an exit, the asset is bought back when its 8-candle
   return recovers above +1%. The asymmetry (−2% out, +1% back in) keeps the
   bot from churning on the same noise that stopped it out.
4. **Portfolio drawdown guard.** If total holdings fall more than 3% below
   their peak, every position is sold to BTC. This is the layer that saves
   the entry on a slow bleed: when prices grind down 0.03% a candle, no
   single asset's 8-candle return ever prints −2%, but the portfolio guard
   still fires. After a guard exit, re-entry follows the same +1% rule.
5. **RAY is never traded.** Of the three assets RAY has the widest 15-minute
   moves (about 0.46% standard deviation vs 0.31% for ETH), so its guard
   exits fire most often and each round trip costs 0.6% in fees. ETH and SOL
   carry the trade.

## Why not plain trend-following

Backtests on the practice window show the usual momentum bots lose money
here: the 1-candle momentum baseline finishes at 0.79 BTC with a 21%
drawdown, because 15-minute candles are mostly noise and every whipsaw
costs 0.6% in fees plus a one-candle fill lag. EMA-crossover and Donchian
variants score 0.92–1.02 on the practice window while buy-and-hold scores
1.05–1.07. The lesson is that exits must be rare and only for real
breakdowns, and entries must not wait for confirmation. This bot is
buy-and-hold with two catastrophe exits instead of a trend system.

## Backtest summary (exact-integer replay of the kit's ledger)

| scenario | score (BTC) | final (BTC) | worst drawdown | trades |
| --- | --- | --- | --- | --- |
| practice window, 1–4 Dec | 1.054 | 1.076 | 2.10% | 2 |
| practice window, time-reversed | 0.944 | 0.972 | 2.86% | 4 |
| crash then flat (noisy) | 0.957 | ~1.00 | ~2.5% | 4 |
| rally after a dip (noisy) | 0.990 | ~1.05 | ~3% | 5 |
| slow −10% bleed (noisy) | 0.938 | ~0.97 | ~3% | 6 |
| buy-and-hold ETH for comparison: 1.069 on the practice window but 0.82
| on the reversed window and 0.79 on a crash — the guard trades a little
| upside for a much better worst case. |

Scenarios were evaluated on the practice window, its time reversal, its
thirds, and synthetic noisy crash/rally/bleed paths with per-asset
15-minute volatility matched to the real data. No parameter was tuned to a
single window: the 8-candle/−2%/+1%/3% guard settings are the flattest
region of the grid, not a peak.

## How it decides, mechanically

The bot mirrors the replay ledger exactly in integer arithmetic (pBTC for
BTC, 10^-12 units for quantities), so it always knows its BTC balance, its
quantities, its pending fills and its total holdings. An order decided on an
asset's line fills at the open of that asset's next candle; the mirror
applies the fill when the asset's next line arrives at exactly t + 15
minutes, and drops the order if the next line comes later (no candle). All
signal math is exact integer comparison on the price strings — no floats,
no randomness, no clock, no network — so two runs on the same candles give
identical answers. A buy is never placed while the portfolio sits in
drawdown-guard territory.

## Limits

The strategy is a directional bet that alts outperform BTC over the final
three days, with exits that cap the damage when they do not. If alts fall
steadily and recover slowly, the guard exits and the re-entry rule can leave
the bot in BTC while prices recover. That is the deliberate price of the
drawdown protection, which is what the score rewards: score = final BTC ×
(1 − worst drawdown).
