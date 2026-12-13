"""Fixed size vs martingale vs grid on one entry signal (video F02), same rules as ea/MM_EA.mq5.

    python research/mm_backtest.py is       # R1-R9, Jul 2021 - 2023
    python research/mm_backtest.py oos --best <variant>   # R10, once

Data, spread and commission come from fvg_backtest.py (same channel protocol).
Entry, the same for all: RSI(14) of H1 closes below 30 (from 30 or above) -> buy at the next bar's open; closes above
70 -> sell. Signals only count while flat. D = 2 x ATR(14) of the signal bar. Base size: lot that loses $100 over D.
  fixed       SL = TP = D, always the base size
  martingale  SL = TP = D, risk doubles after every loss, back to base after a win (cap: also after `cap` doublings)
  grid        no SL; one more order every D against the last fill (lot x mult); all closed at average price + D
Blown: fixed/martingale when the next order is not affordable (loss at SL + commission > balance, or margin); grid when
equity reaches 0. Leverage 1:500, stop-out 0%. A grid order without free margin is skipped and that basket adds no more.
Fills on M1, pessimistic: SL before TP; in a minute where the grid adds an order it cannot also take profit.
Commission (round turn) is charged when a position opens. Not modelled: slippage, swap.
"""
import argparse
import csv
import datetime as dt
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
import fvg_backtest as fb  # noqa: E402

OUT = fb.ROOT / "videos" / "F02-martingale-grid-fixed" / "trades"
SYMS = ("EURUSD", "GBPUSD", "XAUUSD")
DEPOSIT, BASE, LEV = 10_000.0, 100.0, 500.0
BASE_METHODS = {"fixed": dict(mode="fixed"), "martingale": dict(mode="martingale"), "grid": dict(mode="grid")}
VARIANTS = {
    "mart_small": dict(mode="martingale", base=10.0), "grid_small": dict(mode="grid", base=10.0),   # R6
    "mart_cap4": dict(mode="martingale", cap=4),                                                    # R7
    "grid_stop": dict(mode="grid", basket_stop=2000.0),                                             # R8
    "grid_x15": dict(mode="grid", mult=1.5),                                                        # R9
}


def rsi(c: np.ndarray, n: int = 14) -> np.ndarray:
    """MT5's RSI: first average is simple, then Wilder smoothing."""
    d = np.diff(c)
    up, dn = np.maximum(d, 0.0), np.maximum(-d, 0.0)
    out = np.full(len(c), np.nan)
    if len(c) <= n:
        return out
    u, v = up[:n].mean(), dn[:n].mean()
    for i in range(n, len(c)):
        if i > n:
            u, v = (u * (n - 1) + up[i - 1]) / n, (v * (n - 1) + dn[i - 1]) / n
        out[i] = 100.0 - 100.0 / (1.0 + u / v) if v > 0 else (100.0 if u > 0 else 50.0)
    return out


def signals(b: dict, lo=30.0, hi=70.0) -> np.ndarray:
    """+1 / -1 at the bar whose OPEN is traded (signal bar = the one before)."""
    r = rsi(b["c"])
    s = np.zeros(len(r), dtype=int)
    with np.errstate(invalid="ignore"):
        s[1:][(r[1:] < lo) & (r[:-1] >= lo)] = 1
        s[1:][(r[1:] > hi) & (r[:-1] <= hi)] = -1
    return np.r_[0, s[:-1]]


class Market:
    """M1 data, H1 bars, signals and ATR of one symbol, shared by all runs."""
    def __init__(self, sym: str, m1: dict | None = None, tf: int = 60, atr_period: int = 14):
        self.sym, self.m1 = sym, m1 if m1 is not None else fb.load_m1(sym)
        self.b = fb.build_bars(self.m1, tf)
        self.atr = fb.atr(self.b, atr_period)
        self.sig = signals(self.b)
        self.sims = {c: fb.Sim(self.m1, sym, c, 7.0) for c in (True, False)}


def run(mk: Market, mode: str, start: int, end: int, *, costs=True, base=BASE, cap=None, mult=1.0, basket_stop=None,
        seed=None, prob=None, deposit=DEPOSIT, curve=False) -> dict:
    """One account from `start` to `end` (epoch seconds). Returns the closed trades/baskets and how it ended."""
    sim, b, m, digits = mk.sims[costs], mk.b, mk.m1, fb.DIGITS[mk.sym]
    i0, i1 = np.searchsorted(m["t"], [start, end])
    p0, p1 = np.searchsorted(b["t"], [start, end])
    if seed is None:
        sig = mk.sig
    else:                                              # random bar, random direction
        rng = np.random.default_rng(seed)
        sig = np.zeros(len(b["t"]), dtype=int)
        sig[p0:p1] = np.where(rng.random(p1 - p0) < prob, rng.choice([-1, 1], p1 - p0), 0)
    eq = np.full(i1 - i0, np.nan) if curve else None   # account equity at the worst price of each minute
    bal, losses, flat, blown_t, rows = deposit, 0, i0, 0, []

    def mark(a, z, pos_lots, avg, sign, balance):
        if eq is None or z <= a:
            return
        px = sim.bl[a:z] if sign > 0 else sim.ah[a:z]
        eq[a - i0:z - i0] = balance + sign * (px - avg) * pos_lots * sim.contract if pos_lots else balance

    for p in p0 + np.flatnonzero(sig[p0:p1]):
        k = int(b["m_start"][p])
        if k < flat or not mk.atr[p - 1] > 0:
            continue
        sign = int(sig[p])
        D = round(2.0 * float(mk.atr[p - 1]), digits)
        entry = float(sim.ao[k] if sign > 0 else sim.bo[k])
        comm_lot = sim.commission_at(int(m["t"][k]))
        risk = base * 2 ** losses if mode == "martingale" else base
        lots = round(np.floor(risk / (D * sim.contract) / 0.01 + 1e-9) * 0.01, 2)
        if lots < 0.01:
            lots = 0.01
        margin = lots * sim.contract * entry / LEV
        if lots * D * sim.contract + lots * comm_lot > bal or margin > bal:
            blown_t = int(m["t"][k])
            break
        mark(flat, k, 0, 0, 1, bal)

        if mode != "grid":
            sl, tp = round(entry - sign * D, digits), round(entry + sign * D, digits)
            x, px, why, worst = sim.run_position(sign > 0, k, entry, sl, tp, first_minute_tp=True)
            if x >= i1:                                # still open when the period ends
                x, why = i1 - 1, "end"
                px = float(sim.bo[x] if sign > 0 else sim.ao[x])
                worst = float(sim.bl[k:i1].min() if sign > 0 else sim.ah[k:i1].max())
            comm = lots * comm_lot
            mark(k, x + 1, lots, entry, sign, bal - comm)
            pnl = sign * (px - entry) * lots * sim.contract
            if pnl - comm < -bal:                      # gapped past the stop for more than the account: it ends at 0
                pnl, blown_t = comm - bal, int(m["t"][x])
            bal += pnl - comm
            low = bal if why == "sl" else bal - pnl + min(0.0, sign * (worst - entry) * lots * sim.contract)
            rows.append((sign, int(m["t"][k]), int(m["t"][x]), 1, lots, lots, D, entry, float(px), pnl, comm,
                         losses, low, why, bal))
            if why == "sl":
                losses = 0 if cap is not None and losses >= cap else losses + 1
            elif why == "tp":
                losses = 0
            flat = x + 1
            if blown_t:
                bal = 0.0
                break
            continue

        # ---------------- grid basket
        fills, sizes, next_lot = [entry], [lots], lots
        comm, can_add, j, low, why = lots * comm_lot, True, k, bal, None
        while why is None:
            tot = sum(sizes)
            avg = sum(f * s for f, s in zip(fills, sizes)) / tot
            tp = round(avg + sign * D, digits)
            lvl = round(fills[-1] - sign * D, digits)
            # bid at which the basket is worth: equity 0, or the basket stop
            zero = avg - sign * (bal - comm) / (tot * sim.contract)
            stop = avg - sign * (basket_stop - comm) / (tot * sim.contract) if basket_stop else None
            a, hit, step = j, None, 2048
            while a < i1:
                z = min(a + step, i1)
                if sign > 0:
                    h_add, h_tp, h_zero = sim.al[a:z] <= lvl, sim.bh[a:z] >= tp, sim.bl[a:z] <= zero
                    h_stop = sim.bl[a:z] <= stop if stop is not None else np.zeros(z - a, bool)
                else:
                    h_add, h_tp, h_zero = sim.bh[a:z] >= lvl, sim.al[a:z] <= tp, sim.ah[a:z] >= zero
                    h_stop = sim.ah[a:z] >= stop if stop is not None else np.zeros(z - a, bool)
                if not can_add:
                    h_add = np.zeros(z - a, bool)
                any_ = h_add | h_tp | h_zero | h_stop
                if any_.any():
                    hit = a + int(np.argmax(any_))
                    o = hit - a
                    f_add, f_tp, f_zero, f_stop = h_add[o], h_tp[o], h_zero[o], h_stop[o]
                    break
                a, step = z, step * 2
            last = hit if hit is not None else i1 - 1
            mark(j, last + 1, tot, avg, sign, bal - comm)
            seg = sim.bl[j:last + 1].min() if sign > 0 else sim.ah[j:last + 1].max()
            low = min(low, bal - comm + sign * (float(seg) - avg) * tot * sim.contract)
            if hit is None:
                x, px, why = last, float(sim.bo[last] if sign > 0 else sim.ao[last]), "end"
                break
            added = False
            while can_add and f_add:                   # every level this minute reaches, worst case first
                side_open = float(sim.ao[hit] if sign > 0 else sim.bo[hit])
                far = float(sim.al[hit] if sign > 0 else sim.bh[hit])
                lvl = round(fills[-1] - sign * D, digits)
                if sign * (far - lvl) > 0:
                    break
                px_add = min(lvl, side_open) if sign > 0 else max(lvl, side_open)     # gapped through: the open
                size = max(0.01, round(np.floor(next_lot * mult / 0.01 + 1e-9) * 0.01, 2)) if mult != 1.0 else lots
                used = sum(sizes) * sim.contract * px_add / LEV
                tot, avg = sum(sizes), sum(f * s for f, s in zip(fills, sizes)) / sum(sizes)
                equity = bal - comm + sign * (px_add - avg) * tot * sim.contract
                if equity <= 0 or (basket_stop and bal - equity >= basket_stop):
                    break                              # zero or the basket stop comes before this level
                if size * sim.contract * px_add / LEV > equity - used:
                    can_add = False
                    break
                fills.append(px_add); sizes.append(size); next_lot = next_lot * mult
                comm += size * sim.commission_at(int(m["t"][hit]))
                added = True
            tot = sum(sizes)
            avg = sum(f * s for f, s in zip(fills, sizes)) / tot
            worst = float(sim.bl[hit] if sign > 0 else sim.ah[hit])
            at_worst = bal - comm + sign * (worst - avg) * tot * sim.contract
            low = min(low, at_worst)
            if at_worst <= 0:
                x, px, why = hit, avg - sign * (bal - comm) / (tot * sim.contract), "blown"
            elif basket_stop and bal - at_worst >= basket_stop:
                o = float(sim.bo[hit] if sign > 0 else sim.ao[hit])
                s_px = avg - sign * (basket_stop - comm) / (tot * sim.contract)
                x, px, why = hit, (min(s_px, o) if sign > 0 else max(s_px, o)), "stop"
            elif f_tp and not added:
                o = float(sim.bo[hit] if sign > 0 else sim.ao[hit])
                x, px, why = hit, (max(tp, o) if sign > 0 else min(tp, o)), "tp"
            else:
                j = hit + 1
                if j >= i1:
                    x, px, why = i1 - 1, float(sim.bo[i1 - 1] if sign > 0 else sim.ao[i1 - 1]), "end"
        pnl = sign * (px - avg) * tot * sim.contract
        bal += pnl - comm
        rows.append((sign, int(m["t"][k]), int(m["t"][x]), len(fills), lots, tot, D, entry, float(px), pnl, comm,
                     0, low, why, bal))
        flat = x + 1
        if why == "blown":
            bal, blown_t = 0.0, int(m["t"][x])
            break
    mark(max(flat, i0), i1, 0, 0, 1, bal)
    return {"rows": rows, "final": float(bal), "blown": blown_t, "eq": eq, "t": m["t"][i0:i1] if curve else None}


# ---------------------------------------------------------------------------- stats and output
COLS = ["direction", "open_utc", "close_utc", "orders", "first_lot", "total_lots", "distance", "entry", "exit", "pnl",
        "commission", "losses_before", "lowest_equity", "reason", "balance"]


def summary(r: dict, sym: str) -> dict:
    rows = r["rows"]
    net = np.array([x[9] - x[10] for x in rows])
    size = np.array([x[5] * x[6] * fb.CONTRACT[sym] for x in rows])        # dollars per D move, all orders
    gp, gl = net[net > 0].sum(), -net[net < 0].sum()
    out = {"n": len(rows), "orders": int(sum(x[3] for x in rows)), "win": round(float((net > 0).mean() * 100), 1),
           "pf": round(float(gp / gl), 3) if gl else None, "net_per_100": round(float(net.sum() / size.sum() * 100), 2),
           "final": round(r["final"], 2), "blown": fmt(r["blown"]) if r["blown"] else None,
           "max_orders": max(x[3] for x in rows), "max_losses": max(x[11] for x in rows),
           "gp": round(float(gp), 2), "gl": round(float(gl), 2), "comm": round(float(sum(x[10] for x in rows)), 2)}
    if r["eq"] is not None:
        eq = np.maximum(r["eq"], 0.0)
        peak = np.maximum.accumulate(np.maximum(eq, DEPOSIT))
        out["eq_dd"] = round(float(((peak - eq) / peak).max() * 100), 1)
        out["peak_balance"] = round(max([DEPOSIT] + [x[14] for x in rows]), 2)
    return out


def fmt(t: int) -> str:
    return dt.datetime.fromtimestamp(int(t), dt.timezone.utc).strftime("%Y-%m-%d %H:%M")


def save(r: dict, name: str, sym: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    d = fb.DIGITS[sym]
    with (OUT / f"{name}_{sym}.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(COLS)
        for x in r["rows"]:
            w.writerow(["buy" if x[0] > 0 else "sell", fmt(x[1]), fmt(x[2]), x[3], f"{x[4]:.2f}", f"{x[5]:.2f}",
                        f"{x[6]:.{d}f}", f"{x[7]:.{d}f}", f"{x[8]:.{d}f}", f"{x[9]:.2f}", f"{x[10]:.2f}", x[11],
                        f"{x[12]:.2f}", x[13], f"{x[14]:.2f}"])
    if r["eq"] is not None:                             # lowest equity per UTC day, for the charts
        day = r["t"] // 86400
        s = np.flatnonzero(np.r_[True, day[1:] != day[:-1]])
        low = np.maximum(np.minimum.reduceat(r["eq"], s), 0.0)
        with (OUT / f"{name}_{sym}_equity.csv").open("w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["day", "lowest_equity"])
            w.writerows((fmt(t)[:10], f"{e:.2f}") for t, e in zip(day[s] * 86400, low))


def month_starts(first: str, last: str) -> list:
    y, m = map(int, first.split("-"))
    out = []
    while f"{y}-{m:02d}" <= last:
        out.append((f"{y}-{m:02d}", fb.ts(f"{y}-{m:02d}-01"), fb.ts(f"{y + 1}-{m:02d}-01")))
        y, m = (y, m + 1) if m < 12 else (y + 1, 1)
    return out


def survival(mk: Market, kw: dict, starts: list) -> list:
    return [(s, r["final"], r["blown"]) for s, a, z in starts for r in [run(mk, start=a, end=z, **kw)]]


def job(args) -> dict:
    """All runs of one symbol."""
    sym, part, best, seeds = args
    mk = Market(sym)
    oos = part == "oos"
    start = fb.ts(fb.OOS_START if oos else fb.IS_START)
    end = fb.ts(fb.OOS_END if oos else fb.IS_END) + 86400
    starts = month_starts("2024-01", "2025-12") if oos else month_starts("2021-07", "2023-01")
    methods = {**BASE_METHODS, **({v: VARIANTS[v] for v in best.split(",")} if oos else VARIANTS)}
    tag = "R10" if oos else "IS"
    res = {"sym": sym, "main": {}, "surv": {}, "nocost": {}, "rnd": {}}
    for name, kw in methods.items():
        r = run(mk, start=start, end=end, curve=True, **kw)
        save(r, f"{tag}_{name}", sym)
        res["main"][name] = summary(r, sym)
        res["surv"][name] = survival(mk, kw, starts)
    if oos:
        return res
    for name, kw in BASE_METHODS.items():
        r = run(mk, start=start, end=end, costs=False, curve=True, **kw)
        save(r, f"R4_{name}", sym)
        res["nocost"][name] = summary(r, sym)
    # random entries: chance per bar set so that the fixed run makes about as many trades as with the signal
    target = res["main"]["fixed"]["n"]
    prob = target / (np.searchsorted(mk.b["t"], end) - np.searchsorted(mk.b["t"], start))
    for _ in range(4):
        n = np.mean([len(run(mk, "fixed", start, end, seed=s, prob=prob)["rows"]) for s in range(1001, 1011)])
        prob *= target / n
    res["prob"] = float(prob)
    for name, kw in BASE_METHODS.items():
        out = []
        for s in range(1, seeds + 1):
            r = run(mk, start=start, end=end, seed=s, prob=prob, **kw)
            q = summary(r, sym)
            out.append({k: q[k] for k in ("n", "win", "final", "blown", "gp", "gl")})
        res["rnd"][name] = out
    return res


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("part", choices=["is", "oos"])
    ap.add_argument("--best", help="variant name(s), comma separated: " + ", ".join(VARIANTS))
    ap.add_argument("--seeds", type=int, default=100)
    a = ap.parse_args()
    if a.part == "oos" and not a.best:
        ap.error("oos needs --best (write BEST_VARIANT down before opening the locked years)")
    with ProcessPoolExecutor(3) as ex:
        res = list(ex.map(job, [(s, a.part, a.best, a.seeds) for s in SYMS]))
    (OUT / f"results_{a.part}.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    for name in res[0]["main"]:
        print(f"\n== {name}")
        for r in res:
            print("  ", r["sym"], r["main"][name])
        sv = [x for r in res for x in r["surv"][name]]
        fin = np.array([x[1] for x in sv])
        print(f"   12-month accounts: {len(sv)}, blown {sum(bool(x[2]) for x in sv)}, in profit {(fin > DEPOSIT).sum()}, "
              f"median {np.median(fin):.0f}, mean {fin.mean():.0f}")
    for name in res[0]["nocost"]:
        print(f"\n== no costs {name}")
        for r in res:
            print("  ", r["sym"], r["nocost"][name])
    for name in res[0]["rnd"]:
        for r in res:
            x = r["rnd"][name]
            f = np.array([q["final"] for q in x])
            print(f"random {name} {r['sym']}: p={r['prob']:.4f}, trades {np.mean([q['n'] for q in x]):.0f}, "
                  f"blown {sum(bool(q['blown']) for q in x)}/{len(x)}, in profit {(f > DEPOSIT).sum()}, median {np.median(f):.0f}")


if __name__ == "__main__":
    main()
