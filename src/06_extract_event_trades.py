"""Step 6: extract wallet-level trades around each announcement.

Input: data/events_annotated.xlsx (sheet "events")
- treatment: status = selected, with an announcement time (UTC)
- control:   status = control (central bank decisions)
- placebo:   random sample of simple matches; reference time = scheduled close

Tables: events, event_markets, event_trades (window: 30 days before to 1 day after)
Output: results/events_without_time.csv (selected events still missing a time)
"""

import pandas as pd

from config import connect, EVENTS_FILE, RESULTS_DIR

DAYS_BEFORE, DAYS_AFTER = 30, 1
N_PLACEBO = 60
SEED = 42

ev = pd.read_excel(EVENTS_FILE, sheet_name="events")
ev["event_id"] = ev["event_id"].astype(str)
ev["announcement"] = pd.to_datetime(ev["announcement_utc"], errors="coerce").dt.tz_localize("UTC")

studied = ev[ev["status"].isin(["selected", "control"])].copy()
no_time = studied[studied["announcement"].isna()]
studied = studied.dropna(subset=["announcement"])
studied["cohort"] = studied["status"].map({"selected": "treatment", "control": "control"})

# Placebo: simple matches only (no "More Markets", no player props)
placebo = ev[(ev["status"] == "placebo")
             & ~ev["event_title"].str.contains("More Markets", case=False, na=False)
             & (ev["n_markets"] <= 3)]
placebo = placebo.sample(min(N_PLACEBO, len(placebo)), random_state=SEED).copy()
placebo["announcement"] = (pd.to_datetime(placebo["scheduled_close"])  # stored in Paris time
                           .dt.tz_localize("Europe/Paris", ambiguous="NaT", nonexistent="shift_forward")
                           .dt.tz_convert("UTC"))
placebo = placebo.dropna(subset=["announcement"])
placebo["cohort"] = "placebo"

events = pd.concat([studied, placebo], ignore_index=True)
events["announcement_ts"] = (events["announcement"] - pd.Timestamp("1970-01-01", tz="UTC")) // pd.Timedelta(seconds=1)
events["duplicate_of"] = events["duplicate_of"].astype("string")
events["asset"] = events["asset"].astype("string")
events["asset_sign"] = pd.to_numeric(events["asset_sign"], errors="coerce")
events = events[["event_id", "event_title", "cohort", "category", "announcement",
                 "announcement_ts", "duplicate_of", "asset", "asset_sign"]]

print(events.groupby("cohort").size().rename("n_events").to_string())
if len(no_time):
    out = RESULTS_DIR / "events_without_time.csv"
    no_time[["event_id", "event_title", "status", "announcement_date", "note"]].to_csv(
        out, index=False, encoding="utf-8-sig")
    print(f"\n{len(no_time)} selected events without an announcement time, skipped: {out}")

con = connect()
con.register("ev_df", events)
con.execute("CREATE OR REPLACE TABLE events AS SELECT * FROM ev_df")

# Markets of each event and their winning side
con.execute("""
    CREATE OR REPLACE TABLE event_markets AS
    SELECT e.event_id, m.id AS market_id, m.question, m.answer1, m.answer2,
           CASE m.outcome_prices
               WHEN '[''1'', ''0'']' THEN 'token1'
               WHEN '[''0'', ''1'']' THEN 'token2'
           END AS winning_side
    FROM events e
    JOIN markets m ON m.event_id = e.event_id
""")
print(con.sql("SELECT COUNT(*) AS n_markets, COUNT(winning_side) AS n_resolved FROM event_markets"))

# Wallet-level trades in the study window (full scan of users, a few minutes)
before, after = DAYS_BEFORE * 86400, DAYS_AFTER * 86400
con.execute(f"""
    CREATE OR REPLACE TABLE event_trades AS
    SELECT e.event_id, e.cohort, u.market_id, u.timestamp,
           to_timestamp(u.timestamp) AS dt,
           (e.announcement_ts - u.timestamp) / 3600.0 AS hours_before,
           u.address, u.role, u.direction, u.nonusdc_side,
           CASE WHEN u.nonusdc_side = 'token1' THEN em.answer1 ELSE em.answer2 END AS outcome,
           u.price, u.usd_amount, u.token_amount, u.transaction_hash, u.log_index,
           u.nonusdc_side = em.winning_side AS is_winning_outcome,
           (u.direction = 'BUY') = (u.nonusdc_side = em.winning_side) AS correct_bet  -- buy winner or sell loser
    FROM users u
    JOIN event_markets em ON u.market_id = em.market_id
    JOIN events e ON e.event_id = em.event_id
    WHERE em.winning_side IS NOT NULL
      AND u.timestamp BETWEEN e.announcement_ts - {before} AND e.announcement_ts + {after}
""")

print(con.sql("""
    SELECT cohort,
           COUNT(DISTINCT event_id) AS n_events,
           COUNT(*) AS n_rows,
           COUNT(DISTINCT address) AS n_wallets,
           ROUND(SUM(usd_amount) / 1e6, 1) AS volume_millions
    FROM event_trades
    GROUP BY cohort ORDER BY cohort
"""))

print("\nTreatment events, trades before the announcement:")
print(con.sql("""
    SELECT e.event_title,
           COUNT(t.address) AS n_rows_before,
           ROUND(SUM(t.usd_amount) / 1e3) AS volume_k_before
    FROM events e
    LEFT JOIN event_trades t ON t.event_id = e.event_id AND t.hours_before > 0
    WHERE e.cohort = 'treatment'
    GROUP BY e.event_title
    ORDER BY volume_k_before DESC NULLS LAST
""").df().to_string(index=False))

con.close()
