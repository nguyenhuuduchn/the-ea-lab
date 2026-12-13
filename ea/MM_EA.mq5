//+------------------------------------------------------------------+
//| MM_EA.mq5 - The EA Lab, video F02                                |
//|                                                                  |
//| One entry, three ways of managing size:                          |
//|   entry: RSI(14) on H1 closes below 30 -> buy, above 70 -> sell, |
//|          only while flat. D = 2 x ATR(14) of the signal bar.     |
//|   fixed:      SL = TP = D, base size every time                  |
//|   martingale: SL = TP = D, risk doubles after a loss             |
//|   grid:       no SL, one more order every D against the last     |
//|               fill, all closed at average price + D              |
//| Base size = lot that loses InpBaseRisk dollars over D.           |
//| The run stops when the next order is not affordable (fixed,      |
//| martingale) or the tester stops the account out (grid).          |
//| Same rules as research/mm_backtest.py. Hedging account.    |
//|                                                                  |
//| Log: <Common>\Files\TheEALab\F02_<tag>_<symbol>.csv              |
//+------------------------------------------------------------------+
#property copyright "The EA Lab"
#property version   "1.00"
#property description "Fixed vs martingale vs grid for video F02 (backtest research, not a trading product)."

#include <Trade\Trade.mqh>

enum ENUM_MM_MODE
  {
   MM_FIXED      = 0,   // Fixed size
   MM_MARTINGALE = 1,   // Martingale (double after a loss)
   MM_GRID       = 2    // Grid (no stop loss)
  };

input ENUM_MM_MODE InpMode       = MM_FIXED;   // Money management
input double       InpBaseRisk   = 100.0;      // Base size: dollars lost over D
input int          InpCap        = 0;          // Martingale: max doublings (0 = no limit)
input int          InpRsiPeriod  = 14;         // RSI period (H1)
input double       InpRsiLow     = 30.0;       // Buy when RSI closes below
input double       InpRsiHigh    = 70.0;       // Sell when RSI closes above
input int          InpAtrPeriod  = 14;         // ATR period (H1)
input double       InpAtrMult    = 2.0;        // D, x ATR
input double       InpCommission = 7.0;        // Commission per lot, for the affordability check
input string       InpRunTag     = "fixed";    // Tag in the log file name (one per run)
input long         InpMagic      = 260201;     // Magic number

CTrade   g_trade;
int      g_rsi = INVALID_HANDLE, g_atr = INVALID_HANDLE;
datetime g_lastBar = 0;
int      g_losses = 0;        // losses in a row (martingale)
int      g_basket = 0;        // trade / basket number, written in the order comment
double   g_D = 0.0;           // distance of the open trade or basket
double   g_lot = 0.0;         // lot of the open basket
double   g_lastFill = 0.0;    // last grid fill
int      g_dir = 0;
bool     g_canAdd = false;
bool     g_blown = false;

//+------------------------------------------------------------------+
int OnInit()
  {
   if(InpMode == MM_GRID && AccountInfoInteger(ACCOUNT_MARGIN_MODE) != ACCOUNT_MARGIN_MODE_RETAIL_HEDGING)
     {
      Print("The grid needs a hedging account");
      return INIT_FAILED;
     }
   g_rsi = iRSI(_Symbol, PERIOD_H1, InpRsiPeriod, PRICE_CLOSE);
   g_atr = iATR(_Symbol, PERIOD_H1, InpAtrPeriod);
   if(g_rsi == INVALID_HANDLE || g_atr == INVALID_HANDLE)
      return INIT_FAILED;
   g_trade.SetExpertMagicNumber(InpMagic);
   g_trade.SetDeviationInPoints(50);
   g_trade.SetTypeFillingBySymbol(_Symbol);
   return INIT_SUCCEEDED;
  }

//+------------------------------------------------------------------+
void OnDeinit(const int reason)
  {
   IndicatorRelease(g_rsi);
   IndicatorRelease(g_atr);
  }

//+------------------------------------------------------------------+
void OnTick()
  {
   if(g_blown)
      return;
   int open = OpenPositions();
   if(open > 0 && InpMode == MM_GRID)
      ManageGrid();

   datetime t = iTime(_Symbol, PERIOD_H1, 0);
   if(t == 0 || t == g_lastBar)
      return;
   g_lastBar = t;
   if(open > 0)
      return;
   int s = Signal();
   if(s != 0)
      Open(s);
  }

//+------------------------------------------------------------------+
int OpenPositions()
  {
   int n = 0;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
      if(PositionGetTicket(i) != 0 && PositionGetString(POSITION_SYMBOL) == _Symbol &&
         PositionGetInteger(POSITION_MAGIC) == InpMagic)
         n++;
   return n;
  }

//+------------------------------------------------------------------+
//| RSI of the last closed bar against the bar before it.            |
//+------------------------------------------------------------------+
int Signal()
  {
   double r[2];
   if(CopyBuffer(g_rsi, 0, 1, 2, r) != 2)      // r[1] = last closed bar, r[0] = the one before
      return 0;
   if(r[1] < InpRsiLow && r[0] >= InpRsiLow)
      return 1;
   if(r[1] > InpRsiHigh && r[0] <= InpRsiHigh)
      return -1;
   return 0;
  }

//+------------------------------------------------------------------+
void Open(const int dir)
  {
   double a[1];
   MqlTick tick;
   if(CopyBuffer(g_atr, 0, 1, 1, a) != 1 || a[0] <= 0.0 || !SymbolInfoTick(_Symbol, tick))
      return;
   g_D = NormalizeDouble(InpAtrMult * a[0], _Digits);
   double price = dir > 0 ? tick.ask : tick.bid;
   ENUM_ORDER_TYPE type = dir > 0 ? ORDER_TYPE_BUY : ORDER_TYPE_SELL;

   double lossPerLot = 0.0, margin = 0.0;
   if(!OrderCalcProfit(type, _Symbol, 1.0, price, price - dir * g_D, lossPerLot))
      return;
   lossPerLot = MathAbs(lossPerLot);
   double risk = InpBaseRisk * (InpMode == MM_MARTINGALE ? MathPow(2.0, g_losses) : 1.0);
   double step = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP);
   g_lot = NormalizeDouble(MathMax(SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN),
                                   MathFloor(risk / lossPerLot / step + 1e-9) * step), 2);
   if(!OrderCalcMargin(type, _Symbol, g_lot, price, margin))
      return;
   double balance = AccountInfoDouble(ACCOUNT_BALANCE);
   if(g_lot * (lossPerLot + InpCommission) > balance || margin > balance ||
      g_lot > SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MAX))
     {
      PrintFormat("BLOWN: next order %.2f lots, balance %.2f, margin %.2f", g_lot, balance, margin);
      g_blown = true;
      TesterStop();
      return;
     }
   double sl = InpMode == MM_GRID ? 0.0 : NormalizeDouble(price - dir * g_D, _Digits);
   double tp = NormalizeDouble(price + dir * g_D, _Digits);
   g_basket++;
   string cmt = IntegerToString(g_basket);
   bool ok = dir > 0 ? g_trade.Buy(g_lot, _Symbol, 0.0, sl, tp, cmt) : g_trade.Sell(g_lot, _Symbol, 0.0, sl, tp, cmt);
   if(!ok)
      return;
   g_dir = dir;
   g_lastFill = g_trade.ResultPrice();
   g_canAdd = true;
  }

//+------------------------------------------------------------------+
//| Add an order every D against the last fill; move all targets.    |
//+------------------------------------------------------------------+
void ManageGrid()
  {
   MqlTick tick;
   if(!g_canAdd || !SymbolInfoTick(_Symbol, tick))
      return;
   double price = g_dir > 0 ? tick.ask : tick.bid;
   if(g_dir * (price - NormalizeDouble(g_lastFill - g_dir * g_D, _Digits)) > 0.0)
      return;
   double margin = 0.0;
   ENUM_ORDER_TYPE type = g_dir > 0 ? ORDER_TYPE_BUY : ORDER_TYPE_SELL;
   if(!OrderCalcMargin(type, _Symbol, g_lot, price, margin))
      return;
   if(margin > AccountInfoDouble(ACCOUNT_MARGIN_FREE))
     {
      PrintFormat("No margin for another grid order in basket %d", g_basket);
      g_canAdd = false;
      return;
     }
   string cmt = IntegerToString(g_basket);
   bool ok = g_dir > 0 ? g_trade.Buy(g_lot, _Symbol, 0.0, 0.0, 0.0, cmt) : g_trade.Sell(g_lot, _Symbol, 0.0, 0.0, 0.0, cmt);
   if(!ok)
      return;
   g_lastFill = g_trade.ResultPrice();

   double sum = 0.0, lots = 0.0;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
      if(PositionGetTicket(i) != 0 && PositionGetString(POSITION_SYMBOL) == _Symbol &&
         PositionGetInteger(POSITION_MAGIC) == InpMagic)
        {
         sum  += PositionGetDouble(POSITION_PRICE_OPEN) * PositionGetDouble(POSITION_VOLUME);
         lots += PositionGetDouble(POSITION_VOLUME);
        }
   if(lots <= 0.0)
      return;
   double tp = NormalizeDouble(sum / lots + g_dir * g_D, _Digits);
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong tk = PositionGetTicket(i);
      if(tk != 0 && PositionGetString(POSITION_SYMBOL) == _Symbol && PositionGetInteger(POSITION_MAGIC) == InpMagic)
         g_trade.PositionModify(tk, 0.0, tp);
     }
  }

//+------------------------------------------------------------------+
//| Count losses in a row for the martingale.                        |
//+------------------------------------------------------------------+
void OnTradeTransaction(const MqlTradeTransaction &trans, const MqlTradeRequest &request, const MqlTradeResult &result)
  {
   if(InpMode != MM_MARTINGALE || trans.type != TRADE_TRANSACTION_DEAL_ADD || !HistoryDealSelect(trans.deal))
      return;
   if(HistoryDealGetInteger(trans.deal, DEAL_ENTRY) != DEAL_ENTRY_OUT || HistoryDealGetString(trans.deal, DEAL_SYMBOL) != _Symbol)
      return;
   if(HistoryDealGetInteger(trans.deal, DEAL_REASON) == DEAL_REASON_TP)
      g_losses = 0;
   else
      g_losses = (InpCap > 0 && g_losses >= InpCap) ? 0 : g_losses + 1;
  }

//+------------------------------------------------------------------+
//| One row per closed position, plus a summary row.                 |
//+------------------------------------------------------------------+
double OnTester()
  {
   if(!HistorySelect(0, TimeCurrent()))
      return 0.0;
   FolderCreate("TheEALab", FILE_COMMON);
   string stem = StringFormat("TheEALab\\F02_%s_%s", InpRunTag, _Symbol);
   int fh = FileOpen(stem + ".csv", FILE_WRITE | FILE_CSV | FILE_ANSI | FILE_COMMON, ',');
   if(fh == INVALID_HANDLE)
      return 0.0;
   FileWrite(fh, "basket", "direction", "open_time", "close_time", "entry", "exit", "volume", "profit", "commission", "swap",
             "reason", "balance");
   double balance = TesterStatistics(STAT_INITIAL_DEPOSIT);
   int total = HistoryDealsTotal();
   for(int i = 0; i < total; i++)
     {
      ulong d = HistoryDealGetTicket(i);
      if(d == 0)
         continue;
      long type = HistoryDealGetInteger(d, DEAL_TYPE);
      if(type != DEAL_TYPE_BUY && type != DEAL_TYPE_SELL)
         continue;
      balance += HistoryDealGetDouble(d, DEAL_PROFIT) + HistoryDealGetDouble(d, DEAL_COMMISSION) + HistoryDealGetDouble(d, DEAL_SWAP);
      if(HistoryDealGetInteger(d, DEAL_ENTRY) != DEAL_ENTRY_OUT)
         continue;
      long pos = HistoryDealGetInteger(d, DEAL_POSITION_ID);
      ulong in = 0;
      for(int j = 0; j < i; j++)
        {
         ulong e = HistoryDealGetTicket(j);
         if(HistoryDealGetInteger(e, DEAL_POSITION_ID) == pos && HistoryDealGetInteger(e, DEAL_ENTRY) == DEAL_ENTRY_IN)
           {
            in = e;
            break;
           }
        }
      if(in == 0)
         continue;
      long why = HistoryDealGetInteger(d, DEAL_REASON);
      FileWrite(fh, HistoryDealGetString(in, DEAL_COMMENT), HistoryDealGetInteger(in, DEAL_TYPE) == DEAL_TYPE_BUY ? "buy" : "sell",
                TimeToString((datetime)HistoryDealGetInteger(in, DEAL_TIME), TIME_DATE | TIME_SECONDS),
                TimeToString((datetime)HistoryDealGetInteger(d, DEAL_TIME), TIME_DATE | TIME_SECONDS),
                DoubleToString(HistoryDealGetDouble(in, DEAL_PRICE), _Digits), DoubleToString(HistoryDealGetDouble(d, DEAL_PRICE), _Digits),
                DoubleToString(HistoryDealGetDouble(in, DEAL_VOLUME), 2), DoubleToString(HistoryDealGetDouble(d, DEAL_PROFIT), 2),
                DoubleToString(HistoryDealGetDouble(in, DEAL_COMMISSION) + HistoryDealGetDouble(d, DEAL_COMMISSION), 2),
                DoubleToString(HistoryDealGetDouble(d, DEAL_SWAP), 2),
                why == DEAL_REASON_SL ? "sl" : why == DEAL_REASON_TP ? "tp" : why == DEAL_REASON_SO ? "stopout" : "other",
                DoubleToString(balance, 2));
     }
   FileClose(fh);

   int sh = FileOpen(stem + "_summary.csv", FILE_WRITE | FILE_CSV | FILE_ANSI | FILE_COMMON, ',');
   if(sh != INVALID_HANDLE)
     {
      FileWrite(sh, "tag", "symbol", "leverage", "positions", "baskets", "profit_factor", "net_profit", "equity_dd_pct", "blown_flag", "last_tick");
      FileWrite(sh, InpRunTag, _Symbol, AccountInfoInteger(ACCOUNT_LEVERAGE), (long)TesterStatistics(STAT_TRADES), g_basket,
                DoubleToString(TesterStatistics(STAT_PROFIT_FACTOR), 3), DoubleToString(TesterStatistics(STAT_PROFIT), 2),
                DoubleToString(TesterStatistics(STAT_EQUITY_DDREL_PERCENT), 2), (string)g_blown,
                TimeToString(TimeCurrent(), TIME_DATE | TIME_MINUTES));
      FileClose(sh);
     }
   return TesterStatistics(STAT_PROFIT);
  }
//+------------------------------------------------------------------+
