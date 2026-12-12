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

## Files

- `ea/FVG_EA.mq5`: the rules as an MT5 EA
- `research/fvg_backtest.py`: the Python engine; `test_fvg_backtest.py`: hand-worked checks
- `research/mt5_m1.py`, `research/mt5_spread.py`: export M1 bars and sample tick spreads from your own MT5 terminal (read-only)
- `data/spread_samples.csv`: measured hourly spreads used by the engine
- `videos/F01-ict-fair-value-gap/`: trade lists (`trades/`), the MT5 trade log (`mt5/`) and the per-seed random results

## Run it

Price data is not included. With an MT5 terminal installed and logged in (Windows):

```
pip install numpy MetaTrader5
python research/test_fvg_backtest.py
python research/mt5_m1.py EURUSD,GBPUSD,XAUUSD 2021 2026
python research/fvg_backtest.py XAUUSD --tag R1
python research/fvg_backtest.py XAUUSD --tag R10 --oos
python research/fvg_backtest.py XAUUSD --tag R5 --random 0.052 1.159 --seeds 100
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
