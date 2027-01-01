"""F08: the liquidity sweep + order block + fair value gap entry of The Trading Geek, as one mechanical rule set.

    python research/sniper_backtest.py is
    python research/sniper_backtest.py oos --best S2     # opened once

The rules and every choice I had to make are in README.md. Buy side (the sell side mirrors it):
  1. break of structure: a bar closes above the latest known swing high (SWING bars on each side)
  2. the low of that leg swept the latest swing low known before it
  3. order block: the last down-close candle at or before the low of the leg, its whole range (high to low)
  4. fair value gap >= MIN_GAP x ATR(14) inside the leg whose near edge or far edge lies inside the order block
  5. aggressive entry: buy limit at the near edge of that gap; no gap in the block: at the high of the block
     stop: low of the gap's first candle (gap entry) or low of the leg (block entry); target 2R
Costs and fills on M1 are the ones of fvg_backtest.py.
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
from ob_backtest import flip, pf, net, swings  # noqa: E402

SYMS = ("EURUSD", "GBPUSD", "XAUUSD")
SWING, EXPIRY, MIN_RISK, MIN_GAP, RR = 5, 96, 0.5, 0.3, 2.0
RUNS = {"S1": {}, "S2": dict(tf=60), "S3": dict(tf=240), "S4": dict(entry="block"), "S5": dict(confirm=True)}
OUT = fb.ROOT / "videos" / "F08-trading-geek-sniper-entry" / "trades"


def execute(sym, m1, sim, sigs, start, end, seed=None, deposit=10_000.0, risk_pct=1.0):
    rng = np.random.default_rng(seed) if seed is not None else None
    t0, t1 = fb.ts(start), fb.ts(end) + 86400
    d = fb.DIGITS[sym]
    bal, flat, rows = deposit, 0, []
    for s in sigs:
        k, buy, sl, tp = s["k"], s["buy"], s["sl"], s["tp"]
        if not t0 <= m1["t"][k] < t1 or k < flat:
            continue
        limit = "fill" in s
        e = s["fill"] if limit else float(sim.ao[k] if buy else sim.bo[k])
        if rng is not None:
            ds, dt = abs(e - sl), abs(tp - e)
            k = min(k + 1, len(m1["t"]) - 1) if limit else k
            buy, limit = bool(rng.random() < 0.5), False
            e = float(sim.ao[k] if buy else sim.bo[k])
            sl, tp = (round(e - ds, d), round(e + dt, d)) if buy else (round(e + ds, d), round(e - dt, d))
        sg = 1 if buy else -1
        lots = sim.lots(bal, risk_pct, e, sl)
        if lots == 0:
            continue
        if s.get("be"):
            one = round(e + sg * abs(e - sl), d)
            x, px, why, worst = sim.run_position(buy, k, e, sl, one, first_minute_tp=not limit)
            if why == "tp":
                x, px, why, worst = sim.run_position(buy, x, e, e, tp, first_minute_tp=False)
                why = "be" if why == "sl" else why
        else:
            x, px, why, worst = sim.run_position(buy, k, e, sl, tp, first_minute_tp=not limit)
        dl = s.get("deadline")
        if dl is not None and x >= dl > k:
            x, px, why = dl, float(sim.bo[dl] if buy else sim.ao[dl]), "time"
        pnl = sg * (px - e) * sim.contract * lots
        comm = sim.commission_at(int(m1["t"][k])) * lots
        bal += pnl - comm
        rows.append((sg, s["placed"], m1["t"][k], m1["t"][x], e, px, sl, tp, lots, pnl, comm, sim.ao[k] - sim.bo[k],
                     abs(e - sl) / s["atr"], worst, why, bal))
        flat = x + 1
    return np.array(rows, dtype=fb.TRADE)


@lru_cache(1)
def market(sym):
    return fb.load_m1(sym)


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


def setups(b, a, entry="gap", n=SWING):
    """Buy side: [(signal bar, entry price, stop price, 'gap' or 'block')]."""
    o, h, l, c = b["o"], b["h"], b["l"], b["c"]
    sh, sl = swings(h, n), swings(-l, n)
    last_low, m = np.full(len(c), -1), -1
    for i in range(len(c)):
        last_low[i] = m                                # known at the open of bar i
        if i >= n and sl[i - n]:
            m = i - n
    out, top = [], -1
    for i in range(len(c)):
        if i >= n and sh[i - n]:
            top = i - n
        if top < 0 or c[i] <= h[top]:
            continue
        s, top = top, -1                               # each swing high is broken once
        low = i - int(np.argmin(l[s + 1:i + 1][::-1]))
        if last_low[low] < 0 or l[low] >= l[last_low[low]]:
            continue                                   # no sweep, no trade
        ob = low
        while ob >= s and not c[ob] < o[ob]:
            ob -= 1
        if ob < s:
            continue
        zone_hi, zone_lo = h[ob], min(l[ob], l[low])
        pick = None
        if entry == "gap":
            for j in range(ob + 1, i):                 # bar j is the middle candle of the gap, known when j+1 has closed
                near, far = l[j + 1], h[j - 1]
                if near - far >= MIN_GAP * a[i] and far <= zone_hi and near >= zone_lo:
                    pick = (min(near, zone_hi), l[j - 1], "gap")
                    break                              # the gap closest to the origin of the move
        out.append((i, *(pick or (zone_hi, zone_lo, "block"))))
    return out


def orders(b, a, digits, entry="gap"):
    out = []
    for buy in (True, False):
        sg = 1 if buy else -1
        for i, e, s, kind in setups(b if buy else flip(b), a, entry):
            e, s = round(float(sg * e), digits), round(float(sg * s), digits)
            if np.isfinite(a[i]) and a[i] > 0 and (e - s) * sg >= MIN_RISK * a[i]:
                out.append((i, buy, e, s, kind))
    out.sort(key=lambda x: (x[0], not x[1]))
    return [x for k, x in enumerate(out) if k == 0 or x[0] != out[k - 1][0]]


def fills(b, a, sim, m1, digits, entry="gap", confirm=False):
    """Signals for execute. confirm: after the touch, wait for a close above the high of the bar that touched the entry."""
    sig, nb, out = orders(b, a, digits, entry), len(b["t"]), []
    for q, (i, buy, e, s, _) in enumerate(sig):
        p, sg = i + 1, 1 if buy else -1
        if p >= nb:
            continue
        k0 = int(b["m_start"][p])
        if (e >= sim.ao[k0]) if buy else (e <= sim.bo[k0]):
            continue                                   # already through the entry
        until = min(p + EXPIRY, nb, sig[q + 1][0] + 1 if q + 1 < len(sig) else nb)
        if until <= p:
            continue
        k, fill = sim.fill_limit(buy, e, k0, int(b["m_end"][until - 1]))
        if k is None:
            continue
        if not confirm:
            r = abs(e - s)
            out.append(dict(k=k, buy=buy, sl=s, tp=round(e + sg * RR * r, digits), atr=a[i], fill=fill, placed=b["t"][p]))
            continue
        z = int(np.searchsorted(b["t"], m1["t"][k], side="right")) - 1
        for j in range(z + 1, min(z + 6, nb - 1)):     # five bars to confirm, as in F07
            if (b["l"][j] <= s) if buy else (b["h"][j] >= s):
                break
            if (b["c"][j] > b["h"][z]) if buy else (b["c"][j] < b["l"][z]):
                kk = int(b["m_start"][j + 1])
                ee = float(sim.ao[kk] if buy else sim.bo[kk])
                r = (ee - s) * sg
                if r >= MIN_RISK * a[i]:
                    out.append(dict(k=kk, buy=buy, sl=s, tp=round(ee + sg * RR * r, digits), atr=a[i], placed=b["t"][j + 1]))
                break
    return sorted(out, key=lambda x: x["k"])


def job(args):
    sym, kw, span, seeds, costs = args
    kw = dict(kw)
    m1 = market(sym)
    b = fb.build_bars(m1, kw.pop("tf", 15))
    a = fb.atr(b, 14)
    sim = fb.Sim(m1, sym, costs, 7.0)
    sig = fills(b, a, sim, m1, fb.DIGITS[sym], **kw)
    if seeds is None:
        return execute(sym, m1, sim, sig, *span)
    return [execute(sym, m1, sim, sig, *span, seed=s) for s in seeds]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("part", choices=["is", "oos"])
    ap.add_argument("--best", choices=RUNS)
    x = ap.parse_args()
    if x.part == "oos" and not x.best:
        raise SystemExit("--best is needed: choose the variant on the test years first")
    span = (fb.IS_START, fb.IS_END) if x.part == "is" else (fb.OOS_START, fb.OOS_END)
    base, pre, res = x.best or "S1", "OOS_" if x.part == "oos" else "", {}
    OUT.mkdir(parents=True, exist_ok=True)
    chunks = [range(s, s + 25) for s in range(1, 101, 25)]
    with ProcessPoolExecutor(6) as ex:
        fut = {n: [ex.submit(job, (s, kw, span, None, True)) for s in SYMS] for n, kw in RUNS.items()}
        fut["nocost"] = [ex.submit(job, (s, RUNS[base], span, None, False)) for s in SYMS]
        coin = [[ex.submit(job, (s, RUNS[base], span, c, True)) for c in chunks] for s in SYMS]
        for n, fs in fut.items():
            trs = [f.result() for f in fs]
            res[n] = pooled(trs)
            for s, t in zip(SYMS, trs):
                fb.write_csv(t, OUT / f"{pre}{n}_{s}.csv", s)
            print(n, res[n]["trades"], res[n]["pf"], res[n]["final"], {s: v[:2] for s, v in res[n]["sym"].items()}, flush=True)
        seeds = [[t for f in fs for t in f.result()] for fs in coin]
    pfs = np.array([pf(np.concatenate([net(y[i]) for y in seeds])) for i in range(100)])
    res["coin"] = {"of": base, "median": round(float(np.median(pfs)), 4), "p5": round(float(np.percentile(pfs, 5)), 4), "p95": round(float(np.percentile(pfs, 95)), 4),
                   "as_good": int((pfs >= pf(np.concatenate([net(f.result()) for f in fut[base]]))).sum()), "pfs": [round(float(p), 4) for p in pfs]}
    print("coin", {k: v for k, v in res["coin"].items() if k != "pfs"})
    (OUT / f"results_{x.part}.json").write_text(json.dumps(res, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
