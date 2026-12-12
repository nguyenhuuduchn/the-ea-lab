"""Export M1 history from a local MetaTrader 5 terminal (Exness by default) into the same .npz files
that fvg_backtest.py reads.

    python research/mt5_m1.py EURUSD 2021 2026
    python research/mt5_m1.py EURUSD,GBPUSD,XAUUSD 2021 2026 --force
    python research/mt5_m1.py EURUSD --info     (symbol, server offset, oldest bar)

Read-only: it attaches to the terminal and copies bars; it never places or changes orders.

MT5 bars are bid bars with a per-bar spread in points. The account is Exness Raw (spread ~0, cost is the
commission), so the files store ask OHLC = bid OHLC; fvg_backtest.py adds the spread measured by mt5_spread.py. Times come in broker server time; the offset
to UTC is measured from the last Friday close (17:00 New York) and removed, so t is unix seconds UTC.
Exness keeps real M1 for EURUSD/GBPUSD only from mid-June 2021 (hourly bars before that), so tests start 2021-07-01.

Output: data/m1/<SYM>_<YYYY>.npz with t, bo bh bl bc, ao ah al ac, bv av (tick volume on both sides),
plus sp (spread in points). A year that already has a file is skipped unless --force.
"""
import argparse
import datetime as dt
import sys
import time
from pathlib import Path

import numpy as np
import MetaTrader5 as mt5

OUT = Path(__file__).resolve().parents[1] / "data" / "m1"
TERMINAL = r"C:\Program Files\MetaTrader 5 EXNESS\terminal64.exe"
UTC = dt.timezone.utc


def connect(path: str) -> None:
    if not mt5.initialize(path=path):
        sys.exit(f"MT5 initialize failed: {mt5.last_error()} (is the terminal installed and logged in?)")
    acc, term = mt5.account_info(), mt5.terminal_info()
    print(f"terminal: {term.name}, server {acc.server if acc else '?'}, max bars {term.maxbars:,}")


def broker_symbol(sym: str) -> str:
    """Exness names carry suffixes on some account types (EURUSDm, EURUSDz ...): pick the visible match."""
    if mt5.symbol_info(sym) is not None:
        cands = [sym]
    else:
        cands = [s.name for s in (mt5.symbols_get(f"{sym}*") or [])]
    if not cands:
        sys.exit(f"{sym}: no such symbol on this server")
    name = cands[0]
    mt5.symbol_select(name, True)
    return name


def ny_close_utc(day: dt.date) -> dt.datetime:
    """17:00 New York on that day, in UTC (US DST: second Sunday of March to first Sunday of November)."""
    def sunday(y, m, n):
        d = dt.date(y, m, 1)
        return d + dt.timedelta(days=(6 - d.weekday()) % 7 + 7 * (n - 1))
    dst = sunday(day.year, 3, 2) <= day < sunday(day.year, 11, 1)
    return dt.datetime(day.year, day.month, day.day, 21 if dst else 22, tzinfo=UTC)


def server_offset(name: str) -> int:
    """Broker server time minus UTC, in seconds, from the last Friday's close (FX week ends 17:00 New York).
    Works whether the market is open or closed."""
    r = mt5.copy_rates_from_pos(name, mt5.TIMEFRAME_M1, 0, 20_000)
    t = r["time"].astype(np.int64)
    days = np.array([dt.datetime.fromtimestamp(x, UTC).date() for x in t])
    ends = [i for i in range(len(t) - 1) if days[i + 1] != days[i]]
    if time.time() - t[-1] > 6 * 3600:   # weekend: the very last bar is the week's close (server clock ~ UTC +-14 h)
        ends.append(len(t) - 1)
    fri = [i for i in ends if days[i].weekday() == 4]
    if not fri:
        print("  warning: no Friday close in recent bars; assuming server offset 0")
        return 0
    i = fri[-1]
    last_bar_end = dt.datetime.fromtimestamp(t[i] + 60, UTC)
    return round((last_bar_end - ny_close_utc(days[i]).replace(tzinfo=UTC)).total_seconds() / 3600) * 3600


def fetch_range(name: str, a: dt.datetime, b: dt.datetime) -> np.ndarray | None:
    """copy_rates_range for one month, retrying while the terminal pulls history from the server."""
    for attempt in range(6):
        r = mt5.copy_rates_range(name, mt5.TIMEFRAME_M1, a, b)
        if r is not None and len(r):
            return r
        time.sleep(2 + attempt * 3)
    return None


def export_year(sym: str, name: str, year: int, offset: int, force: bool) -> None:
    out = OUT / f"{sym}_{year}.npz"
    if out.exists() and not force:
        print(f"{sym} {year}: exists, skipped")
        return
    parts, empty = [], []
    for m in range(1, 13):
        a = dt.datetime(year, m, 1, tzinfo=UTC)
        b = dt.datetime(year + (m == 12), m % 12 + 1, 1, tzinfo=UTC)
        if a > dt.datetime.now(UTC):
            break
        r = fetch_range(name, a, b - dt.timedelta(seconds=1))
        if r is None:
            empty.append(m)
        else:
            parts.append(r)
    if not parts:
        print(f"{sym} {year}: no bars on the server")
        return
    r = np.concatenate(parts)
    r = r[np.unique(r["time"], return_index=True)[1]]
    d = {
        "t": r["time"].astype(np.int64) - offset,
        "bo": r["open"], "bh": r["high"], "bl": r["low"], "bc": r["close"],
        "ao": r["open"], "ah": r["high"], "al": r["low"], "ac": r["close"],   # Raw account: ask = bid
        "bv": r["tick_volume"].astype(np.float32), "av": r["tick_volume"].astype(np.float32),
        "sp": r["spread"].astype(np.int32),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(out, **d)
    f = dt.datetime.fromtimestamp(d["t"][0], UTC)
    l = dt.datetime.fromtimestamp(d["t"][-1], UTC)
    note = f", empty months {empty}" if empty else ""
    print(f"{sym} {year}: {len(r):,} minutes, {f:%Y-%m-%d %H:%M} -> {l:%Y-%m-%d %H:%M} UTC, "
          f"median spread {np.median(r['spread']):.0f} pt{note}", flush=True)


def info(sym: str) -> None:
    name = broker_symbol(sym)
    si = mt5.symbol_info(name)
    print(f"{sym} -> {name}: digits {si.digits}, point {si.point}, contract {si.trade_contract_size}")
    print(f"server offset {server_offset(name) / 3600:+.0f} h")
    for year in range(2005, dt.date.today().year + 1):
        r = fetch_range(name, dt.datetime(year, 1, 1, tzinfo=UTC), dt.datetime(year, 12, 31, 23, 59, tzinfo=UTC))
        if r is not None:
            print(f"oldest M1 year on server: {year} (first bar {dt.datetime.fromtimestamp(r['time'][0], UTC)})")
            return
    print("no M1 history found")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("symbols")
    ap.add_argument("first", type=int, nargs="?", default=2021)
    ap.add_argument("last", type=int, nargs="?", default=dt.date.today().year)
    ap.add_argument("--terminal", default=TERMINAL)
    ap.add_argument("--force", action="store_true", help="overwrite existing year files")
    ap.add_argument("--info", action="store_true")
    args = ap.parse_args()
    connect(args.terminal)
    try:
        for sym in args.symbols.upper().split(","):
            if args.info:
                info(sym)
                continue
            name = broker_symbol(sym)
            offset = server_offset(name)
            print(f"{sym} -> {name}, server offset {offset / 3600:+.0f} h")
            for year in range(args.first, args.last + 1):
                export_year(sym, name, year, offset, args.force)
    finally:
        mt5.shutdown()


if __name__ == "__main__":
    main()
