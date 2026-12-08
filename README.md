# BTC Ledger: Capital-Preservation Trend Bot

Entry for make.fun bounty
`u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4` — $50 prize
(1st $30 / 2nd $14 / 3rd $6), free entry, deadline 2026-12-11 12:00 UTC.
Final window: 15-minute candles of ETH, SOL, RAY quoted in BTC,
Dec 11 12:15 UTC – Dec 14 12:00 UTC (288 steps). Score = final BTC ×
(1 − worst drawdown); at least one filled trade is required to be eligible.

## The bot

`main.py` (Python 3 stdlib only, no network, deterministic) reads one JSON
candle line per asset on stdin and answers each with exactly one decision
line (`hold` / `buy` / `sell`, pct an integer 20–100).

Strategy in one line: stay in BTC by default; buy 30% of holdings only
when the trend is up (close > EMA12 > EMA48 and +0.5% over 12 candles)
**and** the market structure is bullish (a break of structure up, with no
change of character since) **and** price has just given an SMC trigger — a
fresh BOS breakout, a 0.5% liquidity sweep of a swing low that reclaims it,
a retracement into the bullish order block, or a retracement into a bullish
fair-value gap. Never chase a trend without a trigger. Sell everything on
a wide trend break (close < EMA48 × 0.97), a 5% stop-loss, a 3%
equity-drawdown guard, or after step 270; 24-step cooldown after a sell.
Full rationale, including why there is deliberately **no** CHoCH exit:
`STRATEGY.md`.

## Run it

```sh
python3 main.py < candles.ndjson
```

## Local verification

`tools/backtest.py` rebuilds the harness feed from the kit's practice
dataset (Dec 1–4, 2026) and replays the bot with the exact integer rules
(next-open fills, 0.3% fee, score = final × (1 − drawdown)):

```
$ python3 tools/backtest.py --baselines
feed: 288 steps, 864 lines
bot ['python3', 'main.py']: final=1.063561 BTC  score=1.037789 BTC
    drawdown=2.42%  trades=6
deterministic: YES
decisions: buy=3 sell=3 hold=858
baseline hold: final=1.000000 BTC  score=1.000000 BTC  drawdown=0 ppm  trades=0
baseline momentum: final=0.787967 BTC  score=0.620892 BTC  drawdown=21.20%  trades=440
```

The SMC-filtered bot is essentially tied with the original EMA-only bot on
the practice window (1.0378 vs 1.0387; see `STRATEGY.md` for the full
comparison and the split-half check). Its value is structural, not a
backtest jump: it refuses to buy an extended trend without a trigger, and
it refuses to buy at all after a change of character until a fresh BOS —
the two behaviours that matter most on unseen data, where chasing tops is
what kills the score. `tools/smc_compare.py` reproduces the comparison
(original vs SMC variants, full window and halves).

## Status

Built and verified locally. Not yet pushed to GitHub, not yet submitted —
submission needs a wallet signature (handled separately).
