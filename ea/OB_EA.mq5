//+------------------------------------------------------------------+
//| OB_EA.mq5 - The EA Lab, video F03                                |
//|                                                                  |
//| Order block, same rules as research/ob_backtest.py (buy side):   |
//|   - swing high: above the highs of InpSwing bars on each side    |
//|   - break of structure: close above the latest swing high        |
//|   - order block: last down candle at or before the low of the    |
//|     leg that broke structure                                     |
//|   - strict: + fair value gap in the leg + liquidity sweep        |
//|   - loose: down candle right before a strong up candle           |
//|   - limit at the near edge, SL at the low of the leg, TP 2R      |
//|   - cancelled after InpExpiryBars or by a newer order block      |
//|                                                                  |
//| Backtest research only. Do not attach it to a live account.      |
//| Log: <Common>\Files\TheEALab\F03_<tag>_<symbol>_<tf>.csv         |
//+------------------------------------------------------------------+
#property copyright "The EA Lab"
#property version   "1.00"
#property description "Order block EA for video F03 (backtest research, not a trading product)."

#include <Trade\Trade.mqh>

enum ENUM_OB_KIND
  {
   OB_BOS    = 0,   // Break of structure
   OB_LOOSE  = 1,   // Strong candle only
   OB_STRICT = 2    // Structure + gap + sweep
  };

input ENUM_TIMEFRAMES InpTF         = PERIOD_H1;  // Signal timeframe
input ENUM_OB_KIND    InpKind       = OB_BOS;     // Order block definition
input bool            InpMidEntry   = false;      // Enter at the middle of the block
input int             InpSwing      = 5;          // Swing: bars on each side
input int             InpExpiryBars = 96;         // Cancel pending after N bars
input double          InpMinRiskATR = 0.5;        // Min entry-stop distance, x ATR(14)
input double          InpMinGapATR  = 0.3;        // Strict: min gap, x ATR(14)
input double          InpRiskPct    = 1.0;        // Risk per trade, % of balance
input double          InpRR         = 2.0;        // Take profit, x risk
input string          InpRunTag     = "R10";      // Tag in log file names
input bool            InpWriteLog   = true;       // Write trade log CSV at end of test
input long            InpMagic      = 260103;     // Magic number

CTrade   g_trade;
datetime g_lastBar = 0;
MqlRates g_b[];                       // closed bars, oldest first
int      g_n = 0;
int      g_hi = -1, g_lo = -1;        // latest unbroken swing high / low
int      g_highs[], g_lows[];         // every swing, in order
int      g_waited = 0;                // bars the pending order has waited

struct Signal { bool buy; double entry; double stop; };

//+------------------------------------------------------------------+
int OnInit()
  {
   if(InpRiskPct <= 0 || InpRR <= 0 || InpExpiryBars < 1 || InpSwing < 1)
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
   // every bar closed since the last call; on the first call some history to find the swings
   MqlRates r[];
   int want = (g_lastBar == 0) ? 1000 : iBarShift(_Symbol, InpTF, g_lastBar, true);
   if(want < 1)
      want = 1;
   int got = CopyRates(_Symbol, InpTF, 1, want, r);
   if(got <= 0)
      return;
   g_lastBar = t;

   Signal s = {false, 0.0, 0.0};
   bool ok = false;
   for(int i = 0; i < got; i++)
     {
      ArrayResize(g_b, g_n + 1, 20000);
      g_b[g_n++] = r[i];
      ok = FindSignal(s);
     }

   if(HasPending() && ++g_waited >= InpExpiryBars)
      DeletePending();
   if(!ok)
      return;
   DeletePending();                    // a newer order block replaces the waiting order
   if(!HasPosition())
      PlaceLimit(s);
  }

//+------------------------------------------------------------------+
double Atr14(const int i)
  {
   double sum = 0.0;
   for(int j = i - 13; j <= i; j++)
      sum += MathMax(g_b[j].high, g_b[j - 1].close) - MathMin(g_b[j].low, g_b[j - 1].close);
   return sum / 14.0;
  }

//+------------------------------------------------------------------+
bool IsSwing(const int m, const bool high)
  {
   for(int k = 1; k <= InpSwing; k++)
     {
      if(high && (g_b[m].high <= g_b[m - k].high || g_b[m].high <= g_b[m + k].high))
         return false;
      if(!high && (g_b[m].low >= g_b[m - k].low || g_b[m].low >= g_b[m + k].low))
         return false;
     }
   return true;
  }

//+------------------------------------------------------------------+
//| Latest swing in the list that was known before bar `bar` opened. |
//+------------------------------------------------------------------+
int SwingBefore(const int &list[], const int bar)
  {
   for(int k = ArraySize(list) - 1; k >= 0; k--)
      if(list[k] + InpSwing < bar)
         return list[k];
   return -1;
  }

//+------------------------------------------------------------------+
//| Looks at the newest closed bar, g_b[g_n - 1].                    |
//+------------------------------------------------------------------+
bool FindSignal(Signal &s)
  {
   int i = g_n - 1, m = i - InpSwing;
   if(m >= InpSwing)
     {
      if(IsSwing(m, true))
        {
         g_hi = m;
         int k = ArraySize(g_highs);
         ArrayResize(g_highs, k + 1, 1000);
         g_highs[k] = m;
        }
      if(IsSwing(m, false))
        {
         g_lo = m;
         int k = ArraySize(g_lows);
         ArrayResize(g_lows, k + 1, 1000);
         g_lows[k] = m;
        }
     }
   if(i < 21)
      return false;
   double atr = Atr14(i);
   if(InpKind == OB_LOOSE)
      return Loose(i, atr, s);

   bool up = (g_hi >= 0 && g_b[i].close > g_b[g_hi].high);
   bool dn = (g_lo >= 0 && g_b[i].close < g_b[g_lo].low);
   int sh = g_hi, sl = g_lo;
   if(up)
      g_hi = -1;
   if(dn)
      g_lo = -1;
   if(up && Structure(i, sh, true, atr, s))
      return true;
   return dn && Structure(i, sl, false, atr, s);
  }

//+------------------------------------------------------------------+
bool Structure(const int i, const int swing, const bool buy, const double atr, Signal &s)
  {
   int ext = swing + 1;                // low (high) of the leg, the latest one if equal
   for(int j = swing + 2; j <= i; j++)
      if(buy ? g_b[j].low <= g_b[ext].low : g_b[j].high >= g_b[ext].high)
         ext = j;
   int ob = ext;                       // last opposite candle at or before it
   while(ob >= swing && !(buy ? g_b[ob].close < g_b[ob].open : g_b[ob].close > g_b[ob].open))
      ob--;
   if(ob < swing)
      return false;

   if(InpKind == OB_STRICT)
     {
      double gap = 0.0;
      for(int j = ob + 1; j < i; j++)
         gap = MathMax(gap, buy ? g_b[j + 1].low - g_b[j - 1].high : g_b[j - 1].low - g_b[j + 1].high);
      if(gap <= 0.0 || gap < InpMinGapATR * atr)
         return false;
      int old = buy ? SwingBefore(g_lows, ext) : SwingBefore(g_highs, ext);
      if(old < 0 || (buy ? g_b[ext].low >= g_b[old].low : g_b[ext].high <= g_b[old].high))
         return false;
     }
   double stop = buy ? MathMin(g_b[ext].low, g_b[ob].low) : MathMax(g_b[ext].high, g_b[ob].high);
   return Make(buy, ob, stop, atr, s);
  }

//+------------------------------------------------------------------+
bool Loose(const int i, const double atr, Signal &s)
  {
   double sum = 0.0;
   for(int j = i - 20; j < i; j++)
      sum += MathAbs(g_b[j].close - g_b[j].open);
   if(MathAbs(g_b[i].close - g_b[i].open) < 1.5 * sum / 20.0)
      return false;
   bool prevDown = g_b[i - 1].close < g_b[i - 1].open, prevUp = g_b[i - 1].close > g_b[i - 1].open;
   if(prevDown && g_b[i].close > g_b[i].open && g_b[i].close > g_b[i - 1].high)
      return Make(true, i - 1, MathMin(g_b[i - 1].low, g_b[i].low), atr, s);
   if(prevUp && g_b[i].close < g_b[i].open && g_b[i].close < g_b[i - 1].low)
      return Make(false, i - 1, MathMax(g_b[i - 1].high, g_b[i].high), atr, s);
   return false;
  }

//+------------------------------------------------------------------+
bool Make(const bool buy, const int ob, const double stop, const double atr, Signal &s)
  {
   double e = buy ? g_b[ob].high : g_b[ob].low;
   if(InpMidEntry)
      e = (g_b[ob].high + g_b[ob].low) / 2.0;
   s.buy = buy;
   s.entry = NormalizeDouble(e, _Digits);
   s.stop = NormalizeDouble(stop, _Digits);
   double risk = buy ? s.entry - s.stop : s.stop - s.entry;
   return atr > 0.0 && risk > 0.0 && risk >= InpMinRiskATR * atr;
  }

//+------------------------------------------------------------------+
void PlaceLimit(const Signal &s)
  {
   MqlTick tick;
   if(!SymbolInfoTick(_Symbol, tick))
      return;
   double stops = SymbolInfoInteger(_Symbol, SYMBOL_TRADE_STOPS_LEVEL) * _Point;
   if(s.buy ? s.entry >= tick.ask - stops : s.entry <= tick.bid + stops)
      return;                          // price is already in the block
   double risk = MathAbs(s.entry - s.stop);
   double tp = NormalizeDouble(s.buy ? s.entry + InpRR * risk : s.entry - InpRR * risk, _Digits);
   double lots = LotsForRisk(s.buy, s.entry, s.stop);
   if(lots <= 0.0)
      return;
   g_waited = 0;
   if(s.buy)
      g_trade.BuyLimit(lots, s.entry, _Symbol, s.stop, tp, ORDER_TIME_GTC, 0, "ob");
   else
      g_trade.SellLimit(lots, s.entry, _Symbol, s.stop, tp, ORDER_TIME_GTC, 0, "ob");
  }

//+------------------------------------------------------------------+
void DeletePending()
  {
   for(int i = OrdersTotal() - 1; i >= 0; i--)
     {
      ulong tk = OrderGetTicket(i);
      if(tk != 0 && OrderGetString(ORDER_SYMBOL) == _Symbol && OrderGetInteger(ORDER_MAGIC) == InpMagic)
         g_trade.OrderDelete(tk);
     }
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
bool HasPending()
  {
   for(int i = OrdersTotal() - 1; i >= 0; i--)
     {
      ulong tk = OrderGetTicket(i);
      if(tk == 0)
         continue;
      if(OrderGetString(ORDER_SYMBOL) == _Symbol && OrderGetInteger(ORDER_MAGIC) == InpMagic)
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
   string stem = StringFormat("TheEALab\\F03_%s_%s_%s", InpRunTag, _Symbol, TfName());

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
