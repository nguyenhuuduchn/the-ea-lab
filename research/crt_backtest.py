"""Candle range theory backtest (video F05), same rules as ea/CRT_EA.mq5.

    python research/crt_backtest.py is                 # R1, R4-R9: Jul 2021 - 2023
    python research/crt_backtest.py oos --best R7      # R10: opened once

Buy side (sell is the mirror): bar i-1 is the range; bar i goes below its low, closes back inside the range and does not go above
its high. Buy at the open of bar i+1, stop at the low of bar i, target at the high of bar i-1, 1% risk. Skipped if the stop is
closer than 0.5 x ATR(14). One trade at a time per market. Data, spread, commission and M1 fills come from fvg_backtest.py.
Coin flip: the same signals, stop distance and target distance, but a random direction.
"""
import argparse
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fvg_backtest as fb  # noqa: E402
from ob_backtest import flip, net, pf  # noqa: E402

SYMS = ("EURUSD", "GBPUSD", "XAUUSD")
SEEDS = 100
MIN_RISK = 0.5


# ---------------------------------------------------------------------------- signals
def crt(b, a, target=1.0, big=0.0):
    """[(signal bar, buy, stop, target)]: bar i-1 is the range, bar i sweeps one side and closes back inside."""
    out = []
    for buy in (True, False):
        x, sg = (b, 1) if buy else (flip(b), -1)
        h, l, c = x["h"], x["l"], x["c"]
        ok = np.zeros(len(c), bool)
        ok[1:] = (l[1:] < l[:-1]) & (c[1:] > l[:-1]) & (c[1:] < h[:-1]) & (h[1:] <= h[:-1])
        if big:
            ok[1:] &= (h[:-1] - l[:-1]) >= big * a[1:]
        for i in np.flatnonzero(ok):
            out.append((i, buy, sg * l[i], sg * (l[i - 1] + target * (h[i - 1] - l[i - 1]))))
    return out


# ---------------------------------------------------------------------------- execution
def to_market(raw, b, a, sim, digits):
    """Signals known at the close of bar i -> market orders at the open of bar i+1."""
    out, last = [], -1
    for i, buy, s, t in sorted(raw, key=lambda x: (x[0], not x[1])):
        if i == last or i + 1 >= len(b["t"]) or not a[i] > 0:
            continue
        k = int(b["m_start"][i + 1])
        sg = 1 if buy else -1
        e = float(sim.ao[k] if buy else sim.bo[k])
        risk = (e - s) * sg
        if risk < MIN_RISK * a[i] or (t - e) * sg <= 0:
            continue
        last = i
        out.append(dict(k=k, buy=buy, sl=round(float(s), digits), tp=round(float(t), digits), atr=a[i],
                        placed=b["t"][i + 1]))
    return out


def execute(sym, m1, sim, sigs, start, end, seed=None, deposit=10_000.0, risk_pct=1.0):
    rng = np.random.default_rng(seed) if seed is not None else None
    t0, t1 = fb.ts(start), fb.ts(end) + 86400
    d = fb.DIGITS[sym]
    bal, flat, rows = deposit, 0, []
    for s in sigs:
        k, buy, sl, tp = s["k"], s["buy"], s["sl"], s["tp"]
        if not t0 <= m1["t"][k] < t1 or k < flat:
            continue
        e = float(sim.ao[k] if buy else sim.bo[k])
        if rng is not None:
            ds, dt = abs(e - sl), abs(tp - e)
            buy = bool(rng.random() < 0.5)
            e = float(sim.ao[k] if buy else sim.bo[k])
            sl, tp = (round(e - ds, d), round(e + dt, d)) if buy else (round(e + ds, d), round(e - dt, d))
        sg = 1 if buy else -1
        lots = sim.lots(bal, risk_pct, e, sl)
        if lots == 0:
            continue
        x, px, why, worst = sim.run_position(buy, k, e, sl, tp, first_minute_tp=True)
        pnl = sg * (px - e) * sim.contract * lots
        comm = sim.commission_at(int(m1["t"][k])) * lots
        bal += pnl - comm
        rows.append((sg, s["placed"], m1["t"][k], m1["t"][x], e, px, sl, tp, lots, pnl, comm, sim.ao[k] - sim.bo[k],
                     abs(e - sl) / s["atr"], worst, why, bal))
        flat = x + 1
    return np.array(rows, dtype=fb.TRADE)


# ---------------------------------------------------------------------------- runs
RUNS = {"R1": {}, "R6": dict(tf=60), "R7": dict(tf=240), "R8": dict(target=0.5), "R9": dict(big=1.5)}
OUT = fb.ROOT / "videos" / "F05-candle-range-theory" / "trades"


@lru_cache(1)
def market(sym):
    return fb.load_m1(sym)


def build(sym, m1, costs=True, tf=15, **kw):
    b = fb.build_bars(m1, tf)
    a = fb.atr(b, 14)
    sim = fb.Sim(m1, sym, costs, 7.0)
    return sim, to_market(crt(b, a, **kw), b, a, sim, fb.DIGITS[sym])


def job(args):
    sym, kw, span, seeds = args
    m1 = market(sym)
    sim, sigs = build(sym, m1, **kw)
    if not seeds:
        return execute(sym, m1, sim, sigs, *span)
    return [execute(sym, m1, sim, sigs, *span, seed=s) for s in seeds]


def pooled(trs):
    allt = np.concatenate(trs)
    n = net(allt)
    eq = 30_000 + np.r_[0.0, np.cumsum(n[np.argsort(allt["close_t"], kind="stable")])]
    peak = np.maximum.accumulate(eq)
    risk = np.concatenate([np.abs(t["entry"] - t["sl"]) * fb.CONTRACT[s] * t["lots"] for s, t in zip(SYMS, trs)])
    r = n / risk
    w, lo = n[n > 0].mean(), -n[n < 0].mean()
    hr = allt["open_t"] // 3600 % 24
    ses = {}
    for name, a, z in (("asia", 0, 7), ("london", 7, 12), ("ny", 12, 17), ("late", 17, 24)):
        q = (hr >= a) & (hr < z)
        ses[name] = [int(q.sum()), round(float(pf(n[q])), 3)] if q.any() else [0, None]
    yr = allt["open_t"].astype("datetime64[s]").astype("datetime64[Y]").astype(int) + 1970
    rr = np.abs(allt["tp"] - allt["entry"]) / np.abs(allt["entry"] - allt["sl"])
    return {"trades": len(allt), "pf": round(float(pf(n)), 4), "pf_R": round(float(pf(r)), 4), "win": round(float((n > 0).mean() * 100), 2),
            "breakeven": round(float(lo / (w + lo) * 100), 2), "dd": round(float(((peak - eq) / peak).max() * 100), 1),
            "final": round(float(eq[-1])), "median_rr": round(float(np.median(rr)), 2),
            "comm_share": round(float(allt["commission"].sum() / allt["pnl"][allt["pnl"] > 0].sum() * 100), 1),
            "sym": {s: [len(t), round(float(pf(net(t))), 4), round(float(t["balance"][-1])), float(np.median(np.abs(t["entry"] - t["sl"])).round(5))]
                    for s, t in zip(SYMS, trs)},
            "session": ses, "year": {int(y): [int((yr == y).sum()), round(float(pf(n[yr == y])), 3)] for y in np.unique(yr)},
            "year_sym": {s: {int(y): [int(q.sum()), round(float(pf(net(t)[q])), 3)] for y in np.unique(yr)
                             for q in [t["open_t"].astype("datetime64[s]").astype("datetime64[Y]").astype(int) + 1970 == y] if q.any()}
                         for s, t in zip(SYMS, trs)}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("part", choices=["is", "oos"])
    ap.add_argument("--best")
    a = ap.parse_args()
    if a.part == "oos" and a.best not in RUNS:
        raise SystemExit("--best is needed: write it down before opening the locked years")
    OUT.mkdir(parents=True, exist_ok=True)
    span = (fb.IS_START, fb.IS_END) if a.part == "is" else (fb.OOS_START, fb.OOS_END)
    base = a.best if a.part == "oos" else "R1"
    tasks = {**RUNS, "nocost": {**RUNS[base], "costs": False}}
    chunks = [range(s, s + 25) for s in range(1, SEEDS + 1, 25)]
    res = {}
    with ProcessPoolExecutor(8) as ex:
        fut = {n: [ex.submit(job, (s, kw, span, None)) for s in SYMS] for n, kw in tasks.items()}
        coin = [[ex.submit(job, (s, RUNS[base], span, c)) for c in chunks] for s in SYMS]
        free = [ex.submit(job, (s, {**RUNS[base], "costs": False}, span, range(1, 11))) for s in SYMS]
        for n, fs in fut.items():
            trs = [f.result() for f in fs]
            res[n] = pooled(trs)
            for s, t in zip(SYMS, trs):
                fb.write_csv(t, OUT / f"{'OOS_' if a.part == 'oos' else ''}{n}_{s}.csv", s)
            print(n, json.dumps(res[n]), flush=True)
        seeds = [[t for f in fs for t in f.result()] for fs in coin]
        free = [f.result() for f in free]
    pfs = np.array([pf(np.concatenate([net(x[i]) for x in seeds])) for i in range(SEEDS)])
    mine = pf(np.concatenate([net(f.result()) for f in fut[base]]))
    res["coin"] = {"of": base, "median": round(float(np.median(pfs)), 4), "p5": round(float(np.percentile(pfs, 5)), 4),
                   "p95": round(float(np.percentile(pfs, 95)), 4), "max": round(float(pfs.max()), 4), "as_good": int((pfs >= mine).sum()),
                   "trades": round(float(np.mean([sum(len(x[i]) for x in seeds) for i in range(SEEDS)]))),
                   "sym": {s: [round(float(np.median([pf(net(t)) for t in x])), 4), int(sum(pf(net(t)) >= pf(net(f.result())) for t in x))]
                           for s, x, f in zip(SYMS, seeds, fut[base])}}
    res["coin"]["nocost_median_of_10"] = round(float(np.median([pf(np.concatenate([net(x[i]) for x in free])) for i in range(10)])), 4)
    print("coin", json.dumps(res["coin"]))
    (OUT / f"results_{a.part}.json").write_text(json.dumps(res, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
