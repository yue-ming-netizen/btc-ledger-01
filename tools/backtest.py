"""Local replay for the BTC Ledger bounty (practice window Dec 1-4).

Builds the harness feed from the kit dataset (asset USD / BTC USD, integer
pBTC), runs a bot subprocess in lockstep, and replays it with the exact
integer rules from competition.yaml: orders fill at the next candle's open
with a 0.3% fee, score = final BTC * (1 - worst drawdown).

Usage: python3 tools/backtest.py [bot_cmd...]   (default: python3 main.py)
Also runs the hold and momentum baselines when called with --baselines.
"""
import gzip
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KIT = ROOT / "kit/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4-kit"
SCALE = 10 ** 12
START = 1_000_000_000_000  # pBTC
FEE_NUM, FEE_DEN = 9970, 10000
ASSETS = ["ETH", "SOL", "RAY"]


def load_series():
    data = {}
    for name in ["BTC"] + ASSETS:
        rows = []
        with gzip.open(KIT / f"dataset/candles/{name}.ndjson.gz", "rt") as f:
            for line in f:
                rows.append(json.loads(line))
        data[name] = {r["t"]: r for r in rows}
    return data


def build_feed(data):
    """One step per t (288), lines in ETH, SOL, RAY order, pBTC prices."""
    steps = []
    for t in sorted(data["BTC"]):
        lines = []
        for a in ASSETS:
            if t not in data[a]:
                continue
            r, b = data[a][t], data["BTC"][t]
            ro, rh, rl, rc = int(r["o"]), int(r["h"]), int(r["l"]), int(r["c"])
            bo, bh, bl, bc = int(b["o"]), int(b["h"]), int(b["l"]), int(b["c"])
            lines.append({
                "asset": a, "t": t,
                "open": str(ro * SCALE // bo),
                "high": str(rh * SCALE // bl),
                "low": str(rl * SCALE // bh),
                "close": str(rc * SCALE // bc),
                "volume": "0",
            })
        steps.append((t, lines))
    return steps


def value(qty, price):
    return qty * price // SCALE


def replay(steps, decisions):
    """decisions: list per step of list per line of dict. Returns metrics."""
    balance = START
    pos = {}          # asset -> qty (1e-12 units)
    latest = {}       # asset -> latest close pBTC
    pending = []      # (asset, side, spend_or_qty, decided_t) in order
    reserved = 0
    equity_curve = [START]
    trades = 0
    for step_idx, (t, lines) in enumerate(steps):
        # 1. Fill pending orders at this step's opens, in decision order.
        opens = {l["asset"]: int(l["open"]) for l in lines}
        still_pending = []
        for (asset, side, amount, decided_t) in pending:
            if asset not in opens:
                continue  # rejected: no candle at next step
            op = opens[asset]
            if side == "buy":
                spend = amount
                if spend > balance - reserved + spend:
                    continue
                qty = (spend * FEE_NUM // FEE_DEN) * SCALE // op
                if qty == 0:
                    reserved -= spend
                    continue
                balance -= spend
                reserved -= spend
                pos[asset] = pos.get(asset, 0) + qty
                trades += 1
            else:  # sell
                qty = amount
                if qty == 0 or pos.get(asset, 0) == 0:
                    continue
                qty = min(qty, pos[asset])
                proceeds = value(qty, op) * FEE_NUM // FEE_DEN
                balance += proceeds
                pos[asset] -= qty
                if pos[asset] == 0:
                    del pos[asset]
                trades += 1
        pending = still_pending
        # 2. Answer this step's lines in order, recording decisions.
        for line, d in zip(lines, decisions[step_idx]):
            latest[line["asset"]] = int(line["close"])
            if not isinstance(d, dict) or d.get("action") not in ("buy", "sell"):
                continue
            pct = d.get("pct")
            if type(pct) is not int or not 20 <= pct <= 100:
                continue
            e = balance + sum(value(q, latest[a]) for a, q in pos.items())
            if d["action"] == "buy":
                spend = e * pct // 100
                if spend > balance - reserved:
                    continue
                reserved += spend
                pending.append((line["asset"], "buy", spend, t))
            else:
                amt = (e * pct // 100) * SCALE // latest[line["asset"]]
                if amt == 0:
                    continue
                pending.append((line["asset"], "sell", amt, t))
        # 3. Equity at this step's closes.
        eq = balance + sum(value(q, latest[a]) for a, q in pos.items())
        equity_curve.append(eq)
    # Final liquidation at latest closes, fee per position.
    final = balance
    for a, q in pos.items():
        final += value(q, latest[a]) * FEE_NUM // FEE_DEN
    equity_curve.append(final)
    # Drawdown / score (exact integers).
    peak = equity_curve[0]
    worst_ratio_num, worst_ratio_den = 1, 1  # e_w / peak_w, smallest
    for e in equity_curve:
        if e > peak:
            peak = e
        if e * worst_ratio_den < worst_ratio_num * peak:
            worst_ratio_num, worst_ratio_den = e, peak
    score = final * worst_ratio_num // worst_ratio_den
    dd_ppm = (worst_ratio_den - worst_ratio_num) * 10**6 // worst_ratio_den
    return {
        "final_btc": final / SCALE,
        "score_btc": score / SCALE,
        "drawdown_ppm": dd_ppm,
        "trades": trades,
        "steps": len(steps),
    }


def run_bot(steps, cmd):
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            text=True, cwd=str(ROOT))
    decisions = []
    log = []
    for _t, lines in steps:
        step_dec = []
        for line in lines:
            proc.stdin.write(json.dumps(line, separators=(",", ":")) + "\n")
            proc.stdin.flush()
            ans = proc.stdout.readline()
            if not ans:
                raise RuntimeError("bot exited early / no answer")
            log.append(ans)
            try:
                step_dec.append(json.loads(ans))
            except ValueError:
                step_dec.append({"action": "hold"})
        decisions.append(step_dec)
    proc.stdin.close()
    proc.wait(timeout=10)
    return decisions, "".join(log)


def main():
    data = load_series()
    steps = build_feed(data)
    print(f"feed: {len(steps)} steps, "
          f"{sum(len(l) for _, l in steps)} lines")
    args = [a for a in sys.argv[1:] if a != "--baselines"]
    cmd = args or ["python3", "main.py"]
    decisions, log1 = run_bot(steps, cmd)
    m = replay(steps, decisions)
    print(f"bot {cmd}: final={m['final_btc']:.6f} BTC  "
          f"score={m['score_btc']:.6f} BTC  drawdown={m['drawdown_ppm']} ppm  "
          f"trades={m['trades']}")
    # Determinism: run twice, logs must match byte for byte.
    _, log2 = run_bot(steps, cmd)
    print("deterministic:", "YES" if log1 == log2 else "NO -- FAIL")
    buys = sum(1 for l in log1.splitlines() if '"buy"' in l)
    sells = sum(1 for l in log1.splitlines() if '"sell"' in l)
    print(f"decisions: buy={buys} sell={sells} "
          f"hold={len(log1.splitlines()) - buys - sells}")
    if "--baselines" in sys.argv:
        base = KIT / "baselines"
        for name, bcmd in [("hold", ["node", str(base / "hold/main.ts")]),
                           ("momentum", ["node", str(base / "momentum/main.ts")]),
                           ("momentum-py", ["python3", str(base / "momentum-python/main.py")])]:
            d, _ = run_bot(steps, bcmd)
            bm = replay(steps, d)
            print(f"baseline {name}: final={bm['final_btc']:.6f} BTC  "
                  f"score={bm['score_btc']:.6f} BTC  "
                  f"drawdown={bm['drawdown_ppm']} ppm  trades={bm['trades']}")


if __name__ == "__main__":
    main()
