# IHSG Spot (first version)

A small one-page web app for technical analysis of IHSG and liquid Indonesian stocks,
built for **spot trading only**. Pick a ticker and a timeframe. The app loads recent prices,
computes EMA, RSI, MACD, Bollinger Bands and volume, turns them into one score, and shows
**BUY / SELL / WAIT** with an entry, stop loss and target for a spot trade.

The app is **long only**: you buy shares with your own cash, hold them, then sell them.
There is no leverage, no margin, no short selling and no expiry. A SELL label means sell
the shares you hold or stay out; it is an exit signal, not a short trade. The signal history
and the factor test simulate BUY entries only.

> Signals come from past prices only. This app is **not financial advice**.

## Run it

Needs Python 3.10+ and internet access.

```bash
cd ihsg-scalper
pip install -r requirements.txt
python app.py
```

Then open <http://127.0.0.1:8765> in a browser.

- On Windows, if `python` is not found, use `py app.py`.
- Use `python app.py --port 9000` to change the port.
- No API key, no signup, no database. The app only calls Yahoo Finance.
- When `$PORT` is set, the app listens on that port and on `0.0.0.0`, as a web host expects.

## Deploy on Railway or Render

Railway runs this app now, from the `Procfile` (`web: python app.py`) and the `$PORT` that Railway sets. The free plan is a trial: $5 of usage or 30 days. The app sleeps when nobody visits.

Render needs a credit card to verify your identity, so use Render only if you are fine with that.

### Deploy on Render

The app is a small Python server, so a static host such as Netlify cannot run it. Render's free web service can:

1. Push this folder to a GitHub repository.
2. On Render, choose **New > Blueprint** and pick the repo. Render reads `render.yaml`.
3. Wait for the build, then open the `onrender.com` URL it gives you, on a computer or a phone.

Free plan limits: one small service (0.1 CPU, 512 MB), no card needed. It sleeps after 15 minutes without visitors and wakes in about a minute. The URL is public, so anyone with the link can use it. Render sets `$PORT`; `app.py` reads it.

## What is in the app

- **Tickers:** IHSG (`^JKSE`, default) is the only fixed button. Any IDX stock code works (`.JK` suffix), see below.
- **Timeframes:** 1 min, 5 min (default), 15 min, 1 hour, 1 day.
- **Indicators:** EMA 9 / 21 / 50, RSI 14, MACD 12/26/9, Bollinger Bands 20/2, volume against its 20-bar average, ATR 14, ADX 14, 20-bar support and resistance.
- **Score (−10 … +10):**
  - EMA 9 vs EMA 21: ±2
  - Price vs EMA 50: ±1
  - RSI 14: +2 (≤30) … −2 (≥70)
  - MACD histogram: level + direction, +2 … −2
  - Bollinger Bands: +2 below the lower band, −2 above the upper band
  - Volume: ±1 when volume is ≥1.5× its 20-bar average, in the direction of the bar
- **Spot only:** long trades only. BUY = buy or hold with your own cash. SELL = sell shares you hold or stay out. WAIT = wait. No leverage, margin, short selling or expiry.
- **Signal:** score ≥ +3 is BUY, ≤ −3 is SELL, otherwise WAIT. Reasons are shown in plain words.
- **Cost filter:** a BUY becomes WAIT when the 2×ATR target is smaller than twice the round-trip cost (fee + slippage on both sides + one spread). Such a trade loses money even when the target is hit. The signal card explains the block with the target percent and the cost percent.
- **Levels:** for a BUY, entry = last close (buy), stop = 1.2 × ATR below, target = 2.0 × ATR above (sell); rounded to IDX tick sizes. For a SELL, the levels are exit levels for shares you hold: sell near the entry, target = expected downside, stop = price that cancels the sell idea. WAIT shows a reference buy plan.
- **Too few bars:** a new listing, or a stock that Yahoo has little data for, can have fewer bars than the indicators need (50 bars for the score). The card then shows WAIT, the note tells how many bars the ticker has, and no levels are given: entry shows the last close, and stop, target, risk and reward stay empty until the indicators are ready. The chart still shows the bars that exist.
- **Chart:** candles with EMAs and Bollinger Bands, drawdown/volume panel, RSI panel, MACD panel, and the current stop/target lines. The view is adjustable: drag the chart sideways to move back in time, zoom with the mouse wheel or the **+ Zoom in / − Zoom out** buttons (20 bars to the full history, 120 by default), press **All time** to show every bar loaded, and press **Reset view** or double-click to return to the latest bars. The page loads up to 5,000 bars, which is all the history Yahoo keeps for each timeframe. The price scale follows the bars in view. The view resets when you change ticker or timeframe.
- **Fundamental analysis (stocks only):** a company snapshot from Yahoo Finance `quoteSummary` (crumb + cookie login, free): sector, industry, market cap, trailing and forward P/E, price to book, EPS, book value per share, ROE, ROA, net profit margin, revenue and earnings growth, dividend yield, payout ratio, debt to equity, current ratio, total revenue, net income, beta and the 52-week range. A simple checklist score adds or takes points for each item with fixed limits; the card shows the score in plain words and the top reason. It is slow context, not a spot signal: it does not change BUY / SELL / WAIT.
- **Fair value check (stocks only):** the card also compares the price to a rough fair value and labels it **Undervalued / Fairly valued / Overvalued**. The fair value is the median of up to three estimates that need only the numbers above: the Graham number (√(22.5 × EPS × book value per share)), earnings power (EPS × a fair P/E of 12 plus half the earnings growth rate, kept 8–25) and book value (book value per share × a fair P/B of ROE ÷ 10, kept 0.5–3.5). The card shows the middle estimate, the low–high range and the gap in percent. Price 15% or more below fair is undervalued, 15% or more above is overvalued, the rest is fairly valued. A wide range means the estimates disagree; missing EPS or book value removes that estimate. The card adds a warning when the estimates are far apart (the highest is 1.6× the lowest or more), when the price is outside the 52-week range, or when the fair value estimate itself is outside the 52-week range, so the number does not read like a firm price target. This is a coarse check, not a price target. IHSG has no company financials, so the card shows a note for the index. Data is cached for 10 minutes. Endpoint: `/api/fundamentals?ticker=BMRI`.
- **Signal history (spot, long only):** every change to BUY is one non-overlapping spot trade (buy, then sell at target, stop, or after N bars). SELL signals are exits for shares you hold and are not counted as trades. BUYs that fail the cost filter are left out. “BUYs kept by cost filter” shows how many of the BUY entries that would open a trade passed the filter, as a count and a share. “BUYs skipped by cost filter” counts only the lost trades: a BUY that fires while an earlier trade is still open makes no trade, so it is not counted. When fewer than 10 trades pass the filter, the card shows a small-sample note, because the win rate then says little. Shows gross move, cost and net move, gross and net win rate, average cost, best/worst net, and the last 12 BUY signals. An **equity curve** adds up the net of every closed trade in the order the trades closed, so the total is not read as one number: a smooth run and one lucky trade look different. A **cost stress table** shows the average net at fee levels from 0.00% to 0.30% per side, plus the break-even point: the average move before cost is the round-trip cost that makes the average net zero, and the fee per side that still fits follows from it. The table uses the same closed trades, so a cheaper fee does not add the BUYs the cost filter would then keep. When the average net is zero or less on the selected timeframe, and at least 10 trades passed the filter, the card says **no edge** in plain words instead of leaving the reader to find the minus sign. With fewer trades it stays quiet, because the small-sample note already covers that case. Costs per round trip = broker fee on both sides + slippage on both sides + one bid/ask spread (one IDX tick, or 1 index point; free data has no past bid/ask quotes). Change the fee and slippage in the boxes on the page; defaults are 0.20% and 0.05% per side. The API also accepts `fee` and `slip` (percent per side, 0 to 5): `/api/analyze?ticker=IHSG&tf=5m&fee=0.25&slip=0.05`.
- **Factor test:** for the loaded bars it runs the base score and six variants (EMA 50 trend filter, ADX ≥ 20 filter, support/resistance breakout ±2, EMA 50 + ADX ≥ 20, all three together, and a target ≥ 2× cost filter) through the same trade rules and costs. Only BUY entries are simulated (spot is long only). A table shows trades, net win rate, average move, average cost, average net, total net, and a verdict line says whether any rule beat costs. The best rule on the data is marked. The live score does **not** change; the test only reports.

## Factor study result (25 Dec 2026)

`study.py` runs the same spot simulation (long only: BUY entries only) over 6 tickers (IHSG, BMRI, BBCA, TLKM, ANTM, BBRI) × 4 timeframes (5m, 15m, 1h, 1d), fee 0.20% + slippage 0.05% per side, one-tick spread. Results below are from the spot-only version (25 Dec 2026). The exit sweep at the end uses stop 1.0–2.0 ATR and target 1.5–3.0 ATR by default; change them with `python study.py --targets 2,2.5 --stops 1.5`. Its `pass%` column is the share of BUY entries whose target is at least twice the round-trip cost, so a target of 2 ATR shows why 5-minute BUYs rarely pass the cost filter. The walk-forward check runs the base rule and the EMA 50 + ADX ≥ 20 rule on the early bars and on the late bars of each dataset, to show whether the edge survives. Change the number of parts with `--folds`. The threshold check tries BUY at +2, +3 and +4 with the current stop and target, pools every dataset, and splits the same way. Use `--thresh-only` to run just that check, or `--walk-only` for the walk-forward check alone.

- Base score: 1,817 trades, net win rate 22.2%, average move **−0.09%**, average cost **0.81%**, average net **−0.90%**. Only 2 of 24 datasets had a positive average net (ANTM 1d +1.37%, IHSG 1d +0.61%); on intraday (5m/15m/1h) none of 18 did.
- EMA 50 trend filter: average net −0.92%. ADX ≥ 20: −0.94%. ADX ≥ 25: −0.91%. S/R breakout ±2: −0.89%. EMA 50 + ADX ≥ 20: −0.95%. All three: −0.92%.
- Other rules tried: pure breakout (−0.87%), breakout + trend + ADX (−0.86%), momentum (−0.98%), mean reversion (−0.77%), pullback (−0.72%, 55 trades), MACD cross (−1.06%), target covers cost (−0.91%), target ≥ 2× cost (−0.82%, 526 trades).
- Stop/target sweep (1.0–2.0 ATR stop, 1.5–3.0 ATR target, horizon ×1–×2): best average net −0.82% (stop 2.0, target 3.0, horizon ×1).

Conclusion: no tested factor makes the signal beat costs. The average move before cost is about zero, so the problem is not only costs: the score has no measurable edge on this sample. The factor test card in the app shows the same check live for any ticker and timeframe, with your fee and slippage. An earlier both-sides (long + short) run gave 3,411 trades and net −0.85%; the spot-only check confirms the same conclusion.

### Walk-forward check (26 Dec 2026)

The last table in `study.py` asks a harder question: does a rule still work on bars it was not fitted on? It splits each dataset's bars into 2 equal parts, oldest first, and runs the base rule and the EMA 50 + ADX ≥ 20 rule on each part. A trade that would close after the split stays open in that part, so the early part cannot see the later bars. Use `python study.py --folds 3` for more parts, or `python study.py --walk-only` to run just this check.

- Average net stayed above zero in both parts in only 2 of 48 dataset-rule rows: IHSG 1d base (+0.48% early, +1.05% late, but the late part has 4 trades) and ANTM 1d with the EMA 50 + ADX filter (+1.03%, then +13.38% from 1 trade). Both are daily and both rest on very few trades.
- 45 of 48 rows kept the same sign in both parts, and almost all of them are negative in both. The loss is steady, not a run of bad luck in one period.
- 3 rows flipped sign (IHSG 1d with the filter, BMRI 1d with the filter, ANTM 1d base), so no daily result holds up across the whole record either.
- The intraday loss is a little worse in the later part than in the early part on most datasets.

The daily edge the factor study showed does not survive this split. Treat the intraday signal as a reading aid, not as a strategy that makes money after costs.

### Threshold check (26 Dec 2026)

Is +3 the right BUY cut? `python study.py --thresh-only` tries BUY at +2, +3 and +4 with the app's stop (1.2 ATR) and target (2.0 ATR), pools all 24 datasets, and splits the record in two the same way as the walk-forward check. The score is rounded, so +2 and +3 pick up many of the same trades.

| BUY at | Full record | Early part | Late part | Holds? |
|---|---|---|---|---|
| +2 | −0.90% (2,095 trades) | −0.79% (1,019) | −1.00% (1,076) | no |
| +3 | −0.90% (1,817) | −0.79% (885) | −1.01% (930) | no |
| +4 | −1.03% (1,276) | −0.90% (601) | −1.15% (672) | no |

No BUY threshold is above zero in both parts. A lower cut does not add edge: +2 fires on 278 more trades than +3 and the average net is the same, so the extra entries are as bad as the rest. A higher cut is worse. The late part is also worse than the early part at every cut, so the result does not improve with time either. The score level is not the problem: the entries have no edge before cost either.

With `--folds 3` the loss grows part by part. At +3: −0.81% (607 trades), −0.85% (614), −1.07% (589). At +2: −0.77%, −0.90%, −1.05%. No cut is above zero in any part.

## Any ticker, watchlist and live updates

IHSG is the only fixed button. Type any IDX stock code in the box next to it (for example `BMRI`, `ANTM`, `ICBP`, or `bbca.jk`) and press Enter or **Analyze**. The app adds `.JK` and loads the data from Yahoo Finance. Type `^JKSE` for IHSG, or any other Yahoo `^` index. If Yahoo has no data for the code, the app shows an error and keeps the last good result.

Press **+ Watchlist** to save the stock you are looking at (up to 20). Watchlist chips show the current signal for each stock on the selected timeframe. Click a chip to open it, click × to remove it. The list is stored in this browser (`localStorage`), not on the server.

The status line shows the IDX market status by a WIB clock: Monday to Friday, 09:00–12:00 and 13:30–15:50 WIB. Public holidays are not checked. With **Auto-refresh** on (default), the page loads new prices every 20 s while the market is open and about once a minute when it is closed. During market hours the last bar is still forming, so its close and the signal can change until the bar ends. Yahoo data can be delayed by about 15 minutes, so this is not a true real-time tick feed. A real-time feed needs a paid IDX/broker data source.

The API accepts the same input: `/api/analyze?ticker=BMRI&tf=5m`. Add `light=1` to get only the signal and last price (used for watchlist badges).

## Data source and free limits

Yahoo Finance chart endpoint (`query1.finance.yahoo.com/v8/finance/chart/...`), no key.
Checked on 25 Dec 2026:

| Timeframe | Free history | Notes |
|---|---|---|
| 1 min | ~7–8 days | intraday, WIB |
| 5 min | ~60 days | intraday, WIB |
| 15 min | ~60 days | intraday, WIB |
| 1 hour | ~1 year | intraday, WIB |
| 1 day | ~2 years | end-of-day |

Known limits:

- Yahoo intraday data is **not an official IDX feed** and can be delayed (about 15 minutes). It is fine for learning and slow short-term spot trading, not for tick-by-tick trading.
- IHSG (`^JKSE`) has **no volume on intraday bars** from Yahoo. The volume factor is neutral for IHSG on intraday timeframes.
- The last bar can still be forming while the market is open.
- Lunch-break and closed slots come back as empty bars and are dropped.

## Files

- `app.py` – local web server (Python standard library) + `/api/analyze` and `/api/fundamentals` JSON endpoints
- `analysis.py` – Yahoo fetch, indicators, score, spot plan levels, signal history, factor test, fundamental snapshot
- `study.py` – research helper for the factor study (not called by the app); run `python study.py`
- `static/index.html`, `static/style.css`, `static/app.js` – the one page UI and canvas chart
- `requirements.txt` – requests, pandas, numpy

## What would make it better (next steps)

- A paid or broker real-time IDX data feed (for example an IDX-licensed vendor or your broker's API) for true real-time 1-minute spot entries.
- Real bid/ask spread history (from your broker) to replace the one-tick spread estimate, plus a proper backtest page.
- A signal with a real edge: test on more history and more tickers, and add price action / market context (support and resistance levels, market breadth) instead of more indicators. The app is spot only (long only), so a falling score gives an exit label, not a short trade.
