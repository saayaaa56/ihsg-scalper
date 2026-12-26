"""Factor study: which filter really helps the signal history after trading costs?

Run from this folder:  python study.py
It loads the same data and uses the same trade simulation and cost model as the app,
then compares the base score with variants that add a trend filter (EMA 50), an ADX
filter, a support/resistance breakout factor, strategy variants and exit settings.

This is a research helper. The app does not call it.
"""
from __future__ import annotations

import argparse
import sys

import numpy as np

import analysis as A

TICKERS = ["IHSG", "BMRI", "BBCA", "TLKM", "ANTM", "BBRI"]
TFS = ["5m", "15m", "1h", "1d"]
FEE, SLIP = A.DEFAULT_FEE_PCT, A.DEFAULT_SLIP_PCT

# Exit sweep settings. Change them from the command line, for example:
#   python study.py --targets 2,2.5,3 --stops 1.5
SWEEP_STOPS = (1.0, 1.5, 2.0)
SWEEP_TARGETS = (1.5, 2.0, 3.0)


def _labels(score, buy_ok=None, sell_ok=None, buy_at=3, sell_at=-3):
    buy = score >= buy_at
    sell = score <= sell_at
    if buy_ok is not None:
        buy = buy & buy_ok
    if sell_ok is not None:
        sell = sell & sell_ok
    out = np.where(buy, "BUY", np.where(sell, "SELL", "WAIT")).astype(object)
    out[~np.isfinite(score)] = None
    return out


def _cond(df, buy, sell, need):
    """Labels from boolean conditions; WAIT when no condition matches."""
    valid = np.ones(len(df), dtype=bool)
    for col in need:
        valid &= np.isfinite(df[col].to_numpy(float))
    buy = np.asarray(buy, dtype=bool) & valid
    sell = np.asarray(sell, dtype=bool) & valid
    return np.where(buy, "BUY", np.where(sell, "SELL", "WAIT")).astype(object), ~valid


def strategy_variants(df, kind="stock"):
    close = df["close"].to_numpy(float)
    score = df["score"].to_numpy(float)
    ema9 = df["ema9"].to_numpy(float)
    ema21 = df["ema21"].to_numpy(float)
    ema50 = df["ema50"].to_numpy(float)
    rsi = df["rsi"].to_numpy(float)
    hist = df["macd_hist"].to_numpy(float)
    hist_prev = np.roll(hist, 1); hist_prev[0] = np.nan
    bb_u = df["bb_upper"].to_numpy(float)
    bb_l = df["bb_lower"].to_numpy(float)
    adx = df["adx"].to_numpy(float)
    sr_h = df["sr_high"].to_numpy(float)
    sr_l = df["sr_low"].to_numpy(float)
    vol = df["volume"].to_numpy(float)
    vol_ma = df["vol_ma"].to_numpy(float)
    has_vol = bool(df["has_volume"].iloc[0])
    vol_ok = np.isfinite(vol_ma) & (vol_ma > 0) & (vol >= 1.5 * vol_ma) if has_vol else np.ones(len(df), bool)

    atr = df["atr"].to_numpy(float)
    cost_pct = 2.0 * FEE + 2.0 * SLIP + np.array([A.spread_cost(float(c), kind) / float(c) * 100.0 if c else 0.0 for c in close])
    target_pct = np.where(close > 0, A.TARGET_ATR * atr / close * 100.0, 0.0)
    cost_ok = np.isfinite(target_pct) & (target_pct >= cost_pct)
    cost_ok2 = np.isfinite(target_pct) & (target_pct >= 2.0 * cost_pct)

    trend_buy = close >= ema50
    trend_sell = close <= ema50
    adx20 = np.isfinite(adx) & (adx >= 20)
    adx25 = np.isfinite(adx) & (adx >= 25)
    brk_up = np.isfinite(sr_h) & (close > sr_h)
    brk_dn = np.isfinite(sr_l) & (close < sr_l)

    yield "base", "score >= 3 (current)", _labels(score)
    yield "trend", "base + EMA 50 trend direction", _labels(score, trend_buy, trend_sell)
    yield "adx20", "base + ADX >= 20", _labels(score, adx20, adx20)
    yield "adx25", "base + ADX >= 25", _labels(score, adx25, adx25)
    yield "sr2", "score + 2 on 20-bar breakout", _labels(score + 2.0 * brk_up - 2.0 * brk_dn)
    yield "trend_adx20", "EMA 50 trend + ADX >= 20", _labels(score, trend_buy & adx20, trend_sell & adx20)
    yield ("trend_adx20_sr2", "EMA 50 + ADX >= 20 + breakout +2",
           _labels(score + 2.0 * brk_up - 2.0 * brk_dn, trend_buy & adx20, trend_sell & adx20))
    yield "cost_ok", "base + target (2 ATR) covers cost", _labels(score, cost_ok, cost_ok)
    yield "cost_ok2", "base + target (2 ATR) >= 2x cost", _labels(score, cost_ok2, cost_ok2)

    # pure breakout: new 20-bar high / low
    lab, bad = _cond(df, brk_up, brk_dn, ["ema50"])
    yield "breakout", "close > 20-bar high (BUY) / < 20-bar low (SELL)", lab
    lab, _ = _cond(df, brk_up & trend_buy & adx20, brk_dn & trend_sell & adx20, ["ema50", "adx"])
    yield "brk_trend_adx", "breakout + EMA 50 trend + ADX >= 20", lab
    lab, _ = _cond(df, brk_up & trend_buy & adx20 & vol_ok, brk_dn & trend_sell & adx20 & vol_ok, ["ema50", "adx", "vol_ma"])
    yield "brk_trend_vol", "breakout + EMA 50 trend + volume >= 1.5x", lab

    # momentum: EMA 9 > 21 and MACD histogram positive and rising
    mom_buy = (ema9 > ema21) & (hist > 0) & (hist > hist_prev) & trend_buy
    mom_sell = (ema9 < ema21) & (hist < 0) & (hist < hist_prev) & trend_sell
    lab, bad = _cond(df, mom_buy, mom_sell, ["ema50", "macd_hist"])
    yield "momentum", "EMA 9 > 21 + MACD rising + EMA 50", lab

    # mean reversion: stretched below / above the band
    rev_buy = (rsi <= 30) | (close < bb_l)
    rev_sell = (rsi >= 70) | (close > bb_u)
    lab, _ = _cond(df, rev_buy, rev_sell, ["rsi", "bb_lower"])
    yield "reversion", "RSI <= 30 or close < lower band (mirror for SELL)", lab
    lab, _ = _cond(df, rev_buy & trend_buy, rev_sell & trend_sell, ["rsi", "bb_lower", "ema50"])
    yield "rev_in_trend", "reversion only in the EMA 50 trend direction", lab

    # pullback in a trend: price above EMA 50, EMA 9 above EMA 21, RSI cool
    lab, _ = _cond(df, trend_buy & (ema9 > ema21) & (rsi < 45), trend_sell & (ema9 < ema21) & (rsi > 55), ["ema50", "rsi"])
    yield "pullback", "trend up + RSI < 45 dip (mirror for SELL)", lab

    lab, _ = _cond(df, (hist > 0) & (hist_prev <= 0) & trend_buy, (hist < 0) & (hist_prev >= 0) & trend_sell, ["macd_hist", "ema50"])
    yield "macd_cross", "MACD histogram crosses zero + EMA 50 trend", lab


def _frames(tickers, tfs):
    """Load each dataset once, as (ticker, tf id, ticker info, timeframe, bars)."""
    out = []
    for t in tickers:
        for tf_id in tfs:
            try:
                tinfo = A.find_ticker(t)
                tf = A.find_timeframe(tf_id)
                df, _ = A.load_frame(tinfo["symbol"], tf)
            except Exception as exc:
                print(f"skip {t} {tf_id}: {exc}", file=sys.stderr)
                continue
            if df["score"].notna().sum() >= 60:
                out.append((t, tf_id, tinfo, tf, df))
    return out


def run(tickers=None, tfs=None, fee=FEE, slip=SLIP):
    all_trades, per = {}, {}
    for t, tf_id, tinfo, tf, df in _frames(tickers or TICKERS, tfs or TFS):
        kind = tinfo["kind"]
        intraday = tf["interval"] != "1d"
        for name, desc, labels in strategy_variants(df, kind):
            full = A.simulate_trades(df, labels, kind, tf["horizon"], intraday, fee, slip, max_rows=10**9)
            per.setdefault(name, {"desc": desc, "datasets": {}})
            per[name]["datasets"][(t, tf_id)] = full["stats"]
            bag = all_trades.setdefault(name, {"net": [], "gross": [], "cost": [], "wins": 0, "decided": 0, "closed": 0})
            for row in full["rows"]:
                if row["open"]:
                    continue
                bag["net"].append(row["net_pct"])
                bag["gross"].append(row["gross_pct"])
                bag["cost"].append(row["cost_pct"])
                bag["closed"] += 1
                if row["result_kind"] == "win":
                    bag["wins"] += 1
                if row["result_kind"] in ("win", "loss"):
                    bag["decided"] += 1
    return per, all_trades


def _summary(per, all_trades, names, keys=None, title=""):
    print(f"\n{title}")
    head = f"{'variant':<18}{'trades':>7}{'netWR':>7}{'avgGross':>10}{'avgCost':>9}{'avgNet':>8}{'sumNet':>9}{'ds+':>8}"
    print(head)
    print("-" * len(head))
    for name in names:
        ds = per[name]["datasets"]
        if keys is not None:
            ds = {k: v for k, v in ds.items() if k in keys}
        closed = [s for s in ds.values() if s.get("closed")]
        if not closed:
            continue
        w = sum(s["closed"] for s in closed)
        avg = lambda f: sum((s.get(f) or 0.0) * s["closed"] for s in closed) / w
        pos = sum(1 for s in closed if (s.get("avg_pct") or 0) > 0)
        print(f"{name:<18}{w:>7}{avg('win_rate'):>6.1f}%"
              f"{avg('avg_gross_pct'):>10.2f}{avg('avg_cost_pct'):>9.2f}{avg('avg_pct'):>8.2f}"
              f"{sum((s.get('avg_pct') or 0.0) * s['closed'] for s in closed):>9.1f}{pos:>5}/{len(closed):<2}")


def pass_share(df, kind, fee=FEE, slip=SLIP):
    """Share of BUY entries where the target is at least twice the cost filter's cost.

    The target is A.TARGET_ATR x ATR, so the caller sets that value first. This uses
    the same rule as the app, but counts every BUY entry, even one that fires while a
    trade is open. The app counts only the BUYs that would open a trade.
    """
    close = df["close"].to_numpy(float)
    atr = df["atr"].to_numpy(float)
    spread = np.array([A.spread_cost(float(c), kind) for c in close])
    with np.errstate(invalid="ignore", divide="ignore"):
        target = A.TARGET_ATR * atr / close * 100.0
        cost = 2.0 * (fee + slip) + spread / close * 100.0
    buy = df["label"].to_numpy(object) == "BUY"
    rises = buy & ~np.concatenate(([False], buy[:-1]))
    ok = np.isfinite(target) & (target >= 2.0 * cost)
    n = int(rises.sum())
    return float((rises & ok).sum()) / n if n else 0.0


def _sweep_exits(tickers=None, tfs=None, stops=SWEEP_STOPS, targets=SWEEP_TARGETS):
    """Try other stop / target / horizon settings for base and trend rules."""
    frames = _frames(tickers or TICKERS, tfs or TFS)
    old_stop, old_target = A.STOP_ATR, A.TARGET_ATR
    rows = []
    try:
        for stop_atr in stops:
            for target_atr in targets:
                if target_atr <= stop_atr:
                    continue
                A.STOP_ATR, A.TARGET_ATR = stop_atr, target_atr
                # Share of BUY entries the cost filter keeps at this target.
                share = np.mean([pass_share(df, tinfo["kind"]) for _, _, tinfo, _, df in frames]) * 100.0
                for rule in ("base", "trend_adx20"):
                    for hor_mult in (1, 2):
                        net, gross, cost, ds_net = [], [], [], {}
                        for t, tf_id, tinfo, tf, df in frames:
                            labels = dict((n, l) for n, _, l in strategy_variants(df, tinfo["kind"]))[rule]
                            hor = tf["horizon"] * hor_mult
                            full = A.simulate_trades(df, labels, tinfo["kind"], hor, tf["interval"] != "1d", FEE, SLIP, max_rows=10**9)
                            nets = [r["net_pct"] for r in full["rows"] if not r["open"]]
                            net += nets
                            gross += [r["gross_pct"] for r in full["rows"] if not r["open"]]
                            cost += [r["cost_pct"] for r in full["rows"] if not r["open"]]
                            ds_net[(t, tf_id)] = sum(nets) / len(nets) if nets else 0
                        if net:
                            rows.append((np.mean(net), np.mean(gross), np.mean(cost), len(net),
                                         f"{rule} stop{stop_atr} tgt{target_atr} horx{hor_mult}",
                                         sum(1 for v in ds_net.values() if v > 0), len(ds_net), share))
    finally:
        A.STOP_ATR, A.TARGET_ATR = old_stop, old_target
    rows.sort(reverse=True)
    print("\nExit setting sweep (pooled, all datasets):")
    print(f"{'setting':<36}{'trades':>7}{'avgGross':>10}{'avgCost':>9}{'avgNet':>8}{'ds+':>8}{'pass%':>7}")
    for avg_net, avg_g, avg_c, n, name, pos, cnt, share in rows[:15]:
        print(f"{name:<36}{n:>7}{avg_g:>10.2f}{avg_c:>9.2f}{avg_net:>8.2f}{pos:>5}/{cnt:<2}{share:>7.1f}")
    print("pass% is the share of BUY entries whose target is at least twice the cost.")


# Walk-forward check: run a rule on each part of the record, oldest part first.
# The idea: if the edge is real, it shows up in the early bars and in the late bars.
WF_RULES = ("base", "trend_adx20")


def _slice_stats(df, labels, kind, horizon, intraday, lo, hi, fee=FEE, slip=SLIP):
    """Trades and stats for one slice of the bars, lo up to hi (hi not included).

    Trades that would close after hi stay open in this slice, so they are left out.
    That keeps the early slice blind to the later bars. The raw net of every closed
    trade is kept too, so slices can be pooled without rounding drift.
    """
    part = df.iloc[lo:hi]
    res = A.simulate_trades(part, labels[lo:hi], kind, horizon, intraday, fee, slip, max_rows=10**9)
    st = res["stats"]
    st["nets"] = [r["net_pct"] for r in res["rows"] if not r["open"]]
    st["from"] = A.fmt_time_short(df["time"].iloc[lo], intraday)
    st["to"] = A.fmt_time_short(df["time"].iloc[hi - 1], intraday)
    return st


def walk_forward(df, rule, kind, horizon, intraday, folds=2, fee=FEE, slip=SLIP):
    """Stats for one named rule on each of folds equal parts of the bars."""
    labels = dict((n, l) for n, _, l in strategy_variants(df, kind))[rule]
    return walk_forward_labels(df, labels, kind, horizon, intraday, folds, fee, slip)


def walk_forward_labels(df, labels, kind, horizon, intraday, folds=2, fee=FEE, slip=SLIP):
    """Stats for one label series on each of folds equal parts of the bars.

    The parts start where the score first has a value, so each part has a warm-up
    behind it. Returns an empty list when the bars are too few to split.
    """
    valid = np.flatnonzero(df["score"].notna().to_numpy())
    lo = int(valid[0]) if len(valid) else 0
    n = len(df) - lo
    if folds < 2 or n < (horizon + 1) * folds:
        return []
    edges = [lo + round(n * k / folds) for k in range(folds)] + [len(df)]
    out = []
    for a, b in zip(edges, edges[1:]):
        if b - a < horizon + 1:
            return []
        out.append(_slice_stats(df, labels, kind, horizon, intraday, a, b, fee, slip))
    return out


def _walk_forward(tickers=None, tfs=None, folds=2):
    """Print the walk-forward check: does the edge hold in the early and the late bars?"""
    frames = _frames(tickers or TICKERS, tfs or TFS)
    head = f"{'dataset':<12}{'rule':<14}" + "".join(f"{'net' + str(k + 1):>8}{'trd' + str(k + 1):>7}" for k in range(folds)) + f"{'same':>7}"
    print(f"\nWalk-forward check ({folds} parts of the record, oldest first, horizon in bars per timeframe):")
    print(head)
    print("-" * len(head))
    kept = total = 0
    for t, tf_id, tinfo, tf, df in frames:
        for rule in WF_RULES:
            parts = walk_forward(df, rule, tinfo["kind"], tf["horizon"], tf["interval"] != "1d", folds)
            if not parts:
                continue
            nets = [p["avg_pct"] for p in parts]
            total += 1
            # Same means: every part had trades and the average net stayed on one side of zero.
            known = [v for v in nets if v is not None]
            same = len(known) == folds and (all(v > 0 for v in known) or all(v < 0 for v in known))
            kept += 1 if same and known and all(v > 0 for v in known) else 0
            cells = ""
            for p in parts:
                net_txt = "-" if p["avg_pct"] is None else format(p["avg_pct"], ".2f")
                cells += format(net_txt, ">8") + format(p["closed"], ">7")
            print(format(t + " " + tf_id, "<12") + format(rule, "<14") + cells + format("yes" if same else "no", ">7"))
    print("net = average net % per trade after costs. trd = closed trades.")
    print("same = yes when every part had trades and the average net kept the same sign. A few trades in a part say little.")
    print(f"Average net stayed above zero in every part for {kept} of {total} dataset-rule rows.")


# Threshold sensitivity: is +3 the right BUY cut? Each cut runs on every dataset and
# the trades are pooled, then split by the walk-forward parts. Stop and target stay as
# the app has them (A.STOP_ATR, A.TARGET_ATR), and SELL stays an exit label only.
THRESHOLDS = (2, 3, 4)


def _avg_cell(nets):
    """Net average and trade count, as table cells. A dash when there are no trades."""
    return format("-" if not nets else format(float(np.mean(nets)), ".2f"), ">9") + format(len(nets), ">8")


def _thresholds(tickers=None, tfs=None, folds=2):
    """BUY at +2, +3 and +4, pooled over the tickers and timeframes, early and late bars."""
    frames = _frames(tickers or TICKERS, tfs or TFS)
    head = (f"{'buy at':<8}{'all net':>9}{'all trd':>8}"
            + "".join(f"{'net' + str(k + 1):>9}{'trd' + str(k + 1):>8}" for k in range(folds))
            + f"{'holds':>7}")
    print(f"\nThreshold sensitivity ({folds} parts of the record, oldest first, pooled over "
          f"{len(frames)} datasets, stop {A.STOP_ATR} ATR, target {A.TARGET_ATR} ATR):")
    print(head)
    print("-" * len(head))
    held = 0
    for thr in THRESHOLDS:
        all_nets, parts = [], [[] for _ in range(folds)]
        for t, tf_id, tinfo, tf, df in frames:
            kind, intraday = tinfo["kind"], tf["interval"] != "1d"
            labels = _labels(df["score"].to_numpy(float), buy_at=thr, sell_at=-thr)
            full = A.simulate_trades(df, labels, kind, tf["horizon"], intraday, FEE, SLIP, max_rows=10**9)
            all_nets += [r["net_pct"] for r in full["rows"] if not r["open"]]
            for part, fold in zip(parts, walk_forward_labels(df, labels, kind, tf["horizon"], intraday, folds)):
                part += fold["nets"]
        ok = all(part and np.mean(part) > 0 for part in parts)
        held += 1 if ok else 0
        cells = _avg_cell(all_nets) + "".join(_avg_cell(part) for part in parts)
        print(format(f"+{thr}", "<8") + cells + format("yes" if ok else "no", ">7"))
    print("all = every dataset together on the full record. net = average net % per trade after costs, trd = closed trades.")
    print("holds = yes when the pooled average net stayed above zero in every part. Few trades in a part say little.")
    print(f"Above zero in every part for {held} of {len(THRESHOLDS)} BUY thresholds.")


def _floats(text, default):
    """Read a comma separated list of numbers, or keep the default."""
    if not text:
        return default
    return tuple(float(v) for v in text.replace(" ", "").split(",") if v)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Factor study for the IHSG spot signal.")
    parser.add_argument("--targets", help="target in ATR units, comma separated (default 1.5,2,3)")
    parser.add_argument("--stops", help="stop in ATR units, comma separated (default 1,1.5,2)")
    parser.add_argument("--folds", type=int, default=2, help="parts of the record for the walk-forward check (default 2)")
    parser.add_argument("--walk-only", action="store_true", help="run only the walk-forward check")
    parser.add_argument("--thresh-only", action="store_true", help="run only the threshold sensitivity check")
    args = parser.parse_args(argv)
    stops = _floats(args.stops, SWEEP_STOPS)
    targets = _floats(args.targets, SWEEP_TARGETS)
    folds = max(2, args.folds)
    if args.walk_only:
        _walk_forward(folds=folds)
        return
    if args.thresh_only:
        _thresholds(folds=folds)
        return
    per, all_trades = run()
    names = list(per.keys())
    print(f"\nCosts per trade: fee {FEE}% x2 + slippage {SLIP}% x2 + spread.")
    _summary(per, all_trades, names, title="All datasets (6 tickers x 4 timeframes)")
    intraday_keys = {k for k in per["base"]["datasets"] if k[1] != "1d"}
    _summary(per, all_trades, names, intraday_keys, title="Intraday only (5m, 15m, 1h)")
    daily_keys = {k for k in per["base"]["datasets"] if k[1] == "1d"}
    _summary(per, all_trades, names, daily_keys, title="Daily only (1d)")

    print("\nPer dataset, avg net % per trade (main variants):")
    main_names = ["base", "trend", "adx20", "sr2", "trend_adx20", "cost_ok", "cost_ok2", "reversion"]
    print(f"{'dataset':<12}" + "".join(f"{n[:11]:>12}" for n in main_names))
    for key in sorted(per["base"]["datasets"].keys()):
        line = f"{key[0] + ' ' + key[1]:<12}"
        for n in main_names:
            v = per[n]["datasets"].get(key, {}).get("avg_pct")
            line += f"{('-' if v is None else f'{v:.2f}'):>12}"
        print(line)

    _sweep_exits(stops=stops, targets=targets)
    _walk_forward(folds=folds)
    _thresholds(folds=folds)


if __name__ == "__main__":
    main()
