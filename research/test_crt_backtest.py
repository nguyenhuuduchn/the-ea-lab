"""Hand-checked cases for crt_backtest.py:  python research/test_crt_backtest.py"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fvg_backtest as fb
import crt_backtest as cb


def bars(rows, tf=900, t0=0):
    o, h, l, c = np.array(rows, float).T
    return {"t": t0 + np.arange(len(o)) * tf, "o": o, "h": h, "l": l, "c": c}


def m1_from(prices, t0=0, spread=0.0):
    p = np.array(prices, float)                       # rows: o h l c per minute
    m = {"t": t0 + np.arange(len(p)) * 60}
    for n, col in zip("ohlc", p.T):
        m["b" + n], m["a" + n] = col, col + spread
    return m


# --- CRT: bar 1 sweeps bar 0's low and closes inside -> buy, stop 9, target 12; the mirror is a sell
b = bars([(11, 12, 10, 11), (11, 11.5, 9, 10.5), (10.5, 11, 10, 10.8)])
a = np.ones(3)
assert cb.crt(b, a) == [(1, True, 9.0, 12.0)]
assert cb.crt(b, a, target=0.5) == [(1, True, 9.0, 11.0)]
assert cb.crt(b, a, big=2.5) == []
assert cb.crt(cb.flip(b), a) == [(1, False, -9.0, -12.0)]
assert cb.crt(bars([(11, 12, 10, 11), (11, 12.5, 9, 10.5)]), np.ones(2)) == []          # took both sides
assert cb.crt(bars([(11, 12, 10, 11), (11, 11.5, 9, 9.5)]), np.ones(2)) == []           # closed outside

# --- execution: long from 100, stop 99, target 102, and the coin
def ex(rows, sig, **kw):
    m = m1_from(rows, t0=fb.ts("2022-01-03"))
    sim = fb.Sim(m, "XAUUSD", False, 0.0)
    return cb.execute("XAUUSD", m, sim, [dict(placed=0, atr=1.0, **sig)], "2022-01-01", "2022-12-31", **kw)[0]


flat, up1, back, up2 = (100, 100.5, 99.5, 100), (100, 101, 100, 101), (101, 101, 99.9, 100), (100, 102.5, 100, 102)
s = dict(k=0, buy=True, sl=99.0, tp=102.0)
t = ex([flat, up1, back, up2], s)
assert t["reason"] == "tp" and t["exit"] == 102 and abs(t["pnl"] - 200) < 1e-6          # 1% of 10,000 at 2R
seen = {int(ex([flat, up1, back, up2], s, seed=q)["dir"]) for q in range(20)}
assert seen == {1, -1}

print("all ok")
