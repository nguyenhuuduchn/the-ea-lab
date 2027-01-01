"""F09: can Claude read a chart? 500 anonymous charts, one question each: which level is hit first?

    PY = python research/read_charts.py
    PY make                      # draws the charts and hides the answers (needs the M1 data)
    PY ask [--limit 10]          # shows them to Claude through the Claude Code CLI, 10 per call; can be stopped and resumed
    PY score                     # opens the answers once

The rules are in README.md. The pictures carry no symbol, date, timeframe or price: the last close is 100.
Besides the 500 charts there are 50 upside-down copies (does the answer turn around too?) and 50 exact repeats (does it say the same twice?).
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fvg_backtest as fb  # noqa: E402

OUT = fb.ROOT / "videos" / "F09-can-ai-read-a-chart" / "data"
SYMS = ("EURUSD", "GBPUSD", "XAUUSD")
N, EXTRA, BARS, TF, LEVEL, SEED = 500, 50, 120, 60, 2.0, 20270208
MODEL = "claude-opus-5-6"
PROMPT = """There are {n} chart images in this folder: {names}. Read every one of them.
Each shows 120 one-hour candles of a real market. The name of the market, the dates and the prices are hidden; the last close is 100.
Two dashed lines are at the same distance above and below the last close. For each chart, decide which line price touches first after the last candle.
Judge every chart on its own. Answer with one JSON object per line and nothing else, for example:
{{"chart": "0001", "call": "up", "confidence": 55, "reason": "at most 15 words"}}
"call" is "up" or "down", always one of the two. "confidence" is your probability in percent that the call is right, from 50 to 100."""


def outcome(m1, b, i, level):
    """+1 / -1: which of close +- level is touched first after bar i, on M1 bid; 0 if both in the same minute or never."""
    c, k0 = b["c"][i], int(b["m_end"][i])
    for s in range(k0, len(m1["t"]), 20_000):
        up, dn = m1["bh"][s:s + 20_000] >= c + level, m1["bl"][s:s + 20_000] <= c - level
        hit = up | dn
        if hit.any():
            j = int(np.argmax(hit))
            return 0 if up[j] and dn[j] else (1 if up[j] else -1), s + j
    return 0, None


def draw(o, h, l, c, level, path):
    from PIL import Image, ImageDraw
    W, H, S = 1000, 600, 2
    img = Image.new("RGB", (W * S, H * S), "white")
    d = ImageDraw.Draw(img)
    scale = 100.0 / c[-1]
    o, h, l, c, level = o * scale, h * scale, l * scale, c * scale, level * scale
    lo, hi = min(l.min(), 100 - level), max(h.max(), 100 + level)
    pad = (hi - lo) * .04
    slot = (W - 60) / (len(c) + 14)

    def Y(z):
        return (hi + pad - z) / (hi - lo + 2 * pad) * H * S

    for z, col in ((100 + level, "#0a7d32"), (100 - level, "#c0262d")):
        for x in range(0, W * S, 28):
            d.line((x, Y(z), x + 16, Y(z)), fill=col, width=4)
    for i in range(len(c)):
        x = (30 + slot * (i + .5)) * S
        col = "#0a7d32" if c[i] >= o[i] else "#c0262d"
        d.line((x, Y(h[i]), x, Y(l[i])), fill=col, width=3)
        a, z = Y(max(o[i], c[i])), Y(min(o[i], c[i]))
        d.rectangle((x - slot * .32 * S, a, x + slot * .32 * S, max(z, a + 2)), fill=col)
    img.resize((W, H), Image.LANCZOS).save(path)


def make(load=fb.load_m1):
    if (OUT / "answers.json").exists():
        raise SystemExit("already made: delete data/ to start again")
    (OUT / "charts").mkdir(parents=True, exist_ok=True)
    rng, rows = np.random.default_rng(SEED), []
    for s, sym in enumerate(SYMS):
        m1 = load(sym)
        b = fb.build_bars(m1, TF)
        a = fb.atr(b, 14)
        ok = np.flatnonzero((b["t"] >= fb.ts(fb.IS_START)) & (np.arange(len(a)) >= BARS))
        want, used = N // 3 + (s < N % 3), []
        for i in rng.permutation(ok):
            if len(used) == want:
                break
            if any(abs(i - j) < BARS for j in used):   # no two charts share a candle
                continue
            res, k = outcome(m1, b, i, LEVEL * a[i])
            if not res:
                continue
            used.append(i)
            q = slice(i - BARS + 1, i + 1)
            rows.append(dict(sym=sym, bar=int(b["t"][i]), up=res, level=float(LEVEL * a[i]), close=float(b["c"][i]), hours=round((int(m1["t"][k]) - int(b["t"][i])) / 3600 - 1, 1),
                             spread=float(m1["ao"][b["m_end"][i]] - m1["bo"][b["m_end"][i]]) if int(b["m_end"][i]) < len(m1["t"]) else 0.0,
                             drift=int(np.sign(b["c"][i] - b["c"][i - 20])) or 1, kind="main", ohlc=[b[z][q].tolist() for z in "ohlc"]))
        if len(used) < want:
            raise SystemExit(f"{sym}: only {len(used)} charts without overlap")
    pick = rng.permutation(len(rows))
    for kind, idx in (("mirror", pick[:EXTRA]), ("repeat", pick[EXTRA:2 * EXTRA])):
        for i in idx:
            r = {**rows[i], "kind": kind, "of": int(i)}
            if kind == "mirror":
                o, h, l, c = (np.array(x) for x in r["ohlc"])
                m = 2 * c[-1]
                r.update(ohlc=[(m - o).tolist(), (m - l).tolist(), (m - h).tolist(), (m - c).tolist()], up=-r["up"], drift=-r["drift"])
            rows.append(r)
    order = rng.permutation(len(rows))
    names = {int(j): f"{n:04d}" for n, j in enumerate(order, 1)}
    for j, r in enumerate(rows):
        r["chart"] = names[j]
        if "of" in r:
            r["of"] = names[r["of"]]
        draw(*(np.array(x) for x in r.pop("ohlc")), r["level"], OUT / "charts" / f"{names[j]}.png")
    for r in rows:                                           # no broker prices in the published file, only the cost as a share of the distance
        r["cost"] = (r.pop("spread") + COMMISSION[r["sym"]]) / r.pop("level")
        r.pop("close")
    (OUT / "answers.json").write_text(json.dumps(sorted(rows, key=lambda r: r["chart"]), indent=0), encoding="utf-8")
    print(len(rows), "charts in", OUT / "charts")


def ask(limit, per=10):
    log = OUT / "calls.jsonl"
    done = {json.loads(x)["chart"] for x in log.read_text(encoding="utf-8").splitlines()} if log.exists() else set()
    todo = [p for p in sorted((OUT / "charts").glob("*.png")) if p.stem not in done][:limit]
    exe = shutil.which("claude")
    lock = Lock()

    def one(n):
        batch = todo[n:n + per]
        with tempfile.TemporaryDirectory() as tmp:         # an empty folder: no CLAUDE.md, no answers, no project files
            for p in batch:
                shutil.copy(p, tmp)
            r = subprocess.run([exe, "-p", "--model", MODEL, "--allowedTools", "Read",
                                "--strict-mcp-config", "--output-format", "json"], cwd=tmp, capture_output=True, text=True, encoding="utf-8", timeout=900,
                               input=PROMPT.format(n=len(batch), names=", ".join(p.name for p in batch)))   # by stdin: claude.cmd cuts a multi-line argument
        if r.returncode:
            raise RuntimeError(f"claude failed: {r.stdout[-500:]} {r.stderr[-500:]}")
        msg = json.loads(r.stdout)
        got = {}
        for x in re.findall(r"\{[^{}]*\}", msg["result"]):
            try:
                z = json.loads(x)
            except ValueError:
                continue
            if z.get("call") in ("up", "down"):
                got[str(z["chart"]).zfill(4)] = z
        good = [p.stem for p in batch if p.stem in got]
        with lock, log.open("a", encoding="utf-8") as f:
            for c in good:
                f.write(json.dumps({**got[c], "chart": c, "model": MODEL}, ensure_ascii=False) + "\n")
        print(f"batch {n // per + 1}/{-(-len(todo) // per)}  answered {len(good)}/{len(batch)}  usage {msg.get('usage', {}).get('output_tokens')} out, cost figure {msg.get('total_cost_usd')}", flush=True)

    with ThreadPoolExecutor(4) as ex:                      # each call is its own session with its own 10 charts
        fs = [ex.submit(one, n) for n in range(0, len(todo), per)]
        try:
            for f in fs:
                f.result()
        except Exception as e:                             # stop asking, keep what was answered; run again to resume
            ex.shutdown(cancel_futures=True)
            raise SystemExit(str(e))


COMMISSION = {"EURUSD": 5e-5, "GBPUSD": 7e-5, "XAUUSD": .07}      # round turn, as a price distance per unit


def score():
    from math import comb
    ans = {r["chart"]: r for r in json.loads((OUT / "answers.json").read_text(encoding="utf-8"))}
    calls = {}
    for x in (OUT / "calls.jsonl").read_text(encoding="utf-8").splitlines():
        z = json.loads(x)
        calls.setdefault(z["chart"], z)                    # the first answer counts
    main_ = [(ans[c], z) for c, z in calls.items() if ans[c]["kind"] == "main"]
    sg = lambda z: 1 if z["call"] == "up" else -1
    n = len(main_)
    if n < N:
        print(f"WARNING: {n} of {N} charts answered")
    right = np.array([sg(z) == a["up"] for a, z in main_])
    k = int(right.sum())
    tail = sum(comb(n, i) for i in range(max(k, n - k), n + 1)) / 2 ** n
    conf = np.array([float(z["confidence"]) for _, z in main_])
    r = np.array([(1 if ok else -1) - a["cost"] for ok, (a, _) in zip(right, main_)])
    res = {"n": n, "right": k, "share": round(k / n * 100, 1), "p_two_sided": round(min(1.0, 2 * tail), 4), "calls_up": round(float(np.mean([sg(z) == 1 for _, z in main_]) * 100), 1),
           "always_up": round(float(np.mean([a["up"] == 1 for a, _ in main_]) * 100), 1), "with_last_20_candles": round(float(np.mean([a["up"] == a["drift"] for a, _ in main_]) * 100), 1),
           "against_last_20_candles": round(float(np.mean([a["up"] == -a["drift"] for a, _ in main_]) * 100), 1),
           "claude_follows_drift": round(float(np.mean([sg(z) == a["drift"] for a, z in main_]) * 100), 1),
           "mean_confidence": round(float(conf.mean()), 1), "by_symbol": {s: [int(q.sum()), round(float(right[q].mean() * 100), 1)] for s in SYMS if (q := np.array([a["sym"] == s for a, _ in main_])).any()},
           "by_confidence": {f"{lo}-{hi - 1}": [int(q.sum()), round(float(right[q].mean() * 100), 1)] for lo, hi in ((50, 55), (55, 60), (60, 70), (70, 101)) if (q := (conf >= lo) & (conf < hi)).any()},
           "pf_after_costs": round(float(r[r > 0].sum() / -r[r < 0].sum()), 3)}
    for kind, sign in (("mirror", -1), ("repeat", 1)):
        pair = [(sg(z), sg(calls[ans[c]["of"]])) for c, z in calls.items() if ans[c]["kind"] == kind and ans[c]["of"] in calls]
        res[kind + "_consistent"] = [sum(x == sign * y for x, y in pair), len(pair)]
    print(json.dumps(res, indent=1))
    (OUT / "results.json").write_text(json.dumps(res, indent=1), encoding="utf-8")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("part", choices=["make", "ask", "score"])
    ap.add_argument("--limit", type=int, default=10_000)
    x = ap.parse_args()
    make() if x.part == "make" else ask(x.limit) if x.part == "ask" else score()
