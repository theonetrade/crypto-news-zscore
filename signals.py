#!/usr/bin/env python3
"""The signals of one formation: which coins go long and which go short at a given midnight UTC.

Reads the headlines and the hourly prices, computes the z of every coin that has a price at the
formation, ranks the coins by z (descending, ties by name) and marks the top third long and the bottom
third short. With fewer than MIN_COINS coins the formation gives no signals.

usage: python3 signals.py --headlines headlines_2026-02_2026-04.parquet --prices prices_1h.parquet --day 2026-03-13
"""

import argparse
import json
import math
import re
import sys

import pandas as pd

MIN_HEADLINES = 3   # the day counts for the coin when it has at least this many pairs
Z_WINDOW = 30       # z uses the coin's previous 30 counted days (observed days, not calendar days)
Z_MIN_DAYS = 20     # z is defined once 20 such days exist
MIN_COINS = 8       # the formation ranks only with at least 8 coins that have a z and a price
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
    n, index = index_of_coin[day]
    return {"z": (index - mu) / sigma, "index": index, "n": n, "mu": mu, "sigma": sigma}


def signals(pairs, px, universe, day):
    """The cross-section at the formation (midnight UTC at the end of the day) and the two groups."""
    formation = day + DAY
    index_by_coin = daily_index(pairs, as_of=formation)
    cross = {}
    for coin in universe:
        r = zscore(index_by_coin.get(coin, {}), day)
        has_price = formation in px.index and not pd.isna(px.at[formation, universe[coin]])
        if r is not None and has_price:
            cross[coin] = r
    ranked = sorted(cross.items(), key=lambda kv: (-kv[1]["z"], kv[0]))
    n = len(ranked)
    is_sorted = n >= MIN_COINS
    top_size, bottom_size = (math.ceil(n / 3), n // 3) if is_sorted else (0, 0)
    rows = []
    for rank, (coin, r) in enumerate(ranked, start=1):
        side = "long" if rank <= top_size else "short" if rank > n - bottom_size else "none"
        rows.append({"rank": rank, "coin": coin, "side": side, **r,
                     "price_at_formation": float(px.at[formation, universe[coin]])})
    return {
        "index_day": day.date().isoformat(), "formation_utc": formation.isoformat(),
        "rule": "rank by z descending, ties by name; top ceil(n/3) long, bottom floor(n/3) short, no sign filter",
        "coins_with_z": n, "sorted": is_sorted, "top_size": top_size, "bottom_size": bottom_size,
        "long": [r["coin"] for r in rows if r["side"] == "long"],
        "short": [r["coin"] for r in rows if r["side"] == "short"],
        "cross_section": rows,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--headlines", required=True)
    ap.add_argument("--prices", required=True)
    ap.add_argument("--day", default="2026-03-13", help="UTC day of the index; the formation is the next midnight")
    args = ap.parse_args()

    px, universe = load_prices(args.prices)
    pairs = headline_coin_pairs(load_headlines(args.headlines), universe)
    day = pd.Timestamp(args.day, tz="UTC").floor("D")
    print(json.dumps(signals(pairs, px, universe, day), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
