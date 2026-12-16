#!/usr/bin/env python3
"""Does z carry information? The backtest re-run on a scrambled z.

Builds the z of every coin at every midnight of the sample, runs the book once on the real z and then
many times on two placebos: (1) the z values of each day handed to random coins of the same day, and
(2) each coin's whole z series shifted in time by its own random offset of at least Z_WINDOW formations.
Prints the real book's cumulative net return against the distribution of the placebo books and the
share of placebo books that did at least as well (the p-value).

usage: python3 placebo.py --headlines headlines_2026-02_2026-04.parquet --prices prices_1h.parquet [--draws 300] [--fee-bps 10]
"""

import argparse
import json
import math
import random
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


def z_panel(pairs, px, universe, formations):
    """For every formation: {coin -> z} over the coins with a z and a price at that midnight."""
    panel = []
    for e in formations:
        index_by_coin = daily_index(pairs, as_of=e)
        cross = {}
        for coin in universe:
            z = zscore(index_by_coin.get(coin, {}), e - DAY)
            if z is not None and e in px.index and not pd.isna(px.at[e, universe[coin]]):
                cross[coin] = z
        panel.append(cross)
    return panel


def run_book(panel, formations, px, universe, fee_bps):
    """The same book as backtest.py on a given z panel; returns the cumulative net return in %."""
    def price(coin, t):
        return float(px.at[t, universe[coin]])

    L, S, last_ranked, prev_w, net = set(), set(), {}, {}, 0.0
    for number, e in enumerate(formations, start=1):
        cross = panel[number - 1]
        if len(cross) >= MIN_COINS:
            ranked = [c for c, _ in sorted(cross.items(), key=lambda kv: (-kv[1], kv[0]))]
            n = len(ranked)
            top, bottom = set(ranked[: math.ceil(n / 3)]), set(ranked[n - n // 3:])
            for c in ranked:
                last_ranked[c] = number
            L = {c for c in L if c not in cross or c in top} | top
            S = {c for c in S if c not in cross or c in bottom} | bottom
        for c in list(L | S):
            if number - last_ranked.get(c, number) > STALE_FORMATIONS:
                L.discard(c)
                S.discard(c)
        w = {}
        if L and S:
            w.update({c: 1 / len(L) for c in L})
            w.update({c: -1 / len(S) for c in S})
        gross = sum(wc * math.log(price(c, e + DAY) / price(c, e)) for c, wc in w.items() if e + DAY in px.index)
        turnover = sum(abs(w.get(c, 0.0) - prev_w.get(c, 0.0)) for c in set(w) | set(prev_w))
        prev_w = w
        net += gross - turnover * fee_bps / 1e4
    return net * 100


def shuffled_within_day(panel, rng):
    """The same z values on the same day, handed to the wrong coins."""
    out = []
    for cross in panel:
        coins, values = list(cross), list(cross.values())
        rng.shuffle(values)
        out.append(dict(zip(coins, values)))
    return out


def shifted_in_time(panel, universe, rng):
    """Each coin keeps its own z series, moved off its days by a random offset of at least Z_WINDOW."""
    n = len(panel)
    out = [dict() for _ in panel]
    for coin in universe:
        series = [cross.get(coin) for cross in panel]
        k = rng.randint(Z_WINDOW, n - Z_WINDOW)
        for i in range(n):
            z = series[(i + k) % n]
            if z is not None:
                out[i][coin] = z
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--headlines", required=True)
    ap.add_argument("--prices", required=True)
    ap.add_argument("--draws", type=int, default=300)
    ap.add_argument("--fee-bps", type=float, default=10.0)
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()

    px, universe = load_prices(args.prices)
    pairs = headline_coin_pairs(load_headlines(args.headlines), universe)
    end = px.index.max().floor("D")
    formations = list(pd.date_range(pairs.day.min() + DAY, end, freq="D", tz="UTC"))
    print(f"building the z panel over {len(formations)} formations ...", file=sys.stderr)
    panel = z_panel(pairs, px, universe, formations)
    actual = run_book(panel, formations, px, universe, args.fee_bps)
    rng = random.Random(args.seed)
    output = {"actual_cumulative_net_pct": round(actual, 2), "draws": args.draws, "fee_bps_per_side": args.fee_bps, "placebos": {}}
    for name, make in (("shuffled_within_day", lambda: shuffled_within_day(panel, rng)),
                       ("shifted_in_time", lambda: shifted_in_time(panel, universe, rng))):
        print(f"{name}: {args.draws} draws ...", file=sys.stderr)
        results = sorted(run_book(make(), formations, px, universe, args.fee_bps) for _ in range(args.draws))
        q = lambda f: results[min(len(results) - 1, int(f * len(results)))]
        output["placebos"][name] = {
            "median_pct": round(q(0.5), 2), "pct_95": round(q(0.95), 2), "pct_99": round(q(0.99), 2),
            "max_pct": round(results[-1], 2),
            "p_value": round(sum(r >= actual for r in results) / len(results), 3),
        }
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
