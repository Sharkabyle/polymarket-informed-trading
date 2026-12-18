"""Step 11d: follow large late bets, with no other criterion (pre-specified, nothing calibrated).

Rule: taker trade >= MIN_STAKE dollars within WINDOW_H hours before the market's scheduled
end date (known when the market is created, so the rule is implementable in real time).
Benchmarks on the same markets with the same execution:
  B. small late bets (SMALL_MIN to SMALL_MAX dollars, same window): the crowd
  C. large early bets (>= MIN_STAKE dollars, more than EARLY_DAYS days before the end date)
Evaluated over the whole period, year by year.
Outputs: results/late_large_bets.csv, results/late_large_bets.png
"""

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from backtest_utils import STAKE, open_positions, summary, table
from config import connect, RESULTS_DIR

MIN_STAKE = 10_000
WINDOW_H = 48
SMALL_MIN, SMALL_MAX = 100, 1_000
EARLY_DAYS = 7
FOLLOW_DELAY = 60
N_BOOT = 5000
rng = np.random.default_rng(42)

GROUPS = {
    "A. large late bets": f"usd_amount >= {MIN_STAKE} AND delay_s BETWEEN 0 AND {WINDOW_H * 3600}",
    "B. small late bets": f"usd_amount BETWEEN {SMALL_MIN} AND {SMALL_MAX} AND delay_s BETWEEN 0 AND {WINDOW_H * 3600}",
    "C. large early bets": f"usd_amount >= {MIN_STAKE} AND delay_s > {EARLY_DAYS * 86400}",
}
case_group = " ".join(f"WHEN {cond} THEN '{name}'" for name, cond in GROUPS.items())

con = connect()
s = con.sql(f"""
    WITH t AS (
        SELECT t.*, m.event_id, m.category, m.question,
               CAST(epoch(m.end_date) AS BIGINT) - t.ts AS delay_s,
               t.bet_side = m.winning_side AS bet_won
        FROM universe_trades t JOIN universe_markets m USING (market_id)
    ),
    firsts AS (  -- first signal of each group on each market
        SELECT *, ts + {FOLLOW_DELAY} AS ts_min
        FROM (SELECT *, CASE {case_group} END AS grp FROM t)
        WHERE grp IS NOT NULL
        QUALIFY row_number() OVER (PARTITION BY grp, market_id ORDER BY ts) = 1
    )
    SELECT f.grp, f.ts, f.market_id, f.event_id, f.category, f.question, f.usd_amount, f.p_eff,
           f.delay_s / 3600.0 AS hours_before_end, f.bet_won,
           CASE WHEN u.nonusdc_side = f.bet_side THEN u.price ELSE 1 - u.price END AS follow_price
    FROM firsts f
    ASOF LEFT JOIN universe_trades u ON u.market_id = f.market_id AND u.ts >= f.ts_min
""").df()
con.close()

s = s[(s["follow_price"] > 0.01) & (s["follow_price"] < 0.99)].copy()
s["date"] = pd.to_datetime(s["ts"], unit="s")
s["year"] = s["date"].dt.year
s["entry_price"] = s["follow_price"]
s["pnl"] = np.where(s["bet_won"], STAKE * (1 / s["entry_price"] - 1), -STAKE)
s["price_bucket"] = pd.cut(s["entry_price"], [0, 0.25, 0.5, 0.75, 0.9, 1],
                           labels=["below 0.25", "0.25 to 0.50", "0.50 to 0.75", "0.75 to 0.90", "0.90 and above"])
s["excess"] = s["bet_won"].astype(float) - s["entry_price"]


def by(key):
    return table([{"group": g, key: k, **summary(x)} for (g, k), x in s.groupby(["grp", key], observed=True)])


print(f"Rule: stake >= {MIN_STAKE}$ within {WINDOW_H} h of the market's end date, no other criterion\n")
print("Overview 2024-2026:")
print(table([{"group": g, **summary(x)} for g, x in s.groupby("grp")]))
print("\nBy year:\n" + by("year"))
print("\nBy category:\n" + by("category"))
print("\nBy entry price:\n" + by("price_bucket"))

# Event-level bootstrap: excess of group A and gaps with B and C
events = s["event_id"].unique()
idx = {e: i for i, e in enumerate(events)}
draws = rng.integers(0, len(events), size=(N_BOOT, len(events)))
means = {}
for g in GROUPS:
    d = s[s["grp"] == g]
    m = np.zeros((len(events), 2))
    np.add.at(m[:, 0], d["event_id"].map(idx).to_numpy(), d["excess"].to_numpy())
    np.add.at(m[:, 1], d["event_id"].map(idx).to_numpy(), 1)
    t = m[draws].sum(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        means[g] = t[:, 0] / t[:, 1]
a = "A. large late bets"
print(f"\nEvent-level bootstrap ({N_BOOT} draws), mean excess per position:")
print(f"  {a}: {np.nanmedian(means[a]):+.4f} [95% CI: {np.nanpercentile(means[a], 2.5):+.4f}; "
      f"{np.nanpercentile(means[a], 97.5):+.4f}] | p-value (excess <= 0): {np.nanmean(means[a] <= 0):.3f}")
for g in list(GROUPS)[1:]:
    gap = means[a] - means[g]
    print(f"  gap A - {g[0]}: {np.nanmedian(gap):+.4f} [95% CI: {np.nanpercentile(gap, 2.5):+.4f}; "
          f"{np.nanpercentile(gap, 97.5):+.4f}] | p-value (gap <= 0): {np.nanmean(gap <= 0):.3f}")

evt = (s[s["grp"] == a].groupby("event_id")
       .agg(pnl=("pnl", "sum"), n=("pnl", "count"), question=("question", "first"))
       .sort_values("pnl", ascending=False))
evt["question"] = evt["question"].str.slice(0, 60)
print("\nGroup A, most profitable and most costly events:")
print(pd.concat([evt.head(8), evt.tail(5)]).to_string())

s.to_csv(RESULTS_DIR / "late_large_bets.csv", index=False, encoding="utf-8-sig")
fig, ax = plt.subplots(figsize=(10, 4))
for (g, x), style in zip(s.groupby("grp"), ["-", "--", ":"]):
    c = x.sort_values("date")
    ax.plot(c["date"], c["pnl"].cumsum() / len(c), color="black", linestyle=style, label=g)
ax.axhline(0, color="grey", linewidth=0.8)
ax.set_ylabel("Cumulative pnl per position ($)")
ax.set_title(f"Stakes >= {MIN_STAKE}$ within {WINDOW_H} h of the market's end date")
ax.legend(fontsize=8)
fig.autofmt_xdate()
fig.tight_layout()
fig.savefig(RESULTS_DIR / "late_large_bets.png", dpi=150)
