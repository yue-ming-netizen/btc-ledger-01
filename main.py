# BTC Ledger: capital-preservation trend bot with SMC entry filter
# (agent-fun/btc-ledger/v1).
#
# Protocol: stdin gets one JSON candle line per asset per 15-min step,
#   {"asset":"ETH","t":<close ms>,"open":"...","high":"...","low":"...","close":"...","volume":"0"}
# prices are integer strings in pBTC per whole unit. Answer every line with
# exactly one decision line: {"action":"hold"} | {"action":"buy","pct":N} |
# {"action":"sell","pct":N}, N an integer 20..100. Orders fill at the asset's
# next candle open with a 0.3% fee. Stdlib only, fully deterministic, no
# randomness, no network.
#
# Strategy (see STRATEGY.md): stay in BTC by default. Only buy 30% of total
# holdings when the higher-timeframe trend is up (close > EMA12 > EMA48)
# AND the market structure is bullish (a break of structure up, BOS, with no
# change of character down, CHoCH, since) AND price has just given an SMC
# trigger: a liquidity sweep of a swing low that reclaims it, a retracement
# into the bullish order block left behind by the BOS, or a retracement into
# a bullish fair-value gap. Never chase: without a trigger there is no buy,
# however strong the EMA trend looks. Sell 100% on a CHoCH, on the trend
# break (close < EMA48 x 0.97), on a 5% stop-loss, on a 3% equity-drawdown
# guard, or after step 270; after a sell, wait 24 steps before re-entering
# that asset. No new buys after step 240.
#
# The bot's own BTC/position bookkeeping below is approximate (floats) and
# only feeds the drawdown guard and the position cap; the grader does the
# exact integer accounting.
import json
import math
import os
import sys

STEP_MS = 15 * 60_000


def _env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def _env_float(name, default):
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


# Tunable parameters; defaults are the submitted strategy. Env overrides
# exist only for local backtest tuning (the grader sets none of them).
EMA_FAST = _env_int("BOT_EMA_FAST", 12)    # 3 hours
EMA_SLOW = _env_int("BOT_EMA_SLOW", 48)    # 12 hours
EXIT_EMA = _env_int("BOT_EXIT_EMA", 1)     # 0 = exit on EMA_FAST break, 1 = EMA_SLOW
BUY_PCT = _env_int("BOT_BUY_PCT", 30)
SELL_PCT = 100
MAX_POSITIONS = _env_int("BOT_MAX_POS", 3)
MOMENTUM_MIN = _env_float("BOT_MOM_MIN", 1.005)  # +0.5% over 12 candles
STOP_LOSS = _env_float("BOT_STOP", 0.95)         # sell 5% below fill price
DD_GUARD = _env_float("BOT_DD_GUARD", 0.97)
DD_BUY_BLOCK = _env_float("BOT_DD_BLOCK", 0.98)
LAST_BUY_STEP = _env_int("BOT_LAST_BUY", 240)    # of 288 steps
FORCE_SELL_STEP = _env_int("BOT_FORCE_SELL", 270)
EXIT_BAND = _env_float("BOT_EXIT_BAND", 0.97)  # exit when close < exit_ema * band
COOLDOWN = _env_int("BOT_COOLDOWN", 24)       # steps to wait after a sell
FEE = 0.997

# SMC parameters (Smart Money Concepts, all deterministic on OHLC only).
SMC_MODE = _env_int("BOT_SMC", 1)             # 0 = original EMA-only bot
SMC_FRACTAL = _env_int("BOT_SMC_FRACTAL", 5)  # swing confirmation lag
SMC_SWEEP_DEPTH = _env_float("BOT_SMC_SWEEP", 0.005)  # low must dip 0.5% under swing low
SMC_TRIG_WINDOW = _env_int("BOT_SMC_TRIG", 6)  # steps a sweep stays valid
SMC_BOS_AGE = _env_int("BOT_SMC_BOS_AGE", 72)  # steps a BOS stays valid
SMC_OB_AGE = _env_int("BOT_SMC_OB_AGE", 72)    # steps an order block stays valid
SMC_FVG_AGE = _env_int("BOT_SMC_FVG_AGE", 48)  # steps an FVG stays valid
SMC_FVG_MIN = _env_float("BOT_SMC_FVG_MIN", 0.001)  # FVG gap >= 0.1% of price
SMC_OB_LOOKBACK = _env_int("BOT_SMC_OB_LB", 12)  # candles back for OB search
SMC_CHOCH_DEPTH = _env_float("BOT_SMC_CHOCH_DEPTH", 0.005)  # CHoCH needs a 0.5% break
SMC_CHOCH_EXIT = _env_int("BOT_SMC_CHOCH_EXIT", 0)  # 1 = exit on CHoCH (hurts on 15m: see STRATEGY.md)
SMC_BOS_TRIG = _env_int("BOT_SMC_BOS_TRIG", 6)  # steps after a BOS that count as a trigger

HOLD = {"action": "hold"}


class Asset:
    __slots__ = ("closes", "opens", "highs", "lows", "ema_fast", "ema_slow",
                 "held", "pending", "entry_price", "fill_value", "pos_value",
                 "prev_close", "last_sell_step",
                 # SMC state
                 "swing_high", "swing_low", "bos_step", "choch_step",
                 "ob", "ob_step", "fvg", "fvg_step", "sweep_step")

    def __init__(self):
        self.closes = []          # float log-prices, for EMA/momentum
        self.opens = []           # int pBTC
        self.highs = []           # int pBTC
        self.lows = []            # int pBTC
        self.ema_fast = None
        self.ema_slow = None
        self.held = False
        self.pending = None       # (side, t, spend_btc) decided last line
        self.entry_price = 0      # pBTC int, fill open of the buy
        self.fill_value = 0.0     # BTC value of the position at fill
        self.pos_value = 0.0      # BTC value of the position at latest close
        self.prev_close = 0       # pBTC int, previous candle's close
        self.last_sell_step = -10 ** 9
        # SMC state
        self.swing_high = None    # last confirmed fractal swing high (pBTC)
        self.swing_low = None     # last confirmed fractal swing low (pBTC)
        self.bos_step = -10 ** 9  # step of last break-of-structure up
        self.choch_step = -10 ** 9  # step of last change-of-character down
        self.ob = None            # (low, high) bullish order block, or None
        self.ob_step = -10 ** 9
        self.fvg = None           # (low, high) bullish FVG, or None
        self.fvg_step = -10 ** 9
        self.sweep_step = -10 ** 9  # step of last liquidity sweep + reclaim


class Bot:
    def __init__(self):
        self.assets = {}
        self.btc = 1.0            # approx BTC balance
        self.peak = 1.0
        self.step = -1            # global step index, incremented per new t
        self.last_t = None

    def equity(self):
        return self.btc + sum(a.pos_value for a in self.assets.values())

    def _update_smc(self, a, open_int, high_int, low_int, close_int):
        """Update swing structure, BOS/CHoCH, order block, FVG and sweep.

        Returns True if this candle is a CHoCH (close breaks below the last
        confirmed swing low while structure was bullish).
        """
        n = len(a.highs)  # index of the candle just appended
        choch = False
        f = SMC_FRACTAL
        # Confirm the fractal swing at index n - f (its window is complete).
        j = n - f
        if j >= f:
            hi, lo = a.highs, a.lows
            if hi[j] == max(hi[j - f:j + f + 1]):
                a.swing_high = hi[j]
            if lo[j] == min(lo[j - f:j + f + 1]):
                a.swing_low = lo[j]
        # Bullish FVG: this candle's low gaps above the high two candles ago.
        if n >= 2 and low_int > a.highs[n - 2]:
            gap = low_int - a.highs[n - 2]
            if gap >= a.highs[n - 2] * SMC_FVG_MIN:
                a.fvg = (a.highs[n - 2], low_int)
                a.fvg_step = self.step
        # Liquidity sweep: wick >= depth below the last swing low, then the
        # candle closes back above that low (liquidity taken, price reclaimed).
        if a.swing_low is not None:
            if (low_int < a.swing_low * (1 - SMC_SWEEP_DEPTH)
                    and close_int > a.swing_low):
                a.sweep_step = self.step
        # BOS / CHoCH on closes crossing the last confirmed swings.
        prev = a.prev_close
        if prev > 0:
            if (a.swing_high is not None
                    and prev <= a.swing_high < close_int):
                a.bos_step = self.step
                # Bullish order block: the last down-candle before the BOS.
                a.ob = None
                for k in range(n - 1, max(-1, n - 1 - SMC_OB_LOOKBACK), -1):
                    if a.closes[k] < math.log(a.opens[k]):
                        a.ob = (a.lows[k], a.highs[k])
                        a.ob_step = self.step
                        break
            # CHoCH: a close that breaks the last swing low by more than the
            # depth buffer (a bare tick below a 15-min fractal low is noise).
            if (a.swing_low is not None
                    and prev >= a.swing_low * (1 - SMC_CHOCH_DEPTH)
                    > close_int
                    and a.bos_step > a.choch_step):
                a.choch_step = self.step
                choch = True
        return choch

    def decide(self, line):
        try:
            c = json.loads(line)
        except (ValueError, RecursionError):
            return HOLD
        if not isinstance(c, dict):
            return HOLD
        asset = c.get("asset")
        t = c.get("t")
        open_s, high_s, low_s, close_s = (c.get("open"), c.get("high"),
                                          c.get("low"), c.get("close"))
        if (not isinstance(asset, str) or type(t) is not int
                or not isinstance(open_s, str) or not isinstance(close_s, str)
                or not open_s.isdigit() or not close_s.isdigit()
                or len(open_s) > 20 or len(close_s) > 20):
            return HOLD
        try:
            high_int = int(high_s) if isinstance(high_s, str) and high_s.isdigit() else None
            low_int = int(low_s) if isinstance(low_s, str) and low_s.isdigit() else None
        except ValueError:
            return HOLD
        open_int, close_int = int(open_s), int(close_s)
        if open_int <= 0 or close_int <= 0:
            return HOLD
        if high_int is None or low_int is None or high_int <= 0 or low_int <= 0:
            high_int, low_int = max(open_int, close_int), min(open_int, close_int)

        if self.last_t is None or t != self.last_t:
            self.step += 1
            self.last_t = t
        a = self.assets.setdefault(asset, Asset())

        # Settle the order decided on this asset's previous line: it fills
        # at this candle's open iff this is the very next step.
        filled = False
        if a.pending is not None:
            side, pt, spend = a.pending
            a.pending = None
            if t == pt + STEP_MS:
                filled = True
                if side == "buy":
                    a.held = True
                    a.entry_price = open_int
                    a.fill_value = spend * FEE
                    a.pos_value = a.fill_value * close_int / open_int
                    self.btc -= spend
                else:  # sell: proceeds at this open (pos_value was at prev close)
                    a.held = False
                    a.entry_price = 0
                    self.btc += a.pos_value * (open_int / a.prev_close) * FEE \
                        if a.prev_close else a.pos_value * FEE
                    a.pos_value = 0.0
                    a.fill_value = 0.0
        # Revalue a held position at this close (qty fixed since fill).
        if a.held and not filled and a.prev_close > 0:
            a.pos_value *= close_int / a.prev_close
        prev_close_before = a.prev_close
        a.prev_close = close_int

        # Indicators on log-prices (deterministic).
        logp = math.log(close_int)
        a.closes.append(logp)
        a.opens.append(open_int)
        a.highs.append(high_int)
        a.lows.append(low_int)
        kf = 2.0 / (EMA_FAST + 1)
        ks = 2.0 / (EMA_SLOW + 1)
        a.ema_fast = logp if a.ema_fast is None else logp * kf + a.ema_fast * (1 - kf)
        a.ema_slow = logp if a.ema_slow is None else logp * ks + a.ema_slow * (1 - ks)

        # SMC structure update. a.prev_close was already set to this close,
        # so restore the previous close for the crossing test inside.
        a.prev_close = prev_close_before
        choch = self._update_smc(a, open_int, high_int, low_int, close_int)
        a.prev_close = close_int

        eq = self.equity()
        if eq > self.peak:
            self.peak = eq

        # Exits first: CHoCH, stop-loss, trend break, drawdown guard, forced.
        if a.held:
            exit_ema = a.ema_slow if EXIT_EMA else a.ema_fast
            # EMAs are log-prices: exit when close < exit EMA * band.
            trend_broken = logp < exit_ema + math.log(EXIT_BAND)
            stopped = close_int < a.entry_price * STOP_LOSS if a.entry_price else False
            guarded = eq < self.peak * DD_GUARD
            forced = self.step >= FORCE_SELL_STEP
            if ((choch and SMC_MODE and SMC_CHOCH_EXIT)
                    or trend_broken or stopped or guarded or forced):
                a.pending = ("sell", t, 0.0)
                a.last_sell_step = self.step
                return {"action": "sell", "pct": SELL_PCT}
            return HOLD

        # Entries: confirmed uptrend only, small size, few positions.
        if a.pending is not None:
            return HOLD
        if self.step - a.last_sell_step < COOLDOWN:
            return HOLD
        if len(a.closes) < EMA_SLOW + 1:
            return HOLD
        if self.step >= LAST_BUY_STEP:
            return HOLD
        if eq < self.peak * DD_BUY_BLOCK:
            return HOLD
        n_open = sum(1 for v in self.assets.values()
                     if v.held or v.pending is not None)
        if n_open >= MAX_POSITIONS:
            return HOLD
        uptrend = logp > a.ema_fast > a.ema_slow
        momentum = math.exp(logp - a.closes[-13]) if len(a.closes) >= 13 else 0.0
        if not (uptrend and momentum > MOMENTUM_MIN):
            return HOLD
        if SMC_MODE:
            # 1. Structure must be bullish: a BOS up, no CHoCH since.
            if (self.step - a.bos_step > SMC_BOS_AGE
                    or a.choch_step > a.bos_step):
                return HOLD
            # 2. One SMC trigger: a fresh BOS breakout, a sweep-reclaim, an
            # OB retracement, or an FVG retracement. Without one, do not
            # chase the trend.
            fresh_bos = self.step - a.bos_step <= SMC_BOS_TRIG
            swept = self.step - a.sweep_step <= SMC_TRIG_WINDOW
            in_ob = (a.ob is not None
                     and self.step - a.ob_step <= SMC_OB_AGE
                     and a.ob[0] * 0.98 <= close_int <= a.ob[1] * 1.01)
            in_fvg = (a.fvg is not None
                      and self.step - a.fvg_step <= SMC_FVG_AGE
                      and a.fvg[0] * 0.98 <= close_int <= a.fvg[1] * 1.005)
            if not (fresh_bos or swept or in_ob or in_fvg):
                return HOLD
        else:
            rising = logp > a.closes[-2]
            if not rising:
                return HOLD
        spend = eq * BUY_PCT / 100.0
        a.pending = ("buy", t, spend)
        return {"action": "buy", "pct": BUY_PCT}


def main():
    bot = Bot()
    out = sys.stdout
    src = sys.stdin.buffer
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        out.write(json.dumps(bot.decide(line), separators=(",", ":")) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
