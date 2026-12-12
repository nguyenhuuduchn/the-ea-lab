//+------------------------------------------------------------------+
//| FVG_EA.mq5 - The EA Lab, video F01                               |
//|                                                                  |
//| Fair value gap "as taught":                                      |
//|   - 3-candle gap: bullish if low(c3) > high(c1), bearish mirror  |
//|   - gap must be >= InpMinGapATR x ATR(InpATRPeriod)              |
//|   - limit order at the middle (or the near edge) of the gap      |
//|   - SL beyond candle 1, TP = InpRR x risk                        |
//|   - pending order cancelled after InpExpiryBars bars             |
//|   - one order or position per symbol at a time                   |
//| RandomEntry mode = baseline: random bar, random direction,       |
//| SL = InpRandomSLATR x ATR, same TP multiple, same risk.          |
//|                                                                  |
//| Every closed trade is written to                                 |
//| <Common>\Files\TheEALab\F01_<tag>_<symbol>_<tf>_s<seed>.csv      |
//| at the end of each tester pass (also during optimization).       |
//+------------------------------------------------------------------+
#property copyright "The EA Lab"
#property version   "1.00"
#property description "Fair value gap EA for video F01 (backtest research, not a trading product)."

#include <Trade\Trade.mqh>

enum ENUM_FVG_ENTRY
  {
   ENTRY_MID  = 0,   // Middle of the gap (50%)
   ENTRY_EDGE = 1    // Near edge of the gap
  };

input group "Setup"
input ENUM_TIMEFRAMES InpTF           = PERIOD_M15; // Signal timeframe
input ENUM_FVG_ENTRY  InpEntry        = ENTRY_MID;  // Entry level
input double          InpMinGapATR    = 0.3;        // Min gap size, x ATR (0 = any gap)
input int             InpATRPeriod    = 14;         // ATR period
input bool            InpDisplacement = false;      // Require displacement candle
input double          InpDispMult     = 1.5;        // Displacement: body >= mult x avg body
input int             InpDispLookback = 20;         // Displacement: bars for avg body
input int             InpExpiryBars   = 20;         // Cancel pending after N bars

input group "Risk"
input double          InpRiskPct      = 1.0;        // Risk per trade, % of balance
input double          InpRR           = 2.0;        // Take profit, x risk
input int             InpSLBufferPts  = 0;          // Extra SL buffer, points

input group "Random baseline"
input bool            InpRandomEntry  = false;      // Random entries instead of FVG
input double          InpRandomProb   = 0.01;       // Chance of a trade per bar
input double          InpRandomSLATR  = 1.0;        // SL distance, x ATR
input int             InpSeed         = 1;          // Random seed (optimize 1..100)

input group "Output"
input string          InpRunTag       = "base";     // Tag in log file names (R1, R7, ...)
input bool            InpWriteLog     = true;       // Write trade log CSV at end of test
input bool            InpDraw         = true;       // Draw gaps (live / visual tester only)
input long            InpMagic        = 260101;     // Magic number

CTrade   g_trade;
int      g_atr      = INVALID_HANDLE;
datetime g_lastBar  = 0;

// order ticket -> SL distance in ATR (set when the order is sent)
ulong    g_ordTicket[];
double   g_ordSlAtr[];
// position id -> spread at fill and SL distance in ATR (set when the entry deal arrives)
ulong    g_posId[];
double   g_posSpread[];
double   g_posSlAtr[];

//+------------------------------------------------------------------+
int OnInit()
  {
   if(InpRiskPct <= 0 || InpRR <= 0 || InpExpiryBars < 1 || InpATRPeriod < 1)
     {
      Print("Invalid inputs");
      return INIT_PARAMETERS_INCORRECT;
     }
   g_atr = iATR(_Symbol, InpTF, InpATRPeriod);
   if(g_atr == INVALID_HANDLE)
     {
      Print("iATR failed: ", GetLastError());
      return INIT_FAILED;
     }
   g_trade.SetExpertMagicNumber(InpMagic);
   g_trade.SetDeviationInPoints(10);
   g_trade.SetTypeFillingBySymbol(_Symbol);
   MathSrand(InpSeed);
   return INIT_SUCCEEDED;
  }

//+------------------------------------------------------------------+
void OnDeinit(const int reason)
  {
   if(g_atr != INVALID_HANDLE)
      IndicatorRelease(g_atr);
  }

//+------------------------------------------------------------------+
void OnTick()
  {
   datetime t = iTime(_Symbol, InpTF, 0);
   if(t == 0 || t == g_lastBar)
      return;
   g_lastBar = t;

   ExpirePending();
   if(HasPosition() || HasPending())
      return;

   if(InpRandomEntry)
      TryRandom();
   else
      TryFvg();
  }

//+------------------------------------------------------------------+
double Atr(const int shift)
  {
   double buf[1];
   if(CopyBuffer(g_atr, 0, shift, 1, buf) != 1)
      return 0.0;
   return buf[0];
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
//| Cancel our pending orders that have waited InpExpiryBars bars.   |
//+------------------------------------------------------------------+
void ExpirePending()
  {
   for(int i = OrdersTotal() - 1; i >= 0; i--)
     {
      ulong tk = OrderGetTicket(i);
      if(tk == 0)
         continue;
      if(OrderGetString(ORDER_SYMBOL) != _Symbol || OrderGetInteger(ORDER_MAGIC) != InpMagic)
         continue;
      datetime setup = (datetime)OrderGetInteger(ORDER_TIME_SETUP);
      int barsWaited = iBarShift(_Symbol, InpTF, setup, false);
      if(barsWaited >= InpExpiryBars)
         g_trade.OrderDelete(tk);
     }
  }

//+------------------------------------------------------------------+
//| Displacement: body of the middle candle vs average body before.  |
//+------------------------------------------------------------------+
bool Displaced()
  {
   double body2 = MathAbs(iClose(_Symbol, InpTF, 2) - iOpen(_Symbol, InpTF, 2));
   double sum = 0.0;
   for(int i = 3; i < 3 + InpDispLookback; i++)
      sum += MathAbs(iClose(_Symbol, InpTF, i) - iOpen(_Symbol, InpTF, i));
   double avg = sum / InpDispLookback;
   return (avg > 0.0 && body2 >= InpDispMult * avg);
  }

//+------------------------------------------------------------------+
//| Bars 3, 2, 1 = candles 1, 2, 3 (bar 1 is the newest closed bar). |
//+------------------------------------------------------------------+
void TryFvg()
  {
   double h1 = iHigh(_Symbol, InpTF, 3), l1 = iLow(_Symbol, InpTF, 3);
   double h3 = iHigh(_Symbol, InpTF, 1), l3 = iLow(_Symbol, InpTF, 1);
   double atr = Atr(1);
   if(atr <= 0.0 || h1 == 0.0 || h3 == 0.0)
      return;
   if(InpDisplacement && !Displaced())
      return;

   double buffer = InpSLBufferPts * _Point;
   datetime t1 = iTime(_Symbol, InpTF, 3);

   // Bullish gap: [h1 .. l3]
   if(l3 > h1 && (l3 - h1) >= InpMinGapATR * atr)
     {
      double entry = (InpEntry == ENTRY_MID) ? (l3 + h1) / 2.0 : l3;
      PlaceLimit(true, entry, l1 - buffer, atr, l3, h1, t1);
      return;
     }
   // Bearish gap: [h3 .. l1]
   if(h3 < l1 && (l1 - h3) >= InpMinGapATR * atr)
     {
      double entry = (InpEntry == ENTRY_MID) ? (l1 + h3) / 2.0 : h3;
      PlaceLimit(false, entry, h1 + buffer, atr, l1, h3, t1);
     }
  }

//+------------------------------------------------------------------+
void PlaceLimit(const bool isBuy, double entry, double sl, const double atr,
                const double top, const double bottom, const datetime t1)
  {
   entry = NormalizeDouble(entry, _Digits);
   sl    = NormalizeDouble(sl, _Digits);
   double risk = MathAbs(entry - sl);
   if(risk <= 0.0)
      return;
   double tp = NormalizeDouble(isBuy ? entry + InpRR * risk : entry - InpRR * risk, _Digits);

   MqlTick tick;
   if(!SymbolInfoTick(_Symbol, tick))
      return;
   double stops = SymbolInfoInteger(_Symbol, SYMBOL_TRADE_STOPS_LEVEL) * _Point;
   // Price must still be outside the entry level, otherwise it is already in the gap: skip.
   if(isBuy && entry >= tick.ask - stops)
      return;
   if(!isBuy && entry <= tick.bid + stops)
      return;

   double lots = LotsForRisk(isBuy, entry, sl);
   if(lots <= 0.0)
      return;

   double k = risk / atr;
   string cmt = StringFormat("fvg k=%.3f", k);
   bool ok = isBuy ? g_trade.BuyLimit(lots, entry, _Symbol, sl, tp, ORDER_TIME_GTC, 0, cmt)
                   : g_trade.SellLimit(lots, entry, _Symbol, sl, tp, ORDER_TIME_GTC, 0, cmt);
   if(!ok)
      return;
   RememberOrder(g_trade.ResultOrder(), k);
   DrawGap(isBuy, t1, top, bottom, entry);
  }

//+------------------------------------------------------------------+
void TryRandom()
  {
   if(MathRand() / 32767.0 >= InpRandomProb)
      return;
   bool isBuy = ((MathRand() & 1) == 0);
   double atr = Atr(1);
   if(atr <= 0.0)
      return;
   double dist = InpRandomSLATR * atr;

   MqlTick tick;
   if(!SymbolInfoTick(_Symbol, tick))
      return;
   double entry = isBuy ? tick.ask : tick.bid;
   double sl = NormalizeDouble(isBuy ? entry - dist : entry + dist, _Digits);
   double tp = NormalizeDouble(isBuy ? entry + InpRR * dist : entry - InpRR * dist, _Digits);
   double lots = LotsForRisk(isBuy, entry, sl);
   if(lots <= 0.0)
      return;

   string cmt = StringFormat("rnd k=%.3f", InpRandomSLATR);
   bool ok = isBuy ? g_trade.Buy(lots, _Symbol, 0.0, sl, tp, cmt)
                   : g_trade.Sell(lots, _Symbol, 0.0, sl, tp, cmt);
   if(ok)
      RememberOrder(g_trade.ResultOrder(), InpRandomSLATR);
  }

//+------------------------------------------------------------------+
//| Lots so that a stop-out loses InpRiskPct of balance.             |
//| Rounded down; returns 0 (no trade) if below the minimum volume.  |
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
void RememberOrder(const ulong ticket, const double k)
  {
   if(ticket == 0)
      return;
   int n = ArraySize(g_ordTicket);
   ArrayResize(g_ordTicket, n + 1);
   ArrayResize(g_ordSlAtr, n + 1);
   g_ordTicket[n] = ticket;
   g_ordSlAtr[n]  = k;
  }

//+------------------------------------------------------------------+
double SlAtrForOrder(const ulong ticket)
  {
   for(int i = ArraySize(g_ordTicket) - 1; i >= 0; i--)
      if(g_ordTicket[i] == ticket)
         return g_ordSlAtr[i];
   return 0.0;
  }

//+------------------------------------------------------------------+
//| Record the spread at the moment each of our positions is filled. |
//+------------------------------------------------------------------+
void OnTradeTransaction(const MqlTradeTransaction &trans,
                        const MqlTradeRequest &request,
                        const MqlTradeResult &result)
  {
   if(trans.type != TRADE_TRANSACTION_DEAL_ADD)
      return;
   if(!HistoryDealSelect(trans.deal))
      return;
   if(HistoryDealGetInteger(trans.deal, DEAL_MAGIC) != InpMagic)
      return;
   if(HistoryDealGetInteger(trans.deal, DEAL_ENTRY) != DEAL_ENTRY_IN)
      return;

   MqlTick tick;
   double spread = SymbolInfoTick(_Symbol, tick) ? tick.ask - tick.bid : 0.0;
   ulong posId = (ulong)HistoryDealGetInteger(trans.deal, DEAL_POSITION_ID);
   ulong order = (ulong)HistoryDealGetInteger(trans.deal, DEAL_ORDER);

   int n = ArraySize(g_posId);
   ArrayResize(g_posId, n + 1);
   ArrayResize(g_posSpread, n + 1);
   ArrayResize(g_posSlAtr, n + 1);
   g_posId[n]     = posId;
   g_posSpread[n] = spread;
   g_posSlAtr[n]  = SlAtrForOrder(order);
  }

//+------------------------------------------------------------------+
int PosIndex(const ulong posId)
  {
   for(int i = ArraySize(g_posId) - 1; i >= 0; i--)
      if(g_posId[i] == posId)
         return i;
   return -1;
  }

//+------------------------------------------------------------------+
void DrawGap(const bool isBuy, const datetime t1, const double top, const double bottom, const double entry)
  {
   if(!InpDraw)
      return;
   if(MQLInfoInteger(MQL_TESTER) && !MQLInfoInteger(MQL_VISUAL_MODE))
      return;
   datetime t2 = iTime(_Symbol, InpTF, 1) + (datetime)(InpExpiryBars * PeriodSeconds(InpTF));
   string base = StringFormat("FVG_%I64d", (long)t1);
   color c = isBuy ? clrSeaGreen : clrIndianRed;

   if(ObjectCreate(0, base, OBJ_RECTANGLE, 0, t1, top, t2, bottom))
     {
      ObjectSetInteger(0, base, OBJPROP_COLOR, c);
      ObjectSetInteger(0, base, OBJPROP_FILL, true);
      ObjectSetInteger(0, base, OBJPROP_BACK, true);
     }
   string line = base + "_entry";
   if(ObjectCreate(0, line, OBJ_TREND, 0, t1, entry, t2, entry))
     {
      ObjectSetInteger(0, line, OBJPROP_COLOR, clrWhite);
      ObjectSetInteger(0, line, OBJPROP_STYLE, STYLE_DOT);
      ObjectSetInteger(0, line, OBJPROP_RAY_RIGHT, false);
     }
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
   string stem = StringFormat("TheEALab\\F01_%s_%s_%s_s%d", InpRunTag, _Symbol, TfName(), InpSeed);

   int fh = FileOpen(stem + ".csv", FILE_WRITE | FILE_CSV | FILE_ANSI | FILE_COMMON, ',');
   if(fh == INVALID_HANDLE)
     {
      Print("Cannot write trade log: ", GetLastError());
      return;
     }
   FileWrite(fh, "tag", "seed", "symbol", "tf", "position_id", "direction", "open_time", "close_time",
             "entry", "exit", "sl", "tp", "volume", "profit", "commission", "swap",
             "spread_entry", "sl_atr", "contract_size", "close_reason");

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

      int p = PosIndex(posId);
      double spread = (p >= 0) ? g_posSpread[p] : 0.0;
      double slAtr  = (p >= 0) ? g_posSlAtr[p] : 0.0;

      FileWrite(fh, InpRunTag, InpSeed, _Symbol, TfName(), (long)posId, dir,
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
                DoubleToString(spread, _Digits), DoubleToString(slAtr, 3),
                DoubleToString(contract, 0), why);
     }
   FileClose(fh);

   // One summary row with the tester's own statistics (equity drawdown is only known here).
   int sh = FileOpen(stem + "_summary.csv", FILE_WRITE | FILE_CSV | FILE_ANSI | FILE_COMMON, ',');
   if(sh == INVALID_HANDLE)
      return;
   FileWrite(sh, "tag", "seed", "symbol", "tf", "trades", "profit_factor", "net_profit",
             "equity_dd_pct", "balance_dd_pct", "initial_deposit");
   FileWrite(sh, InpRunTag, InpSeed, _Symbol, TfName(),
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
