"""Compare the original EMA-only bot vs the SMC-filtered bot.

Runs each variant on the full practice window and on each half (fresh bot
per half, as in STRATEGY.md), using backtest's exact integer replay.

Usage: python3 tools/smc_compare.py [env-override-variants...]
"""
import json
import os
import subprocess
import sys

sys.path.insert(0, str(__file__.rsplit("/", 1)[0]))
from backtest import build_feed, load_series, replay

ROOT = __file__.rsplit("/tools", 1)[0]


def run_with_env(steps, env):
    full = dict(os.environ)
    full.update(env)
    proc = subprocess.Popen(["python3", "main.py"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, text=True, env=full,
                            cwd=ROOT)
    decisions = []
    for _t, lines in steps:
        sd = []
        for line in lines:
            proc.stdin.write(json.dumps(line, separators=(",", ":")) + "\n")
            proc.stdin.flush()
            sd.append(json.loads(proc.stdout.readline()))
        decisions.append(sd)
    proc.stdin.close()
    proc.wait(timeout=10)
    return replay(steps, decisions)


def show(name, steps, env):
    m = run_with_env(steps, env)
    print(f"{name:34s} score={m['score_btc']:.6f} final={m['final_btc']:.6f} "
          f"dd={m['drawdown_ppm']/10000:.2f}% trades={m['trades']}")
    return m


data = load_series()
steps = build_feed(data)
half = len(steps) // 2
print(f"feed: {len(steps)} steps")
print("--- full window ---")
show("original (SMC off)", steps, {"BOT_SMC": "0"})
show("SMC (default: BOS trig 6, no CHoCH exit)", steps, {})
show("SMC, no BOS trigger", steps, {"BOT_SMC_BOS_TRIG": "0"})
show("SMC, BOS trig 3", steps, {"BOT_SMC_BOS_TRIG": "3"})
show("SMC, BOS trig 12", steps, {"BOT_SMC_BOS_TRIG": "12"})
show("SMC + buffered CHoCH exit 0.5%", steps, {"BOT_SMC_CHOCH_EXIT": "1"})
show("SMC, sweep-only trigger", steps, {"BOT_SMC_OB_AGE": "0", "BOT_SMC_FVG_AGE": "0", "BOT_SMC_BOS_TRIG": "0"})
show("SMC, OB/FVG only (no sweep, no BOS)", steps, {"BOT_SMC_TRIG": "0", "BOT_SMC_BOS_TRIG": "0"})
print("--- first half (choppy) ---")
show("original (SMC off)", steps[:half], {"BOT_SMC": "0"})
show("SMC (default)", steps[:half], {})
print("--- second half (trending) ---")
show("original (SMC off)", steps[half:], {"BOT_SMC": "0"})
show("SMC (default)", steps[half:], {})
