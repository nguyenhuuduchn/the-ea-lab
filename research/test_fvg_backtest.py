"""Hand-built checks for fvg_backtest.py: every expected number below is worked out by hand.

    python research/test_fvg_backtest.py
"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fvg_backtest as fb  # noqa: E402

T0 = fb.ts("2020-01-06")          # a Monday
SPREAD = 0.0001
W = (1.1000, 1.1005, 1.0995, 1.1000)   # quiet warm-up bar


def bars_to_m1(bars, spread=SPREAD):
    """Each 15-minute bar (o, h, l, c[, 'spike']) becomes 15 M1 bars with the path o -> h -> l -> c.
    'spike' puts h and l inside the same minute."""
    cols = {k: [] for k in ("t", "bo", "bh", "bl", "bc")}
    for n, bar in enumerate(bars):
        o, h, l, c = bar[:4]
        spike = len(bar) > 4
        path = [(o, o, o, o)]
        if spike:
            path += [(o, h, l, c)]
        else:
            path += [(o, h, o, h), (h, h, l, l), (l, max(l, c), l, c)]
        path += [(c, c, c, c)] * (15 - len(path))
        for m, (mo, mh, ml, mc) in enumerate(path):
            cols["t"].append(T0 + n * 900 + m * 60)
            cols["bo"].append(mo); cols["bh"].append(mh); cols["bl"].append(ml); cols["bc"].append(mc)
    m1 = {k: np.array(v, dtype=np.int64 if k == "t" else float) for k, v in cols.items()}
    for side in ("o", "h", "l", "c"):
        m1["a" + side] = m1["b" + side] + spread
    m1["bv"] = m1["av"] = np.ones(len(m1["t"]))
    return m1


def run(bars, **kw):
    params = dict(min_gap_atr=0.0, atr_period=3, start="2020-01-06", end="2020-01-06")
    params.update(kw)
    return fb.backtest("EURUSD", bars_to_m1(bars), **params)


C1 = (1.1000, 1.1010, 1.0990, 1.1008)
C2 = (1.1008, 1.1050, 1.1004, 1.1048)
C3 = (1.1048, 1.1060, 1.1030, 1.1055)   # gap 1.1010 .. 1.1030 -> buy limit 1.1020, SL 1.0990, TP 1.1080


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  ({detail})" if detail else ""))
    if not cond:
        check.failed = True


check.failed = False

# 1. bullish gap, fill, take profit
tr = run([W] * 5 + [C1, C2, C3, (1.1052, 1.1056, 1.1015, 1.1030), (1.1030, 1.1085, 1.1028, 1.1084)])
ok = len(tr) == 1
if ok:
    t = tr[0]
    check("1 buy fills at 1.1020, SL 1.0990, TP 1.1080",
          t["dir"] == 1 and np.isclose(t["entry"], 1.1020) and np.isclose(t["sl"], 1.0990) and np.isclose(t["tp"], 1.1080))
    check("1 lots 0.33 (100 USD / 300 USD per lot)", np.isclose(t["lots"], 0.33), t["lots"])
    check("1 TP: pnl 198.00, commission 2.31", t["reason"] == "tp" and np.isclose(t["pnl"], 198.0) and np.isclose(t["commission"], 2.31),
          f"{t['reason']} {t['pnl']:.2f} {t['commission']:.2f}")
else:
    check("1 exactly one trade", False, len(tr))

# 2. SL and TP touched in the same minute -> stop loss
tr = run([W] * 5 + [C1, C2, C3, (1.1052, 1.1056, 1.1015, 1.1030), (1.1030, 1.1085, 1.0985, 1.1000, "spike")])
check("2 SL wins when SL and TP share a minute", len(tr) == 1 and tr[0]["reason"] == "sl" and np.isclose(tr[0]["pnl"], -99.0),
      f"{tr['reason'] if len(tr) else '-'} {tr['pnl'] if len(tr) else '-'}")

# 3. pending order blocks new signals until it expires
C4 = (1.1055, 1.1100, 1.1050, 1.1098)
C5 = (1.1098, 1.1110, 1.1070, 1.1105)   # gap C3..C5: 1.1060 .. 1.1070 -> buy limit 1.1065
C6 = (1.1105, 1.1108, 1.1062, 1.1070)   # would fill 1.1065, never reaches 1.1020
tail = [(1.1070, 1.1075, 1.1066, 1.1070)] * 3
tr3 = run([W] * 5 + [C1, C2, C3, C4, C5, C6] + tail, expiry_bars=3)
tr1 = run([W] * 5 + [C1, C2, C3, C4, C5, C6] + tail, expiry_bars=1)
check("3 expiry 3: second signal blocked, no trade", len(tr3) == 0, len(tr3))
check("3 expiry 1: first order expired, second fills at 1.1065",
      len(tr1) == 1 and np.isclose(tr1[0]["entry"], 1.1065), tr1["entry"] if len(tr1) else "-")

# 4. price already past the entry when the order would be sent -> skipped
tr = run([W] * 5 + [C1, C2, C3, (1.1018, 1.1025, 1.1010, 1.1020)] + tail)
check("4 skipped when ask at placement <= entry", len(tr) == 0, len(tr))

# 5. bearish mirror of case 1 (prices reflected around 1.1000)
mir = lambda bar: tuple([2.2 - bar[0], 2.2 - bar[2], 2.2 - bar[1], 2.2 - bar[3]] + list(bar[4:]))
bars = [W] * 5 + [C1, C2, C3, (1.1052, 1.1056, 1.1015, 1.1030), (1.1030, 1.1085, 1.1028, 1.1084)]
tr = run([mir(b) for b in bars])
if len(tr) == 1:
    t = tr[0]
    # sell limit at 2.2-1.1020 = 1.0980 fills on bid; buys back on ask (+1 pip spread): TP 1.0920
    check("5 sell: entry 1.0980, SL 1.1010, TP 1.0920", t["dir"] == -1 and np.isclose(t["entry"], 1.0980)
          and np.isclose(t["sl"], 1.1010) and np.isclose(t["tp"], 1.0920))
    check("5 TP reached on ask, pnl 198.00", t["reason"] == "tp" and np.isclose(t["pnl"], 198.0), f"{t['reason']} {t['pnl']:.2f}")
else:
    check("5 exactly one trade", False, len(tr))

# 6. no-costs run uses bid on both sides and no commission
tr = run(bars, costs=False)
check("6 no costs: commission 0", len(tr) == 1 and tr[0]["commission"] == 0.0)

# 7. ATR = simple average of true range (MT5)
b = fb.build_bars(bars_to_m1([(1.0, 1.2, 0.9, 1.1), (1.1, 1.3, 1.0, 1.2), (1.2, 1.25, 0.95, 1.0)]), 15)
a = fb.atr(b, 3)
check("7 ATR(3) = (0.3 + 0.3 + 0.3)/3", np.isclose(a[2], 0.3), str(a))

sys.exit(1 if check.failed else 0)
