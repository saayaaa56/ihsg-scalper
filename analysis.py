"""Technical analysis engine for IHSG and liquid Indonesian stocks.

Data source: Yahoo Finance public chart endpoint (no API key, no signup).
Everything here is plain Python + pandas/numpy; no other services are used.
"""
from __future__ import annotations

import math
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import NamedTuple

import numpy as np
import pandas as pd
import requests

YAHOO_HOSTS = ("query1.finance.yahoo.com", "query2.finance.yahoo.com")
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    )
}

# Score settings
BUY_AT = 3
SELL_AT = -3
# The score needs a value for EMA 50, so the first bar with a score is bar 50.
SCORE_MIN_BARS = 50
STOP_ATR = 1.2      # stop loss = 1.2 x ATR away from entry
TARGET_ATR = 2.0    # target = 2.0 x ATR away from entry
CHART_BARS = 5000   # bars sent to the browser: all the history Yahoo keeps for each timeframe
MAX_HISTORY_ROWS = 12
# Below this many closed trades the win rate and the averages say little.
MIN_TRADES_FOR_WIN_RATE = 10
# Most points sent to the browser for the equity curve; long records are sampled down.
MAX_EQUITY_POINTS = 240
# A daily bar with less turnover than this is easy to enter and hard to leave.
MIN_DAILY_VOLUME = 1_000_000

# Trading cost settings for the signal history (all in percent, per side unless noted)
DEFAULT_FEE_PCT = 0.20   # broker fee, one side (buy or sell); a round trip pays it twice
DEFAULT_SLIP_PCT = 0.05  # slippage, one side: the gap between the price you expect and the fill you get
MAX_COST_PCT = 5.0       # upper limit for the fee and slippage inputs
SPREAD_INDEX = 1.0       # index spread in points (IHSG quotes move in steps of 1 point)

# Preset tickers. Only IHSG is fixed; every other stock comes from the search box or the watchlist.
TICKERS = [
    {"id": "IHSG", "symbol": "^JKSE", "name": "IHSG", "desc": "Jakarta Composite Index", "kind": "index"},
]

WIB = timezone(timedelta(hours=7))  # Jakarta time, UTC+7 all year (no daylight saving)

# Regular IDX trading hours in WIB, Monday to Friday (holidays are not in this table)
MORNING_OPEN = 9 * 60          # 09:00
MORNING_CLOSE = 12 * 60        # 12:00
AFTERNOON_OPEN = 13 * 60 + 30  # 13:30
AFTERNOON_CLOSE = 15 * 60 + 50 # 15:50

TIMEFRAMES = [
    {
        "id": "1m", "label": "1 min", "long": "1-minute", "interval": "1m", "range": "7d",
        "horizon": 15, "retention": "Yahoo keeps about 7 days of 1-minute bars.",
    },
    {
        "id": "5m", "label": "5 min", "long": "5-minute", "interval": "5m", "range": "60d",
        "horizon": 12, "retention": "Yahoo keeps about 60 days of 5-minute bars.",
    },
    {
        "id": "15m", "label": "15 min", "long": "15-minute", "interval": "15m", "range": "60d",
        "horizon": 10, "retention": "Yahoo keeps about 60 days of 15-minute bars.",
    },
    {
        "id": "1h", "label": "1 hour", "long": "1-hour", "interval": "60m", "range": "1y",
        "horizon": 10, "retention": "Yahoo keeps about 1 year of 1-hour bars.",
    },
    {
        "id": "1d", "label": "1 day", "long": "1-day", "interval": "1d", "range": "2y",
        "horizon": 10, "retention": "Yahoo keeps about 2 years of daily bars.",
    },
]

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


class DataError(Exception):
    """Base error for data problems."""


class InputError(DataError):
    """The user asked for an unknown ticker or timeframe."""


class FetchError(DataError):
    """Price data could not be loaded from Yahoo Finance."""


# ---------------------------------------------------------------------------
# Lookup helpers
# ---------------------------------------------------------------------------

STOCK_CODE = re.compile(r"^[A-Z0-9]{1,6}$")
INDEX_CODE = re.compile(r"^\^[A-Z0-9]{1,10}$")


def find_ticker(value: str) -> dict:
    """Match a preset ticker, or accept any IDX stock code / Yahoo index symbol."""
    key = (value or "").strip().upper()
    for t in TICKERS:
        if key in (t["id"], t["symbol"].upper(), t["name"].upper()):
            return t
    if key.endswith(".JK"):
        key = key[:-3]
    if STOCK_CODE.match(key):
        return {
            "id": key, "symbol": key + ".JK", "name": key,
            "desc": "IDX stock (loaded from Yahoo Finance)", "kind": "stock", "custom": True,
        }
    if INDEX_CODE.match(key):
        return {
            "id": key, "symbol": key, "name": key[1:],
            "desc": "Market index (loaded from Yahoo Finance)", "kind": "index", "custom": True,
        }
    raise InputError(
        f"'{value}' is not a valid code. Type an IDX stock code with letters and digits only, "
        f"for example BMRI, ANTM or TLKM. For an index, start with ^ (for example ^JKSE)."
    )


def find_timeframe(value: str) -> dict:
    key = (value or "").strip().lower()
    for tf in TIMEFRAMES:
        if key == tf["id"].lower():
            return tf
    raise InputError(f"Unknown timeframe '{value}'. Choose one of: {', '.join(tf['id'] for tf in TIMEFRAMES)}.")


def available_options() -> dict:
    return {"tickers": TICKERS, "timeframes": [{k: tf[k] for k in ("id", "label", "long", "retention")} for tf in TIMEFRAMES]}


# ---------------------------------------------------------------------------
# Data loading
# ---------------------------------------------------------------------------

def _fetch_yahoo(symbol: str, interval: str, rng: str) -> dict:
    params = {"range": rng, "interval": interval, "includePrePost": "false"}
    last_err = None
    for host in YAHOO_HOSTS:
        url = f"https://{host}/v8/finance/chart/{symbol}"
        try:
            resp = requests.get(url, params=params, headers=HEADERS, timeout=15)
            if resp.status_code != 200:
                last_err = f"Yahoo returned HTTP {resp.status_code}"
                continue
            payload = resp.json()
            chart = payload.get("chart") or {}
            err = chart.get("error")
            if err:
                last_err = err.get("description") or str(err)
                continue
            result = chart.get("result") or []
            if not result or not result[0].get("timestamp"):
                last_err = "Yahoo returned no price bars"
                continue
            return result[0]
        except requests.RequestException as exc:
            last_err = str(exc)
        except ValueError as exc:  # bad JSON
            last_err = f"Yahoo returned bad JSON ({exc})"
    raise FetchError(f"Could not load data from Yahoo Finance for {symbol} ({interval}). {last_err or ''}".strip())


def _clean_bars(result: dict) -> tuple[pd.DataFrame, dict]:
    meta = result.get("meta") or {}
    stamps = result.get("timestamp") or []
    quote = (result.get("indicators", {}).get("quote") or [{}])[0]
    opens = quote.get("open") or []
    highs = quote.get("high") or []
    lows = quote.get("low") or []
    closes = quote.get("close") or []
    volumes = quote.get("volume") or []

    rows = []
    for i, ts in enumerate(stamps):
        try:
            o, h, l, c = opens[i], highs[i], lows[i], closes[i]
        except IndexError:
            continue
        if o is None or h is None or l is None or c is None:
            continue  # lunch break / closed slots on intraday data
        v = volumes[i] if i < len(volumes) and volumes[i] is not None else 0
        rows.append((ts, float(o), float(h), float(l), float(c), float(v)))

    if not rows:
        raise FetchError("Yahoo returned only empty bars for this ticker and timeframe.")

    df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"])
    df["time"] = pd.to_datetime(df["ts"], unit="s", utc=True).dt.tz_convert("Asia/Jakarta")
    df = df.drop(columns=["ts"]).sort_values("time").drop_duplicates("time").reset_index(drop=True)
    info = {"currency": meta.get("currency") or "IDR", "exchange": meta.get("exchangeName") or "JKT"}
    return df, info


# ---------------------------------------------------------------------------
# Indicators
# ---------------------------------------------------------------------------

def add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    close, high, low, open_, vol = df["close"], df["high"], df["low"], df["open"], df["volume"]

    df["ema9"] = close.ewm(span=9, adjust=False, min_periods=9).mean()
    df["ema21"] = close.ewm(span=21, adjust=False, min_periods=21).mean()
    df["ema50"] = close.ewm(span=50, adjust=False, min_periods=50).mean()

    # RSI 14 (Wilder smoothing)
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = gain.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    avg_loss = loss.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    rsi = 100.0 - 100.0 / (1.0 + rs)
    rsi = rsi.mask((avg_loss == 0) & (avg_gain > 0), 100.0)
    df["rsi"] = rsi.where(avg_gain.notna() & avg_loss.notna())

    # MACD 12 / 26 / 9
    macd = close.ewm(span=12, adjust=False, min_periods=12).mean() - close.ewm(span=26, adjust=False, min_periods=26).mean()
    df["macd"] = macd
    df["macd_signal"] = macd.ewm(span=9, adjust=False, min_periods=9).mean()
    df["macd_hist"] = df["macd"] - df["macd_signal"]

    # Bollinger Bands 20, 2
    mid = close.rolling(20, min_periods=20).mean()
    sd = close.rolling(20, min_periods=20).std(ddof=0)
    df["bb_mid"] = mid
    df["bb_upper"] = mid + 2.0 * sd
    df["bb_lower"] = mid - 2.0 * sd

    # ATR 14 (Wilder smoothing)
    prev_close = close.shift(1)
    tr = pd.concat([high - low, (high - prev_close).abs(), (low - prev_close).abs()], axis=1).max(axis=1)
    df["atr"] = tr.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()

    # ADX 14 (Wilder): trend strength, no direction
    up_move = high.diff()
    down_move = -low.diff()
    plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
    minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)
    plus_di = 100.0 * pd.Series(plus_dm, index=df.index).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean() / df["atr"]
    minus_di = 100.0 * pd.Series(minus_dm, index=df.index).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean() / df["atr"]
    di_sum = (plus_di + minus_di).replace(0.0, np.nan)
    dx = 100.0 * (plus_di - minus_di).abs() / di_sum
    df["plus_di"] = plus_di
    df["minus_di"] = minus_di
    df["adx"] = dx.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()

    # Support / resistance: highest high and lowest low of the 20 bars BEFORE this bar
    df["sr_high"] = high.rolling(20, min_periods=20).max().shift(1)
    df["sr_low"] = low.rolling(20, min_periods=20).min().shift(1)

    # Volume
    has_volume = bool((vol > 0).any())
    df["has_volume"] = has_volume
    df["vol_ma"] = vol.rolling(20, min_periods=20).mean() if has_volume else np.nan
    return df


def add_score(df: pd.DataFrame) -> pd.DataFrame:
    """Add score (-10..+10) and label (BUY / SELL / WAIT) for every bar."""
    df = df.copy()
    close, open_ = df["close"], df["open"]

    # 1. EMA trend: fast EMA 9 vs slow EMA 21 -> +/-2
    trend_fast = np.where(df["ema9"] > df["ema21"], 2.0, -2.0)
    # 2. Bigger trend: price vs EMA 50 -> +/-1
    trend_slow = np.where(close >= df["ema50"], 1.0, -1.0)
    # 3. RSI 14 -> +2 .. -2
    rsi = df["rsi"]
    rsi_pts = np.select(
        [rsi <= 30, rsi <= 45, rsi < 55, rsi < 70],
        [2.0, 1.0, 0.0, -1.0],
        default=-2.0,
    )
    # 4. MACD histogram: sign (+/-1) plus direction (+/-1) -> +2 .. -2
    hist = df["macd_hist"]
    hist_prev = hist.shift(1)
    macd_pts = np.sign(hist) + np.sign(hist - hist_prev)
    # 5. Bollinger extremes -> +2 / -2 / 0
    bb_pts = np.where(close < df["bb_lower"], 2.0, np.where(close > df["bb_upper"], -2.0, 0.0))
    # 6. Volume: strong volume confirms the bar colour -> +/-1
    vol_ratio = df["volume"] / df["vol_ma"]
    vol_raw = np.where(
        vol_ratio >= 1.5,
        np.where(close > open_, 1.0, np.where(close < open_, -1.0, 0.0)),
        0.0,
    )
    vol_pts = np.where(df["has_volume"], vol_raw, 0.0)

    valid = (
        df[["ema50", "rsi", "macd_hist", "bb_lower", "atr"]].notna().all(axis=1)
        & hist_prev.notna()
    )
    score = trend_fast + trend_slow + rsi_pts + macd_pts + bb_pts + vol_pts
    df["score"] = np.where(valid, score, np.nan).astype(float)
    label = pd.Series(np.where(score >= BUY_AT, "BUY", np.where(score <= SELL_AT, "SELL", "WAIT")), index=df.index)
    df["label"] = label.where(valid, None)
    return df


# ---------------------------------------------------------------------------
# Price helpers
# ---------------------------------------------------------------------------

def clamp_cost(value, default: float) -> float:
    """Keep a cost input inside 0 .. MAX_COST_PCT. Bad input falls back to the default."""
    if value is None or value == "":
        return default
    try:
        v = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(v):
        return default
    return max(0.0, min(MAX_COST_PCT, v))


def cost_pct_at(price: float, kind: str, fee_pct: float, slip_pct: float) -> float:
    """Round-trip cost in percent: fee and slippage on both sides, plus one full spread."""
    return cost_pct_side(price, kind, 2.0 * (fee_pct + slip_pct))


def cost_pct_side(price: float, kind: str, side_pct: float) -> float:
    """Round-trip cost in percent when side_pct already holds fee + slippage for both sides."""
    if not price:
        return 0.0
    return side_pct + spread_cost(price, kind) / price * 100.0


def target_pct_at(price: float, atr: float) -> float:
    """Target as a percent of price: 2 x ATR above the entry."""
    return TARGET_ATR * atr / price * 100.0 if price > 0 else 0.0


def target_ok(price: float, atr: float, kind: str, fee_pct: float, slip_pct: float) -> bool:
    """True when the 2 x ATR target is at least twice the round-trip cost."""
    return target_ok_side(price, atr, kind, 2.0 * (fee_pct + slip_pct))


def target_ok_side(price: float, atr: float, kind: str, side_pct: float) -> bool:
    """True when the 2 x ATR target is at least twice the round-trip cost.

    This holds the one cost filter rule. The signal card asks target_ok and the
    signal history asks this function, so they cannot disagree about a BUY.
    side_pct is fee + slippage for both sides, summed once by the caller.
    """
    return target_pct_at(price, atr) >= 2.0 * cost_pct_side(price, kind, side_pct)


def cost_ok_mask(df: pd.DataFrame, kind: str, fee_pct: float, slip_pct: float):
    """True on bars where target_ok holds.

    The fee and slippage part of the cost is the same on every bar, so it is summed
    once here and not once per bar.
    """
    side_pct = 2.0 * (fee_pct + slip_pct)
    closes = df["close"].to_numpy(float)
    atrs = df["atr"].to_numpy(float)
    return np.array([
        target_ok_side(float(c), float(a), kind, side_pct) for c, a in zip(closes, atrs)
    ])


def spread_cost(price: float, kind: str) -> float:
    """Bid/ask spread cost in price points for one round trip.

    One full spread is paid per trade: half when you buy, half when you sell.
    No free data source gives a past bid/ask, so we use one IDX tick (or 1 index
    point) as the tightest normal spread. Real spreads can be wider.
    """
    if price <= 0:
        return 0.0
    return float(SPREAD_INDEX) if kind == "index" else float(tick_size(price))


def tick_size(price: float) -> int:
    """IDX tick size (price step)."""
    if price < 200:
        return 1
    if price < 500:
        return 2
    if price < 2000:
        return 5
    if price < 5000:
        return 10
    return 25


def round_level(price: float, kind: str, mode: str = "nearest") -> float:
    """Round a price to a valid IDX tick. mode: nearest / down / up."""
    if kind == "index":
        return round(float(price), 2)
    t = tick_size(price)
    if mode == "down":
        return int(math.floor(price / t) * t)
    if mode == "up":
        return int(math.ceil(price / t) * t)
    return int(math.floor(price / t + 0.5) * t)


def market_status(now: datetime | None = None) -> dict:
    """IDX market status by the clock in WIB. Public holidays are not checked."""
    dt = now.astimezone(WIB) if now is not None else datetime.now(WIB)
    wd = dt.weekday()  # 0 = Monday ... 6 = Sunday
    mins = dt.hour * 60 + dt.minute
    if wd >= 5:
        state, text = "closed", "IDX market is closed (weekend). Prices are from the last trading day."
    elif mins < MORNING_OPEN:
        state, text = "closed", "IDX market is closed. It opens at 09:00 WIB."
    elif mins < MORNING_CLOSE:
        state, text = "open", "IDX market is open now (morning session, until 12:00 WIB)."
    elif mins < AFTERNOON_OPEN:
        state, text = "break", "IDX market is in the lunch break. Session 2 opens at 13:30 WIB."
    elif mins < AFTERNOON_CLOSE:
        state, text = "open", "IDX market is open now (afternoon session, until 15:50 WIB)."
    else:
        state, text = "closed", "IDX market is closed for today. Prices are from the last trading session."
    now_txt = f"{WEEKDAYS[dt.weekday()]}, {dt.day} {MONTHS[dt.month - 1]} {dt.year} {dt:%H:%M} WIB"
    return {"state": state, "open": state == "open", "text": text, "now": now_txt, "holidays_checked": False}


def fmt_time_short(dt: pd.Timestamp, intraday: bool) -> str:
    if intraday:
        return f"{dt.day} {MONTHS[dt.month - 1]} {dt:%H:%M}"
    return f"{dt.day} {MONTHS[dt.month - 1]} {dt:%y}"


def fmt_time_full(dt: pd.Timestamp, intraday: bool) -> str:
    wd = WEEKDAYS[dt.weekday()]
    if intraday:
        return f"{wd}, {dt.day} {MONTHS[dt.month - 1]} {dt.year} {dt:%H:%M} WIB"
    return f"{wd}, {dt.day} {MONTHS[dt.month - 1]} {dt.year}"


# ---------------------------------------------------------------------------
# Reasons (plain words)
# ---------------------------------------------------------------------------

def build_reasons(last: pd.Series, has_volume: bool) -> list[dict]:
    reasons: list[dict] = []
    close = float(last["close"])
    open_ = float(last["open"])
    ema9, ema21, ema50 = float(last["ema9"]), float(last["ema21"]), float(last["ema50"])
    rsi = float(last["rsi"])
    hist = float(last["macd_hist"])
    hist_prev = float(last["macd_hist_prev"])
    bb_up, bb_lo = float(last["bb_upper"]), float(last["bb_lower"])

    # 1. EMA 9 vs 21
    up = ema9 > ema21
    reasons.append({
        "name": "Trend · EMA 9 vs EMA 21", "points": 2 if up else -2, "kind": "bull" if up else "bear",
        "text": "EMA 9 is above EMA 21. The short trend is up." if up else "EMA 9 is below EMA 21. The short trend is down.",
    })

    # 2. Price vs EMA 50
    up = close >= ema50
    reasons.append({
        "name": "Bigger trend · price vs EMA 50", "points": 1 if up else -1, "kind": "bull" if up else "bear",
        "text": "Price is above EMA 50. The bigger trend is up." if up else "Price is below EMA 50. The bigger trend is down.",
    })

    # 3. RSI
    if rsi <= 30:
        pts, kind, text = 2, "bull", f"RSI is {rsi:.0f}, below 30. Price is oversold and may bounce."
    elif rsi <= 45:
        pts, kind, text = 1, "bull", f"RSI is {rsi:.0f}, below 45. Sellers are losing power."
    elif rsi < 55:
        pts, kind, text = 0, "neutral", f"RSI is {rsi:.0f}, in the middle zone. No clear push."
    elif rsi < 70:
        pts, kind, text = -1, "bear", f"RSI is {rsi:.0f}, above 55. Buyers are strong, but the move is getting warm."
    else:
        pts, kind, text = -2, "bear", f"RSI is {rsi:.0f}, above 70. Price is overbought and may cool down."
    reasons.append({"name": "RSI 14", "points": pts, "kind": kind, "text": text})

    # 4. MACD
    if hist > 0 and hist >= hist_prev:
        pts, kind, text = 2, "bull", "MACD histogram is positive and rising. Momentum is growing."
    elif hist > 0:
        pts, kind, text = 0, "neutral", "MACD histogram is positive but falling. Momentum is slowing."
    elif hist <= 0 and hist <= hist_prev:
        pts, kind, text = -2, "bear", "MACD histogram is negative and falling. Downside momentum is growing."
    else:
        pts, kind, text = 0, "neutral", "MACD histogram is negative but rising. Selling pressure is easing."
    reasons.append({"name": "MACD 12, 26, 9", "points": pts, "kind": kind, "text": text})

    # 5. Bollinger
    if close < bb_lo:
        pts, kind, text = 2, "bull", "Price closed below the lower Bollinger band. The drop is stretched."
    elif close > bb_up:
        pts, kind, text = -2, "bear", "Price closed above the upper Bollinger band. The rise is stretched."
    else:
        pts, kind, text = 0, "neutral", "Price is inside the Bollinger bands. The range is normal."
    reasons.append({"name": "Bollinger Bands 20, 2", "points": pts, "kind": kind, "text": text})

    # 6. Volume
    if not has_volume:
        reasons.append({
            "name": "Volume", "points": 0, "kind": "neutral",
            "text": "Volume is not available for this symbol on this timeframe. This factor stays neutral.",
        })
    else:
        ratio = float(last["volume"]) / float(last["vol_ma"]) if float(last["vol_ma"]) > 0 else float("nan")
        if not math.isfinite(ratio):
            pts, kind, text = 0, "neutral", "Volume average is not ready yet. This factor stays neutral."
        elif ratio >= 1.5:
            if close > open_:
                pts, kind, text = 1, "bull", f"Volume is {ratio:.1f}x the 20-bar average and the bar is green. Buyers are active."
            elif close < open_:
                pts, kind, text = -1, "bear", f"Volume is {ratio:.1f}x the 20-bar average and the bar is red. Sellers are active."
            else:
                pts, kind, text = 0, "neutral", f"Volume is {ratio:.1f}x the 20-bar average, but the bar is flat."
        elif ratio < 0.6:
            pts, kind, text = 0, "neutral", f"Volume is low ({ratio:.1f}x the 20-bar average). Few traders are active."
        else:
            pts, kind, text = 0, "neutral", f"Volume is normal ({ratio:.1f}x the 20-bar average)."
        reasons.append({"name": "Volume vs 20-bar average", "points": pts, "kind": kind, "text": text})
    return reasons


# ---------------------------------------------------------------------------
# Signal + spot plan
# ---------------------------------------------------------------------------

def no_score_signal(df: pd.DataFrame, tinfo: dict, tf: dict, intraday: bool,
                    fee_pct: float = DEFAULT_FEE_PCT, slip_pct: float = DEFAULT_SLIP_PCT) -> dict:
    """A WAIT card for a ticker with too few bars for the score (a new listing, for example).

    The chart still loads. No levels are given, because the indicators that set them are
    not ready yet.
    """
    close = float(df["close"].iloc[-1])
    kind = tinfo["kind"]
    n = len(df)
    return {
        "label": "WAIT",
        "score": None,
        "max_score": 10,
        "buy_at": BUY_AT,
        "sell_at": SELL_AT,
        "mode": "spot",
        "side": "wait",
        "entry": float(round_level(close, kind)),
        "stop": None,
        "target": None,
        "risk": None,
        "reward": None,
        "risk_pct": None,
        "reward_pct": None,
        "rr": None,
        "atr": None,
        "cost_pct": round(cost_pct_at(close, kind, fee_pct, slip_pct), 3),
        "target_pct": None,
        "cost_blocked": False,
        "filter_note": None,
        "summary": f"No signal yet: the score needs {SCORE_MIN_BARS} {tf['long']} bars and this ticker has {n}.",
        "trade_note": (
            "WAIT means hold. There is not enough price history on this timeframe for the indicators. "
            "Try a shorter timeframe, or a stock with a longer history."
        ),
        "plan_note": "No levels yet, because the indicators are not ready.",
        "reasons": [],
        "signal_time": fmt_time_full(df["time"].iloc[-1], intraday),
    }


def build_signal(
    df: pd.DataFrame, li: int, tinfo: dict, tf: dict, intraday: bool, has_volume: bool,
    fee_pct: float = DEFAULT_FEE_PCT, slip_pct: float = DEFAULT_SLIP_PCT,
) -> dict:
    """Build the BUY / SELL / WAIT signal and a spot-only plan.

    Spot means you buy with your own cash, hold the shares, then sell them.
    BUY = buy now. WAIT = hold. SELL = sell now, because you hold the shares.
    Entry is the price where you get in. The stop loss is the price where you get
    out when the price falls. The target is the price where you take profit when
    the price rises.

    A BUY becomes WAIT when the 2 x ATR target is smaller than twice the round-trip
    cost. Such a trade loses money even when the target is hit.
    """
    last = df.iloc[li]
    kind = tinfo["kind"]
    score = int(round(float(last["score"])))
    label = str(last["label"])
    close = float(last["close"])
    entry = round_level(close, kind)
    step = 0.01 if kind == "index" else tick_size(close)

    atr = float(last["atr"])
    if not math.isfinite(atr) or atr <= 0:
        atr = max(close * 0.005, step)

    cost_pct = cost_pct_at(close, kind, fee_pct, slip_pct)
    target_pct = target_pct_at(close, atr)
    # Ask the same function the signal history asks, so the card and the trades agree.
    cost_blocked = label == "BUY" and not target_ok(close, atr, kind, fee_pct, slip_pct)
    if cost_blocked:
        label = "WAIT"

    if label == "SELL":
        # Sell now. You exit at the current price, so no stop loss and no target apply.
        stop = target = None
        side = "sell"
    else:
        # Buy plan, and the reference plan for WAIT. Stop below, target above.
        stop, target = entry_levels(entry, atr, kind)
        side = "buy" if label == "BUY" else "hold"

    if stop is None:
        risk = reward = risk_pct = reward_pct = rr = None
    else:
        risk = abs(entry - stop)
        reward = abs(target - entry)
        risk_pct = round(risk / entry * 100, 2) if entry else 0.0
        reward_pct = round(reward / entry * 100, 2) if entry else 0.0
        rr = round(reward / risk, 2) if risk else 0.0
    row = last.copy()
    row["macd_hist_prev"] = float(df["macd_hist"].iloc[li - 1]) if li > 0 else float(last["macd_hist"])
    if not math.isfinite(float(row["macd_hist_prev"])):
        row["macd_hist_prev"] = float(last["macd_hist"])
    reasons = build_reasons(row, has_volume)
    n_bull = sum(1 for r in reasons if r["points"] > 0)
    n_bear = sum(1 for r in reasons if r["points"] < 0)

    filter_note = None
    if cost_blocked:
        summary = f"The score says BUY, but the target is too small to pay for the trade on {tf['long']} bars."
        filter_note = (
            f"Cost filter: the score says BUY, but the target is {target_pct:.2f}% above the entry "
            f"and one round trip costs {cost_pct:.2f}%. The target must be at least twice the cost "
            f"({2.0 * cost_pct:.2f}%) to leave a profit. Wait for a wider target or lower costs."
        )
        trade_note = (
            "Wait. A BUY only counts when the target is at least twice the round-trip cost. "
            "Try a longer timeframe or a calmer fee, and wait for more movement."
        )
        plan_note = "Reference levels only: the cost filter blocks this BUY."
    elif label == "BUY":
        summary = f"Buy side has the edge on {tf['long']} bars: {n_bull} factors point up, {n_bear} point down."
        trade_note = (
            "BUY means buy now with your own cash. Entry is the price you buy at. "
            "Sell if the price falls to the stop loss. Take profit at the target. "
            "If the price moves your way, move the stop up to protect profit."
        )
        plan_note = "Buy plan: entry = price you buy at, stop loss = exit below, target = take profit above."
    elif label == "SELL":
        summary = f"Sell side has the edge on {tf['long']} bars: {n_bear} factors point down, {n_bull} point up."
        trade_note = (
            "SELL means sell now. You hold the shares, so sell them at the current price. "
            "If you hold no shares, stay out."
        )
        plan_note = "Sell now at this price. No stop loss and no target are set, because you exit at once."
    else:
        summary = f"No clear edge on {tf['long']} bars: {n_bull} factors point up, {n_bear} point down."
        trade_note = (
            "WAIT means hold. If you hold shares, keep them. If you hold no shares, stay out. "
            "Buy only when the label turns BUY."
        )
        plan_note = "Reference levels for a buy: entry, stop loss below, target above. They apply when the label turns BUY."

    return {
        "label": label,
        "score": score,
        "max_score": 10,
        "buy_at": BUY_AT,
        "sell_at": SELL_AT,
        "mode": "spot",
        "side": side,
        "entry": float(entry),
        "stop": float(stop) if stop is not None else None,
        "target": float(target) if target is not None else None,
        "risk": float(risk) if risk is not None else None,
        "reward": float(reward) if reward is not None else None,
        "risk_pct": risk_pct,
        "reward_pct": reward_pct,
        "rr": rr,
        "atr": round(atr, 4),
        "cost_pct": round(cost_pct, 3),
        "target_pct": round(target_pct, 2),
        "cost_blocked": bool(cost_blocked),
        "filter_note": filter_note,
        "summary": summary,
        "trade_note": trade_note,
        "plan_note": plan_note,
        "reasons": reasons,
        "signal_time": fmt_time_full(df["time"].iloc[li], intraday),
    }


# ---------------------------------------------------------------------------
# Signal history (simple walk-forward check)
# ---------------------------------------------------------------------------

class Trade(NamedTuple):
    """One simulated spot trade, kept as a tuple so the walk stays fast."""

    i: int                 # bar where the trade opened
    exit_i: int | None     # bar where it closed, None while still open
    exit_price: float
    entry: float
    stop: float
    target: float
    result: str            # Target hit, Stop hit, Time exit, Open
    res_kind: str          # win, loss, flat, open
    gross_pct: float       # price move before costs
    cost_pct: float        # round-trip cost
    net_pct: float         # move after costs
    spread_pts: float


def entry_levels(entry: float, atr: float, kind: str) -> tuple[float, float]:
    """Stop and target for a spot buy at entry, snapped to the tick size."""
    if atr <= 0:
        atr = max(entry * 0.005, 0.01)
    min_step = 0.01 if kind == "index" else tick_size(entry)
    stop = min(float(round_level(entry - STOP_ATR * atr, kind, "down")), entry - min_step)
    target = max(float(round_level(entry + TARGET_ATR * atr, kind, "up")), entry + min_step)
    return stop, target


def find_exit(highs, lows, closes, start: int, stop: float, target: float, horizon: int):
    """First stop, target or time exit after bar start: (bar, price, result).

    The bar is None when the trade is still open at the end of the data.
    """
    n = len(closes)
    for j in range(start + 1, min(start + horizon, n - 1) + 1):
        if float(lows[j]) <= stop:
            return j, stop, "Stop hit"
        if float(highs[j]) >= target:
            return j, target, "Target hit"
    if start + horizon <= n - 1:
        return start + horizon, float(closes[start + horizon]), "Time exit"
    return None, float(closes[n - 1]), "Open"


def simulate_trades(
    df: pd.DataFrame,
    labels,
    kind: str,
    horizon: int,
    intraday: bool,
    fee_pct: float = DEFAULT_FEE_PCT,
    slip_pct: float = DEFAULT_SLIP_PCT,
    max_rows: int = MAX_HISTORY_ROWS,
    skipped=None,
) -> dict:
    """Walk forward over one label per bar and return spot trades plus stats.

    A change to BUY opens a buy, and the trade closes at target, stop, or after the
    horizon. SELL labels are exits for shares you hold, so they do not open a trade.

    skipped is an optional bool mask over the bars. A marked bar would have opened a
    trade, but the cost filter removed it, so it is counted in the stats instead of
    traded. Counting happens on this same walk: a marked bar inside a trade, or inside
    a lost trade already counted, is left out, because it would not have opened one.
    """
    closes = df["close"].to_numpy(float)
    highs = df["high"].to_numpy(float)
    lows = df["low"].to_numpy(float)
    atrs = df["atr"].to_numpy(float)
    # The datetime array is read one bar at a time, and only for shown rows. Turning the
    # whole column into a numpy array costs about 8 ms per call on 3,700 bars.
    times = df["time"].array
    n = len(df)
    trades: list[Trade] = []  # bar numbers, not time strings: rows are built at the end
    lost_trades = 0  # trades the cost filter removed: BUYs counted only while flat
    busy_until = -1  # last bar of a trade or of a counted lost trade
    i = 0
    prev_lab = None  # label of the previous bar; a trade opens only when the label changes to BUY

    while i < n:
        lab = labels[i]
        if lab != "BUY" or lab == prev_lab:
            if skipped is not None and skipped[i] and i > busy_until:
                # No trade is open here, so this BUY would have opened one.
                lost_trades += 1
                atr_skip = float(atrs[i]) if np.isfinite(atrs[i]) else 0.0
                stop_skip, target_skip = entry_levels(float(closes[i]), atr_skip, kind)
                exit_skip, _, _ = find_exit(highs, lows, closes, i, stop_skip, target_skip, horizon)
                busy_until = n - 1 if exit_skip is None else exit_skip
            prev_lab = lab
            i += 1
            continue
        entry = float(closes[i])
        atr = float(atrs[i]) if np.isfinite(atrs[i]) else 0.0
        stop, target = entry_levels(entry, atr, kind)
        exit_i, exit_price, result = find_exit(highs, lows, closes, i, stop, target, horizon)
        if exit_i is not None:
            busy_until = max(busy_until, exit_i)

        pct = (exit_price - entry) / entry * 100.0

        # Costs for one round trip: fee on both sides, slippage on both sides, one full spread.
        spread_pts = spread_cost(entry, kind)
        cost_pct = cost_pct_at(entry, kind, fee_pct, slip_pct)
        net_pct = pct - cost_pct

        if result == "Open":
            res_kind = "open"
        elif net_pct > 0:
            res_kind = "win"
        elif net_pct < 0:
            res_kind = "loss"
        else:
            res_kind = "flat"

        trades.append(Trade(
            i, exit_i, float(exit_price), entry, stop, target, result, res_kind,
            round(pct, 2), round(cost_pct, 3), round(net_pct, 2), round(spread_pts, 4),
        ))

        if result == "Open":
            break
        prev_lab = labels[exit_i]
        i = exit_i + 1

    closed = [t for t in trades if t.result != "Open"]
    wins = sum(1 for t in closed if t.res_kind == "win")
    losses = sum(1 for t in closed if t.res_kind == "loss")
    decided = wins + losses
    net = [t.net_pct for t in closed]
    gross = [t.gross_pct for t in closed]
    costs = [t.cost_pct for t in closed]
    spread_pcts = [t.spread_pts / t.entry * 100.0 for t in trades]
    gross_wins = sum(1 for t in closed if t.gross_pct > 0)
    flipped = sum(1 for t in closed if t.gross_pct > 0 and t.net_pct <= 0)
    stats = {
        "closed": len(closed),
        "wins": wins,
        "losses": losses,
        "win_rate": round(wins / decided * 100, 1) if decided else None,
        "gross_win_rate": round(gross_wins / len(closed) * 100, 1) if closed else None,
        "avg_pct": round(sum(net) / len(net), 2) if net else None,
        "avg_gross_pct": round(sum(gross) / len(gross), 2) if gross else None,
        "avg_cost_pct": round(sum(costs) / len(costs), 3) if costs else None,
        "best_pct": max(net) if net else None,
        "worst_pct": min(net) if net else None,
        "flipped_by_cost": flipped,
        "horizon_bars": horizon,
        "fee_pct": round(fee_pct, 3),
        "slip_pct": round(slip_pct, 3),
        "fee_cost_pct": round(2.0 * fee_pct, 3),
        "slip_cost_pct": round(2.0 * slip_pct, 3),
        "spread_cost_pct": round(sum(spread_pcts) / len(spread_pcts), 3) if spread_pcts else None,
        "total_net_pct": round(sum(net), 1) if net else None,
        # BUY entries that passed the filter and became trades (closed or still open).
        "trades_taken": len(trades),
        # Trades the cost filter removed: the BUY entries that are really lost.
        "blocked_by_cost": int(lost_trades),
    }

    # Equity curve: net % added up trade by trade, in the order the trades closed.
    # A long record is sampled down, so the page gets a short list.
    running, points = 0.0, []
    for t in closed:
        running += t.net_pct
        points.append((t.exit_i, round(running, 2)))
    if points:
        step = max(1, math.ceil(len(points) / MAX_EQUITY_POINTS))
        picked = points[::step]
        if picked[-1] != points[-1]:
            picked.append(points[-1])
    else:
        picked = []
    stats["equity"] = {
        "labels": [fmt_time_short(times[i], intraday) for i, _ in picked],
        "values": [v for _, v in picked],
        "trades": len(points),
    }

    # Time strings are made here only for the rows the page shows.
    tail = trades[-max_rows:] if max_rows > 0 else []
    rows = [
        {
            "signal_time": fmt_time_short(times[t.i], intraday),
            "signal_time_full": fmt_time_full(times[t.i], intraday),
            "label": "BUY",
            "entry": round(t.entry, 4),
            "stop": round(t.stop, 4),
            "target": round(t.target, 4),
            "exit_time": fmt_time_short(times[t.exit_i], intraday) if t.exit_i is not None else "Still open",
            "exit_price": round(t.exit_price, 4),
            "result": t.result,
            "result_kind": t.res_kind,
            "gross_pct": t.gross_pct,
            "cost_pct": t.cost_pct,
            "net_pct": t.net_pct,
            "spread_pts": t.spread_pts,
            "open": t.result == "Open",
        }
        for t in reversed(tail)
    ]
    return {"stats": stats, "rows": rows}


# Fee per side the cost stress table tries, in percent.
STRESS_FEES = (0.0, 0.05, 0.10, 0.15, 0.20, 0.30)


def cost_stress(st: dict) -> dict:
    """Break-even cost and the average net at a few fee levels.

    This uses the same closed trades, so the cost filter is not run again: a lower
    fee would also let more BUYs pass, and those trades are not in this table.

    The break-even cost is the average move before cost. At that cost per round trip
    the average net is zero. Slippage and spread stay as they are, so the fee part
    that is still worth paying follows from it.
    """
    gross = st.get("avg_gross_pct")
    closed = int(st.get("closed") or 0)
    if gross is None or not closed:
        return {"rows": [], "breakeven_cost_pct": None, "max_fee_pct": None,
                "note": "No closed trades, so there is no cost to compare against."}

    slip = float(st.get("slip_pct") or 0.0)
    spread = float(st.get("spread_cost_pct") or 0.0)
    extra = 2.0 * slip + spread  # cost that does not depend on the fee
    fee_now = st.get("fee_pct")
    fees = sorted(set(STRESS_FEES + ((round(float(fee_now), 3),) if fee_now is not None else ())))

    rows = []
    for fee in fees:
        cost = 2.0 * fee + extra
        net = gross - cost
        rows.append({
            "fee_pct": round(fee, 3),
            "cost_pct": round(cost, 2),
            "avg_net_pct": round(net, 2),
            "total_net_pct": round(net * closed, 1),
            "current": fee_now is not None and abs(fee - float(fee_now)) < 1e-9,
        })

    breakeven = round(gross, 2)
    max_fee = (gross - extra) / 2.0
    if gross > 0:
        note = (
            f"Break-even: the average trade gains {gross:+.2f}% before cost, so a round trip of "
            f"{breakeven:.2f}% makes the average net zero. With slippage {slip:.2f}% per side and the "
            f"spread, the broker fee can be up to {max_fee:.2f}% per side and still break even."
        )
    else:
        note = (
            f"Even at zero cost this timeframe does not make money: the average move before cost is "
            f"{gross:+.2f}%. A lower fee will not turn it positive."
        )
        max_fee = None
    return {
        "rows": rows,
        "breakeven_cost_pct": breakeven,
        "max_fee_pct": round(max_fee, 2) if max_fee is not None else None,
        "note": note,
    }


def build_history(
    df: pd.DataFrame,
    kind: str,
    horizon: int,
    intraday: bool,
    fee_pct: float = DEFAULT_FEE_PCT,
    slip_pct: float = DEFAULT_SLIP_PCT,
    max_rows: int = MAX_HISTORY_ROWS,
) -> dict:
    """Signal history for the BUY entries stored in df.

    BUY entries blocked by the cost filter are left out. The skipped count comes from
    the same walk as the trades: a blocked BUY is counted only when no trade is open at
    that bar, so it is a trade the filter really removes. A BUY that fires while a
    trade is still open opens nothing, so counting it would overstate the filter.
    """
    labels = df["label"].to_numpy(object)
    buys = labels == "BUY"
    ok = cost_ok_mask(df, kind, fee_pct, slip_pct)
    kept = np.where(buys & ok, "BUY", np.where(labels == "SELL", "SELL", "WAIT")).astype(object)
    kept[df["label"].isna()] = None

    # A BUY that starts here passes the score but fails the cost filter.
    rises = buys & ~np.concatenate(([False], buys[:-1]))
    skipped = rises & ~ok
    out = simulate_trades(df, kept, kind, horizon, intraday, fee_pct, slip_pct, max_rows, skipped=skipped)
    st = out["stats"]
    # All BUY entries that would have opened a trade, before the filter split them
    # into the trades taken and the trades lost.
    st["buy_entries"] = int(st["trades_taken"] + st["blocked_by_cost"])
    st["min_trades"] = MIN_TRADES_FOR_WIN_RATE
    st["few_trades"] = bool(st["closed"] < MIN_TRADES_FOR_WIN_RATE)
    st["cost_stress"] = cost_stress(st)
    return out


# ---------------------------------------------------------------------------
# Factor test: does a filter help after trading costs?
# ---------------------------------------------------------------------------

FACTOR_RULES = [
    ("base", "Base score", "Current rule: score +3 BUY / -3 SELL. Spot: only BUY signals open a trade."),
    ("trend", "EMA 50 trend filter", "Only BUY when price is above EMA 50."),
    ("adx20", "ADX ≥ 20 filter", "Only buy when ADX 14 is 20 or more."),
    ("sr2", "Support/resistance breakout", "Add +2 when price closes above the 20-bar high, -2 below the 20-bar low."),
    ("trend_adx20", "EMA 50 + ADX ≥ 20", "Both filters together."),
    ("trend_adx20_sr2", "All three factors", "EMA 50 trend + ADX ≥ 20 + breakout ±2."),
    ("cost_ok2", "Target ≥ 2× cost", "Only trade when the 2×ATR target is at least twice the round-trip cost."),
]


def factor_labels(df: pd.DataFrame, rule: str, kind: str, fee_pct: float, slip_pct: float):
    """BUY / WAIT labels for one factor-test rule (spot: long entries only)."""
    close = df["close"].to_numpy(float)
    score = df["score"].to_numpy(float)
    ema50 = df["ema50"].to_numpy(float)
    adx = df["adx"].to_numpy(float)
    sr_h = df["sr_high"].to_numpy(float)
    sr_l = df["sr_low"].to_numpy(float)
    trend_buy = close >= ema50
    adx_ok = np.isfinite(adx) & (adx >= 20)
    brk_up = np.isfinite(sr_h) & (close > sr_h)
    brk_dn = np.isfinite(sr_l) & (close < sr_l)

    buy_ok = None
    if rule == "trend":
        buy_ok = trend_buy
    elif rule == "adx20":
        buy_ok = adx_ok
    elif rule == "sr2":
        score = score + 2.0 * brk_up - 2.0 * brk_dn
    elif rule == "trend_adx20":
        buy_ok = trend_buy & adx_ok
    elif rule == "trend_adx20_sr2":
        score = score + 2.0 * brk_up - 2.0 * brk_dn
        buy_ok = trend_buy & adx_ok
    elif rule == "cost_ok2":
        buy_ok = cost_ok_mask(df, kind, fee_pct, slip_pct)

    buy = score >= BUY_AT
    if buy_ok is not None:
        buy = buy & buy_ok
    labels = np.where(buy, "BUY", "WAIT").astype(object)
    labels[~np.isfinite(score)] = None
    return labels


def factor_test(df: pd.DataFrame, kind: str, horizon: int, intraday: bool, fee_pct: float, slip_pct: float) -> dict:
    """Run every factor rule on the loaded bars with the same trade rules and costs.

    Only BUY entries are simulated. Returns each rule's stats
    plus a plain-word verdict so the page can show whether any filter really beat
    trading costs on this data.
    """
    rows = []
    for rid, name, rule in FACTOR_RULES:
        labels = factor_labels(df, rid, kind, fee_pct, slip_pct)
        # The table shows counts and averages only, so no trade rows are built.
        res = simulate_trades(df, labels, kind, horizon, intraday, fee_pct, slip_pct, max_rows=0)
        st = res["stats"]
        rows.append({
            "id": rid,
            "name": name,
            "rule": rule,
            "trades": st["closed"],
            "win_rate": st["win_rate"],
            "avg_gross_pct": st["avg_gross_pct"],
            "avg_cost_pct": st["avg_cost_pct"],
            "avg_net_pct": st["avg_pct"],
            "total_net_pct": st["total_net_pct"],
            "beats_cost": bool(st["avg_pct"] is not None and st["avg_pct"] > 0),
        })

    scored = [r for r in rows if r["avg_net_pct"] is not None]
    best = max(scored, key=lambda r: r["avg_net_pct"]) if scored else None
    base_net = rows[0]["avg_net_pct"]
    improved = [r["name"] for r in rows[1:] if best and r["avg_net_pct"] is not None
                and base_net is not None and r["avg_net_pct"] > base_net]
    for r in rows:
        r["best"] = r is best

    if best is None:
        verdict = "No closed trades yet on the loaded bars, so the factor test has no result."
        beats = False
    elif best["avg_net_pct"] > 0:
        beats = True
        extra = "" if best["id"] == "base" else " It also scored higher than the base score."
        verdict = (
            f"One rule beat costs: {best['name']}. Average net {best['avg_net_pct']:+.2f}% per trade "
            f"over {best['trades']} closed trades, after {best['avg_cost_pct']:.2f}% average cost.{extra}"
        )
    else:
        beats = False
        verdict = (
            f"No rule beat costs on this data. Best: {best['name']}, average net {best['avg_net_pct']:+.2f}% "
            f"per trade over {best['trades']} closed trades. The price move before cost averages "
            f"{best['avg_gross_pct']:+.2f}% and the round-trip cost averages {best['avg_cost_pct']:.2f}%. "
            + ("Rules that scored higher than the base score: " + ", ".join(improved) + "."
               if improved else "No rule scored higher than the base score.")
        )
    return {"rows": rows, "best": best["id"] if best else None, "beats_cost": beats, "verdict": verdict}


# ---------------------------------------------------------------------------
# Main entry
# ---------------------------------------------------------------------------

_CACHE: dict[tuple[str, str], tuple[float, pd.DataFrame, dict]] = {}
_CACHE_TTL = 20.0
_LOCK = threading.Lock()


def load_frame(symbol: str, tf: dict) -> tuple[pd.DataFrame, dict]:
    key = (symbol, tf["interval"])
    now = time.time()
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and now - hit[0] < _CACHE_TTL:
            return hit[1], dict(hit[2])
    try:
        result = _fetch_yahoo(symbol, tf["interval"], tf["range"])
    except FetchError:
        # Yahoo is down or timed out. An old copy is better than no chart: return it
        # with a stale flag, and the page says the data may be old.
        with _LOCK:
            hit = _CACHE.get(key)
        if hit:
            info = dict(hit[2])
            info["stale"] = True
            return hit[1], info
        raise
    df, info = _clean_bars(result)
    df = add_indicators(df)
    df = add_score(df)
    info["stale"] = False
    with _LOCK:
        _CACHE[key] = (time.time(), df, info)
    return df, dict(info)


def _series(s: pd.Series, digits: int = 4) -> list:
    return [None if pd.isna(v) else round(float(v), digits) for v in s]


def analyze(ticker_id: str, tf_id: str, fee_pct=None, slip_pct=None, light: bool = False) -> dict:
    tinfo = find_ticker(ticker_id)
    tf = find_timeframe(tf_id)
    fee = clamp_cost(fee_pct, DEFAULT_FEE_PCT)
    slip = clamp_cost(slip_pct, DEFAULT_SLIP_PCT)
    try:
        df, info = load_frame(tinfo["symbol"], tf)
    except FetchError:
        if tinfo.get("custom"):
            raise InputError(
                f"Yahoo Finance has no price data for '{tinfo['id']}' on {tf['label']} bars. "
                f"Check the code (for example BMRI, ANTM, TLKM) or try another timeframe."
            )
        raise
    intraday = tf["interval"] != "1d"
    kind = tinfo["kind"]

    valid_idx = df.index[df["score"].notna()]
    if len(df) < 3:
        raise FetchError(
            f"Yahoo returned only {len(df)} bar(s) for {tinfo['name']} on {tf['label']} bars, "
            "so there is nothing to draw. Try another timeframe."
        )
    # A new listing, or a code Yahoo has little data for, can have too few bars for the
    # score. Show the chart and a WAIT card that says why, instead of an error.
    ready = len(valid_idx) > 0
    li = int(valid_idx[-1]) if ready else len(df) - 1
    has_volume = bool(df["has_volume"].iloc[li])

    signal = (build_signal(df, li, tinfo, tf, intraday, has_volume, fee, slip)
              if ready else no_score_signal(df, tinfo, tf, intraday, fee, slip))
    liquidity = None
    if kind == "stock" and has_volume and tf["id"] == "1d":
        window = df["volume"].iloc[max(0, li - 19):li + 1]
        avg_vol = float(window.mean())
        low = avg_vol < MIN_DAILY_VOLUME
        liquidity = {
            "avg_volume": int(avg_vol),
            "low": bool(low),
            "text": (
                f"Low liquidity: average daily volume is {avg_vol:,.0f} shares, below "
                f"{MIN_DAILY_VOLUME:,}. It can be hard to sell without moving the price."
                if low else
                f"Liquidity is fine: average daily volume is {avg_vol:,.0f} shares."
            ),
        }
    signal["liquidity"] = liquidity
    last = df.iloc[li]
    market = market_status()

    history = None if light else build_history(df, kind, tf["horizon"], intraday, fee, slip)
    factors = None if light else factor_test(df, kind, tf["horizon"], intraday, fee, slip)

    # Session change vs previous close
    last_close = float(df["close"].iloc[-1])
    prev_close = None
    if intraday:
        last_date = df["time"].iloc[-1].date()
        prev = df[df["time"].dt.date < last_date]
        if len(prev):
            prev_close = float(prev["close"].iloc[-1])
    elif len(df) >= 2:
        prev_close = float(df["close"].iloc[-2])
    change_pct = round((last_close / prev_close - 1.0) * 100.0, 2) if prev_close else None

    # Chart slice
    start = max(0, len(df) - CHART_BARS)
    chunk = df.iloc[start:]
    vol_ma = chunk["vol_ma"]
    chart = {
        "labels": [fmt_time_short(t, intraday) for t in chunk["time"]],
        "full_labels": [fmt_time_full(t, intraday) for t in chunk["time"]],
        "open": _series(chunk["open"]),
        "high": _series(chunk["high"]),
        "low": _series(chunk["low"]),
        "close": _series(chunk["close"]),
        "volume": [None if pd.isna(v) else int(v) for v in chunk["volume"]],
        "vol_ma": [None if pd.isna(v) else round(float(v), 2) for v in vol_ma],
        "vol_available": bool(chunk["has_volume"].iloc[0]),
        "ema9": _series(chunk["ema9"]),
        "ema21": _series(chunk["ema21"]),
        "ema50": _series(chunk["ema50"]),
        "bb_upper": _series(chunk["bb_upper"]),
        "bb_mid": _series(chunk["bb_mid"]),
        "bb_lower": _series(chunk["bb_lower"]),
        "rsi": _series(chunk["rsi"]),
        "macd": _series(chunk["macd"]),
        "macd_signal": _series(chunk["macd_signal"]),
        "macd_hist": _series(chunk["macd_hist"]),
    }

    def num(v, digits=4):
        return None if pd.isna(v) else round(float(v), digits)

    vol_last = float(last["volume"])
    vol_ma_last = float(last["vol_ma"]) if pd.notna(last["vol_ma"]) else None
    values = {
        "close": round(last_close, 4),
        "ema9": num(last["ema9"]),
        "ema21": num(last["ema21"]),
        "ema50": num(last["ema50"]),
        "rsi": num(last["rsi"], 2),
        "macd": num(last["macd"]),
        "macd_signal": num(last["macd_signal"]),
        "macd_hist": num(last["macd_hist"]),
        "bb_upper": num(last["bb_upper"]),
        "bb_mid": num(last["bb_mid"]),
        "bb_lower": num(last["bb_lower"]),
        "atr": num(last["atr"]),
        "volume": int(vol_last) if has_volume else None,
        "vol_ma": int(vol_ma_last) if (has_volume and vol_ma_last) else None,
        "vol_ratio": round(vol_last / vol_ma_last, 2) if (has_volume and vol_ma_last) else None,
        "has_volume": has_volume,
        "adx": num(last["adx"], 2),
        "sr_high": num(last["sr_high"], 4),
        "sr_low": num(last["sr_low"], 4),
    }

    start_dt = df["time"].iloc[0]
    end_dt = df["time"].iloc[-1]
    sig_time = fmt_time_full(df["time"].iloc[li], intraday)
    note = (
        f"Signal timeframe: {tf['long']} bars{'' if intraday else ' (end-of-day)'}. "
        f"The {signal['label']} score uses the last bar: {sig_time}. "
        f"{tf['retention']} This page loaded {len(df):,} bars, from {fmt_time_full(start_dt, intraday)} "
        f"to {fmt_time_full(end_dt, intraday)}."
    )
    if not ready:
        note = (
            f"Signal timeframe: {tf['long']} bars{'' if intraday else ' (end-of-day)'}. "
            f"The score is not ready: it needs {SCORE_MIN_BARS} bars and Yahoo has {len(df)} for this ticker. "
            f"The chart shows the bars that exist. Try a shorter timeframe, or a stock with more history."
        )
    if not intraday:
        note += " Daily bars are not intraday data. Use them for swing or spot context; short-term spot entries need a shorter timeframe."
    if market["open"] and intraday:
        note += (
            f" {market['text']} The last bar is still forming: its close, volume and the signal can change "
            "until the bar ends. Yahoo data can be delayed by about 15 minutes."
        )
    else:
        note += f" {market['text']}"

    meta = {
        "ticker": tinfo["id"],
        "name": tinfo["name"],
        "desc": tinfo["desc"],
        "kind": kind,
        "symbol": tinfo["symbol"],
        "currency": info["currency"],
        "tf": tf["id"],
        "tf_label": tf["label"],
        "tf_long": tf["long"],
        "intraday": intraday,
        "bars_loaded": int(len(df)),
        "bars_from": fmt_time_full(start_dt, intraday),
        "bars_to": fmt_time_full(end_dt, intraday),
        "last_bar": fmt_time_full(end_dt, intraday),
        "signal_time": sig_time,
        "signal_bars_ago": int(len(df) - 1 - li),
        "change_pct": change_pct,
        "horizon_bars": tf["horizon"],
        "fee_pct": round(fee, 3),
        "slip_pct": round(slip, 3),
        "cost_defaults": {"fee_pct": DEFAULT_FEE_PCT, "slip_pct": DEFAULT_SLIP_PCT},
        "market": market,
        "timeframe_note": note,
        "last_bar_iso": end_dt.isoformat(),
        "data_age_min": round(max(0.0, (datetime.now(WIB) - end_dt).total_seconds() / 60.0), 1),
        "stale": bool(info.get("stale")),
        "source": "Yahoo Finance chart data (free, no API key)",
        "fetched_at": time.strftime("%H:%M:%S"),
    }

    if light:
        return {
            "meta": meta,
            "signal": {"label": signal["label"], "score": signal["score"], "entry": signal["entry"]},
            "values": {"close": values["close"]},
            "history": None,
        "factors": None,
        "chart": None,
    }

    return {
        "meta": meta,
        "signal": signal,
        "values": values,
        "history": history,
        "factors": factors,
        "chart": chart,
    }


# ---------------------------------------------------------------------------
# Fundamental snapshot (Yahoo Finance quoteSummary, stocks only)
# ---------------------------------------------------------------------------

_FUND_TTL = 600.0  # seconds; fundamentals change slowly
_FUND_CACHE: dict[str, tuple[float, dict]] = {}
_FUND_LOCK = threading.Lock()
_FUND_SESSION = requests.Session()
_FUND_SESSION.headers.update(HEADERS)
_FUND_CRUMB = {"value": None, "time": 0.0}


def _yahoo_crumb(force: bool = False) -> str:
    """Short token that Yahoo needs for quoteSummary. One cookie call, cached for 1 hour."""
    now = time.time()
    with _FUND_LOCK:
        if not force and _FUND_CRUMB["value"] and now - _FUND_CRUMB["time"] < 3600:
            return _FUND_CRUMB["value"]
        try:
            _FUND_SESSION.get("https://fc.yahoo.com", timeout=10)  # sets the cookie
        except requests.RequestException:
            pass
        crumb = ""
        try:
            resp = _FUND_SESSION.get("https://query1.finance.yahoo.com/v1/test/getcrumb", timeout=10)
            text = resp.text.strip() if resp.status_code == 200 else ""
            if text and len(text) <= 32 and "<" not in text:
                crumb = text
        except requests.RequestException:
            pass
        _FUND_CRUMB["value"] = crumb or None
        _FUND_CRUMB["time"] = now
        return crumb


def _fetch_quote_summary(symbol: str) -> dict:
    modules = "summaryDetail,financialData,defaultKeyStatistics,price,assetProfile,calendarEvents"
    last_err = "no data"
    for attempt in (0, 1):
        crumb = _yahoo_crumb(force=attempt == 1)
        if not crumb:
            continue
        for host in YAHOO_HOSTS:
            url = f"https://{host}/v10/finance/quoteSummary/{symbol}"
            try:
                resp = _FUND_SESSION.get(url, params={"modules": modules, "crumb": crumb}, timeout=15)
            except requests.RequestException as exc:
                last_err = str(exc)
                continue
            if resp.status_code != 200:
                last_err = f"Yahoo returned HTTP {resp.status_code}"
                continue
            try:
                payload = resp.json()
            except ValueError as exc:
                last_err = f"Yahoo returned bad JSON ({exc})"
                continue
            qs = payload.get("quoteSummary") or {}
            err = qs.get("error") or {}
            result = qs.get("result") or []
            if result:
                return result[0]
            desc = str(err.get("description") or "Yahoo returned no fundamental data")
            last_err = desc
            if "crumb" not in desc.lower() and "unauthorized" not in desc.lower():
                break  # not a login problem: another host will not help
    raise FetchError(f"Could not load fundamental data from Yahoo Finance for {symbol}. {last_err}".strip())


def _fval(node):
    """Read a Yahoo {raw: number} wrapper or a plain number."""
    v = node.get("raw") if isinstance(node, dict) else node
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    v = float(v)
    return v if math.isfinite(v) else None


def _fnum(section, key):
    return _fval(section.get(key)) if isinstance(section, dict) else None


def _event_date(node):
    """Turn a Yahoo date wrapper into (text, days from today) in WIB."""
    raw = _fval(node)
    if raw is None:
        return None, None
    try:
        dt = datetime.fromtimestamp(raw, tz=timezone.utc).astimezone(WIB)
    except (OverflowError, OSError, ValueError):
        return None, None
    return dt.strftime("%d %b %Y"), (dt.date() - datetime.now(WIB).date()).days


def _money(v, digits: int = 2) -> str:
    if v is None:
        return "–"
    a = abs(v)
    if a >= 1e12:
        return f"Rp {v / 1e12:,.2f}T"
    if a >= 1e9:
        return f"Rp {v / 1e9:,.2f}B"
    if a >= 1e6:
        return f"Rp {v / 1e6:,.2f}M"
    if a >= 1e3:
        return f"Rp {v:,.0f}"
    return f"Rp {v:,.{digits}f}"


def _times(v) -> str:
    return "–" if v is None else f"{v:,.2f}×"


def _pct_txt(v, signed: bool = False) -> str:
    if v is None:
        return "–"
    return f"{v:+.1f}%" if signed else f"{v:,.1f}%"


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _range_warning(name: str, value: float, lo, hi) -> str | None:
    """Say when a value sits outside the 52-week range. None when it is inside or the range is missing."""
    if lo is None or hi is None or lo <= 0 or hi <= 0 or lo <= value <= hi:
        return None
    side = "above" if value > hi else "below"
    return f"{name} is {side} the 52-week range ({_money(lo)} – {_money(hi)})."


def _fair_value(price, eps, bvps, roe, earn_g, w52l=None, w52h=None) -> dict | None:
    """Rough fair value from up to three simple estimates, then compare it to the price.

    Each estimate only uses numbers Yahoo already gives us:
      - Graham number: sqrt(22.5 x EPS x book value per share). Needs profit and book value.
      - Earnings power: EPS x a fair P/E of 12 plus half the earnings growth rate (clamped 8..25).
      - Book value: book value per share x a fair P/B of ROE / 10 (clamped 0.5..3.5).
    The fair value is the median of the estimates that we can compute. The low and high
    are the smallest and largest estimate. A stock counts as undervalued when the price
    is 15% or more below the fair value, and overvalued when it is 15% or more above.
    This is a coarse check, not a price target. It adds a warning when the estimates
    disagree a lot, or when the price or the fair value sits outside the 52-week range.
    """
    if price is None or price <= 0:
        return None
    methods: list[tuple[str, float]] = []
    if eps is not None and eps > 0 and bvps is not None and bvps > 0:
        methods.append(("Graham number", math.sqrt(22.5 * eps * bvps)))
    if eps is not None and eps > 0:
        fair_pe = _clamp(12.0 + 0.5 * (earn_g or 0.0), 8.0, 25.0)
        methods.append(("Earnings power", eps * fair_pe))
    if bvps is not None and bvps > 0 and roe is not None:
        fair_pb = _clamp(roe / 10.0, 0.5, 3.5)
        methods.append(("Book value", bvps * fair_pb))
    if not methods:
        return None

    values = sorted(v for _, v in methods)
    fair = float(np.median(values))
    if not math.isfinite(fair) or fair <= 0:
        return None

    diff = (price / fair - 1.0) * 100.0
    if diff <= -15.0:
        kind, label = "under", "Undervalued"
    elif diff >= 15.0:
        kind, label = "over", "Overvalued"
    else:
        kind, label = "fair", "Fairly valued"

    warnings: list[str] = []
    if len(values) > 1 and values[0] > 0 and values[-1] / values[0] >= 1.6:
        warnings.append(
            f"Estimates are {values[-1] / values[0]:.1f}x apart "
            f"({_money(values[0])} – {_money(values[-1])}). Not a price target."
        )
    for name, value in (("Price", price), ("Fair value", fair)):
        warn = _range_warning(name, value, w52l, w52h)
        if warn:
            warnings.append(warn)

    return {
        "price": round(float(price), 2),
        "fair": round(fair, 2),
        "low": round(values[0], 2),
        "high": round(values[-1], 2),
        "diff_pct": round(diff, 1),
        "upside_pct": round((fair / price - 1.0) * 100.0, 1),
        "label": label,
        "kind": kind,
        "warnings": warnings,
        "estimates": ", ".join(f"{name} {_money(round(v, 2))}" for name, v in methods),
    }


def _fund_factors(m: dict) -> list[dict]:
    """Simple checklist for a stock. Each item adds or takes points, based on fixed limits."""
    out: list[dict] = []

    def add(name, pts, text):
        out.append({"name": name, "points": int(pts), "text": text})

    pe = m.get("pe")
    if pe is not None:
        if pe <= 0:
            add("Valuation · P/E", -2, "The company lost money in the last 12 months (negative P/E).")
        elif pe <= 10:
            add("Valuation · P/E", 2, f"P/E is {pe:.1f}. The price is low compared with earnings.")
        elif pe <= 15:
            add("Valuation · P/E", 1, f"P/E is {pe:.1f}. The price is fair compared with earnings.")
        elif pe <= 25:
            add("Valuation · P/E", 0, f"P/E is {pe:.1f}. The price is at a normal level compared with earnings.")
        else:
            add("Valuation · P/E", -1, f"P/E is {pe:.1f}. The price is high compared with earnings.")

    pb = m.get("pb")
    if pb is not None and pb > 0:
        if pb <= 1:
            add("Valuation · P/B", 1, f"Price to book is {pb:.2f}. The price is near the book value of the company.")
        elif pb <= 2.5:
            add("Valuation · P/B", 0, f"Price to book is {pb:.2f}. The level is normal.")
        else:
            add("Valuation · P/B", -1, f"Price to book is {pb:.2f}. The price is high compared with book value.")

    roe = m.get("roe")
    if roe is not None:
        if roe >= 15:
            add("Profitability · ROE", 2, f"ROE is {roe:.1f}%. The company earns a high return on its equity.")
        elif roe >= 8:
            add("Profitability · ROE", 1, f"ROE is {roe:.1f}%. The company earns a fair return on its equity.")
        elif roe >= 0:
            add("Profitability · ROE", 0, f"ROE is {roe:.1f}%. The return on equity is low.")
        else:
            add("Profitability · ROE", -2, f"ROE is {roe:.1f}%. The company loses money on its equity.")

    margin = m.get("margin")
    if margin is not None:
        if margin >= 10:
            add("Profitability · net margin", 1, f"Net profit margin is {margin:.1f}%. The company keeps a good part of its sales as profit.")
        elif margin >= 0:
            add("Profitability · net margin", 0, f"Net profit margin is {margin:.1f}%.")
        else:
            add("Profitability · net margin", -1, f"Net profit margin is {margin:.1f}%. The company loses money on its sales.")

    eg, rg = m.get("earnings_growth"), m.get("revenue_growth")
    if eg is not None and rg is not None:
        if eg > 0 and rg > 0:
            pts = 2 if (eg >= 10 or rg >= 10) else 1
            add("Growth · revenue and earnings", pts, f"Revenue grew {rg:+.1f}% and earnings grew {eg:+.1f}% from a year ago.")
        elif eg < 0 and rg < 0:
            add("Growth · revenue and earnings", -2, f"Revenue fell {rg:.1f}% and earnings fell {eg:.1f}% from a year ago.")
        elif eg < 0:
            add("Growth · revenue and earnings", -1, f"Revenue grew {rg:+.1f}%, but earnings fell {eg:.1f}% from a year ago.")
        else:
            add("Growth · revenue and earnings", 1, f"Earnings grew {eg:+.1f}%, but revenue fell {rg:.1f}% from a year ago.")

    dy = m.get("div_yield")
    if dy is not None:
        if dy >= 2:
            add("Dividend", 1, f"Dividend yield is {dy:.2f}%. The company pays a good cash dividend.")
        elif dy > 0:
            add("Dividend", 0, f"Dividend yield is {dy:.2f}%.")
        else:
            add("Dividend", 0, "The company pays no dividend.")

    de = m.get("debt_equity")
    if de is not None and not m.get("is_financial"):
        if de <= 1:
            add("Debt · debt to equity", 1, f"Debt is {de:.2f}× equity. The balance sheet has low debt.")
        elif de <= 2:
            add("Debt · debt to equity", 0, f"Debt is {de:.2f}× equity. The level is normal.")
        else:
            add("Debt · debt to equity", -1, f"Debt is {de:.2f}× equity. The company carries high debt.")
    return out


def fundamentals(ticker_id: str) -> dict:
    """Company fundamentals snapshot for one stock. Indices have none."""
    tinfo = find_ticker(ticker_id)
    ticker = tinfo["id"]
    if tinfo["kind"] != "stock":
        return {
            "available": False, "ticker": ticker,
            "reason": f"{ticker} is a market index. It has no company financials. "
                      "Type a stock code (for example BMRI or BBCA) to see fundamental data.",
        }
    symbol = tinfo["symbol"]
    now = time.time()
    with _FUND_LOCK:
        hit = _FUND_CACHE.get(symbol)
        if hit and now - hit[0] < _FUND_TTL:
            return hit[1]

    data = _fetch_quote_summary(symbol)
    sd = data.get("summaryDetail") or {}
    fd = data.get("financialData") or {}
    ks = data.get("defaultKeyStatistics") or {}
    pr = data.get("price") or {}
    ap = data.get("assetProfile") or {}
    cal = data.get("calendarEvents") or {}
    ex_div, ex_days = _event_date(cal.get("exDividendDate"))
    earn_node = (cal.get("earnings") or {}).get("earningsDate")
    earn, earn_days = (None, None)
    if isinstance(earn_node, list) and earn_node:
        earn, earn_days = _event_date(earn_node[0])

    sector = str(ap.get("sector") or "")
    industry = str(ap.get("industry") or "")
    is_financial = any(w in (sector + " " + industry).lower() for w in ("bank", "financial", "insurance"))

    def as_pct(v):
        return None if v is None else v * 100.0

    pe = _fnum(sd, "trailingPE")
    fpe = _fnum(sd, "forwardPE")
    pb = _fnum(ks, "priceToBook")
    eps = _fnum(ks, "trailingEps")
    bvps = _fnum(ks, "bookValue")
    roe = as_pct(_fnum(fd, "returnOnEquity"))
    roa = as_pct(_fnum(fd, "returnOnAssets"))
    margin = as_pct(_fnum(fd, "profitMargins"))
    rev_g = as_pct(_fnum(fd, "revenueGrowth"))
    earn_g = as_pct(_fnum(fd, "earningsGrowth"))
    dy = _fnum(sd, "dividendYield")
    if dy is not None:
        dy = dy if abs(dy) > 1.0 else dy * 100.0  # Yahoo gives a fraction (0.04 = 4%)
    payout = as_pct(_fnum(sd, "payoutRatio"))
    de_raw = _fnum(fd, "debtToEquity")
    de = de_raw / 100.0 if de_raw is not None else None  # Yahoo reports debt/equity in percent
    cr = _fnum(fd, "currentRatio")
    mcap = _fnum(pr, "marketCap") or _fnum(sd, "marketCap")
    revenue = _fnum(fd, "totalRevenue")
    net_income = _fnum(ks, "netIncomeToCommon") or _fnum(fd, "netIncome")
    beta = _fnum(sd, "beta")
    w52h = _fnum(sd, "fiftyTwoWeekHigh")
    w52l = _fnum(sd, "fiftyTwoWeekLow")

    price = _fnum(pr, "regularMarketPrice") or _fnum(sd, "regularMarketPrice")
    if price is None and eps is not None and pe is not None:
        price = eps * pe
    valuation = _fair_value(price, eps, bvps, roe, earn_g, w52l, w52h)

    rows: list[dict] = []

    def add(label: str, value: str, note: str = ""):
        rows.append({"label": label, "value": value, "note": note})

    add("Sector", sector or "–")
    add("Industry", industry or "–")
    add("Market cap", _money(mcap), "Share price × number of shares")
    add("P/E (trailing)", _times(pe), "Share price ÷ earnings per share, last 12 months")
    add("P/E (forward)", _times(fpe), "Share price ÷ expected earnings per share, next 12 months")
    add("Price to book", _times(pb), "Share price ÷ book value per share")
    add("EPS (trailing)", "–" if eps is None else f"Rp {eps:,.2f}", "Profit per share, last 12 months")
    add("Book value per share", "–" if bvps is None else f"Rp {bvps:,.2f}")
    add("ROE", _pct_txt(roe), "Return on equity: profit ÷ shareholders' equity")
    add("ROA", _pct_txt(roa), "Return on assets: profit ÷ total assets")
    add("Net profit margin", _pct_txt(margin), "Net profit ÷ revenue")
    add("Revenue growth", _pct_txt(rev_g, True), "Versus the same quarter a year ago")
    add("Earnings growth", _pct_txt(earn_g, True), "Versus the same quarter a year ago")
    add("Dividend yield", _pct_txt(dy, False) if dy is not None else "–", "Dividend per year ÷ share price")
    add("Payout ratio", _pct_txt(payout), "Part of profit paid out as dividend")
    add("Debt to equity", _times(de), "Total debt ÷ shareholders' equity" + (
        " (not meaningful for financial firms)" if is_financial else ""))
    add("Current ratio", _times(cr), "Short-term assets ÷ short-term debt")
    add("Total revenue (ttm)", _money(revenue))
    add("Net income (ttm)", _money(net_income))
    add("Beta", "–" if beta is None else f"{beta:,.2f}", "How much the price moves with the market (1 = same)")
    week52 = "–" if (w52l is None or w52h is None) else f"{_money(w52l)} – {_money(w52h)}"
    add("52-week range", week52)
    if valuation:
        add("Price now", _money(valuation["price"]))
        add(
            "Fair value (estimate)",
            _money(valuation["fair"]),
            "Middle of the simple estimates: " + valuation["estimates"],
        )
        add(
            "Fair value range",
            f'{_money(valuation["low"])} – {_money(valuation["high"])}',
            "Lowest and highest estimate. A wide range means the estimates disagree.",
        )
        add(
            "Price vs fair value",
            f'{valuation["diff_pct"]:+.1f}%  ({valuation["label"]})',
            "0% is exactly fair. Below -15% is undervalued, above +15% is overvalued.",
        )

    factors = _fund_factors({
        "pe": pe, "pb": pb, "roe": roe, "margin": margin,
        "earnings_growth": earn_g, "revenue_growth": rev_g,
        "div_yield": dy, "debt_equity": de, "is_financial": is_financial,
    })
    score = sum(f["points"] for f in factors)
    if not factors:
        label = "No data"
    elif score >= 4:
        label = "Strong"
    elif score >= 2:
        label = "Good"
    elif score >= 0:
        label = "Mixed"
    elif score >= -2:
        label = "Weak"
    else:
        label = "Very weak"
    pos = sorted([f for f in factors if f["points"] > 0], key=lambda f: -f["points"])
    neg = sorted([f for f in factors if f["points"] < 0], key=lambda f: f["points"])
    verdict = f"Fundamental score {score:+d}: {label.lower()}."
    if pos:
        verdict += " " + pos[0]["text"]
    if neg:
        verdict += " " + neg[0]["text"]
    if not factors:
        verdict = "Yahoo returned no usable fundamental numbers for this stock."
    if valuation:
        verdict += (
            f" Valuation: {valuation['label'].lower()}. Price {_money(valuation['price'])} is "
            f"{abs(valuation['diff_pct']):.0f}% {'below' if valuation['diff_pct'] < 0 else 'above'} "
            f"the fair value estimate of {_money(valuation['fair'])}."
        )

    near: list[str] = []
    if ex_days is not None and 0 <= ex_days <= 7:
        near.append(f"ex-dividend on {ex_div} ({ex_days} day{'s' if ex_days != 1 else ''} away)")
    if earn_days is not None and 0 <= earn_days <= 7:
        near.append(f"earnings on {earn} ({earn_days} day{'s' if earn_days != 1 else ''} away)")
    if near:
        events = {
            "near": True,
            "text": "Corporate action nearby: " + "; ".join(near) + ". The price can gap around this date.",
            "ex_dividend": ex_div, "ex_dividend_days": ex_days,
            "earnings": earn, "earnings_days": earn_days,
        }
    elif ex_div or earn:
        events = {
            "near": False, "text": "No dividend or earnings date in the next 7 days.",
            "ex_dividend": ex_div, "ex_dividend_days": ex_days,
            "earnings": earn, "earnings_days": earn_days,
        }
    else:
        events = {
            "near": False, "text": "No corporate action calendar for this stock.",
            "ex_dividend": None, "ex_dividend_days": None,
            "earnings": None, "earnings_days": None,
        }

    out = {
        "available": True,
        "ticker": ticker,
        "name": str(pr.get("longName") or pr.get("shortName") or ticker),
        "score": score,
        "label": label,
        "verdict": verdict,
        "valuation": valuation,
        "events": events,
        "factors": factors,
        "rows": rows,
        "source": "Yahoo Finance quoteSummary (free, may be delayed)",
        "note": (
            "Fundamentals are a snapshot for context. The fair value is a coarse estimate from "
            "EPS, book value, ROE and earnings growth, not a price target. "
            "The spot signal comes from price data only."
        ),
    }
    with _FUND_LOCK:
        _FUND_CACHE[symbol] = (time.time(), out)
    return out
