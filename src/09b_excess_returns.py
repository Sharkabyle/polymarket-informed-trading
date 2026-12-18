"""Step 9b: excess hit rate over the price paid (score version 2).

For each bet before the announcement, p = price paid for the outcome bet on (the market's
implied probability). Excess = 1 - p if the bet wins, -p if it loses. Without private
information the mean excess is close to zero. Bounded in [-1, 1], it is far less noisy
than returns.

Outputs: excess by cohort, event-level bootstrap, calibration by price bucket
(results/calibration.csv, results/calibration.png), excess by category.
"""

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from config import connect, RESULTS_DIR

SUSPECT_QUANTILE = 0.99
N_BOOT = 5000
rng = np.random.default_rng(42)

con = connect()
con.execute("""
    CREATE OR REPLACE TABLE bets AS
    SELECT event_id, address, usd_amount, correct_bet,
           CASE WHEN direction = 'BUY' THEN price ELSE 1 - price END AS p_eff
    FROM event_trades
    WHERE hours_before > 0 AND usd_amount > 0
""")
df = con.sql("""
    SELECT s.cohort, s.event_id, s.address, s.score,
           SUM(b.usd_amount) AS stake,
           SUM((b.correct_bet::INT - b.p_eff) * b.usd_amount) / SUM(b.usd_amount) AS excess,
           ANY_VALUE(e.category) AS category,
           ANY_VALUE(coalesce(regexp_replace(CAST(e.duplicate_of AS VARCHAR), '\\.0$', ''), s.event_id))
               AS event_key
    FROM scores_v2 s
    JOIN bets b USING (event_id, address)
    JOIN events e USING (event_id)
    GROUP BY s.cohort, s.event_id, s.address, s.score
""").df()

# Merge duplicates, then same threshold as 08b
df["excess_x_stake"] = df["excess"] * df["stake"]
agg = (df.groupby(["cohort", "event_key", "address"])
         .agg(score=("score", "max"), stake=("stake", "sum"), exs=("excess_x_stake", "sum"),
              category=("category", "first"))
         .reset_index())
agg["excess"] = agg["exs"] / agg["stake"]
threshold = agg["score"].quantile(SUSPECT_QUANTILE)
agg["suspect"] = agg["score"] >= threshold

print(f"Mean excess (top {100 * (1 - SUSPECT_QUANTILE):.0f}% of score v2, duplicates merged)\n")
rows = []
for g in ("treatment", "control", "placebo"):
    for status, d in (("suspect", agg[(agg["cohort"] == g) & agg["suspect"]]),
                      ("other", agg[(agg["cohort"] == g) & ~agg["suspect"]])):
        rows.append({"cohort": g, "status": status, "n": len(d),
                     "excess_per_wallet": round(d["excess"].mean(), 4),
                     "excess_per_dollar": round(d["exs"].sum() / d["stake"].sum(), 4)})
print(pd.DataFrame(rows).to_string(index=False))

print(f"\nEvent-level bootstrap ({N_BOOT} draws), excess gap suspects - others:")
for g in ("treatment", "control", "placebo"):
    d = agg[agg["cohort"] == g]
    per_evt = np.array([[x["suspect"].sum(), x.loc[x["suspect"], "excess"].sum(),
                         (~x["suspect"]).sum(), x.loc[~x["suspect"], "excess"].sum()]
                        for _, x in d.groupby("event_key")])
    t = per_evt[rng.integers(0, len(per_evt), size=(N_BOOT, len(per_evt)))].sum(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        gap = t[:, 1] / t[:, 0] - t[:, 3] / t[:, 2]
    gap = gap[~np.isnan(gap)]
    print(f"  {g:<10} median gap: {np.median(gap):+.4f} "
          f"[95% CI: {np.percentile(gap, 2.5):+.4f}; {np.percentile(gap, 97.5):+.4f}]"
          f" | one-sided p-value: {np.mean(gap <= 0):.3f} | {len(per_evt)} events")

# Calibration: realised hit rate vs price paid, by price bucket
calib = con.sql(f"""
    SELECT s.cohort,
           CASE WHEN s.score >= {threshold} THEN 'suspect' ELSE 'other' END AS status,
           CASE WHEN b.p_eff < 0.10 THEN '1. below 0.10'
                WHEN b.p_eff < 0.25 THEN '2. 0.10 to 0.25'
                WHEN b.p_eff < 0.50 THEN '3. 0.25 to 0.50'
                WHEN b.p_eff < 0.75 THEN '4. 0.50 to 0.75'
                ELSE                     '5. 0.75 and above' END AS price_bucket,
           COUNT(*) AS n_trades,
           ROUND(SUM(b.usd_amount) / 1e3) AS volume_k,
           ROUND(SUM(b.p_eff * b.usd_amount) / SUM(b.usd_amount), 3) AS implied_prob,
           ROUND(SUM(b.correct_bet::INT * b.usd_amount) / SUM(b.usd_amount), 3) AS hit_rate
    FROM bets b
    JOIN scores_v2 s USING (event_id, address)
    GROUP BY ALL
    ORDER BY s.cohort, status DESC, price_bucket
""").df()
con.close()

calib["excess"] = (calib["hit_rate"] - calib["implied_prob"]).round(3)
calib.to_csv(RESULTS_DIR / "calibration.csv", index=False, encoding="utf-8-sig")
print("\nCalibration (dollar-weighted):")
print(calib.to_string(index=False))

fig, ax = plt.subplots(figsize=(6, 6))
ax.plot([0, 1], [0, 1], color="grey", linewidth=1, linestyle=":", label="Perfect calibration")
styles = {("treatment", "suspect"): ("black", "-", "o"), ("treatment", "other"): ("black", "--", "s"),
          ("control", "suspect"): ("grey", "-", "^"), ("placebo", "suspect"): ("grey", "--", "v")}
for (g, s), (colour, line, marker) in styles.items():
    c = calib[(calib["cohort"] == g) & (calib["status"] == s)]
    if len(c):
        ax.plot(c["implied_prob"], c["hit_rate"], color=colour, linestyle=line, marker=marker,
                label=f"{g}, {s}")
ax.set_xlim(0, 1)
ax.set_ylim(0, 1)
ax.set_xlabel("Implied probability (price paid)")
ax.set_ylabel("Realised hit rate")
ax.set_title("Calibration of bets before the announcement")
ax.legend(fontsize=8, loc="upper left")
fig.tight_layout()
fig.savefig(RESULTS_DIR / "calibration.png", dpi=150)

print("\nTreatment, suspects' excess by category (exploratory):")
cat = (agg[(agg["cohort"] == "treatment") & agg["suspect"]].groupby("category")
       .agg(n_events=("event_key", "nunique"), n_suspects=("address", "count"),
            excess_per_wallet=("excess", "mean")))
print(cat.round(4).to_string())
