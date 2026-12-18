"""Step 11: simple backtest of the copy-trading strategy.

Rule (information available at the trade): wallet age <= MAX_AGE days, prior markets
<= MAX_MARKETS, stake >= MIN_STAKE, price paid <= MAX_PRICE, share of 24 h volume >= MIN_SHARE.
Protocol: grid search on signals before 2026, best rule frozen and tested on 2026.
Benchmark: same stake and price filters applied to wallets older than 180 days.
Outputs: results/backtest_simple_positions.csv, results/backtest_simple_cumulative.png
"""

import itertools

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

from backtest_utils import STAKE, open_positions, summary, event_bootstrap, table
from config import connect, RESULTS_DIR

TEST_START = pd.Timestamp("2026-01-01")
MIN_POSITIONS = 30
GRID = {"MAX_AGE": [1, 3, 7], "MAX_MARKETS": [0, 2, 5], "MIN_STAKE": [1_000, 3_000, 10_000],
        "MAX_PRICE": [0.25, 0.40, 0.60], "MIN_SHARE": [0.0, 0.05, 0.20]}

con = connect()
s = con.sql("SELECT * FROM signal_candidates WHERE follow_price > 0.01 AND follow_price < 0.99").df()
old = con.sql("""
    SELECT t.ts, t.market_id, m.event_id, m.category, t.usd_amount, t.p_eff,
           t.bet_side = m.winning_side AS bet_won
    FROM universe_trades t
    JOIN wallet_first w USING (address)
    JOIN universe_markets m USING (market_id)
    WHERE t.ts - w.first_ts > 180 * 86400 AND t.usd_amount >= 1000
      AND t.p_eff > 0.01 AND t.p_eff < 0.99
""").df()
con.close()
s["date"] = pd.to_datetime(s["ts"], unit="s")
old["date"] = pd.to_datetime(old["ts"], unit="s")


def apply_rule(df, p):
    return df[(df["age_days"] <= p["MAX_AGE"]) & (df["n_prior_markets"] <= p["MAX_MARKETS"])
              & (df["usd_amount"] >= p["MIN_STAKE"]) & (df["p_eff"] <= p["MAX_PRICE"])
              & (df["volume_share_24h"] >= p["MIN_SHARE"])]


train, test = s[s["date"] < TEST_START], s[s["date"] >= TEST_START]
results = []
for values in itertools.product(*GRID.values()):
    p = dict(zip(GRID, values))
    b = summary(open_positions(apply_rule(train, p)))
    if b["n_positions"] >= MIN_POSITIONS:
        results.append({**p, **b})
if not results:
    raise SystemExit(f"No rule reaches {MIN_POSITIONS} positions: widen the grid.")
grid = pd.DataFrame(results).sort_values("return_pct", ascending=False)
print(f"Training (before 2026): {len(grid)} rules with at least {MIN_POSITIONS} positions. Top 5:")
print(grid.head(5).to_string(index=False))

best = grid.iloc[0][list(GRID)].to_dict()
print(f"\nSelected rule: {best}")
pos = open_positions(apply_rule(test, best))
print("\nOut of sample (2026):")
print(table([{"period": "training", **summary(open_positions(apply_rule(train, best)))},
             {"period": "test", **summary(pos)}]))

if len(pos) >= 5:
    b = event_bootstrap(pos, "pnl")
    print(f"\nTest, mean pnl per position: {b['mean']:.1f}$ "
          f"[95% CI: {b['ci_low']:.1f}; {b['ci_high']:.1f}] | one-sided p-value: {b['p_value']:.3f}")

o = old[(old["date"] >= TEST_START) & (old["usd_amount"] >= best["MIN_STAKE"])
        & (old["p_eff"] <= best["MAX_PRICE"])]
bench = open_positions(o, price_col="p_eff")  # approximation: entry at the followed wallet's price
print("\nBenchmark, 2026: wallets older than 180 days, same stake and price filters")
print(table([{"strategy": "recent wallets (signal)", **summary(pos)},
             {"strategy": "old wallets", **summary(bench)}]))

pos.to_csv(RESULTS_DIR / "backtest_simple_positions.csv", index=False, encoding="utf-8-sig")
fig, ax = plt.subplots(figsize=(10, 4))
for f, style, name in ((pos, "-", "Recent wallets (signal)"), (bench, "--", "Old wallets")):
    if len(f):
        c = f.sort_values("date")
        ax.plot(c["date"], c["pnl"].cumsum(), color="black", linestyle=style, label=name)
ax.axhline(0, color="grey", linewidth=0.8)
ax.set_ylabel(f"Cumulative pnl ($, {STAKE}$ per position)")
ax.set_title("Out-of-sample backtest (2026)")
ax.legend(fontsize=8)
fig.autofmt_xdate()
fig.tight_layout()
fig.savefig(RESULTS_DIR / "backtest_simple_cumulative.png", dpi=150)
