//+------------------------------------------------------------------+
//| CRT_EA.mq5 - The EA Lab, video F05                               |
//|                                                                  |
//| Candle range theory, same rules as crt() in                      |
//| research/crt_backtest.py (buy side, the sell side mirrors it):   |
//|   - candle 1 is the range                                        |
//|   - candle 2 goes below its low, closes back inside the range    |
//|     and does not go above its high                               |
//|   - buy at the open of candle 3, SL at the low of candle 2,      |
//|     TP at the high of candle 1                                   |
//|   - skipped if the stop is closer than InpMinRiskATR x ATR(14)   |
//|   - one position at a time                                       |
//|                                                                  |
//| Backtest research only. Do not attach it to a live account.      |
//| Log: <Common>\Files\TheEALab\F05_<tag>_<symbol>_<tf>.csv         |
//+------------------------------------------------------------------+
#property copyright "The EA Lab"
#property version   "1.00"
#property description "Candle range theory EA for video F05 (backtest research, not a trading product)."

#include <Trade\Trade.mqh>

input ENUM_TIMEFRAMES InpTF         = PERIOD_H4;  // Signal timeframe
input double          InpTarget     = 1.0;        // Take profit, share of the range (1 = far side)
input double          InpMinRiskATR = 0.5;        // Min entry-stop distance, x ATR(14)
input double          InpRiskPct    = 1.0;        // Risk per trade, % of balance
input string          InpRunTag     = "R10";      // Tag in log file names
input bool            InpWriteLog   = true;       // Write trade log CSV at end of test
input long            InpMagic      = 260105;     // Magic number

CTrade   g_trade;
datetime g_lastBar = 0;

//+------------------------------------------------------------------+
int OnInit()
  {
   if(InpRiskPct <= 0 || InpTarget <= 0 || InpTarget > 1)
      return INIT_PARAMETERS_INCORRECT;
   g_trade.SetExpertMagicNumber(InpMagic);
   g_trade.SetDeviationInPoints(10);
   g_trade.SetTypeFillingBySymbol(_Symbol);
   return INIT_SUCCEEDED;
  }

//+------------------------------------------------------------------+
void OnTick()
  {
   datetime t = iTime(_Symbol, InpTF, 0);
   if(t == 0 || t == g_lastBar)
      return;
   MqlRates r[];                       // closed bars, oldest first: r[14] = candle 2, r[13] = candle 1
   if(CopyRates(_Symbol, InpTF, 1, 15, r) != 15)
      return;
   g_lastBar = t;
   if(HasPosition())
      return;

   bool inside = r[14].close > r[13].low && r[14].close < r[13].high;
   bool low    = r[14].low < r[13].low, high = r[14].high > r[13].high;
   if(!inside || low == high)          // no sweep, or both sides swept
      return;
   bool buy = low;

   double atr = 0.0;
   for(int j = 1; j <= 14; j++)
      atr += MathMax(r[j].high, r[j - 1].close) - MathMin(r[j].low, r[j - 1].close);
   atr /= 14.0;

   MqlTick tick;
   if(!SymbolInfoTick(_Symbol, tick))
      return;
   double range = r[13].high - r[13].low;
   double entry = buy ? tick.ask : tick.bid;
   double stop  = NormalizeDouble(buy ? r[14].low : r[14].high, _Digits);
   double tp    = NormalizeDouble(buy ? r[13].low + InpTarget * range : r[13].high - InpTarget * range, _Digits);
   double risk  = buy ? entry - stop : stop - entry;
   if(risk < InpMinRiskATR * atr || (buy ? tp <= entry : tp >= entry))
      return;
   double lots = LotsForRisk(buy, entry, stop);
   if(lots <= 0.0)
      return;
   if(buy)
      g_trade.Buy(lots, _Symbol, 0.0, stop, tp, "crt");
   else
      g_trade.Sell(lots, _Symbol, 0.0, stop, tp, "crt");
  }

//+------------------------------------------------------------------+
bool HasPosition()
  {
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong tk = PositionGetTicket(i);
      if(tk == 0)
         continue;
      if(PositionGetString(POSITION_SYMBOL) == _Symbol && PositionGetInteger(POSITION_MAGIC) == InpMagic)
         return true;
     }
   return false;
  }

//+------------------------------------------------------------------+
//| Lots so that a stop-out loses InpRiskPct of balance.             |
//+------------------------------------------------------------------+
double LotsForRisk(const bool isBuy, const double entry, const double sl)
  {
   double lossPerLot = 0.0;
   if(!OrderCalcProfit(isBuy ? ORDER_TYPE_BUY : ORDER_TYPE_SELL, _Symbol, 1.0, entry, sl, lossPerLot))
      return 0.0;
   lossPerLot = MathAbs(lossPerLot);
   if(lossPerLot <= 0.0)
      return 0.0;

   double money = AccountInfoDouble(ACCOUNT_BALANCE) * InpRiskPct / 100.0;
   double step  = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP);
   double vmin  = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);
   double vmax  = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MAX);
   if(step <= 0.0)
      return 0.0;

   double lots = MathFloor(money / lossPerLot / step) * step;
   if(lots < vmin)
      return 0.0;
   lots = MathMin(lots, vmax);
   int digits = (int)MathMax(0.0, MathCeil(-MathLog10(step)));
   return NormalizeDouble(lots, digits);
  }

//+------------------------------------------------------------------+
string TfName()
  {
   return StringSubstr(EnumToString(InpTF), 7);   // "PERIOD_M15" -> "M15"
  }

//+------------------------------------------------------------------+
//| One row per closed position.                                     |
//+------------------------------------------------------------------+
void WriteTradeLog()
  {
   if(!HistorySelect(0, TimeCurrent()))
      return;
   FolderCreate("TheEALab", FILE_COMMON);
   string stem = StringFormat("TheEALab\\F05_%s_%s_%s", InpRunTag, _Symbol, TfName());

   int fh = FileOpen(stem + ".csv", FILE_WRITE | FILE_CSV | FILE_ANSI | FILE_COMMON, ',');
   if(fh == INVALID_HANDLE)
     {
      Print("Cannot write trade log: ", GetLastError());
      return;
     }
   FileWrite(fh, "tag", "symbol", "tf", "position_id", "direction", "open_time", "close_time",
             "entry", "exit", "sl", "tp", "volume", "profit", "commission", "swap",
             "contract_size", "close_reason");

   double contract = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_CONTRACT_SIZE);
   int total = HistoryDealsTotal();
   for(int i = 0; i < total; i++)
     {
      ulong outDeal = HistoryDealGetTicket(i);
      if(outDeal == 0 || HistoryDealGetInteger(outDeal, DEAL_MAGIC) != InpMagic)
         continue;
      long entryType = HistoryDealGetInteger(outDeal, DEAL_ENTRY);
      if(entryType != DEAL_ENTRY_OUT && entryType != DEAL_ENTRY_OUT_BY)
         continue;
      ulong posId = (ulong)HistoryDealGetInteger(outDeal, DEAL_POSITION_ID);

      // find the matching entry deal
      ulong inDeal = 0;
      for(int j = 0; j < total; j++)
        {
         ulong d = HistoryDealGetTicket(j);
         if(d != 0 && (ulong)HistoryDealGetInteger(d, DEAL_POSITION_ID) == posId &&
            HistoryDealGetInteger(d, DEAL_ENTRY) == DEAL_ENTRY_IN)
           {
            inDeal = d;
            break;
           }
        }
      if(inDeal == 0)
         continue;

      ulong order = (ulong)HistoryDealGetInteger(inDeal, DEAL_ORDER);
      double sl = HistoryOrderGetDouble(order, ORDER_SL);
      double tp = HistoryOrderGetDouble(order, ORDER_TP);
      string dir = (HistoryDealGetInteger(inDeal, DEAL_TYPE) == DEAL_TYPE_BUY) ? "buy" : "sell";

      long reason = HistoryDealGetInteger(outDeal, DEAL_REASON);
      string why = (reason == DEAL_REASON_SL) ? "sl" : (reason == DEAL_REASON_TP) ? "tp" : "other";

      FileWrite(fh, InpRunTag, _Symbol, TfName(), (long)posId, dir,
                TimeToString((datetime)HistoryDealGetInteger(inDeal, DEAL_TIME), TIME_DATE | TIME_SECONDS),
                TimeToString((datetime)HistoryDealGetInteger(outDeal, DEAL_TIME), TIME_DATE | TIME_SECONDS),
                DoubleToString(HistoryDealGetDouble(inDeal, DEAL_PRICE), _Digits),
                DoubleToString(HistoryDealGetDouble(outDeal, DEAL_PRICE), _Digits),
                DoubleToString(sl, _Digits), DoubleToString(tp, _Digits),
                DoubleToString(HistoryDealGetDouble(inDeal, DEAL_VOLUME), 2),
                DoubleToString(HistoryDealGetDouble(outDeal, DEAL_PROFIT), 2),
                DoubleToString(HistoryDealGetDouble(inDeal, DEAL_COMMISSION) +
                               HistoryDealGetDouble(outDeal, DEAL_COMMISSION), 2),
                DoubleToString(HistoryDealGetDouble(outDeal, DEAL_SWAP), 2),
                DoubleToString(contract, 0), why);
     }
   FileClose(fh);

   // One summary row with the tester's own statistics (equity drawdown is only known here).
   int sh = FileOpen(stem + "_summary.csv", FILE_WRITE | FILE_CSV | FILE_ANSI | FILE_COMMON, ',');
   if(sh == INVALID_HANDLE)
      return;
   FileWrite(sh, "tag", "symbol", "tf", "trades", "profit_factor", "net_profit",
             "equity_dd_pct", "balance_dd_pct", "initial_deposit");
   FileWrite(sh, InpRunTag, _Symbol, TfName(),
             (long)TesterStatistics(STAT_TRADES),
             DoubleToString(TesterStatistics(STAT_PROFIT_FACTOR), 3),
             DoubleToString(TesterStatistics(STAT_PROFIT), 2),
             DoubleToString(TesterStatistics(STAT_EQUITY_DDREL_PERCENT), 2),
             DoubleToString(TesterStatistics(STAT_BALANCE_DDREL_PERCENT), 2),
             DoubleToString(TesterStatistics(STAT_INITIAL_DEPOSIT), 2));
   FileClose(sh);
  }

//+------------------------------------------------------------------+
double OnTester()
  {
   if(InpWriteLog)
      WriteTradeLog();
   return TesterStatistics(STAT_PROFIT_FACTOR);
  }
//+------------------------------------------------------------------+
