"""Measure the real bid/ask spread from MT5 ticks: one full weekday per month, per UTC hour.

    python research/mt5_spread.py EURUSD,GBPUSD,XAUUSD 2021-07 2026-12

Read-only. The spread column of M1 bars is close to the bar's minimum and understates the cost, so the spread comes
from ticks instead. Output: data/spread_samples.csv (symbol, day, hour, ticks, time-weighted mean, median, p95;
prices, not points). Days already in the file are skipped, so it can be stopped and resumed.
"""
import csv
import datetime as dt
import sys
import time
from pathlib import Path

import numpy as np
import MetaTrader5 as mt5

OUT = Path(__file__).resolve().parents[1] / "data" / "spread_samples.csv"
TERMINAL = r"C:\Program Files\MetaTrader 5 EXNESS\terminal64.exe"
UTC = dt.timezone.utc


def sample_days(y: int, m: int) -> list:
    """Weekdays from the 8th on, starting with a weekday that rotates by month; later ones are fallbacks."""
    d = dt.date(y, m, 8)
    while d.weekday() != (y * 12 + m) % 5:
        d += dt.timedelta(days=1)
    return [x for x in (d, d + dt.timedelta(days=7)) if x < dt.datetime.now(UTC).date()]


def hourly(sym: str, day: dt.date) -> list:
    rows = []
    for h in range(0, 24, 6):
        a = dt.datetime(day.year, day.month, day.day, h, tzinfo=UTC)
        t = mt5.copy_ticks_range(sym, a, a + dt.timedelta(hours=6, seconds=-1), mt5.COPY_TICKS_INFO)
        if t is None or not len(t):
            continue
        t = t[(t["bid"] > 0) & (t["ask"] > 0)]
        ms, sp = t["time_msc"], t["ask"] - t["bid"]
        hours = ms // 3_600_000 % 24
        for hh in range(h, h + 6):
            w = np.flatnonzero(hours == hh)
            if len(w) < 20:
                continue
            dur = np.minimum(np.diff(np.r_[ms[w], ms[w][-1] + 1000]), 60_000)
            dur = np.maximum(dur, 1)
            rows.append([sym, day, hh, len(w), f"{np.average(sp[w], weights=dur):.7f}",
                         f"{np.median(sp[w]):.7f}", f"{np.percentile(sp[w], 95):.7f}"])
    return rows


def main() -> None:
    syms, first, last = sys.argv[1].split(","), sys.argv[2], sys.argv[3]
    done = set()
    if OUT.exists():
        done = {(r["symbol"], r["day"][:7]) for r in csv.DictReader(OUT.open())}
    if not mt5.initialize(path=TERMINAL):
        sys.exit(f"MT5 initialize failed: {mt5.last_error()}")
    try:
        new = not OUT.exists()
        with OUT.open("a", newline="") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["symbol", "day", "hour", "ticks", "mean", "median", "p95"])
            y, m = map(int, last.split("-"))
            while f"{y}-{m:02d}" >= first:
                for s in syms:
                    if (s, f"{y}-{m:02d}") in done:
                        continue
                    t0, rows = time.time(), []
                    for day in sample_days(y, m):
                        rows = hourly(s, day)
                        if rows:
                            break
                    w.writerows(rows)
                    f.flush()
                    print(s, y, m, f"{len(rows)} hours, {time.time() - t0:.0f}s", flush=True)
                y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    finally:
        mt5.shutdown()


if __name__ == "__main__":
    main()
