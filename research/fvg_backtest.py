"""Fair value gap backtest on Exness M1 (Raw account, exported by mt5_m1.py), same rules as ea/FVG_EA.mq5.

    python research/fvg_backtest.py EURUSD --tag R1
    python research/fvg_backtest.py EURUSD --tag R7 --entry edge
    python research/fvg_backtest.py EURUSD --tag R5 --random 0.004 1.1 --seeds 100

Rules (signal timeframe bars are built from M1 bid, like MT5 charts):
  - bars i-2, i-1, i = candles 1, 2, 3; checked when bar i has closed (at the open of bar i+1)
  - bullish gap if low(c3) > high(c1); bearish if high(c3) < low(c1); size >= min_gap_atr x ATR(14) of bar i
  - ATR is MT5's: simple average of true range
  - limit order at the middle (or near edge) of the gap, placed at the open of bar i+1, skipped if price is
    already at or past the entry level
  - SL beyond candle 1, TP = rr x risk, order cancelled at the open of the expiry_bars-th bar after placement
  - one order or position at a time; a new signal is only looked at while flat
  - lots: floor(balance x risk% / loss at SL per lot, 0.01), skipped below 0.01
  - costs: ask = bid + the measured tick spread (mt5_spread.py; mean per symbol, quarter and UTC hour, see
    spread_table) + commission per lot round turn, by the
    open date: COMMISSION_FROM overrides commission_per_lot (EURUSD: 7 $ to 2023, 5 $ from 2024)
Fills on M1 bars, pessimistic where M1 cannot tell the order of events:
  - a limit fills when the ask low (buy) / bid high (sell) reaches the entry; at the open price if it gapped through
  - in the fill minute only the stop is checked; if SL and TP are both touched in one minute, SL wins
  - stops and targets that gap at a minute's open are filled at that open
Not modelled: slippage, swap.
"""
import argparse
import csv
import datetime as dt
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "m1"
SPREADS = ROOT / "data" / "spread_samples.csv"
CONTRACT = {"EURUSD": 100_000.0, "GBPUSD": 100_000.0, "AUDCAD": 100_000.0, "XAUUSD": 100.0}
DIGITS = {"EURUSD": 5, "GBPUSD": 5, "AUDCAD": 5, "XAUUSD": 3}
# round-turn commission per lot from a date on (Exness Raw); before the first date commission_per_lot applies
COMMISSION_FROM = {"EURUSD": [("2024-01-01", 5.0)]}
IS_START, IS_END = "2021-07-01", "2023-12-31"   # before mid-June 2021 Exness "M1" of EURUSD/GBPUSD is hourly bars
OOS_START, OOS_END = "2024-01-01", "2026-12-31"

TRADE = np.dtype([
    ("dir", "i1"), ("placed", "i8"), ("open_t", "i8"), ("close_t", "i8"), ("entry", "f8"), ("exit", "f8"),
    ("sl", "f8"), ("tp", "f8"), ("lots", "f8"), ("pnl", "f8"), ("commission", "f8"), ("spread", "f8"),
    ("sl_atr", "f8"), ("worst", "f8"), ("reason", "U5"), ("balance", "f8"),
])


# ---------------------------------------------------------------------------- data
def load_m1(sym: str) -> dict:
    files = sorted(DATA.glob(f"{sym}_*.npz"))
    if not files:
        raise SystemExit(f"no data for {sym} in {DATA}")
    parts = [dict(np.load(f)) for f in files]
    m1 = {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}
    day, hour = (m1["t"] // 86400 + 3) % 7, m1["t"] // 3600 % 24       # 0 = Monday
    open_market = ~((day == 5) | ((day == 6) & (hour < 21)))            # a few stray weekend bars in the export
    m1 = {k: v[open_market] for k, v in m1.items()}
    sp = minute_spread(sym, m1["t"])
    for side in "ohlc":
        m1["a" + side] = m1["b" + side] + sp
    return m1


def spread_samples(sym: str) -> dict:
    """{(year, quarter): 24 hourly mean spreads} from the tick samples; hours without ticks get that quarter's mean."""
    cells = {}
    with SPREADS.open() as f:
        for r in csv.DictReader(f):
            if r["symbol"] == sym:
                q = (int(r["day"][:4]), (int(r["day"][5:7]) - 1) // 3 + 1)
                cells.setdefault(q, [[] for _ in range(24)])[int(r["hour"])].append(float(r["mean"]))
    out = {}
    for q, hours in cells.items():
        all_hours = np.mean([x for h in hours for x in h])
        out[q] = np.array([np.mean(h) if h else all_hours for h in hours])
    return out


def spread_table(sym: str) -> dict:
    """Exness serves no ticks before 2022, so 2021 uses 2022 Q1. It serves GBPUSD ticks for 2026 only, so earlier
    GBPUSD quarters are EURUSD's spread plus the 2026 GBPUSD - EURUSD difference, hour by hour (an estimate)."""
    tab = spread_samples(sym)
    if sym == "GBPUSD":
        eu = spread_samples("EURUSD")
        diff = np.mean([tab[q] - eu[q] for q in tab], axis=0)
        tab = {q: tab[q] if q in tab else np.maximum(eu[q] + diff, 0.0) for q in eu}
    first = min(tab)
    for q in range(1, 5):
        tab.setdefault((2021, q), tab[first])
    return tab


def minute_spread(sym: str, t: np.ndarray) -> np.ndarray:
    tab = spread_table(sym)
    month = t.astype("datetime64[s]").astype("datetime64[M]").astype(int)   # months since 1970-01
    year, quarter, hour = month // 12 + 1970, month % 12 // 3 + 1, t // 3600 % 24
    out = np.full(len(t), np.nan)
    for (y, q), by_hour in tab.items():
        w = (year == y) & (quarter == q)
        out[w] = by_hour[hour[w]]
    if np.isnan(out).any():
        raise SystemExit(f"{sym}: no spread sample for some quarters")
    return out


def build_bars(m1: dict, minutes: int) -> dict:
    """Signal-timeframe bars from M1 bid; also the M1 index range of every bar."""
    sec = minutes * 60
    key = m1["t"] // sec
    starts = np.flatnonzero(np.r_[True, key[1:] != key[:-1]])
    ends = np.r_[starts[1:], len(key)]
    return {
        "t": key[starts] * sec,
        "o": m1["bo"][starts],
        "h": np.maximum.reduceat(m1["bh"], starts),
        "l": np.minimum.reduceat(m1["bl"], starts),
        "c": m1["bc"][ends - 1],
        "m_start": starts, "m_end": ends,
    }


def atr(b: dict, period: int) -> np.ndarray:
    prev_c = np.r_[b["c"][0], b["c"][:-1]]
    tr = np.maximum(b["h"], prev_c) - np.minimum(b["l"], prev_c)
    tr[0] = b["h"][0] - b["l"][0]
    out = np.full(len(tr), np.nan)
    cs = np.cumsum(np.r_[0.0, tr])
    out[period - 1:] = (cs[period:] - cs[:-period]) / period
    return out


def ts(day: str) -> int:
    return int(dt.datetime.fromisoformat(day).replace(tzinfo=dt.timezone.utc).timestamp())


# ---------------------------------------------------------------------------- engine
class Sim:
    def __init__(self, m1: dict, sym: str, costs: bool, commission_per_lot: float):
        self.m = m1
        self.contract = CONTRACT[sym]
        self.commission = commission_per_lot if costs else 0.0
        self.comm_steps = [(ts(d), c) for d, c in COMMISSION_FROM.get(sym, [])] if costs else []
        if costs:
            self.ah, self.al, self.ao = m1["ah"], m1["al"], m1["ao"]
        else:  # no spread: both sides trade on bid
            self.ah, self.al, self.ao = m1["bh"], m1["bl"], m1["bo"]
        self.bh, self.bl, self.bo = m1["bh"], m1["bl"], m1["bo"]

    def commission_at(self, t: int) -> float:
        c = self.commission
        for since, step in self.comm_steps:
            if t >= since:
                c = step
        return c

    def lots(self, balance: float, risk_pct: float, entry: float, sl: float) -> float:
        loss_per_lot = abs(entry - sl) * self.contract
        if loss_per_lot <= 0:
            return 0.0
        lots = np.floor(balance * risk_pct / 100.0 / loss_per_lot / 0.01 + 1e-9) * 0.01
        return round(lots, 2) if lots >= 0.01 else 0.0

    def fill_limit(self, is_buy: bool, entry: float, i0: int, i1: int):
        """First M1 index in [i0, i1) where the limit fills, and the fill price; (None, None) if never."""
        touch = self.al[i0:i1] <= entry if is_buy else self.bh[i0:i1] >= entry
        if not touch.any():
            return None, None
        k = i0 + int(np.argmax(touch))
        if is_buy:
            return k, min(entry, self.ao[k])
        return k, max(entry, self.bo[k])

    def run_position(self, is_buy: bool, k: int, entry: float, sl: float, tp: float, first_minute_tp: bool):
        """Walk M1 from the fill minute k until SL or TP. Returns (exit index, exit price, reason, worst price)."""
        n = len(self.bo)
        # fill minute: stop only (unless the entry was a market order at the minute's open)
        if is_buy:
            if self.bl[k] <= sl:
                return k, sl, "sl", self.bl[k]
            if first_minute_tp and self.bh[k] >= tp:
                return k, tp, "tp", self.bl[k]
        else:
            if self.ah[k] >= sl:
                return k, sl, "sl", self.ah[k]
            if first_minute_tp and self.al[k] <= tp:
                return k, tp, "tp", self.ah[k]
        worst = self.bl[k] if is_buy else self.ah[k]
        start, chunk = k + 1, 4096
        while start < n:
            end = min(start + chunk, n)
            if is_buy:
                lo, hi, op = self.bl[start:end], self.bh[start:end], self.bo[start:end]
                hit_sl, hit_tp = lo <= sl, hi >= tp
            else:
                lo, hi, op = self.al[start:end], self.ah[start:end], self.ao[start:end]
                hit_sl, hit_tp = hi >= sl, lo <= tp
            hit = hit_sl | hit_tp
            if hit.any():
                j = int(np.argmax(hit))
                g = start + j
                if is_buy:
                    worst = min(worst, lo[:j + 1].min())
                    if hit_sl[j]:
                        return g, min(sl, op[j]), "sl", worst
                    return g, max(tp, op[j]), "tp", worst
                worst = max(worst, hi[:j + 1].max())
                if hit_sl[j]:
                    return g, max(sl, op[j]), "sl", worst
                return g, min(tp, op[j]), "tp", worst
            worst = min(worst, lo.min()) if is_buy else max(worst, hi.max())
            start = end
        return n - 1, (self.bo[-1] if is_buy else self.ao[-1]), "end", worst


def backtest(sym: str, m1: dict, *, tf=15, entry_mode="mid", min_gap_atr=0.3, atr_period=14,
             displacement=False, disp_mult=1.5, disp_lookback=20, expiry_bars=20, risk_pct=1.0, rr=2.0,
             start=IS_START, end=IS_END, deposit=10_000.0, costs=True, commission_per_lot=7.0,
             random_prob=None, random_sl_atr=1.0, seed=1) -> np.ndarray:
    b = build_bars(m1, tf)
    a = atr(b, atr_period)
    sim = Sim(m1, sym, costs, commission_per_lot)
    rng = np.random.default_rng(seed)
    t_start, t_end = ts(start), ts(end) + 86400
    nb = len(b["t"])
    body = np.abs(b["c"] - b["o"])
    trades, balance, flat_from = [], deposit, 0   # flat_from: first M1 index at which we are flat again

    first = max(3, disp_lookback + 3 if displacement else 3, atr_period)
    for p in range(first, nb):                     # p = bar where the order would be placed
        bt = b["t"][p]
        if bt < t_start:
            continue
        if bt >= t_end:
            break
        m_open = b["m_start"][p]
        if m_open < flat_from:
            continue
        i = p - 1                                  # candle 3 (newest closed bar)
        atr_i = a[i]
        if not np.isfinite(atr_i) or atr_i <= 0:
            continue

        if random_prob is not None:
            if rng.random() >= random_prob:
                continue
            is_buy = rng.random() < 0.5
            dist = random_sl_atr * atr_i
            entry = sim.ao[m_open] if is_buy else sim.bo[m_open]
            sl = entry - dist if is_buy else entry + dist
            tp = entry + rr * dist if is_buy else entry - rr * dist
            lots = sim.lots(balance, risk_pct, entry, sl)
            if lots == 0:
                continue
            k, fill, k_sl_atr, market = m_open, entry, random_sl_atr, True
        else:
            h1, l1, h3, l3 = b["h"][i - 2], b["l"][i - 2], b["h"][i], b["l"][i]
            if displacement:
                # EA: average body of bars 3 .. 3+N-1 counted from the new bar = candle 1 and the N-1 bars before it
                avg = body[i - 1 - disp_lookback:i - 1].mean()
                if not (avg > 0 and body[i - 1] >= disp_mult * avg):
                    continue
            if l3 > h1 and (l3 - h1) >= min_gap_atr * atr_i:
                is_buy, entry, sl = True, ((l3 + h1) / 2 if entry_mode == "mid" else l3), l1
            elif h3 < l1 and (l1 - h3) >= min_gap_atr * atr_i:
                is_buy, entry, sl = False, ((l1 + h3) / 2 if entry_mode == "mid" else h3), h1
            else:
                continue
            digits = DIGITS[sym]
            entry, sl = round(entry, digits), round(sl, digits)
            risk = abs(entry - sl)
            if risk <= 0:
                continue
            tp = round(entry + rr * risk if is_buy else entry - rr * risk, digits)
            # price already at/through the entry when the order would be sent: skip (as the EA does)
            if is_buy and entry >= sim.ao[m_open]:
                continue
            if not is_buy and entry <= sim.bo[m_open]:
                continue
            lots = sim.lots(balance, risk_pct, entry, sl)
            if lots == 0:
                continue
            last_bar = min(p + expiry_bars, nb) - 1          # pending during bars p .. p+expiry-1
            k, fill = sim.fill_limit(is_buy, entry, m_open, b["m_end"][last_bar])
            if k is None:
                flat_from = b["m_end"][last_bar]      # the pending order blocked new signals until it expired
                continue
            k_sl_atr, market = risk / atr_i, False

        x, exit_px, reason, worst = sim.run_position(is_buy, k, fill, sl, tp, first_minute_tp=market)
        sign = 1.0 if is_buy else -1.0
        pnl = sign * (exit_px - fill) * sim.contract * lots
        comm = sim.commission_at(int(m1["t"][k])) * lots
        spread = (m1["ao"][k] - m1["bo"][k]) if costs else 0.0
        balance += pnl - comm
        trades.append((1 if is_buy else -1, bt, m1["t"][k], m1["t"][x], fill, exit_px, sl, tp, lots, pnl, comm,
                       spread, k_sl_atr, worst, reason, balance))
        flat_from = x + 1
    return np.array(trades, dtype=TRADE)


# ---------------------------------------------------------------------------- stats
def stats(tr: np.ndarray, deposit: float = 10_000.0) -> dict:
    if len(tr) == 0:
        return {"trades": 0}
    net = tr["pnl"] - tr["commission"]
    gp, gl = net[net > 0].sum(), -net[net < 0].sum()
    bal = np.r_[deposit, tr["balance"]]
    peak = np.maximum.accumulate(bal)
    bal_dd = ((peak - bal) / peak).max() * 100
    return {
        "trades": int(len(tr)),
        "net": float(net.sum()),
        "pf": float(gp / gl) if gl > 0 else float("inf"),
        "win_rate": float((net > 0).mean() * 100),
        "max_dd_pct": float(bal_dd),
        "final": float(bal[-1]),
        "avg_sl_atr": float(np.median(tr["sl_atr"])),
    }


def equity_dd(tr: np.ndarray, contract: float, deposit: float = 10_000.0) -> float:
    """Max drawdown % including the worst open loss of each trade (equity, not just balance)."""
    if len(tr) == 0:
        return 0.0
    bal_before = np.r_[deposit, tr["balance"][:-1]]
    sign = tr["dir"].astype(float)
    open_loss = np.minimum(0.0, sign * (tr["worst"] - tr["entry"]) * contract * tr["lots"])
    lows = bal_before + open_loss
    points = np.empty(2 * len(tr) + 1)
    points[0] = deposit
    points[1::2] = lows
    points[2::2] = tr["balance"]
    peak = np.maximum.accumulate(points)
    return float(((peak - points) / peak).max() * 100)


def write_csv(tr: np.ndarray, path: Path, sym: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fmt = lambda t: dt.datetime.fromtimestamp(int(t), dt.timezone.utc).strftime("%Y-%m-%d %H:%M")
    d = DIGITS[sym]
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["direction", "placed_utc", "open_utc", "close_utc", "entry", "exit", "sl", "tp", "lots",
                    "pnl", "commission", "spread_at_fill", "sl_atr", "reason", "balance"])
        for r in tr:
            w.writerow(["buy" if r["dir"] > 0 else "sell", fmt(r["placed"]), fmt(r["open_t"]), fmt(r["close_t"]),
                        f"{r['entry']:.{d}f}", f"{r['exit']:.{d}f}", f"{r['sl']:.{d}f}", f"{r['tp']:.{d}f}",
                        f"{r['lots']:.2f}", f"{r['pnl']:.2f}", f"{r['commission']:.2f}", f"{r['spread']:.{d}f}",
                        f"{r['sl_atr']:.3f}", r["reason"], f"{r['balance']:.2f}"])


# ---------------------------------------------------------------------------- cli
def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("symbol", choices=sorted(CONTRACT))
    ap.add_argument("--tag", required=True)
    ap.add_argument("--tf", type=int, default=15, help="signal timeframe in minutes (15, 60)")
    ap.add_argument("--entry", choices=["mid", "edge"], default="mid")
    ap.add_argument("--min-gap", type=float, default=0.3)
    ap.add_argument("--displacement", action="store_true")
    ap.add_argument("--no-costs", action="store_true")
    ap.add_argument("--oos", action="store_true", help="run 2024-2026 instead of 2021-07..2023")
    ap.add_argument("--random", nargs=2, type=float, metavar=("PROB", "SL_ATR"))
    ap.add_argument("--seeds", type=int, default=1)
    ap.add_argument("--out", type=Path, default=ROOT / "videos" / "F01-ict-fair-value-gap" / "trades")
    args = ap.parse_args()

    m1 = load_m1(args.symbol)
    start, end = (OOS_START, OOS_END) if args.oos else (IS_START, IS_END)
    kw = dict(tf=args.tf, entry_mode=args.entry, min_gap_atr=args.min_gap, displacement=args.displacement,
              costs=not args.no_costs, start=start, end=end)
    if args.random:
        kw.update(random_prob=args.random[0], random_sl_atr=args.random[1])
    pfs = []
    for seed in range(1, args.seeds + 1):
        tr = backtest(args.symbol, m1, seed=seed, **kw)
        s = stats(tr)
        s["equity_dd_pct"] = equity_dd(tr, CONTRACT[args.symbol])
        name = f"{args.tag}_{args.symbol}" + (f"_s{seed}" if args.random else "")
        write_csv(tr, args.out / f"{name}.csv", args.symbol)
        pfs.append(s.get("pf", float("nan")))
        if args.seeds == 1 or seed <= 3:
            print(name, {k: (round(v, 3) if isinstance(v, float) else v) for k, v in s.items()})
    if args.seeds > 1:
        pfs = np.array(pfs)
        print(f"{args.tag} {args.symbol}: {args.seeds} seeds, PF median {np.median(pfs):.3f}, "
              f"p5 {np.percentile(pfs, 5):.3f}, p95 {np.percentile(pfs, 95):.3f}")


if __name__ == "__main__":
    main()
