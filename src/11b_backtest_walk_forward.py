"""Step 11b: walk-forward backtest with robustness checks.

Windows (rules always selected on past data only):
- train 2024, test 2025
- train 2024-2025, test 2026
Checks: share of eligible rules profitable in test (rule skill vs period effect),
event-level bootstrap, concentration (without the most profitable events),
benchmark against wallets older than 180 days.
Outputs: results/backtest_wf_positions.csv, results/backtest_wf_cumulative.png
"""

import itertools

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from backtest_utils import STAKE, open_positions, summary, event_bootstrap, table
from config import connect, RESULTS_DIR

WINDOWS = [("2025-01-01", "2026-01-01"), ("2026-01-01", "2027-01-01")]  # (test start, test end)
MIN_POSITIONS = 30
GRID = {"MAX_AGE": [1, 3, 7], "MAX_MARKETS": [0, 2, 5], "MIN_STAKE": [500, 1_000, 3_000, 10_000],
        "MAX_PRICE": [0.25, 0.40, 0.60], "MIN_SHARE": [0.0, 0.05, 0.20]}

con = connect()
s = con.sql("SELECT * FROM signal_candidates WHERE follow_price > 0.01 AND follow_price < 0.99").df()
old = con.sql("""
    SELECT t.ts, t.market_id, m.event_id, m.category, m.question, t.usd_amount, t.p_eff,
           t.bet_side = m.winning_side AS bet_won
    FROM universe_trades t
    JOIN wallet_first w USING (address)
    JOIN universe_markets m USING (market_id)
    WHERE t.ts - w.first_ts > 180 * 86400 AND t.usd_amount >= 500
      AND t.p_eff > 0.01 AND t.p_eff < 0.99
""").df()
con.close()
for d in (s, old):
    d["date"] = pd.to_datetime(d["ts"], unit="s")


def apply_rule(df, p):
    return df[(df["age_days"] <= p["MAX_AGE"]) & (df["n_prior_markets"] <= p["MAX_MARKETS"])
              & (df["usd_amount"] >= p["MIN_STAKE"]) & (df["p_eff"] <= p["MAX_PRICE"])
              & (df["volume_share_24h"] >= p["MIN_SHARE"])]


rules = [dict(zip(GRID, v)) for v in itertools.product(*GRID.values())]
oos, oos_old = [], []

for start, end in WINDOWS:
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    train = s[s["date"] < start]
    test = s[(s["date"] >= start) & (s["date"] < end)]

    rows = []
    for p in rules:
        b_train = summary(open_positions(apply_rule(train, p)))
        if b_train["n_positions"] < MIN_POSITIONS:
            continue
        b_test = summary(open_positions(apply_rule(test, p)))
        rows.append({**p, "train_return": b_train["return_pct"],
                     "test_return": b_test.get("return_pct", np.nan), "n_test": b_test["n_positions"]})
    if not rows:
        print(f"\nTest {start.year}: no eligible rule, window skipped")
        continue
    g = pd.DataFrame(rows).sort_values("train_return", ascending=False)
    best = g.iloc[0][list(GRID)].to_dict()

    pos = open_positions(apply_rule(test, best))
    o = old[(old["date"] >= start) & (old["date"] < end)
            & (old["usd_amount"] >= best["MIN_STAKE"]) & (old["p_eff"] <= best["MAX_PRICE"])]
    bench = open_positions(o, price_col="p_eff")
    oos.append(pos)
    oos_old.append(bench)

    tested = g.loc[g["n_test"] > 0, "test_return"]
    print(f"\n{'=' * 70}\nTEST {start.year} (trained before {start.date()})\n{'=' * 70}")
    print(f"Selected rule: {best} (training return: {g.iloc[0]['train_return']}%)")
    print(table([{"strategy": "recent wallets (signal)", **summary(pos)},
                 {"strategy": "old wallets", **summary(bench)}]))
    print(f"Robustness: {len(g)} eligible rules, {100 * (tested > 0).mean():.0f}% profitable in test, "
          f"median test return {tested.median():.1f}%")

if not oos:
    raise SystemExit("No usable test window.")

all_pos, all_old = pd.concat(oos, ignore_index=True), pd.concat(oos_old, ignore_index=True)
print(f"\n{'=' * 70}\nOUT OF SAMPLE, BOTH TEST WINDOWS\n{'=' * 70}")
print(table([{"strategy": "recent wallets (signal)", **summary(all_pos)},
             {"strategy": "old wallets", **summary(all_old)}]))
print("\nBy category:")
print(table([{"category": c, **summary(x)} for c, x in all_pos.groupby("category")]))

b = event_bootstrap(all_pos, "pnl")
print(f"\nMean pnl per position: {b['mean']:.1f}$ [95% CI by event: {b['ci_low']:.1f}; {b['ci_high']:.1f}]"
      f" | one-sided p-value: {b['p_value']:.3f} | {b['n_events']} events")

evt = (all_pos.groupby("event_id").agg(pnl=("pnl", "sum"), n=("pnl", "count"), question=("question", "first"))
       .sort_values("pnl", ascending=False))
for k in (1, 3, 5):
    rest = evt.iloc[k:]
    print(f"  without the {k} most profitable events: pnl {rest['pnl'].sum():.0f}$, "
          f"return {100 * rest['pnl'].sum() / (STAKE * rest['n'].sum()):.1f}%")
evt["question"] = evt["question"].str.slice(0, 60)
print("\nMost profitable and most costly events:")
print(pd.concat([evt.head(5), evt.tail(5)]).to_string())

all_pos.to_csv(RESULTS_DIR / "backtest_wf_positions.csv", index=False, encoding="utf-8-sig")
fig, ax = plt.subplots(figsize=(10, 4))
for f, style, name in ((all_pos, "-", "Recent wallets (signal)"), (all_old, "--", "Old wallets")):
    c = f.sort_values("date")
    ax.plot(c["date"], c["pnl"].cumsum(), color="black", linestyle=style, label=name)
ax.axhline(0, color="grey", linewidth=0.8)
ax.set_ylabel(f"Cumulative pnl ($, {STAKE}$ per position)")
ax.set_title("Walk-forward out-of-sample backtest (2025, then 2026)")
ax.legend(fontsize=8)
fig.autofmt_xdate()
fig.tight_layout()
fig.savefig(RESULTS_DIR / "backtest_wf_cumulative.png", dpi=150)
