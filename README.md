<p align="center">
  <img src="./assets/images/logo.png" height="115px" alt="crypto-news-zscore" />
</p>

<p align="center">
  <strong>News tone as a cross-sectional crypto signal</strong><br>
  A daily news index per coin, its z-score, a long/short book and a placebo test.<br>
  Five scripts, two parquet files, no API key.
</p>

## Why

A crypto headline mostly describes a move that has already happened: the price went up, then the
press wrote that it went up. But a weak drift in the same direction remains for a day or two after
publication, as the market finishes pricing the news. That remainder is the edge this repository
measures. It is small against the daily volatility of a coin, so it can only be collected on
average, across many coins and many days, in a book that is long the coins with unusually good news
and short the coins with unusually bad news.

The repository builds that book step by step, one script per step, and ends with a placebo test
that asks whether the news carries information at all. Runs offline on two parquet files

## What is inside

Five scripts. Each one does one thing and depends on nobody: the loading and the computation are
repeated in every file so that a file reads on its own. All of them read the parquet files from
this folder, print JSON to stdout and notes to stderr.

| Script | What it prints | Reads |
|---|---|---|
| `daily_index.py` | The index of one coin on one UTC day: how many headline × coin pairs were published, how many were in the database by midnight, their mean score, the most positive and the most negative headlines | headlines |
| `zscore.py` | The z of that coin on that day: the window of the previous 30 counted days, μ, σ, z | headlines |
| `signals.py` | The signals of one midnight: every coin with a z and a price, the ranking, which go long and which go short | headlines, prices |
| `backtest.py` | The signals of every midnight of the sample, the positions they open and close, the book on hourly closes; `--out` writes every position to a CSV | headlines, prices |
| `placebo.py` | The same backtest on a scrambled z: does z carry information, or is it a number about nothing | headlines, prices |

The data files are a public sample licensed CC BY-NC 4.0:

| File | Contents |
|---|---|
| `headlines_2026-02_2026-04.parquet` | 25,407 crypto headlines, February to April 2026, each scored once in [−1, 1] for every coin it mentions: `published_at`, `ingested_at`, `coins`, `score`, `headline`, `news_type`, `source` |
| `prices_1h.parquet` | Hourly closes of 36 Binance USDT pairs, 2026-02-01 to 2026-05-04: `ts`, `symbol`, `close` |

Data: [katelabs](https://katelabs.io), dataset [katelabs/crypto-news-scored](https://huggingface.co/datasets/katelabs/crypto-news-scored), CC BY-NC 4.0.  
Method: Senkevich, A. (2026), "The flow, not the headline", SSRN, https://doi.org/10.2139/ssrn.7669918.

## The rule

The unit of data is the pair headline × coin: a headline about three coins is three pairs with
three scores in [−1, 1]. The constants are the same in every file:

| Constant | Value | Meaning |
|---|---|---|
| `MIN_HEADLINES` | 3 | a coin's day counts when at least three pairs about it were in the database by midnight UTC |
| `Z_WINDOW` | 30 | z uses the coin's previous 30 counted days, strictly before the day; observed days, not calendar days |
| `Z_MIN_DAYS` | 20 | z is defined once 20 such days exist |
| `MIN_COINS` | 8 | a midnight gives signals when at least eight coins have a z and a price |
| `STALE_FORMATIONS` | 7 | a held coin leaves the book after seven midnights in a row without a ranking |

1. **The index of the day.** `I` is the mean score of the coin's pairs on the UTC day. Only pairs
   with `ingested_at` by the formation, midnight UTC at the end of the day, are counted, so the
   index is what was knowable at the time.
2. **The coin against itself.** `z = (I − μ) / σ`, with μ and σ (ddof = 1) over the window. BTC's
   news is always warmer than a memecoin's, so raw indices are not comparable across coins; z says
   how unusual today is for this coin.
3. **Ranking instead of a threshold.** At midnight the coins are sorted by z descending, ties by
   name. The top ⌈n/3⌉ go long, the bottom ⌊n/3⌋ go short, with no filter on the sign. On a day
   when the whole market is in good news every z is high, and the relative place in the list
   removes that common background: on a bullish day the book shorts the least bullish coins.
4. **Long minus short removes the market.** The book's return is the mean return of the longs minus
   the mean return of the shorts. A move of the whole market adds the same to both legs and cancels.
5. **Hold while the signal is in its zone.** A position closes when the coin is ranked out of its
   third, or after seven formations without a ranking, not after a fixed horizon. This keeps
   turnover down and collects the drift of the second and third day. A position lives about three
   days on average.

Entries and exits are at the hourly close printed at the formation's midnight. The book holds one
unit of capital a leg with equal weights within the leg; fees are 10 bps a side on every weight
change.

## Quick start

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/theonetrade/crypto-news-zscore.git
cd crypto-news-zscore
uv sync --python 3.13          # installs the pinned pandas and pyarrow into .venv
```

One coin, one day: the index and the headlines behind it.

```bash
uv run python daily_index.py --headlines headlines_2026-02_2026-04.parquet --coin BTC --day 2026-03-13
```

```json
{"coin": "BTC", "day": "2026-03-13", "formation_utc": "2026-03-14T00:00:00+00:00",
 "pairs_published": 113, "pairs_ingested_by_formation": 112, "index": 0.296429, "day_counts": true,
 "most_positive": [{"score": 0.9, "headline": "Bitcoin Price Hits $72,500 as Joint SEC-CFTC Regulatory Framework ..."}]}
```

The z of that day against the coin's previous 30 counted days.

```bash
uv run python zscore.py --headlines headlines_2026-02_2026-04.parquet --coin BTC --day 2026-03-13
```

```json
{"coin": "BTC", "day": "2026-03-13", "index": 0.296429, "n": 112,
 "mu": 0.014795, "sigma": 0.158565, "z": 1.77614, "history_days": 30,
 "history": [{"day": "2026-02-11", "index": -0.189147, "n": 129}, "... to 2026-03-12"]}
```

The signals of the midnight that ends that day.

```bash
uv run python signals.py --headlines headlines_2026-02_2026-04.parquet --prices prices_1h.parquet --day 2026-03-13
```

```json
{"index_day": "2026-03-13", "formation_utc": "2026-03-14T00:00:00+00:00",
 "coins_with_z": 8, "sorted": true, "top_size": 3, "bottom_size": 2,
 "long": ["ETH", "BTC", "SOL"], "short": ["DOGE", "SHIB"],
 "cross_section": [{"rank": 1, "coin": "ETH", "side": "long", "z": 1.814313, "index": 0.432812, "n": 64, "price_at_formation": 2092.22}, "..."]}
```

The whole sample, and the placebo.

```bash
uv run python backtest.py --headlines headlines_2026-02_2026-04.parquet --prices prices_1h.parquet --out positions.csv
uv run python placebo.py  --headlines headlines_2026-02_2026-04.parquet --prices prices_1h.parquet --draws 300
```

Their output is the test run below. `--fee-bps` changes the fee a side in both; `--seed` fixes the
placebo draws.

## Outputs

| File | Contents |
|---|---|
| stdout | The JSON summary of every script |
| `positions.csv` | With `--out`: every position of the backtest: coin, side, time and price of entry and exit, log return in bps, days held, whether it was still open at the end of the sample |
| `positions_daily.csv` | With `--out`: one row per midnight: whether it ranked, the size of each leg, gross and net return in bps, turnover |

The `positions.csv` in this folder is the one from the test run below.

## Test run

Software: Python 3.13, pandas 3.1.2, pyarrow 26.0.1, as pinned in `pyproject.toml` and `uv.lock`.

**Backtest.** 25,306 headline × coin pairs on the 36 coins that have a price series. The first z
needs 20 counted days of history, so the first ranked midnight is 2026-03-14 and the book trades
for the last seven weeks of the sample.

| | |
|---|---|
| Midnights in the sample | 92 |
| Midnights that ranked | 36 |
| Days with a book | 52 |
| Coins long / short, mean | 3.9 / 2.9 |
| Positions | 120 (63 long, 57 short) |
| Mean hold | 2.88 days |
| Mean log return per position | 78.7 bps gross, 58.7 bps net |
| Hit rate | 0.60 |
| Book, gross | 28.6 bps a day |
| Turnover | 0.80 a day |
| Break-even fee | 35.6 bps a side |
| Book, net of 10 bps a side | 20.5 bps a day, 18.9% cumulative |

**Placebo.** The same book 300 times on a scrambled z. In the first placebo the z values of each
day are handed to random coins of the same day; in the second each coin's whole z series is shifted
in time by its own random offset of at least 30 formations. The p-value is the share of placebo
books that did at least as well as the real one.

| Placebo | Median | 95th pct | 99th pct | Max | p-value |
|---|---|---|---|---|---|
| z shuffled within the day | −8.25% | 6.50% | 11.90% | 14.72% | 0.000 |
| z shifted in time | −4.35% | 11.82% | 20.76% | 25.25% | 0.017 |

Read it this way: the same z values given to the wrong coins of the same day lose money on fees,
and none of the 300 draws reached the real +18.9%. The z series moved off their days reached it in
5 draws of 300. The book's return comes from which coin was in the news on which day.

The sample is short. With a signal of some twenty bps a day against a daily coin volatility of
several percent, the signal-to-noise ratio is tiny, and 36 ranked midnights are not hundreds. The
numbers above show that the pipeline works and that z is not noise on this sample; they are not an
estimate of a live return.

## Bringing your own data

The scripts stop with `headlines file lacks columns` or `prices file lacks columns` when a parquet
file misses a field. These are the fields and their roles:

| Field | Role |
|---|---|
| `published_at` | the UTC day the pair belongs to |
| `ingested_at` | whether the pair was in the database by midnight; only such pairs count |
| `coins` | the coins the headline is about, as a list; one pair per coin |
| `score` | the headline's score for that coin in [−1, 1], set once and never revised |
| `headline` | the text, to read a position back to its news; optional |
| `ts`, `symbol`, `close` | hourly closes; the midnight takes the close at 00:00 UTC, and `BTCUSDT` maps to the coin tag `BTC` |

Scores computed from price, volume or volatility make z partly a z of past returns, which carries
no spread; the score must come from the text alone. If headline-level data is not available, the
minimum is a daily series per coin: the raw mean score of the UTC day without smoothing, the number
of pairs that day, an explicit null for days under the threshold, and history from 31 counted days.

## Errors

| What you see | What it means |
|---|---|
| `"z": null` with a `why` field in `zscore.py` | the coin has fewer than 20 counted days before the date, or the day itself does not count |
| `"sorted": false` in `signals.py` | fewer than 8 coins have a z at that midnight; no signals |

## Layout

```
daily_index.py                      the index of one coin on one UTC day
zscore.py                           its z against the previous 30 counted days
signals.py                          the long and short groups of one midnight
backtest.py                         every midnight of the sample, the positions, the book
placebo.py                          the same book on a scrambled z
headlines_2026-02_2026-04.parquet   25,407 scored headlines, February to April 2026
prices_1h.parquet                   hourly closes of 36 Binance USDT pairs
positions.csv                       the 120 positions of the test run
assets/images/logo.png
pyproject.toml                      uv project pinning pandas and pyarrow
uv.lock                             the resolved versions
```

## Disclaimer

These are research and analysis tools, not trading advice. Past performance does not predict
future returns.
