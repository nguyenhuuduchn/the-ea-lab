# The EA Lab: code and trade lists

Code behind the videos on The EA Lab: popular trading strategies turned into exact rules, then backtested with costs, a random-entry baseline and a locked out-of-sample period. Losing results are published too.

Research code, not a trading product. **Do not run these EAs on a live account.** Nothing here is financial advice.

## F01: ICT fair value gap

Rules: M15 three-candle gap, at least 0.3 x ATR(14). Limit order at the middle of the gap, stop beyond candle 1, target 2R. The order expires after 20 bars. One trade at a time per market, 1% risk.

EURUSD, GBPUSD and XAUUSD, one 10,000 USD account each, results pooled:

| Run | Period | Trades | Profit factor |
|---|---|---|---|
| R1 base | Jul 2021 - 2023 | 6,219 | 0.84 |
| R4 base, no spread or commission | Jul 2021 - 2023 | 6,247 | 1.00 |
| R5 random entries, median of 100 seeds | Jul 2021 - 2023 | about 6,290 | 0.85 |
| R6 base on H1 | Jul 2021 - 2023 | 1,334 | 0.93 |
| R7 entry at the near edge | Jul 2021 - 2023 | 5,440 | 0.82 |
| R8a no minimum gap | Jul 2021 - 2023 | 8,457 | 0.81 |
| R8b minimum gap 0.5 x ATR | Jul 2021 - 2023 | 4,612 | 0.84 |
| R9 displacement filter | Jul 2021 - 2023 | 5,453 | 0.82 |
| **R10 base, out-of-sample** | **2024 - 11 Dec 2026** | **6,760** | **0.91** |

R2 and R3 (by market, by session) are computed from the R1 trades.

**MT5 cross-check:** `FVG_EA.mq5` on XAUUSD, 2024 - 11 Dec 2026, "Every tick based on real ticks": 2,130 trades, profit factor 0.96. The Python engine gives 2,237 trades and 0.99 for the same period.

## F02: martingale vs grid vs fixed size

One entry for all three: RSI(14) on H1 closes below 30, buy; above 70, sell; only while flat. Step D = 2 x ATR(14). The base size loses 100 USD over D, no compounding.

- **Fixed:** stop D, target D.
- **Martingale:** the same, but the risk doubles after a loss and returns to base after a win.
- **Grid:** no stop, one more order every D against the last one, everything closes at the average price + D.

Blown means the next order is not affordable (fixed, martingale) or equity reached zero (grid). Leverage 1:500. EURUSD, GBPUSD and XAUUSD, one 10,000 USD account each:

| | Fixed | Martingale | Grid |
|---|---|---|---|
| Jul 2021 - 2023, three accounts | PF 0.97, 0 blown | 3 of 3 blown | 203 of 206 baskets won, 3 of 3 blown |
| Same years, new account every month, up to 12 months | 0 of 57 blown | 31 of 57 | 47 of 57 |
| Same years, random entries | 0 of 300 blown | 249 of 300 | 248 of 300 |
| **2024 - 11 Dec 2026, three accounts** | **PF 0.96, 0 blown** | **3 of 3 blown** | **3 of 3 blown** |
| **2024 - 2026, new account every month** | **0 of 72 blown** | **42 of 72** | **51 of 72** |

Two variants were run on the locked years, decided before opening them: the martingale capped at four doublings (chosen by the rule; 2 of 72 blown) and the grid with 10x smaller orders (19 of 72 blown, after 0 of 57 in the test years). The 12-month accounts overlap, so they are not independent.

**MT5 cross-check:** `MM_EA.mq5` on EURUSD, H1, leverage 1:500. "Every tick based on real ticks" on the broker's live server. The runs from 2024 are 100% real ticks. The broker has no EURUSD ticks before 2022, so the run from Jul 2021 uses ticks generated from M1 bars for its first six months.

| Run | Python engine | MT5 tester |
|---|---|---|
| Fixed, 2024 - 10 Dec 2026 | 426 trades, PF 1.14 | 424 trades, PF 1.15 |
| Martingale, from 2024 | blown 12 Jul 2024 | blown 12 Jul 2024 |
| Grid, from 2024 | blown 11 Nov 2024 | blown 11 Nov 2024 |
| Grid, from Jul 2021 | 83 wins, blown 13 Apr 2023 | 71 wins, blown 1 Feb 2023 |
| Grid, from Jan 2022 (tester only) | | 50 wins, blown 12 Jan 2023 |

In the last two rows the same basket (sold at 0.98472 on 4 Nov 2022) ended every account. Near misses of a target and the swap charged by the tester change the path before it.

## F03: order block

Three definitions, buy side (sell is the mirror). **Loose:** a down candle, then an up candle that closes above its high with a body of at least 1.5 x the 20-bar average. **Structure:** a close above a swing high (5 bars on each side); the block is the last down candle at or before the low of that move. **Strict:** structure + a fair value gap of at least 0.3 x ATR(14) in the move + a sweep of the previous swing low.

Limit order at the near edge of the block, stop at the low of the move, target 2R, 1% risk. Skipped if the stop is under 0.5 x ATR(14). Cancelled after 96 bars or by a newer block. One trade at a time per market.

| Run | Period | Trades | Profit factor |
|---|---|---|---|
| R1 structure, M15 | Jul 2021 - 2023 | 3,936 | 0.79 |
| R4 R1 without spread and commission | Jul 2021 - 2023 | 3,941 | 0.96 |
| R5 random entries, median of 100 seeds | Jul 2021 - 2023 | about 3,880 | 0.86 |
| R6 structure, H1 (chosen) | Jul 2021 - 2023 | 1,010 | 0.98 |
| R7 loose, M15 | Jul 2021 - 2023 | 7,839 | 0.83 |
| R8 strict, M15 | Jul 2021 - 2023 | 974 | 0.77 |
| R9 R1 with entry at the middle of the block | Jul 2021 - 2023 | 3,217 | 0.68 |
| **R10 structure, H1, out-of-sample** | **2024 - 11 Dec 2026** | **1,162** | **0.95** |
| R10 random entries, median of 100 seeds | 2024 - 11 Dec 2026 | about 1,140 | 0.95 |
| Structure / loose / strict on M15, for comparison | 2024 - 11 Dec 2026 | 4,639 / 9,767 / 1,029 | 0.85 / 0.88 / 0.91 |

The variant was chosen by a rule written before testing: highest pooled profit factor in the test years with at least 300 trades.

**H4, an extra check** added after the locked years were open, not used to choose anything:

| H4 | Jul 2021 - 2023 | 2024 - 11 Dec 2026 |
|---|---|---|
| Order block, structure | 275 trades, PF 0.98 | 296 trades, PF 0.79 |
| Fair value gap (F01 base) | 413 trades, PF 1.09 | 486 trades, PF 0.84 |

On H4 the order block scored 0.980 in the test years against 0.975 on H1, but with fewer than 300 trades.

**MT5 cross-check:** `OB_EA.mq5`, H1, 2024 - 11 Dec 2026, leverage 1:500. 100% real ticks, on the broker's live server.

| Market | Python engine | MT5 tester |
|---|---|---|
| EURUSD | 395 trades, PF 0.83 | 392 trades, PF 0.82 |
| XAUUSD | 369 trades, PF 1.12 | 359 trades, PF 1.08 |

## F05: candle range theory (CRT) against a coin flip

Rules, buy side (sell is the mirror): candle 1 is the range. Candle 2 goes below its low, closes back inside the range and does not go above its high. Buy at the open of candle 3, stop at the low of candle 2, target at the high of candle 1, 1% risk. Skipped if the stop is under 0.5 x ATR(14). One trade at a time per market.

The baseline is a coin: the same signals, the same stop and target distances, but a random direction, 100 times.

| Run | Period | Trades | Profit factor |
|---|---|---|---|
| R1 base, M15 | Jul 2021 - 2023 | 7,984 | 0.56 |
| R4 R1 without spread and commission | Jul 2021 - 2023 | 24,600 | 0.92 |
| R5 coin flip on R1, median of 100 seeds | Jul 2021 - 2023 | about 9,200 | 0.63 |
| R6 base, H1 | Jul 2021 - 2023 | 5,585 | 0.78 |
| R7 base, H4 (chosen) | Jul 2021 - 2023 | 1,251 | 0.97 |
| R8 R1 with the target at half the range | Jul 2021 - 2023 | 8,399 | 0.37 |
| R9 R1, candle 1 at least 1.5 x ATR(14) | Jul 2021 - 2023 | 6,029 | 0.75 |
| **R10 base, H4, out-of-sample** | **2024 - 11 Dec 2026** | **1,634** | **0.92** |
| R10 coin flip, median of 100 seeds | 2024 - 11 Dec 2026 | about 1,644 | 0.94 |
| Base on M15 / H1, for comparison | 2024 - 11 Dec 2026 | 9,840 / 6,891 | 0.67 / 0.88 |

R2 and R3 (by market, by session) are computed from the R1 trades. R4 has more trades because the accounts don't run out of money. The variant was chosen by the same rule as in F03. In R10, 58 of the 100 coins did as well as the pattern or better. Gold alone: 1.09 against a coin median of 1.03, 32 of 100 as good or better.

Not tested: a higher-timeframe bias, fixed trading hours, entries on a smaller timeframe, or trading the pattern the other way around.

**MT5 cross-check:** `CRT_EA.mq5`, H4, 2024 - 11 Dec 2026, leverage 1:500. 100% real ticks, on the broker's live server. GBPUSD was not run: the broker has real ticks for it from 2026 only.

| Market | Python engine | MT5 tester |
|---|---|---|
| EURUSD | 562 trades, PF 0.90 | 562 trades, PF 0.90 |
| XAUUSD | 521 trades, PF 1.09 | 524 trades, PF 1.04 |

With commission charged on both sides, the MT5 numbers would be 0.87 and 1.04.

## Files

- `ea/FVG_EA.mq5`: the rules as an MT5 EA
- `research/fvg_backtest.py`: the Python engine; `test_fvg_backtest.py`: hand-worked checks
- `ea/MM_EA.mq5`, `research/mm_backtest.py`, `research/test_mm_backtest.py`: the same for F02
- `ea/OB_EA.mq5`, `research/ob_backtest.py`, `research/test_ob_backtest.py`: the same for F03 (the last part of the test needs price data)
- `ea/CRT_EA.mq5`, `research/crt_backtest.py`, `research/test_crt_backtest.py`: the same for F05
- `research/mt5_m1.py`, `research/mt5_spread.py`: export M1 bars and sample tick spreads from your own MT5 terminal (read-only)
- `data/spread_samples.csv`: measured hourly spreads used by the engine
- `videos/F01-ict-fair-value-gap/`: trade lists (`trades/`), the MT5 trade log (`mt5/`) and the per-seed random results
- `videos/F02-martingale-grid-fixed/`: trade and basket lists with result summaries (`trades/`), the MT5 trade logs (`mt5/`)
- `videos/F03-order-block/`: trade lists (`trades/`), MT5 trade logs including H4 runs of F01 and F03 (`mt5/`; the H4 runs use generated ticks before 2026) and the per-seed random results
- `videos/F05-candle-range-theory/`: trade lists with result summaries (`trades/`; `OOS_` is 2024 - 2026, `nocost` is the base run without costs), the MT5 trade logs (`mt5/`) and the profit factor of every coin

## Run it

Price data is not included. With an MT5 terminal installed and logged in (Windows):

```
pip install numpy MetaTrader5
python research/test_fvg_backtest.py
python research/mt5_m1.py EURUSD,GBPUSD,XAUUSD 2021 2026
python research/fvg_backtest.py XAUUSD --tag R1
python research/fvg_backtest.py XAUUSD --tag R10 --oos
python research/fvg_backtest.py XAUUSD --tag R5 --random 0.052 1.159 --seeds 100
python research/test_mm_backtest.py
python research/mm_backtest.py is
python research/mm_backtest.py oos --best mart_cap4,grid_small
python research/test_ob_backtest.py
python research/ob_backtest.py is
python research/ob_backtest.py random
python research/ob_backtest.py oos --best R6
python research/ob_backtest.py h4
python research/test_crt_backtest.py
python research/crt_backtest.py is
python research/crt_backtest.py oos --best R7
```

`mt5_m1.py` and `mt5_spread.py` have the terminal path in `TERMINAL`; change it to yours. Other brokers' data will give different numbers.

## Known limits

- Commission: 7 USD per lot round turn (EURUSD 5 USD from 2024). No slippage and no swap.
- Spread is an hourly average per quarter, sampled from one day of ticks per month. No ticks were available for 2021 (2022 Q1 is used) or for GBPUSD before 2026 (estimated from EURUSD).
- When one minute touches both stop and target, the stop is counted.
- The MT5 tester charged commission on one side only (3.5 USD per lot) and did include swap, so the cross-check is close but not identical in costs.
- All runs were repeated once after fixing the 2021 start date and adding spread. The rules and the chosen variant did not change.

## License

MIT, see [LICENSE](LICENSE).
