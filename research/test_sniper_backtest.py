"""Hand-checked cases for sniper_backtest.py:  python research/test_sniper_backtest.py"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sniper_backtest as f8
import fvg_backtest as fb


def bars(rows, tf=900, t0=0):
    o, h, l, c = np.array(rows, float).T
    return {"t": t0 + np.arange(len(o)) * tf, "o": o, "h": h, "l": l, "c": c}


# swing low 90 at bar 5, swing high 110 at bar 11, sweep to 89 at bar 17 (down candle = order block 95-89),
# then up: bar 18 is the middle candle of a gap (95 -> 97.. no: high of bar 17 = 93, low of bar 19 = 95), break of 110 at bar 21
R = [(100, 101, 99 - i, 100) for i in range(5)] + [(100, 101, 90, 100)] + [(100, 102 + i, 95, 100) for i in range(5)] + [(100, 110, 96, 104)]
R += [(104, 108 - i, 96 - i * .5, 100) for i in range(5)] + [(96, 96, 89, 91)] + [(91, 99, 90, 98), (98, 103, 95.5, 102), (102, 107, 101, 106), (106, 112, 105, 111)]
b, a = bars(R), np.ones(len(R))
got = f8.setups(b, a)
# gaps after the block (bar 17, high 96): middle 18 -> low[19]=95.5, high[17]=96: no gap; middle 19 -> low[20]=101, high[18]=99: gap 99-101, above the block
assert got == [(21, 96.0, 89.0, "block")], got
R2 = [list(r) for r in R]
R2[17] = (95, 96, 89, 91); R2[18] = (91, 94, 90, 94); R2[19] = (94, 104, 93.9, 103); R2[20] = (103, 107, 95.5, 106)
got = f8.setups(bars(R2), a)                            # middle 19: high[18]=94, low[20]=95.5 -> gap 94-95.5 inside the block 89-96
assert got == [(21, 95.5, 90.0, "gap")], got
assert f8.setups(bars(R2), a, entry="block") == [(21, 96.0, 89.0, "block")]
assert f8.setups(bars(R2), a * 10) == [(21, 96.0, 89.0, "block")]                       # gap below 0.3 ATR
R3 = [list(r) for r in R2]
R3[17] = (95, 96, 90.5, 91); R3[18] = (91, 94, 90.6, 94)
assert f8.setups(bars(R3), a) == []                     # the low 90 was not swept
m = f8.orders({k: (v if k == "t" else v) for k, v in {**{"t": b["t"]}, **{k: -x for k, x in (("o", bars(R2)["o"]), ("h", bars(R2)["l"]), ("l", bars(R2)["h"]), ("c", bars(R2)["c"]))}}.items()}, a, 2)
assert m == [(21, False, -95.5, -90.0, "gap")], m       # the sell side mirrors it

# fills on M1: limit at 95.5 is touched in the bar after the signal
rows = []
for r in R2 + [(111, 112, 94.5, 96), (96, 118, 96, 117)]:
    o, h, l, c = r
    rows += [(o, o, o, o)] * 5 + [(o, h, min(o, c), h)] + [(h, h, l, l)] + [(l, max(l, c), l, c)] + [(c, c, c, c)] * 7
p = np.array(rows, float)
m1 = {"t": fb.ts("2022-01-03") + np.arange(len(p)) * 60}
for n, col in zip("ohlc", p.T):
    m1["b" + n], m1["a" + n] = col, col
bb = fb.build_bars(m1, 15)
sim = fb.Sim(m1, "XAUUSD", False, 0.0)
s = f8.fills(bb, np.ones(len(bb["t"])), sim, m1, 3)
assert len(s) == 1 and s[0]["buy"] and s[0]["fill"] == 95.5 and s[0]["sl"] == 90 and abs(s[0]["tp"] - 106.5) < 1e-9, s
assert (s[0]["k"] - 22 * 15) == 6                      # minute 6 of bar 22 trades through the limit
import sniper_backtest as sb
t = sb.execute("XAUUSD", m1, sim, s, "2022-01-01", "2022-12-31")
assert len(t) == 1 and t[0]["reason"] == "tp" and abs(t[0]["pnl"] - 200) < 2.5, t
c = f8.fills(bb, np.ones(len(bb["t"])), sim, m1, 3, confirm=True)
assert c == [] or c[0]["k"] > s[0]["k"]
print("all ok")
