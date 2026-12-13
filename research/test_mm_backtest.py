"""Hand-built checks for mm_backtest.py: every expected number below is worked out by hand.

    python research/test_mm_backtest.py

EURUSD, no spread unless stated, D = 0.0020 (ATR forced to 0.0010), so the base size is $100 / $200 per lot = 0.50 lot
and the commission is 0.50 x $7 = $3.50. One H1 bar = 60 one-minute bars.
"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fvg_backtest as fb  # noqa: E402
import mm_backtest as mm  # noqa: E402

T0 = fb.ts("2022-01-03")          # a Monday; $7 commission applies
failed = False


def check(name, cond, detail=""):
    global failed
    failed |= not cond
    print(("PASS " if cond else "FAIL ") + name + (f"  ({detail})" if detail != "" else ""))


def market(hours, sig, spread=0.0):
    """hours: list of price paths; each path is a list of minutes, a minute is a price or (o, h, l, c).
    Short paths are padded with their last close. sig: {hour: +1/-1}, traded at that hour's open."""
    rows, last = [], None
    for path in hours:
        mins = [(x, x, x, x) if np.isscalar(x) else x for x in path]
        mins += [(mins[-1][3],) * 4] * (60 - len(mins))
        rows += mins
    a = np.array(rows, float)
    m = {"t": T0 + 60 * np.arange(len(a)), "bo": a[:, 0], "bh": a[:, 1], "bl": a[:, 2], "bc": a[:, 3]}
    for s in "ohlc":
        m["a" + s] = m["b" + s] + spread
    mk = mm.Market("EURUSD", m)
    mk.atr = np.full(len(mk.b["t"]), 0.0010)
    mk.sig = np.array([sig.get(i, 0) for i in range(len(mk.b["t"]))])
    return mk


def go(mk, mode, **kw):
    return mm.run(mk, mode, T0, int(mk.m1["t"][-1]) + 60, curve=True, **kw)


q = 1.1000
# 1. fixed: one win (+100 - 3.50), one loss (-100 - 3.50)
mk = market([[q], [q, 1.1020], [1.1020], [1.1020, 1.1000]], {1: 1, 3: 1})
r = go(mk, "fixed")
check("1 fixed: 0.50 lot, +96.50 then -103.50", [x[4] for x in r["rows"]] == [0.5, 0.5]
      and np.allclose([x[9] - x[10] for x in r["rows"]], [96.5, -103.5]), [round(x[9] - x[10], 2) for x in r["rows"]])
check("1 final 9993.00", np.isclose(r["final"], 9993.0), r["final"])

# 2. martingale: lose, lose, win -> 0.5, 1.0, 2.0 lots; -103.5 -207 +386 = +75.50; then back to 0.5
legs = [[q], [q, 1.0980], [1.0980, 1.0960], [1.0960, 1.0980], [1.0980, 1.1000]]
mk = market(legs, {1: 1, 2: 1, 3: 1, 4: 1})
r = go(mk, "martingale")
check("2 martingale lots 0.5 1 2 0.5", [x[4] for x in r["rows"]] == [0.5, 1.0, 2.0, 0.5], [x[4] for x in r["rows"]])
check("2 net after three trades +75.50", np.isclose(r["rows"][2][14], 10_075.5), r["rows"][2][14])

# 3. martingale blows up: losses 103.5 x (1+2+4+8+16+32) = 6520.50; 64x needs 6624 > 3479.50 left
down = [[q]] + [[q - 0.002 * i, q - 0.002 * (i + 1)] for i in range(7)]
mk = market(down, {i: 1 for i in range(1, 8)})
r = go(mk, "martingale")
check("3 six losses, seventh order not affordable", len(r["rows"]) == 6 and bool(r["blown"]) and np.isclose(r["final"], 3479.5),
      (len(r["rows"]), r["final"]))
r = go(mk, "martingale", cap=2)
check("3 cap 2: sizes 1 2 4 1 2 4 1", [x[4] for x in r["rows"]] == [0.5, 1, 2, 0.5, 1, 2, 0.5] and not r["blown"])

# 4. grid: buy 1.1000, add 1.0980 and 1.0960; average 1.0980, target 1.1000; profit 1.5 lots x 20 pips = 300 - 10.50
mk = market([[q], [q, 1.0980, 1.0960, 1.0955, 1.0980, 1.1000]], {1: 1})
r = go(mk, "grid")
x = r["rows"][0]
check("4 grid: 3 orders, 1.5 lots, +289.50", x[3] == 3 and np.isclose(x[5], 1.5) and np.isclose(x[9] - x[10], 289.5) and x[13] == "tp",
      (x[3], x[5], round(x[9] - x[10], 2)))
check("4 lowest equity at 1.0955: 10000 - 375 - 10.50", np.isclose(x[12], 9614.5), x[12])

# 5. one minute that reaches a new level and the new target: no profit in that minute
mk = market([[q], [q, (q, 1.1015, 1.0980, 1.1000), 1.1005]], {1: 1})
r = go(mk, "grid")
check("5 add and target in one minute: basket stays open", r["rows"][0][3] == 2 and r["rows"][0][13] == "end", r["rows"][0][13])

# 6. grid blow-up: at level n the orders are 100 x n(n-1)/2 down. Level 13: equity 10000 - 7800 - 42 = 2158, margin used
#    12 x 0.5 lot x ~1.08 x 200 = 1296, so order 13 fits. Level 14: equity 854.50 < margin already used (~1400): no order.
#    13 orders lose 1300 per D, so equity is zero 0.657 D below level 14
mk = market([[q]] + [[q - 0.0005 * (i + 60 * h) for i in range(60)] for h in range(2)], {1: 1})
r = go(mk, "grid")
x = r["rows"][0]
check("6 grid blown with 13 orders, final 0", x[3] == 13 and x[13] == "blown" and r["final"] == 0 and np.isclose(x[14], 0), (x[3], x[13]))

# 7. basket stop 2000: level n loses 100 n(n-1)/2, 6 orders = 1500 + 21 commission; 479 more / 3.0 lots = 15.97 pips lower
r = go(mk, "grid", basket_stop=2000.0)
x = r["rows"][0]
check("7 basket stop: 6 orders, about -2000", x[3] == 6 and x[13] == "stop" and -2000 - 3 * 100_000 * 0.0005 <= x[9] - x[10] <= -1999.9,
      (x[3], round(x[9] - x[10], 2)))

# 8. spread: buy at the ask (1.1001), target 1.1021 on the bid; sell at the bid, target on the ask
mk = market([[q], [q, 1.1020, 1.1021]], {1: 1}, spread=0.0001)
r = go(mk, "fixed")
check("8 buy fills at ask, +100 at bid 1.1021", np.isclose(r["rows"][0][7], 1.1001) and np.isclose(r["rows"][0][9], 100.0))
mk = market([[q], [q, 1.0980, 1.0979]], {1: -1}, spread=0.0001)
r = go(mk, "grid")
check("8 sell basket closes when the ask is 1.0980", r["rows"][0][13] == "tp" and np.isclose(r["rows"][0][9], 100.0)
      and r["rows"][0][2] == T0 + 3600 + 120)

# 9. grid multiplier 1.5: lots 0.5, 0.75, 1.12 (1.125 rounded down)
mk = market([[q], [q, 1.0980, 1.0960]], {1: 1})
r = go(mk, "grid", mult=1.5)
check("9 x1.5 lots add up to 2.37", np.isclose(r["rows"][0][5], 2.37), r["rows"][0][5])

# 10. RSI, 3 periods, changes +1 -1 +2 | +1: first 100 - 100/(1 + 1/(1/3)) = 75; then up (2+1)/3, down (2/3)/3
v = mm.rsi(np.array([10, 11, 10, 12, 13.0]), 3)
check("10 RSI 75 then 81.82", np.isclose(v[3], 75.0) and np.isclose(v[4], 100 - 100 / 5.5), v[3:].tolist())

# 11. signal bar i is traded at the open of bar i+1
b = {"c": np.r_[np.linspace(1.2, 1.2, 1), 1.2 + 0.001 * (np.arange(1, 16) % 2), 1.10, 1.10, 1.10]}
s = mm.signals(b)
check("11 drop at bar 16 -> buy at bar 17", s[17] == 1 and np.count_nonzero(s) == 1, np.flatnonzero(s).tolist())

sys.exit(1 if failed else 0)
