"""Checks for ob_backtest.py: cases worked out by hand, then a second implementation that walks minute by minute.

    python research/test_ob_backtest.py
"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fvg_backtest as fb  # noqa: E402
import ob_backtest as ob  # noqa: E402

T0 = fb.ts("2022-01-03")          # a Monday
failed = False


def check(name, cond, detail=""):
    global failed
    print(("PASS " if cond else "FAIL ") + name + (f"  ({detail})" if detail != "" else ""))
    failed |= not cond


def to_m1(bars, spread=0.0001):
    """15-minute bars (o, h, l, c) as 15 minutes with the path o -> h -> l -> c."""
    cols = {k: [] for k in ("t", "bo", "bh", "bl", "bc")}
    for n, (o, h, l, c) in enumerate(bars):
        path = [(o, o, o, o), (o, h, o, h), (h, h, l, l), (l, max(l, c), l, c)] + [(c, c, c, c)] * 11
        for m, bar in enumerate(path):
            cols["t"].append(T0 + n * 900 + m * 60)
            for k, z in zip(("bo", "bh", "bl", "bc"), bar):
                cols[k].append(z)
    m1 = {k: np.array(v, dtype=np.int64 if k == "t" else float) for k, v in cols.items()}
    for s in "ohlc":
        m1["a" + s] = m1["b" + s] + spread
    return m1


# swing low 1.0990 at bar 6, swing high 1.1030 at bar 12, down leg to 1.0985 at bar 18, break of structure at bar 20
UP = [(1.1000, 1.1010, 1.0998, 1.1001)] * 6 + [(1.1001, 1.1002, 1.0990, 1.1000)] + [(1.1000, 1.1010, 1.0998, 1.1005)] * 5 + [
    (1.1005, 1.1030, 1.1004, 1.1020)] + [(1.1020, 1.1022, 1.1008, 1.1010)] * 5 + [
    (1.1005, 1.1006, 1.0985, 1.0995),        # 18: last down candle, low of the leg = order block 1.0985 .. 1.1006
    (1.0995, 1.1020, 1.0994, 1.1018),        # 19
    (1.1018, 1.1050, 1.1012, 1.1048)]        # 20: closes above 1.1030; gap 1.1006 .. 1.1012 over bar 19
BACK = [(1.1048, 1.1050, 1.1003, 1.1010), (1.1010, 1.1060, 1.1008, 1.1055)]     # fills 1.1006, then hits 1.1048
WARM = [(1.1000, 1.1005, 1.0996, 1.1000)] * 3
KW = dict(start="2022-01-03", end="2022-01-03", atr_period=3)

tr = ob.backtest("EURUSD", to_m1(WARM + UP + BACK), **KW)
check("1 one buy", len(tr) == 1, len(tr))
if len(tr) == 1:
    t = tr[0]
    check("1 entry 1.1006, stop 1.0985, target 1.1048", t["dir"] == 1 and np.allclose([t["entry"], t["sl"], t["tp"]], [1.1006, 1.0985, 1.1048]))
    check("1 placed at the open of bar 21", t["placed"] == T0 + (3 + 21) * 900)
    check("1 lots 0.47, pnl 197.40, commission 3.29", t["reason"] == "tp" and np.allclose([t["lots"], t["pnl"], t["commission"]], [0.47, 197.4, 3.29]))
mir = [(2.2 - o, 2.2 - l, 2.2 - h, 2.2 - c) for o, h, l, c in WARM + UP + BACK]
tr = ob.backtest("EURUSD", to_m1(mir), **KW)
check("2 the mirror is a sell 1.0994 -> 1.0952", len(tr) == 1 and tr[0]["dir"] == -1 and np.allclose([tr[0]["entry"], tr[0]["sl"], tr[0]["tp"]], [1.0994, 1.1015, 1.0952]),
      [tuple(x) for x in tr])
tr = ob.backtest("EURUSD", to_m1(WARM + UP + BACK), entry="mid", **KW)
check("3 middle entry 1.09955 is not reached", len(tr) == 0, len(tr))
tr = ob.backtest("EURUSD", to_m1(WARM + UP + BACK), expiry=1, **KW)
check("4 expiry 1 bar: still fills in the first bar", len(tr) == 1)
quiet = [(1.1048, 1.1049, 1.1040, 1.1045)]
check("4 expiry 1 bar: no fill afterwards", len(ob.backtest("EURUSD", to_m1(WARM + UP + quiet + BACK), expiry=1, **KW)) == 0)

b = fb.build_bars(to_m1(WARM + UP + BACK), 15)
a = fb.atr(b, 3)
check("5 strict: needs gap 0.0006 >= 0.3 ATR and the sweep of 1.0990", a[23] * 0.3 > 0.0006 and not ob.buy_blocks(b, a, "strict"), f"ATR {a[23]:.5f}")
check("5 strict passes when the ATR is small", [s[:2] for s in ob.buy_blocks(b, a * 0.1, "strict")] == [(23, 21)])
noswp = [list(x) for x in UP]
noswp[18][2] = 1.0991
b2 = fb.build_bars(to_m1(WARM + [tuple(x) for x in noswp] + BACK), 15)
check("5 strict fails without the sweep", not ob.buy_blocks(b2, a * 0.1, "strict") and len(ob.buy_blocks(b2, a, "bos")) == 1)


# ---------------------------------------------------------------- second implementation: state machine, minute by minute
def slow(sym, m1, kind, entry, start, end):
    n, d = 5, fb.DIGITS[sym]
    t0, t1 = fb.ts(start), fb.ts(end) + 86400
    bars, cur, key = [], None, None                # closed bars [t, o, h, l, c]
    hi = lo = None                                 # index of the latest unbroken swing high / low
    lows, highs = [], []                           # (index, known from bar) of every swing
    order = pos = None
    bal, out = 10_000.0, []

    def signal():
        nonlocal hi, lo
        i = len(bars) - 1
        if i >= 2 * n:
            m = i - n
            near = [bars[j] for j in range(m - n, m + n + 1) if j != m]
            if all(bars[m][2] > x[2] for x in near):
                hi = m
                highs.append((m, i + 1))
            if all(bars[m][3] < x[3] for x in near):
                lo = m
                lows.append((m, i + 1))
        if i < 14:
            return None
        atr = sum(max(bars[j][2], bars[j - 1][4]) - min(bars[j][3], bars[j - 1][4]) for j in range(i - 13, i + 1)) / 14
        res = []
        if kind == "loose":
            if i < 21:
                return None
            x, y = bars[i - 1], bars[i]
            mean = sum(abs(z[4] - z[1]) for z in bars[i - 20:i]) / 20
            big = abs(y[4] - y[1]) >= 1.5 * mean
            if x[4] < x[1] and y[4] > y[1] and y[4] > x[2] and big:
                res.append((True, i - 1, min(x[3], y[3])))
            if x[4] > x[1] and y[4] < y[1] and y[4] < x[3] and big:
                res.append((False, i - 1, max(x[2], y[2])))
        else:
            if hi is not None and bars[i][4] > bars[hi][2]:
                s, hi = hi, None
                low = min(range(s + 1, i + 1), key=lambda j: (bars[j][3], -j))
                k = next((j for j in range(low, s - 1, -1) if bars[j][4] < bars[j][1]), None)
                if k is not None:
                    ok = True
                    if kind == "strict":
                        gap = max([bars[j + 1][3] - bars[j - 1][2] for j in range(k + 1, i)] or [0])
                        before = [m for m, known in lows if known <= low]
                        ok = gap > 0 and gap >= 0.3 * atr and bool(before) and bars[low][3] < bars[before[-1]][3]
                    if ok:
                        res.append((True, k, min(bars[low][3], bars[k][3])))
            if lo is not None and bars[i][4] < bars[lo][3]:
                s, lo = lo, None
                top = min(range(s + 1, i + 1), key=lambda j: (-bars[j][2], -j))
                k = next((j for j in range(top, s - 1, -1) if bars[j][4] > bars[j][1]), None)
                if k is not None:
                    ok = True
                    if kind == "strict":
                        gap = max([bars[j - 1][3] - bars[j + 1][2] for j in range(k + 1, i)] or [0])
                        before = [m for m, known in highs if known <= top]
                        ok = gap > 0 and gap >= 0.3 * atr and bool(before) and bars[top][2] > bars[before[-1]][2]
                    if ok:
                        res.append((False, k, max(bars[top][2], bars[k][2])))
        for buy, k, stop in res:
            e = (bars[k][2] if buy else bars[k][3]) if entry == "edge" else (bars[k][2] + bars[k][3]) / 2
            e, stop = round(e, d), round(stop, d)
            if abs(e - stop) >= 0.5 * atr and (e > stop) == buy:
                return buy, e, stop
        return None

    for j in range(len(m1["t"])):
        t = int(m1["t"][j])
        bo, bh, bl, bc, ao, ah, al = (float(m1[k][j]) for k in ("bo", "bh", "bl", "bc", "ao", "ah", "al"))
        if t // 900 != key:
            if cur:
                bars.append(cur)
                sig = signal()
                if order:
                    order[4] += 1
                    if order[4] >= 96:
                        order = None
                if sig and t0 <= t // 900 * 900 < t1:
                    order = None                   # a newer order block replaces the waiting order
                    buy, e, stop = sig
                    lots = np.floor(bal * 0.01 / (abs(e - stop) * fb.CONTRACT[sym]) / 0.01 + 1e-9) * 0.01
                    if not pos and (e < ao if buy else e > bo) and lots >= 0.01:
                        order = [buy, e, stop, round(lots, 2), 0]
            key, cur = t // 900, [t // 900 * 900, bo, bh, bl, bc]
        else:
            cur[2], cur[3], cur[4] = max(cur[2], bh), min(cur[3], bl), bc
        if pos:
            buy, e, stop, tp, lots, t_open = pos
            px = None
            if buy:
                px = min(stop, bo) if bl <= stop else max(tp, bo) if bh >= tp else None
            else:
                px = max(stop, ao) if ah >= stop else min(tp, ao) if al <= tp else None
            if px is not None:
                bal += (px - e) * (1 if buy else -1) * fb.CONTRACT[sym] * lots - (5.0 if sym == "EURUSD" and t_open >= fb.ts("2024-01-01") else 7.0) * lots
                out.append((t_open, t, buy, round(e, d), round(px, d), bal))
                pos = None
        elif order and (al <= order[1] if order[0] else bh >= order[1]):
            buy, e, stop, lots, _ = order
            fill = min(e, ao) if buy else max(e, bo)
            tp = round(e + 2 * (e - stop), d)
            order = None
            if (bl <= stop) if buy else (ah >= stop):
                bal += (stop - fill) * (1 if buy else -1) * fb.CONTRACT[sym] * lots - (5.0 if sym == "EURUSD" and t >= fb.ts("2024-01-01") else 7.0) * lots
                out.append((t, t, buy, round(fill, d), round(stop, d), bal))
            else:
                pos = (buy, fill, stop, tp, lots, t)
    return out


S, E = "2022-02-01", "2022-07-31"                  # test years only
for sym in ("EURUSD", "XAUUSD"):
    full = fb.load_m1(sym)
    w = (full["t"] >= fb.ts("2022-01-02")) & (full["t"] < fb.ts("2022-08-15"))
    m1 = {k: v[w] for k, v in full.items()}
    for kind, entry in (("bos", "edge"), ("loose", "edge"), ("strict", "edge"), ("bos", "mid")):
        fast = ob.backtest(sym, m1, kind=kind, entry=entry, start=S, end=E)
        ref = slow(sym, m1, kind, entry, S, E)
        a = [(int(t["open_t"]), int(t["close_t"]), bool(t["dir"] > 0), round(float(t["entry"]), fb.DIGITS[sym]), round(float(t["exit"]), fb.DIGITS[sym])) for t in fast if t["reason"] != "end"]
        r = [x[:5] for x in ref]
        same = a == r and (not ref or abs(ref[-1][5] - fast["balance"][len(a) - 1]) < 0.01)
        diff = next((z for z in zip(a, r) if z[0] != z[1]), "") if not same else f"{len(a)} trades"
        check(f"6 {sym} {kind} {entry}: same trades as the minute-by-minute version", same, f"{len(a)} vs {len(r)} {diff}")

sys.exit(1 if failed else 0)
