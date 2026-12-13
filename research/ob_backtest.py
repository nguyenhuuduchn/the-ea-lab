"""Order block backtest (video F03) on Exness M1. Data, costs and M1 fills come from fvg_backtest.py.

    python research/ob_backtest.py is       # R1, R4, R6-R9: Jul 2021 - 2023
    python research/ob_backtest.py random   # R5: 100 random runs per market
    python research/ob_backtest.py oos --best R6   # R10: opened once
    python research/ob_backtest.py h4       # extra check added after R10: H4, both periods

Rules, buy side (sell is the mirror); bars are M1 bid resampled, like MT5 charts:
  - swing high: high above the highs of SWING bars on each side, known once the right-hand bars have closed
  - break of structure: a bar closes above the latest swing high; every swing can be broken once
  - low of the leg: lowest low after the swing high, up to the breaking bar
  - order block:
      bos     last down-close candle at or before the low of the leg (not before the swing high)
      strict  bos + the leg leaves a fair value gap >= 0.3 ATR + the low of the leg is below the latest swing low
              that was known before it
      loose   down candle followed by an up candle with a body >= 1.5 x the mean body of the 20 bars before it,
              closing above the down candle's high; no structure
  - buy limit at the high (mid: middle) of the order block candle, stop at the low of the leg, target 2R, 1% risk
  - skipped if entry - stop < 0.5 ATR(14), or if price is already at or below the entry
  - cancelled after 96 bars or when a newer order block appears; signals during an open trade are ignored
"""
import argparse
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fvg_backtest as fb  # noqa: E402

SYMS = ("EURUSD", "GBPUSD", "XAUUSD")
OUT = fb.ROOT / "videos" / "F03-order-block" / "trades"
SWING, EXPIRY, MIN_RISK, MIN_GAP, RR = 5, 96, 0.5, 0.3, 2.0
RUNS = {"R1": {}, "R4": dict(costs=False), "R6": dict(tf=60), "R7": dict(kind="loose"), "R8": dict(kind="strict"),
        "R9": dict(entry="mid")}


def swings(x: np.ndarray, n: int) -> np.ndarray:
    """True where x is strictly above its n neighbours on both sides."""
    ok = np.zeros(len(x), bool)
    if len(x) > 2 * n:
        mid = x[n:-n]
        ok[n:-n] = np.logical_and.reduce([(mid > x[n - k:len(x) - n - k]) & (mid > x[n + k:len(x) - n + k])
                                          for k in range(1, n + 1)])
    return ok


def flip(b: dict) -> dict:
    """Mirror prices, so that the sell side can use the buy-side code."""
    return {"o": -b["o"], "h": -b["l"], "l": -b["h"], "c": -b["c"]}


def buy_blocks(b: dict, a: np.ndarray, kind: str, n: int = SWING) -> list:
    """[(signal bar, order block bar, stop price)] for the buy side."""
    o, h, l, c = b["o"], b["h"], b["l"], b["c"]
    out = []
    if kind == "loose":
        body = np.abs(c - o)
        for i in range(21, len(c)):
            if c[i - 1] < o[i - 1] and c[i] > o[i] and c[i] > h[i - 1] and body[i] >= 1.5 * body[i - 20:i].mean():
                out.append((i, i - 1, min(l[i - 1], l[i])))
        return out
    sh, sl = swings(h, n), swings(-l, n)
    last_low = np.full(len(c), -1)                  # latest swing low already known at the open of each bar
    m = -1
    for i in range(len(c)):
        last_low[i] = m
        if i >= n and sl[i - n]:
            m = i - n
    top = -1                                        # latest unbroken swing high
    for i in range(len(c)):
        if i >= n and sh[i - n]:
            top = i - n
        if top < 0 or c[i] <= h[top]:
            continue
        s, top = top, -1
        low = i - int(np.argmin(l[s + 1:i + 1][::-1]))       # latest one if several are equal
        ob = low
        while ob >= s and not c[ob] < o[ob]:
            ob -= 1
        if ob < s:
            continue
        if kind == "strict":
            gap = max((l[j + 1] - h[j - 1] for j in range(ob + 1, i)), default=0.0)
            if not (gap > 0 and gap >= MIN_GAP * a[i]):
                continue
            if last_low[low] < 0 or l[low] >= l[last_low[low]]:
                continue
        out.append((i, ob, min(l[low], l[ob])))
    return out


def signals(b: dict, a: np.ndarray, kind: str, entry: str, digits: int) -> list:
    """Every valid order block as (signal bar, is_buy, entry, stop), by bar. The buy side goes first on a tie."""
    out = []
    for buy in (True, False):
        bb = b if buy else flip(b)
        sg = 1 if buy else -1
        for i, ob, stop in buy_blocks(bb, a, kind):
            e = bb["h"][ob] if entry == "edge" else (bb["h"][ob] + bb["l"][ob]) / 2
            e, stop = round(float(sg * e), digits), round(float(sg * stop), digits)
            if np.isfinite(a[i]) and abs(e - stop) >= MIN_RISK * a[i] and (e - stop) * sg > 0:
                out.append((i, buy, e, stop))
    out.sort(key=lambda s: (s[0], not s[1]))
    return [s for k, s in enumerate(out) if k == 0 or s[0] != out[k - 1][0]]


def backtest(sym, m1, *, tf=15, kind="bos", entry="edge", start=fb.IS_START, end=fb.IS_END, costs=True, deposit=10_000.0,
             risk_pct=1.0, commission_per_lot=7.0, expiry=EXPIRY, atr_period=14):
    b = fb.build_bars(m1, tf)
    a = fb.atr(b, atr_period)
    sim = fb.Sim(m1, sym, costs, commission_per_lot)
    t0, t1, nb = fb.ts(start), fb.ts(end) + 86400, len(b["t"])
    sigs = [s for s in signals(b, a, kind, entry, fb.DIGITS[sym]) if s[0] + 1 < nb and t0 <= b["t"][s[0] + 1] < t1]
    trades, balance, flat_from = [], deposit, 0
    for k, (i, buy, e, stop) in enumerate(sigs):
        p = i + 1                                             # the order goes in at the open of bar p
        m_open = b["m_start"][p]
        if m_open < flat_from:
            continue
        if (e >= sim.ao[m_open]) if buy else (e <= sim.bo[m_open]):
            continue
        lots = sim.lots(balance, risk_pct, e, stop)
        if lots == 0:
            continue
        until = min(p + expiry, nb)
        if k + 1 < len(sigs):
            until = min(until, sigs[k + 1][0] + 1)            # replaced by the next order block
        f, fill = sim.fill_limit(buy, e, m_open, b["m_end"][until - 1])
        if f is None:
            continue
        risk = abs(e - stop)
        tp = round(float(e + RR * risk if buy else e - RR * risk), fb.DIGITS[sym])
        x, px, why, worst = sim.run_position(buy, f, fill, stop, tp, first_minute_tp=False)
        pnl = (1 if buy else -1) * (px - fill) * sim.contract * lots
        comm = sim.commission_at(int(m1["t"][f])) * lots
        balance += pnl - comm
        trades.append((1 if buy else -1, b["t"][p], m1["t"][f], m1["t"][x], fill, px, stop, tp, lots, pnl, comm,
                       (m1["ao"][f] - m1["bo"][f]) if costs else 0.0, risk / a[i], worst, why, balance))
        flat_from = x + 1
    return np.array(trades, dtype=fb.TRADE)


# ---------------------------------------------------------------------------- pooled numbers
def net(tr):
    return tr["pnl"] - tr["commission"]


def pf(n):
    return n[n > 0].sum() / -n[n < 0].sum() if (n < 0).any() else float("inf")


def pooled(trs: dict) -> dict:
    allt = np.concatenate(list(trs.values()))
    n = net(allt)
    eq = 30_000 + np.r_[0.0, np.cumsum(n[np.argsort(allt["close_t"], kind="stable")])]
    peak = np.maximum.accumulate(eq)
    return {"trades": len(allt), "pf": pf(n), "win": (n > 0).mean() * 100, "dd": ((peak - eq) / peak).max() * 100,
            "final": eq[-1], "avg_win_R": n[n > 0].mean(), "avg_loss": n[n < 0].mean()}


def show(tag, trs):
    s = pooled(trs)
    print(f"{tag:12s} {s['trades']:6d} trades  PF {s['pf']:.3f}  win {s['win']:.1f}%  DD {s['dd']:.1f}%  $30,000 -> {s['final']:,.0f}  |  "
          + "  ".join(f"{k} {len(t)} PF {pf(net(t)):.3f} ${t['balance'][-1]:,.0f}" for k, t in trs.items()), flush=True)


def details(trs):
    allt = np.concatenate(list(trs.values()))
    n, hr = net(allt), allt["open_t"] // 3600 % 24
    for name, lo, hi in (("Asia 00-07", 0, 7), ("London 07-12", 7, 12), ("NY 12-17", 12, 17), ("17-24", 17, 24)):
        w = (hr >= lo) & (hr < hi)
        print(f"  {name}: {w.sum()} trades, PF {pf(n[w]):.3f}")
    win, loss = n[n > 0].mean(), -n[n < 0].mean()
    print(f"  break-even win rate {loss / (win + loss) * 100:.1f}%  commission / gross profit "
          f"{allt['commission'].sum() / allt['pnl'][allt['pnl'] > 0].sum() * 100:.1f}%")
    for s, t in trs.items():
        print(f"  {s}: median stop {np.median(np.abs(t['entry'] - t['sl'])):.5f}, {np.median(t['sl_atr']):.3f} ATR")


def random_runs(data, base: dict, tag: str, tf: int, start: str, end: str, seeds=100):
    """Random entries with the base run's median stop and about its number of trades, pooled over the three markets."""
    nets, counts = [[] for _ in range(seeds)], []
    for sym, tr in base.items():
        m1, want, stop = data[sym], len(tr), float(np.median(tr["sl_atr"]))
        kw = dict(tf=tf, start=start, end=end, random_sl_atr=stop)
        prob = 0.02
        for _ in range(6):                                    # tune the entry probability to the trade count
            got = np.mean([len(fb.backtest(sym, m1, random_prob=prob, seed=1000 + s, **kw)) for s in range(3)])
            if abs(got / want - 1) < 0.02:
                break
            prob = min(1.0, prob * want / got)
        c = []
        for s in range(seeds):
            t = fb.backtest(sym, m1, random_prob=prob, seed=s + 1, **kw)
            fb.write_csv(t, OUT / f"{tag}_{sym}_s{s + 1}.csv", sym)
            nets[s].append(net(t))
            c.append(len(t))
        counts.append(np.mean(c))
        pfs = [pf(x[-1]) for x in nets]
        print(f"  {sym}: prob {prob:.4f}, stop {stop:.3f} ATR, {np.mean(c):.0f} trades (wanted {want}), median PF {np.median(pfs):.3f}", flush=True)
    pfs = np.array([pf(np.concatenate(x)) for x in nets])
    mine = pf(np.concatenate([net(t) for t in base.values()]))
    print(f"{tag}: random PF median {np.median(pfs):.3f}, p5 {np.percentile(pfs, 5):.3f}, p95 {np.percentile(pfs, 95):.3f}, "
          f"{sum(counts):.0f} trades; {(pfs >= mine).sum()} of {seeds} runs >= {mine:.3f}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["is", "random", "oos", "h4"])
    ap.add_argument("--best", choices=["R1", "R6", "R7", "R8", "R9"])
    args = ap.parse_args()
    data = {s: fb.load_m1(s) for s in SYMS}

    def run(tag, save, **kw):
        trs = {s: backtest(s, data[s], **kw) for s in SYMS}
        for s, t in trs.items():
            fb.write_csv(t, OUT / f"{save}_{s}.csv", s)
        show(save, trs)
        return trs

    if args.what == "is":
        for tag, kw in RUNS.items():
            trs = run(tag, tag, **kw)
            details(trs)
    elif args.what == "random":
        random_runs(data, {s: backtest(s, data[s]) for s in SYMS}, "R5", 15, fb.IS_START, fb.IS_END)
    elif args.what == "h4":                                   # run after the locked years were open: never used to choose
        for tag, start, end in (("H4is", fb.IS_START, fb.IS_END), ("H4oos", fb.OOS_START, fb.OOS_END)):
            trs = run(tag, tag, tf=240, start=start, end=end)
            random_runs(data, trs, tag + "rnd", 240, start, end)
            fvg = {s: fb.backtest(s, data[s], tf=240, start=start, end=end) for s in SYMS}
            for s, t in fvg.items():
                fb.write_csv(t, OUT / f"{tag}_fvg_{s}.csv", s)
            show(tag + "_fvg", fvg)
    else:
        if not args.best:
            raise SystemExit("--best is needed: write BEST_VARIANT into script.md first")
        span = dict(start=fb.OOS_START, end=fb.OOS_END)
        best = run("R10", "R10", **RUNS[args.best], **span)
        details(best)
        for name, tag in (("bos", "R1"), ("loose", "R7"), ("strict", "R8")):
            if tag != args.best:
                run(tag, f"R10_{name}", **RUNS[tag], **span)
        run("nc", "R10_nocost", **{**RUNS[args.best], "costs": False}, **span)
        random_runs(data, best, "R10rnd", RUNS[args.best].get("tf", 15), fb.OOS_START, fb.OOS_END)


if __name__ == "__main__":
    main()
