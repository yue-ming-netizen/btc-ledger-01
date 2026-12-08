# Strategy: BTC Ledger — Capital-Preservation Trend Bot with SMC Entry Filter

## Goal

Score = final BTC × (1 − worst drawdown). A trade only helps if its expected
gain beats both the 0.3% fee (each way) and the drawdown it can cause. So the
bot is deliberately lazy: BTC is the safe default, trades are few, small
enough to cap the damage, and exits are wide enough that 15-minute noise does
not whipsaw it.

## Rules

- **Universe:** ETH, SOL, RAY quoted in BTC, 15-minute candles, 288 steps.
- **Default position:** 100% BTC. BTC quoted in BTC is always 1, so sitting
  in BTC has zero drawdown by construction.
- **Entry (all must hold):**
  - Warm-up done: at least 49 closes seen (EMA48 needs history).
  - Confirmed uptrend: close > EMA12 > EMA48 (log-price EMAs, 3h / 12h).
  - Momentum: +0.5% over the last 12 candles (3h), i.e. above the fee.
  - Market structure bullish (SMC): a break of structure up (BOS — a close
    above the last confirmed 5-candle-fractal swing high) within the last
    72 steps, and no change of character down (CHoCH — a close breaking the
    last confirmed swing low) since that BOS. After a CHoCH, no new buys
    until a fresh BOS.
  - One SMC trigger (no chasing without one):
    - a fresh BOS breakout (within 6 steps), or
    - a liquidity sweep: a candle wicks ≥ 0.5% below the last swing low and
      closes back above it (within 6 steps), or
    - a retracement into the bullish order block — the last down-candle
      before the BOS (within 72 steps), or
    - a retracement into a bullish fair-value gap — a gap ≥ 0.1% between
      the low and the high two candles earlier (within 48 steps).
  - Equity within 2% of its peak (no buying into a drawdown).
  - Fewer than 3 positions open; step < 240 (no late entries that would be
    force-liquidated at the end with a fee).
  - Size: **30% of total holdings** per buy (the minimum is 20%; 30% was
    chosen after backtesting — see below).
- **Exit (sell 100% of that asset):**
  - Trend break: close falls below EMA48 × 0.97 (a wide band, not the fast
    EMA — exiting on EMA12 cost ~4% on the practice window to whipsaws).
  - Stop-loss: close 5% below the fill price.
  - Drawdown guard: total equity 3% below its peak — sell everything.
  - Forced: step ≥ 270, close all positions before the end.
  - After any sell, that asset is on cooldown for 24 steps (6h) so a choppy
    market cannot make the bot re-enter immediately.
- **Deliberately no CHoCH exit.** A CHoCH exit was tested and rejected: on
  15-minute data a close below a 5-candle-fractal swing low is mostly noise,
  and exiting on it cut winning positions after 3–11 steps (e.g. RAY bought
  step 57, sold step 60 flat). Even with a 0.5% break buffer it scored
  0.987–1.014 vs 1.038 without it, with 10–12 trades instead of 6. The wide
  EMA48 × 0.97 exit already does the trend-break job. The CHoCH is still
  used — as an entry block, not an exit.
- **Determinism:** no randomness, no network, no wall-clock, no float
  comparisons on fill-critical values; the same input always gives the same
  decisions (verified: two runs on the practice window produce byte-identical
  decision logs).

## Why this shape

On the practice window (Dec 1–4, 2026) all three assets rose 7–10% against
BTC, yet the one-candle momentum baseline scored only 0.621 (440 trades,
21% drawdown) — it bought tops and sold bottoms and paid the fee 440 times.
A narrow-band version of this bot (exit on EMA12, 1.5% stop) scored 0.960
with 24 trades. Widening the exit band to EMA48 × 0.97 and adding the
cooldown cut that to 6 trades and lifted the score to **1.039**.

## SMC optimisation (Dec 9, 2026)

The SMC filter was added on top of the EMA bot and compared on the same
practice window (`tools/smc_compare.py`, exact integer replay):

| Bot | Score (BTC) | Final (BTC) | Worst DD | Trades |
|-----|-------------|-------------|----------|--------|
| Hold (no trade, ineligible for prizes) | 1.000 | 1.000 | 0.00% | 0 |
| Momentum baseline (kit) | 0.621 | 0.788 | 21.20% | 440 |
| Original EMA-only bot | 1.039 | 1.062 | 2.24% | 6 |
| **SMC bot (submitted)** | **1.038** | **1.064** | **2.42%** | **6** |
| SMC + CHoCH exit (rejected) | 0.987–1.014 | 1.014–1.040 | 2.51–2.71% | 10–12 |
| SMC sweep-only trigger (rejected) | 1.027 | 1.051 | 2.33% | 6 |
| SMC, no BOS trigger (rejected) | 1.035 | 1.061 | 2.42% | 6 |

Honest reading: on this window the SMC version is essentially tied with the
original (−0.001 score, slightly higher final BTC, slightly higher
drawdown). The entries move — RAY a step earlier (48 vs 49, on the fresh
BOS), ETH/SOL later (129 vs 54/74, waiting for structure + a trigger) — but
all three positions are still held to the forced exit at step 270, so the
outcome barely changes. The filter's value is on unseen data: it cannot buy
an extended trend with no trigger, and it cannot buy after a structure
break. That is the behaviour that protects the score when the final window
does not trend as cleanly as Dec 1–4 did.

Robustness (split halves, fresh bot per half):

| Half | Original | SMC |
|------|----------|-----|
| First half (choppy) | 0.985 / final 0.997, DD 1.25% | **0.986 / final 0.998, DD 1.16%** |
| Second half (trending) | 1.050 / final 1.069, DD 1.78% | 1.050 / final 1.069, DD 1.78% |

The SMC bot is no worse in the choppy half and identical in the trending
half. No parameter was tuned to a single best point: the trigger set (BOS 6
steps, sweep 0.5% / 6 steps, OB 72 steps, FVG 48 steps) was chosen from
signal-density counts (sweeps 6–10 per asset, BOS 5–10 per asset on the
window), and the neighbouring variants score within 0.003 of each other.

## Local verification (practice window, exact integer replay)

| Bot | Score (BTC) | Final (BTC) | Worst DD | Trades |
|-----|-------------|-------------|----------|--------|
| Hold (no trade, ineligible for prizes) | 1.000 | 1.000 | 0.00% | 0 |
| Momentum baseline (kit) | 0.621 | 0.788 | 21.20% | 440 |
| This bot | **1.038** | **1.064** | **2.42%** | **6** |

The final window (Dec 11–14) is unseen data; nothing here is fitted to it.

## Files

- `main.py` — the bot (Python 3 stdlib only, run as `python3 main.py`).
  `BOT_SMC=0` restores the original EMA-only bot for comparison.
- `tools/backtest.py` — local exact-integer replay + determinism check.
- `tools/tune.py` — parameter-variant comparison used during development.
- `tools/smc_compare.py` — original vs SMC variants, full window and halves.
