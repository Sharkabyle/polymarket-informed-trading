"""Step 12: why does the best rule lose in 2025 and win in 2026?

Rule studied (best of 11c): stake >= 10,000$, at most 2 prior markets, price <= 0.40.
Requires table signals_10k (run 11c first).
Two explanations tested:
1. Platform growth: many new wallets in 2025, hence many false signals
   -> new wallets per quarter, age of followed wallets, win rate by year
2. Common factor: unlikely outcomes paid off for EVERYONE in 2026
   -> excess of all bets >= 1,000$ on unlikely outcomes, by year and wallet age
Outputs: results/diagnostic_rule_positions.csv, results/diagnostic_new_wallets.png
"""

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

from backtest_utils import STAKE, open_positions
from config import connect, RESULTS_DIR

MIN_STAKE, MAX_MARKETS, MAX_PRICE = 10_000, 2, 0.40

con = connect()
pos = open_positions(con.sql(f"""
    SELECT * FROM signals_10k
    WHERE usd_amount >= {MIN_STAKE} AND n_prior_markets <= {MAX_MARKETS} AND p_eff <= {MAX_PRICE}
      AND follow_price > 0.01 AND follow_price < 0.99
""").df())
new_wallets = con.sql("""
    SELECT date_trunc('month', to_timestamp(first_ts)) AS month, COUNT(*) AS new_wallets
    FROM wallet_first GROUP BY month ORDER BY month
""").df()
longshots = con.sql(f"""
    SELECT year(to_timestamp(t.ts)) AS year,
           CASE WHEN t.ts - w.first_ts <= 7 * 86400 THEN '1. 7 days or less'
                WHEN t.ts - w.first_ts <= 180 * 86400 THEN '2. 7 to 180 days'
                ELSE '3. more than 180 days' END AS wallet_age,
           COUNT(*) AS n_bets, COUNT(DISTINCT t.market_id) AS n_markets,
           ROUND(AVG(t.p_eff), 3) AS avg_price,
           ROUND(AVG((t.bet_side = m.winning_side)::INT), 3) AS win_rate,
           ROUND(AVG((t.bet_side = m.winning_side)::INT - t.p_eff), 4) AS excess
    FROM universe_trades t
    JOIN wallet_first w USING (address)
    JOIN universe_markets m USING (market_id)
    WHERE t.usd_amount >= 1000 AND t.p_eff <= {MAX_PRICE} AND t.p_eff > 0.01
    GROUP BY ALL ORDER BY year, wallet_age
""").df()
con.close()

pos["date"] = pd.to_datetime(pos["ts"], unit="s")
pos["year"] = pos["date"].dt.year

print(f"Rule: stake >= {MIN_STAKE}$, at most {MAX_MARKETS} prior markets, price <= {MAX_PRICE}\n")
print("A. Rule positions by year:")
yearly = pos.groupby("year").agg(
    n_positions=("pnl", "count"), n_events=("event_id", "nunique"),
    median_age_days=("age_days", "median"),
    share_wallets_7d=("age_days", lambda a: (a <= 7).mean()),
    win_rate=("bet_won", "mean"), avg_price=("entry_price", "mean"), total_pnl=("pnl", "sum"))
yearly["return_pct"] = 100 * yearly["total_pnl"] / (STAKE * yearly["n_positions"])
print(yearly.round(3).to_string())

print("\nBy year and category:")
cat = pos.groupby(["year", "category"]).agg(n=("pnl", "count"), win_rate=("bet_won", "mean"),
                                            total_pnl=("pnl", "sum"))
cat["return_pct"] = 100 * cat["total_pnl"] / (STAKE * cat["n"])
print(cat.round(3).to_string())

cols = ["date", "category", "question", "entry_price", "age_days"]
won = pos[pos["bet_won"]].sort_values("date").assign(question=lambda d: d["question"].str.slice(0, 60))
print("\nAll winning positions:")
print(won[cols + ["pnl"]].round({"entry_price": 2, "age_days": 1, "pnl": 0}).to_string(index=False))
lost = (pos[~pos["bet_won"]].sort_values("usd_amount", ascending=False).head(15)
        .assign(question=lambda d: d["question"].str.slice(0, 60)))
print("\n15 largest losing bets followed:")
print(lost[cols + ["usd_amount"]].round({"entry_price": 2, "age_days": 1, "usd_amount": 0}).to_string(index=False))

print("\nB. New wallets per quarter (wallets staking at least 500$ in the universe):")
new_wallets["month"] = pd.to_datetime(new_wallets["month"]).dt.tz_localize(None)
print(new_wallets.set_index("month")["new_wallets"].resample("QE").sum().to_string())

print(f"\nC. All bets >= 1,000$ on unlikely outcomes (price <= {MAX_PRICE}), by year and wallet age:")
print(longshots.to_string(index=False))

pos.to_csv(RESULTS_DIR / "diagnostic_rule_positions.csv", index=False, encoding="utf-8-sig")
fig, ax = plt.subplots(figsize=(10, 4))
ax.bar(new_wallets["month"], new_wallets["new_wallets"], width=20, color="grey", label="New wallets")
ax2 = ax.twinx()
monthly = pos.set_index("date")["pnl"].resample("MS").count()
ax2.plot(monthly.index, monthly.values, color="black", marker="o", label="Rule positions")
ax.set_ylabel("New wallets per month")
ax2.set_ylabel("Rule positions per month")
ax.set_title("New wallets and rule signals")
fig.legend(loc="upper left", fontsize=8)
fig.autofmt_xdate()
fig.tight_layout()
fig.savefig(RESULTS_DIR / "diagnostic_new_wallets.png", dpi=150)
