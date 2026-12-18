"""Step 11c: walk-forward backtest of a simplified rule on large bets.

Rule: stake >= 10,000$, prior markets <= MAX_MARKETS, price paid <= MAX_PRICE, any wallet age.
Only 9 rules, so far less room for overfitting than 11b. Same walk-forward protocol.
Benchmark: experienced bettors (more than 20 prior markets), same stake and price filters.
Table: signals_10k (rebuilt from step 10 tables, no scan of users).
Outputs: results/backtest_large_bets_positions.csv, results/backtest_large_bets_cumulative.png
"""

import itertools

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

from backtest_utils import STAKE, open_positions, summary, event_bootstrap, table
from config import connect, RESULTS_DIR

MIN_STAKE = 10_000
GRID = {"MAX_MARKETS": [0, 2, 5], "MAX_PRICE": [0.25, 0.40, 0.60]}
CATEGORIES = None            # e.g. ["geopolitics"]; None = whole universe
EXPERIENCED_MARKETS = 20
WINDOWS = [("2025-01-01", "2026-01-01"), ("2026-01-01", "2027-01-01")]
FOLLOW_DELAY = 60
MIN_POSITIONS = 20

con = connect()
con.execute(f"""
    CREATE OR REPLACE TABLE signals_10k AS
    WITH c AS (
        SELECT t.*, (t.ts - w.first_ts) / 86400.0 AS age_days
        FROM universe_trades t JOIN wallet_first w USING (address)
        WHERE t.usd_amount >= {MIN_STAKE}
    ),
    nm AS (
        SELECT c.transaction_hash, c.log_index,
               COUNT(DISTINCT wm.market_id) FILTER (WHERE wm.market_id <> c.market_id) AS n_prior_markets
        FROM c
        LEFT JOIN universe_wallet_market_first wm ON wm.address = c.address AND wm.first_ts < c.ts
        GROUP BY c.transaction_hash, c.log_index
    ),
    follow AS (
        SELECT c.transaction_hash, c.log_index,
               CASE WHEN t.nonusdc_side = c.bet_side THEN t.price ELSE 1 - t.price END AS follow_price
        FROM (SELECT *, ts + {FOLLOW_DELAY} AS ts_min FROM c) c
        ASOF LEFT JOIN universe_trades t ON t.market_id = c.market_id AND t.ts >= c.ts_min
    )
    SELECT c.ts, c.market_id, c.address, c.usd_amount, c.p_eff, c.age_days,
           nm.n_prior_markets, f.follow_price, m.event_id, m.category, m.question,
           c.bet_side = m.winning_side AS bet_won
    FROM c
    JOIN nm USING (transaction_hash, log_index)
    LEFT JOIN follow f USING (transaction_hash, log_index)
    JOIN universe_markets m USING (market_id)
""")
s = con.sql("SELECT * FROM signals_10k WHERE follow_price > 0.01 AND follow_price < 0.99").df()
con.close()
s["date"] = pd.to_datetime(s["ts"], unit="s")
if CATEGORIES:
    s = s[s["category"].isin(CATEGORIES)]
print(f"Categories: {CATEGORIES or 'all'}")
print(f"{len(s)} trades of at least {MIN_STAKE}$ on {s['market_id'].nunique()} markets")


def apply_rule(df, p):
    return df[(df["n_prior_markets"] <= p["MAX_MARKETS"]) & (df["p_eff"] <= p["MAX_PRICE"])]


def experienced(df, p):
    return df[(df["n_prior_markets"] > EXPERIENCED_MARKETS) & (df["p_eff"] <= p["MAX_PRICE"])]


rules = [dict(zip(GRID, v)) for v in itertools.product(*GRID.values())]
oos, oos_exp = [], []
for start, end in WINDOWS:
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    train, test = s[s["date"] < start], s[(s["date"] >= start) & (s["date"] < end)]
    rows = []
    for p in rules:
        b_train, b_test = summary(open_positions(apply_rule(train, p))), summary(open_positions(apply_rule(test, p)))
        rows.append({**p, "n_train": b_train["n_positions"], "train_return": b_train.get("return_pct"),
                     "n_test": b_test["n_positions"], "test_return": b_test.get("return_pct")})
    g = pd.DataFrame(rows)
    eligible = g[g["n_train"] >= MIN_POSITIONS].sort_values("train_return", ascending=False)
    if eligible.empty:
        print(f"\nTest {start.year}: no rule with {MIN_POSITIONS} training positions")
        continue
    best = eligible.iloc[0][list(GRID)].to_dict()
    pos, pos_exp = open_positions(apply_rule(test, best)), open_positions(experienced(test, best))
    oos.append(pos)
    oos_exp.append(pos_exp)

    tested = g.loc[g["n_test"] > 0, "test_return"]
    print(f"\n{'=' * 70}\nTEST {start.year} (trained before {start.date()})\n{'=' * 70}")
    print("All 9 rules (training and test):")
    print(g.to_string(index=False))
    print(f"Rules profitable in test: {int((tested > 0).sum())} of {len(tested)}")
    print(f"\nSelected rule: {best}")
    print(table([{"strategy": "selected rule", **summary(pos)},
                 {"strategy": "experienced bettors", **summary(pos_exp)}]))

if oos:
    all_pos, all_exp = pd.concat(oos, ignore_index=True), pd.concat(oos_exp, ignore_index=True)
    print(f"\n{'=' * 70}\nOUT OF SAMPLE, BOTH TEST WINDOWS\n{'=' * 70}")
    print(table([{"strategy": "selected rule", **summary(all_pos)},
                 {"strategy": "experienced bettors", **summary(all_exp)}]))
    print("\nBy category:")
    print(table([{"category": c, **summary(x)} for c, x in all_pos.groupby("category")]))

    b = event_bootstrap(all_pos, "pnl")
    print(f"\nMean pnl per position: {b['mean']:.1f}$ [95% CI by event: {b['ci_low']:.1f}; {b['ci_high']:.1f}]"
          f" | one-sided p-value: {b['p_value']:.3f} | {b['n_events']} events")

    evt = (all_pos.groupby("event_id").agg(pnl=("pnl", "sum"), n=("pnl", "count"),
                                           question=("question", "first")).sort_values("pnl", ascending=False))
    for k in (1, 3, 5):
        rest = evt.iloc[k:]
        if rest["n"].sum():
            print(f"  without the {k} most profitable events: pnl {rest['pnl'].sum():.0f}$, "
                  f"return {100 * rest['pnl'].sum() / (STAKE * rest['n'].sum()):.1f}%")
    evt["question"] = evt["question"].str.slice(0, 60)
    print("\nMost profitable and most costly events:")
    print(pd.concat([evt.head(5), evt.tail(5)]).to_string())

    all_pos.to_csv(RESULTS_DIR / "backtest_large_bets_positions.csv", index=False, encoding="utf-8-sig")
    fig, ax = plt.subplots(figsize=(10, 4))
    for f, style, name in ((all_pos, "-", "Selected rule"), (all_exp, "--", "Experienced bettors")):
        if len(f):
            c = f.sort_values("date")
            ax.plot(c["date"], c["pnl"].cumsum(), color="black", linestyle=style, label=name)
    ax.axhline(0, color="grey", linewidth=0.8)
    ax.set_ylabel(f"Cumulative pnl ($, {STAKE}$ per position)")
    ax.set_title(f"Out-of-sample backtest, stakes >= {MIN_STAKE}$, any wallet age")
    ax.legend(fontsize=8)
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(RESULTS_DIR / "backtest_large_bets_cumulative.png", dpi=150)
