"""Step 8b: suspicion score, version 2, compared with version 1.

Changes from v1 (reuses existing tables, a few minutes):
- avg_bet_price: average price paid for the outcome bet on (low = bet on an unlikely outcome)
- age, specialization and timing ranked within each event, not across all bettors
- timing of the FIRST bet instead of the last one
- tie-aware ranks: if 30% of an event's bettors are 0 days old, age is worth 0.7 for them, not 1
Score = mean of six ranks; top 1% (after merging duplicates) are suspects.

Table: scores_v2. Output: results/score_v2_by_event.csv
"""

import numpy as np
import pandas as pd

from config import connect, RESULTS_DIR

MIN_STAKE = 100
SUSPECT_QUANTILE = 0.99
N_BOOT = 2000
CASE_EVENT_ID = "16180"  # case study: "Maduro out by...?"
rng = np.random.default_rng(42)

con = connect()

# Average bet price before the announcement (selling at p = betting on the other side at 1 - p)
con.execute("""
    CREATE OR REPLACE TABLE bet_price AS
    SELECT event_id, address,
           SUM(CASE WHEN direction = 'BUY' THEN price ELSE 1 - price END * usd_amount)
               / SUM(usd_amount) AS avg_bet_price
    FROM event_trades
    WHERE hours_before > 0 AND usd_amount > 0
    GROUP BY event_id, address
""")

# "Low = suspicious": 1 - cume_dist; "high = suspicious": percent_rank
con.execute(f"""
    CREATE OR REPLACE TABLE scores_v2 AS
    WITH f AS (
        SELECT f.*, p.avg_bet_price
        FROM features f JOIN bet_price p USING (event_id, address)
        WHERE f.stake_usd >= {MIN_STAKE}
    ),
    r AS (
        SELECT *,
               1 - cume_dist() OVER (PARTITION BY event_id ORDER BY age_days)               AS r_age,
               1 - cume_dist() OVER (PARTITION BY event_id ORDER BY n_prior_markets)        AS r_specialization,
               1 - cume_dist() OVER (PARTITION BY event_id ORDER BY first_bet_hours_before) AS r_timing,
               percent_rank()  OVER (ORDER BY stake_usd)                                    AS r_stake,
               1 - cume_dist() OVER (ORDER BY avg_bet_price)                                AS r_price,
               percent_rank()  OVER (ORDER BY taker_share)                                  AS r_taker
        FROM f
    )
    SELECT *, (r_age + r_specialization + r_timing + r_stake + r_price + r_taker) / 6 AS score
    FROM r
""")

df = con.sql("""
    SELECT s.cohort, s.event_id, s.address, s.score AS score_v2, v1.score AS score_v1,
           s.stake_usd, s.pnl_ex_post, e.event_title, e.category,
           coalesce(regexp_replace(CAST(e.duplicate_of AS VARCHAR), '\\.0$', ''), s.event_id) AS event_key
    FROM scores_v2 s
    JOIN events e USING (event_id)
    LEFT JOIN scores v1 USING (event_id, address)
""").df()
case = con.sql(f"""
    SELECT left(address, 10) AS wallet, ROUND(score, 3) AS score, ROUND(age_days, 1) AS age_days,
           n_prior_markets, ROUND(stake_usd) AS stake_usd,
           ROUND(first_bet_hours_before, 1) AS first_bet_h, ROUND(avg_bet_price, 2) AS bet_price,
           ROUND(pnl_ex_post) AS pnl_ex_post
    FROM scores_v2
    WHERE event_id = '{CASE_EVENT_ID}'
    ORDER BY score DESC
    LIMIT 10
""").df()
con.close()

# Merge duplicates: a wallet counts once per announcement
agg = (df.groupby(["cohort", "event_key", "address"])
         .agg(score_v1=("score_v1", "max"), score_v2=("score_v2", "max"),
              stake=("stake_usd", "sum"), pnl=("pnl_ex_post", "sum"))
         .reset_index())
info = df.groupby("event_key").agg(event_title=("event_title", "first"), category=("category", "first"))
for v in ("v1", "v2"):
    agg[f"suspect_{v}"] = agg[f"score_{v}"] >= agg[f"score_{v}"].quantile(SUSPECT_QUANTILE)


def ret(d):
    return 100 * d["pnl"].sum() / d["stake"].sum() if d["stake"].sum() else np.nan


print(f"Score v1 vs v2 (top {100 * (1 - SUSPECT_QUANTILE):.0f}%, duplicates merged):")
rows = []
for v in ("v1", "v2"):
    for g in ("treatment", "control", "placebo"):
        d = agg[agg["cohort"] == g]
        s = d[d[f"suspect_{v}"]]
        rows.append({"score": v, "cohort": g, "n_suspects": len(s),
                     "stake_k": round(s["stake"].sum() / 1e3), "pnl_k": round(s["pnl"].sum() / 1e3),
                     "suspect_return_pct": round(ret(s), 1),
                     "other_return_pct": round(ret(d[~d[f"suspect_{v}"]]), 1)})
print(pd.DataFrame(rows).to_string(index=False))

# Event-level bootstrap (bets on the same event are not independent)
print(f"\nScore v2, event-level bootstrap ({N_BOOT} draws):")
for g in ("treatment", "control", "placebo"):
    d = agg[agg["cohort"] == g]
    per_evt = np.array([[x.loc[x["suspect_v2"], "pnl"].sum(), x.loc[x["suspect_v2"], "stake"].sum(),
                         x.loc[~x["suspect_v2"], "pnl"].sum(), x.loc[~x["suspect_v2"], "stake"].sum()]
                        for _, x in d.groupby("event_key")])
    t = per_evt[rng.integers(0, len(per_evt), size=(N_BOOT, len(per_evt)))].sum(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        r_s, r_o = t[:, 0] / t[:, 1], t[:, 2] / t[:, 3]
    print(f"  {g:<10} suspect return: {100 * np.nanmedian(r_s):6.1f}% "
          f"[95% CI: {100 * np.nanpercentile(r_s, 2.5):6.1f}; {100 * np.nanpercentile(r_s, 97.5):6.1f}]"
          f" | gap > 0 in {100 * np.nanmean(r_s - r_o > 0):.0f}% of draws")

sus = agg[(agg["cohort"] == "treatment") & agg["suspect_v2"]].sort_values("pnl", ascending=False)
print(f"\nScore v2, treatment: {len(sus)} suspects, total pnl {sus['pnl'].sum() / 1e3:.0f}k$")
for k in (1, 5, 10):
    rest = sus.iloc[k:]
    print(f"  without the top {k:>2}: pnl {rest['pnl'].sum() / 1e3:7.0f}k$, return {ret(rest):5.1f}%")

print("\nScore v2, treatment, by category (exploratory):")
cat = (agg[agg["cohort"] == "treatment"].join(info["category"], on="event_key")
       .groupby("category")
       .apply(lambda x: pd.Series({
           "n_events": x["event_key"].nunique(), "n_suspects": int(x["suspect_v2"].sum()),
           "suspect_pnl_k": round(x.loc[x["suspect_v2"], "pnl"].sum() / 1e3),
           "suspect_return_pct": round(ret(x[x["suspect_v2"]]), 1)}), include_groups=False))
print(cat.to_string())

detail = (agg[agg["cohort"] == "treatment"].groupby("event_key")
          .apply(lambda x: pd.Series({
              "n_suspects_v1": int(x["suspect_v1"].sum()),
              "suspect_pnl_v1_k": round(x.loc[x["suspect_v1"], "pnl"].sum() / 1e3),
              "n_suspects_v2": int(x["suspect_v2"].sum()),
              "suspect_pnl_v2_k": round(x.loc[x["suspect_v2"], "pnl"].sum() / 1e3)}), include_groups=False)
          .join(info).sort_values("suspect_pnl_v2_k", ascending=False))
detail.to_csv(RESULTS_DIR / "score_v2_by_event.csv", encoding="utf-8-sig")
detail["event_title"] = detail["event_title"].str.slice(0, 48)
print("\nScore v2, treatment, by event (v1 for comparison):")
print(detail[["event_title", "n_suspects_v1", "suspect_pnl_v1_k",
              "n_suspects_v2", "suspect_pnl_v2_k"]].to_string(index=False))

print("\nCase study, score v2: top 10 wallets:")
print(case.to_string(index=False))
