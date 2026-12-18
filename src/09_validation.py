"""Step 9: statistical validation of the score (version 1).

1. Merge duplicates (markets about the same announcement form one event)
2. Sensitivity to the threshold (top 5%, 1%, 0.5%)
3. Event-level bootstrap of the suspects' return and of the gap with other wallets
4. Concentration: does the result survive without the largest gains?
5. Treatment detail by event
Outputs: results/validation_thresholds.csv, results/validation_events.csv
"""

import numpy as np
import pandas as pd

from config import connect, RESULTS_DIR

QUANTILES = [0.95, 0.99, 0.995]
REF_QUANTILE = 0.99
N_BOOT = 2000
rng = np.random.default_rng(42)

con = connect()
df = con.sql("""
    SELECT s.cohort, s.event_id, s.address, s.score, s.stake_usd, s.pnl_ex_post,
           e.event_title, e.duplicate_of
    FROM scores s JOIN events e USING (event_id)
""").df()
con.close()

df["event_key"] = (df["duplicate_of"].astype("string").str.replace(r"\.0$", "", regex=True)
                   .fillna(df["event_id"]))
titles = df.groupby("event_key")["event_title"].first()
agg = (df.groupby(["cohort", "event_key", "address"])
         .agg(score=("score", "max"), stake=("stake_usd", "sum"), pnl=("pnl_ex_post", "sum"))
         .reset_index())
print("Events after merging duplicates:")
print(agg.groupby("cohort")["event_key"].nunique().to_string())


def summary(d):
    stake = d["stake"].sum()
    return pd.Series({"n": len(d), "stake_k": round(stake / 1e3), "pnl_k": round(d["pnl"].sum() / 1e3),
                      "return_pct": round(100 * d["pnl"].sum() / stake, 1) if stake else np.nan})


rows = []
for q in QUANTILES:
    thr = agg["score"].quantile(q)
    for g in ("treatment", "control", "placebo"):
        d = agg[agg["cohort"] == g]
        for status, sub in (("suspect", d[d["score"] >= thr]), ("other", d[d["score"] < thr])):
            rows.append({"top": f"{100 * (1 - q):.1f}%", "cohort": g, "status": status, **summary(sub)})
thresholds = pd.DataFrame(rows)
print("\nSensitivity to the threshold:")
print(thresholds.to_string(index=False))
thresholds.to_csv(RESULTS_DIR / "validation_thresholds.csv", index=False, encoding="utf-8-sig")

agg["suspect"] = agg["score"] >= agg["score"].quantile(REF_QUANTILE)
print(f"\nEvent-level bootstrap, top {100 * (1 - REF_QUANTILE):.0f}%, {N_BOOT} draws:")
for g in ("treatment", "control", "placebo"):
    d = agg[agg["cohort"] == g]
    per_evt = np.array([[x.loc[x["suspect"], "pnl"].sum(), x.loc[x["suspect"], "stake"].sum(),
                         x.loc[~x["suspect"], "pnl"].sum(), x.loc[~x["suspect"], "stake"].sum()]
                        for _, x in d.groupby("event_key")])
    t = per_evt[rng.integers(0, len(per_evt), size=(N_BOOT, len(per_evt)))].sum(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        r_s, r_o = t[:, 0] / t[:, 1], t[:, 2] / t[:, 3]
    gap = r_s - r_o
    print(f"  {g:<10} suspect return: {100 * np.nanmedian(r_s):6.1f}% "
          f"[95% CI: {100 * np.nanpercentile(r_s, 2.5):6.1f}; {100 * np.nanpercentile(r_s, 97.5):6.1f}]"
          f" | gap > 0 in {100 * (gap[~np.isnan(gap)] > 0).mean():.0f}% of draws")

sus = agg[(agg["cohort"] == "treatment") & agg["suspect"]].sort_values("pnl", ascending=False)
print(f"\nTreatment: {len(sus)} suspects, total pnl {sus['pnl'].sum() / 1e3:.0f}k$")
for k in (1, 5, 10):
    rest = sus.iloc[k:]
    print(f"  without the top {k:>2}: pnl {rest['pnl'].sum() / 1e3:7.0f}k$, "
          f"return {100 * rest['pnl'].sum() / rest['stake'].sum():5.1f}%")

detail = (agg[agg["cohort"] == "treatment"].groupby("event_key")
          .apply(lambda x: pd.Series({
              "n_suspects": int(x["suspect"].sum()),
              "suspect_stake_k": round(x.loc[x["suspect"], "stake"].sum() / 1e3),
              "suspect_pnl_k": round(x.loc[x["suspect"], "pnl"].sum() / 1e3),
              "other_pnl_k": round(x.loc[~x["suspect"], "pnl"].sum() / 1e3)}), include_groups=False)
          .join(titles).sort_values("suspect_pnl_k", ascending=False))
detail.to_csv(RESULTS_DIR / "validation_events.csv", encoding="utf-8-sig")
detail["event_title"] = detail["event_title"].str.slice(0, 50)
print("\nTreatment, by event:")
print(detail[["event_title", "n_suspects", "suspect_stake_k", "suspect_pnl_k", "other_pnl_k"]]
      .to_string(index=False))
