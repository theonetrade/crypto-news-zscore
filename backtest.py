#!/usr/bin/env python3
"""The backtest: the signals of every midnight of the sample, the positions they open and close, and the
book's return on the hourly closes.

Every midnight UTC the coins are ranked by z (the index as it was ingested by then); the top third is
held long and the bottom third short until the coin is ranked out of its third or goes STALE_FORMATIONS
formations without a ranking. Entries and exits are at the close printed at the formation's midnight.
The book is one unit of capital a leg with equal weights within the leg; fees are FEE_BPS a side on
every weight change. Prints the summary as JSON; --out writes every position to a CSV.

usage: python3 backtest.py --headlines headlines_2026-02_2026-04.parquet --prices prices_1h.parquet [--fee-bps 10] [--out positions.csv]
"""

import argparse
import json
import math
import re
import sys

import pandas as pd

MIN_HEADLINES = 3       # the day counts for the coin when it has at least this many pairs
Z_WINDOW = 30           # z uses the coin's previous 30 counted days (observed days, not calendar days)
Z_MIN_DAYS = 20         # z is defined once 20 such days exist
MIN_COINS = 8           # the formation ranks only with at least 8 coins that have a z and a price
STALE_FORMATIONS = 7    # a held coin leaves the book after 7 formations without a ranking
DAY = pd.Timedelta(days=1)


def load_headlines(path):
    """One row per headline: published_at, ingested_at (UTC), coins (list), score in [-1, 1]."""
    heads = pd.read_parquet(path)
    missing = {"published_at", "ingested_at", "coins", "score"} - set(heads.columns)
    if missing:
        raise SystemExit(f"headlines file lacks columns: {sorted(missing)}")
    heads = heads.copy()
    heads["published_at"] = pd.to_datetime(heads["published_at"], utc=True)
    heads["ingested_at"] = pd.to_datetime(heads["ingested_at"], utc=True)
    return heads


def ticker(symbol):
    """BTCUSDT -> BTC: the coin tag the headlines use."""
    return re.sub(r"-?(USDT|USDC|USD|BUSD)$", "", symbol, flags=re.I).upper()


def load_prices(path):
    """Hourly closes as a table (ts x symbol) and the universe as {ticker: symbol}."""
    prices = pd.read_parquet(path)
    missing = {"ts", "symbol", "close"} - set(prices.columns)
    if missing:
        raise SystemExit(f"prices file lacks columns: {sorted(missing)}")
    prices = prices.copy()
    prices["ts"] = pd.to_datetime(prices["ts"], utc=True)
    px = prices.pivot(index="ts", columns="symbol", values="close").sort_index()
    return px, {ticker(s): s for s in px.columns}


def headline_coin_pairs(heads, universe):
    """A headline about three coins is three pairs; only coins with a price series are kept."""
    pairs = heads.explode("coins").rename(columns={"coins": "coin"})
    pairs = pairs[pairs.coin.isin(universe)].copy()
    pairs["day"] = pairs.published_at.dt.floor("D")   # the UTC day of publication
    return pairs


def daily_index(pairs, as_of):
    """coin -> {day -> (n, I)} over the pairs ingested by as_of, days with at least MIN_HEADLINES pairs."""
    p = pairs[pairs.ingested_at <= as_of]
    grouped = p.groupby(["coin", "day"]).score.agg(["count", "mean"])
    out = {}
    for (coin, day), r in grouped.iterrows():
        if r["count"] >= MIN_HEADLINES:
            out.setdefault(coin, {})[day] = (int(r["count"]), float(r["mean"]))
    return out


def zscore(index_of_coin, day):
    """z of the day against the coin's previous Z_WINDOW counted days, strictly before the day."""
    if day not in index_of_coin:
        return None
    history = sorted(d for d in index_of_coin if d < day)[-Z_WINDOW:]
    if len(history) < Z_MIN_DAYS:
        return None
    values = pd.Series([index_of_coin[d][1] for d in history])
    mu, sigma = float(values.mean()), float(values.std(ddof=1))
    if not sigma > 0:
        return None
    return (index_of_coin[day][1] - mu) / sigma


def signals(pairs, px, universe, formation):
    """The coins ranked at the formation: (ranked coins, top third, bottom third); empty when unsorted."""
    day = formation - DAY
    index_by_coin = daily_index(pairs, as_of=formation)
    cross = {}
    for coin in universe:
        z = zscore(index_by_coin.get(coin, {}), day)
        if z is not None and formation in px.index and not pd.isna(px.at[formation, universe[coin]]):
            cross[coin] = z
    if len(cross) < MIN_COINS:
        return set(), set(), set()
    ranked = [c for c, _ in sorted(cross.items(), key=lambda kv: (-kv[1], kv[0]))]
    n = len(ranked)
    return set(ranked), set(ranked[: math.ceil(n / 3)]), set(ranked[n - n // 3:])


def backtest(pairs, px, universe, fee_bps):
    """The book over the whole sample; returns (summary, positions, daily rows)."""
    def price(coin, t):
        return float(px.at[t, universe[coin]])

    end = px.index.max().floor("D")
    formations = pd.date_range(pairs.day.min() + DAY, end, freq="D", tz="UTC")
    L, S = set(), set()            # the legs
    last_ranked = {}               # coin -> number of the formation that last ranked it
    open_positions = {}            # coin -> position
    positions, daily, prev_w = [], [], {}

    def close(coin, pos, t, at_end=False):
        sign = 1 if pos["side"] == "long" else -1
        positions.append({"coin": coin, "side": pos["side"], "open": pos["open"], "open_px": pos["open_px"],
                          "close": t, "close_px": price(coin, t),
                          "log_ret_bps": sign * math.log(price(coin, t) / pos["open_px"]) * 1e4,
                          "hold_days": (t - pos["open"]) / DAY, "open_at_end": at_end})

    for number, e in enumerate(formations, start=1):
        ranked, top, bottom = signals(pairs, px, universe, e)
        if ranked:
            for c in ranked:
                last_ranked[c] = number
            L = {c for c in L if c not in ranked or c in top} | top          # ranked out of the top third: exit
            S = {c for c in S if c not in ranked or c in bottom} | bottom    # ranked out of the bottom third: exit
        for c in list(L | S):
            if number - last_ranked.get(c, number) > STALE_FORMATIONS:
                L.discard(c)
                S.discard(c)
        for c, pos in list(open_positions.items()):
            if (pos["side"] == "long" and c not in L) or (pos["side"] == "short" and c not in S):
                close(c, pos, e)
                del open_positions[c]
        for c in L:
            open_positions.setdefault(c, {"side": "long", "open": e, "open_px": price(c, e)})
        for c in S:
            open_positions.setdefault(c, {"side": "short", "open": e, "open_px": price(c, e)})
        # the book's return over the next day: one unit a leg, equal weights within the leg
        w = {}
        if L and S:
            w.update({c: 1 / len(L) for c in L})
            w.update({c: -1 / len(S) for c in S})
        gross = sum(wc * math.log(price(c, e + DAY) / price(c, e)) for c, wc in w.items() if e + DAY in px.index)
        turnover = sum(abs(w.get(c, 0.0) - prev_w.get(c, 0.0)) for c in set(w) | set(prev_w))
        prev_w = w
        daily.append({"formation": e.isoformat(), "ranked": bool(ranked), "long": len(L), "short": len(S),
                      "gross_bps": gross * 1e4, "turnover": turnover, "net_bps": gross * 1e4 - turnover * fee_bps})
    for c, pos in open_positions.items():
        close(c, pos, end, at_end=True)

    dd = pd.DataFrame(daily)
    td = pd.DataFrame(positions)
    with_book = dd[(dd["long"] > 0) & (dd["short"] > 0)]
    gross, turnover = float(dd.gross_bps.mean()), float(dd.turnover.mean())
    summary = {
        "formations": len(dd),
        "ranked_formations": int(dd.ranked.sum()),
        "first_ranked_formation": dd[dd.ranked].formation.min(),
        "days_with_a_book": len(with_book),
        "coins_long_mean": round(float(with_book["long"].mean()), 1),
        "coins_short_mean": round(float(with_book["short"].mean()), 1),
        "positions": len(td),
        "positions_long": int((td.side == "long").sum()),
        "positions_short": int((td.side == "short").sum()),
        "mean_hold_days": round(float(td.hold_days.mean()), 2),
        "mean_log_return_bps": round(float(td.log_ret_bps.mean()), 1),
        "mean_log_return_bps_net": round(float(td.log_ret_bps.mean()) - 2 * fee_bps, 1),
        "hit_rate": round(float((td.log_ret_bps > 0).mean()), 2),
        "book_gross_bps_per_day": round(gross, 1),
        "turnover_per_day": round(turnover, 2),
        "break_even_fee_bps": round(gross / turnover, 1),
        "book_net_bps_per_day": round(float(dd.net_bps.mean()), 1),
        "book_cumulative_net_pct": round(float(dd.net_bps.sum()) / 100, 2),
        "fee_bps_per_side": fee_bps,
    }
    return summary, td, dd


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--headlines", required=True)
    ap.add_argument("--prices", required=True)
    ap.add_argument("--fee-bps", type=float, default=10.0, help="fee per side")
    ap.add_argument("--out", help="write every position to this CSV (and the daily rows to <out>_daily.csv)")
    args = ap.parse_args()

    px, universe = load_prices(args.prices)
    pairs = headline_coin_pairs(load_headlines(args.headlines), universe)
    print(f"{len(pairs)} headline x coin pairs on {len(universe)} coins, {pairs.day.min().date()} .. {pairs.day.max().date()}; "
          f"prices {px.index.min()} .. {px.index.max()}", file=sys.stderr)
    summary, positions, daily = backtest(pairs, px, universe, args.fee_bps)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if args.out:
        positions.sort_values(["open", "coin"]).to_csv(args.out, index=False)
        daily.to_csv(args.out.replace(".csv", "_daily.csv"), index=False)
        print(f"positions written to {args.out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
