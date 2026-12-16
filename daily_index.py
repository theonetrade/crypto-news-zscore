#!/usr/bin/env python3
"""The news index of one coin on one UTC day.

Reads the headlines parquet, takes the headline x coin pairs about the coin published on the day and
already in the database by the formation (midnight UTC at the end of the day), and prints their count,
their mean score (the index I) and the headlines behind it.

usage: python3 daily_index.py --headlines headlines_2026-02_2026-04.parquet --coin BTC --day 2026-03-13
"""

import argparse
import json
import sys

import pandas as pd

MIN_HEADLINES = 3   # the day counts for the coin when it has at least this many pairs
DAY = pd.Timedelta(days=1)


def load_headlines(path):
    """One row per headline: published_at, ingested_at (UTC), coins (list), score in [-1, 1], headline."""
    heads = pd.read_parquet(path)
    missing = {"published_at", "ingested_at", "coins", "score"} - set(heads.columns)
    if missing:
        raise SystemExit(f"headlines file lacks columns: {sorted(missing)}")
    heads = heads.copy()
    heads["published_at"] = pd.to_datetime(heads["published_at"], utc=True)
    heads["ingested_at"] = pd.to_datetime(heads["ingested_at"], utc=True)
    if "headline" not in heads.columns:
        heads["headline"] = ""
    return heads


def headline_coin_pairs(heads):
    """A headline about three coins is three pairs, each with the headline's score for that coin."""
    pairs = heads.explode("coins").rename(columns={"coins": "coin"})
    pairs["day"] = pairs.published_at.dt.floor("D")   # the UTC day of publication
    return pairs


def daily_index(pairs, coin, day):
    """The index of the coin on the day from the pairs ingested by the formation."""
    formation = day + DAY
    on_day = pairs[(pairs.coin == coin) & (pairs.day == day)]
    counted = on_day[on_day.ingested_at <= formation]
    by_score = counted.sort_values("score", ascending=False)
    return {
        "coin": coin,
        "day": day.date().isoformat(),
        "formation_utc": formation.isoformat(),
        "pairs_published": len(on_day),
        "pairs_ingested_by_formation": len(counted),
        "index": float(counted.score.mean()) if len(counted) else None,
        "day_counts": len(counted) >= MIN_HEADLINES,
        "most_positive": [{"score": float(r.score), "headline": str(r.headline)[:120]} for r in by_score.head(3).itertuples()],
        "most_negative": [{"score": float(r.score), "headline": str(r.headline)[:120]} for r in by_score.tail(2).itertuples()],
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--headlines", required=True)
    ap.add_argument("--coin", default="BTC")
    ap.add_argument("--day", default="2026-03-13", help="UTC day of the index; the formation is the next midnight")
    args = ap.parse_args()

    pairs = headline_coin_pairs(load_headlines(args.headlines))
    day = pd.Timestamp(args.day, tz="UTC").floor("D")
    result = daily_index(pairs, args.coin.upper(), day)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
