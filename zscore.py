#!/usr/bin/env python3
"""The z-score of one coin on one UTC day.

Reads the headlines parquet, builds the coin's daily index for every day (mean score of the pairs about
the coin, days with at least MIN_HEADLINES pairs, pairs ingested by the formation), takes the previous
Z_WINDOW counted days strictly before the day, and prints mu, sigma (ddof=1), z and the whole window.

usage: python3 zscore.py --headlines headlines_2026-02_2026-04.parquet --coin BTC --day 2026-03-13
"""

import argparse
import json
import sys

import pandas as pd

MIN_HEADLINES = 3   # the day counts for the coin when it has at least this many pairs
Z_WINDOW = 30       # z uses the coin's previous 30 counted days (observed days, not calendar days)
Z_MIN_DAYS = 20     # z is defined once 20 such days exist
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


def headline_coin_pairs(heads):
    """A headline about three coins is three pairs, each with the headline's score for that coin."""
    pairs = heads.explode("coins").rename(columns={"coins": "coin"})
    pairs["day"] = pairs.published_at.dt.floor("D")   # the UTC day of publication
    return pairs


def counted_days(pairs, coin, as_of):
    """day -> (n, I) for the coin, over the pairs ingested by as_of, days with at least MIN_HEADLINES pairs."""
    p = pairs[(pairs.coin == coin) & (pairs.ingested_at <= as_of)]
    grouped = p.groupby("day").score.agg(["count", "mean"])
    return {day: (int(r["count"]), float(r["mean"])) for day, r in grouped.iterrows() if r["count"] >= MIN_HEADLINES}


def zscore(index_of_coin, day):
    """z of the day against the coin's previous Z_WINDOW counted days, strictly before the day."""
    if day not in index_of_coin:
        return None, "the day itself does not count (fewer than MIN_HEADLINES pairs)"
    history = sorted(d for d in index_of_coin if d < day)[-Z_WINDOW:]
    if len(history) < Z_MIN_DAYS:
        return None, f"only {len(history)} counted days before the day, {Z_MIN_DAYS} needed"
    values = pd.Series([index_of_coin[d][1] for d in history])
    mu, sigma = float(values.mean()), float(values.std(ddof=1))
    if not sigma > 0:
        return None, "sigma is zero"
    n, index = index_of_coin[day]
    return {
        "index": index, "n": n, "mu": mu, "sigma": sigma, "z": (index - mu) / sigma,
        "history_days": len(history),
        "history": [{"day": d.date().isoformat(), "index": index_of_coin[d][1], "n": index_of_coin[d][0]} for d in history],
    }, None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--headlines", required=True)
    ap.add_argument("--coin", default="BTC")
    ap.add_argument("--day", default="2026-03-13", help="UTC day of the index; the formation is the next midnight")
    args = ap.parse_args()

    pairs = headline_coin_pairs(load_headlines(args.headlines))
    day = pd.Timestamp(args.day, tz="UTC").floor("D")
    coin = args.coin.upper()
    formation = day + DAY
    result, why = zscore(counted_days(pairs, coin, as_of=formation), day)
    output = {
        "coin": coin, "day": day.date().isoformat(), "formation_utc": formation.isoformat(),
        "rule": f"z = (index - mu) / sigma; mu and sigma (ddof=1) over the previous {Z_WINDOW} counted days "
                f"strictly before the day; defined once {Z_MIN_DAYS} counted days exist",
    }
    output.update(result if result else {"z": None, "why": why})
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
