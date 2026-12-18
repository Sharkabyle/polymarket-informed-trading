"""Step 5: keyword-based selection of candidate events.

Outputs:
- tables candidate_markets (one row per market) and candidate_events (one row per event)
- results/candidate_events.csv: all non-sports events plus a random sample of matches,
  to be annotated by hand (status, announcement_utc, source), which gives data/events_annotated.xlsx
"""

from config import connect, RESULTS_DIR

# (category, priority, regex on question + event title); lowest priority wins
CATEGORIES = [
    ("sports_placebo", 0, r" vs\.? |f1 drivers|super bowl|world series|stanley cup|nba champion"),
    ("awards", 1, r"nobel|oscar|person of the year|ballon d.or|pulitzer|booker"),
    ("justice", 2, r"supreme court|indict|verdict|convicted|sentenced|ruling|pardon"),
    ("nominations", 3, r"nominat|fed chair|secretary of|appoint|next ceo|next pope|attorney general"),
    ("geopolitics", 4, r"strike on|airstrike|military action|invade|invasion|missile|capture"),
    ("corporate", 5, r"acquire|acquisition|merger|ipo |announce"),
    ("macro", 6, r"fomc|rate cut|rate hike|interest rate|fed decision"),
]
INFO_TYPE = {
    "awards": "secret_decision", "justice": "secret_decision", "nominations": "secret_decision",
    "geopolitics": "secret_decision", "corporate": "to_check", "macro": "public_info",
    "sports_placebo": "placebo",
}
# Events without a single announcement time, or too fragmented
EXCLUSIONS = r"\.\.\.|fdv|market cap|continues through|ends on|how many|margin of victory"

MIN_EVENT_VOLUME = 1_000_000
START, END = "2024-01-01", "2026-09-30"
N_PLACEBO = 150

RESULTS_DIR.mkdir(parents=True, exist_ok=True)
con = connect()
cats = ", ".join(f"('{c}', {p}, '{m}')" for c, p, m in CATEGORIES)
types = ", ".join(f"('{c}', '{t}')" for c, t in INFO_TYPE.items())

# 1. Candidate markets (no volume filter yet, to keep every market of an event)
con.execute(f"""
    CREATE OR REPLACE TABLE candidate_markets AS
    SELECT m.id AS market_id, m.event_id, m.event_title, m.question,
           m.answer1, m.answer2, m.outcome_prices, m.neg_risk,
           m.volume, m.created_at, m.end_date, k.category,
           CASE m.outcome_prices
               WHEN '[''1'', ''0'']' THEN m.answer1
               WHEN '[''0'', ''1'']' THEN m.answer2
           END AS winning_outcome
    FROM markets m
    JOIN (VALUES {cats}) AS k(category, priority, pattern)
      ON regexp_matches(lower(m.question || ' ' || coalesce(m.event_title, '')), k.pattern)
    WHERE m.closed = 1
      AND m.end_date BETWEEN '{START}' AND '{END}'
      AND NOT regexp_matches(lower(coalesce(m.event_title, m.question)), '{EXCLUSIONS}')
    QUALIFY row_number() OVER (PARTITION BY m.id ORDER BY k.priority) = 1
""")

# 2. One row per event, filtered on total event volume
con.execute(f"""
    CREATE OR REPLACE TABLE candidate_events AS
    SELECT c.event_id,
           any_value(c.event_title) AS event_title,
           any_value(c.category) AS category,
           any_value(t.info_type) AS info_type,
           COUNT(*) AS n_markets,
           ROUND(SUM(c.volume)) AS volume,
           MIN(c.created_at) AS created_at,
           MAX(c.end_date) AS scheduled_close,
           CASE WHEN COUNT(*) = 1 THEN any_value(c.winning_outcome)
                ELSE string_agg(CASE WHEN c.winning_outcome = 'Yes' THEN c.question END, ' | ')
           END AS winner
    FROM candidate_markets c
    JOIN (VALUES {types}) AS t(category, info_type) USING (category)
    GROUP BY c.event_id
    HAVING SUM(c.volume) >= {MIN_EVENT_VOLUME}
""")

# 3. Export: every non-sports event plus a reproducible random sample of matches
con.execute("SELECT setseed(0.42)").fetchall()
events = con.sql(f"""
    SELECT *, NULL::VARCHAR AS announcement_utc, NULL::VARCHAR AS source, NULL::VARCHAR AS status
    FROM (
        SELECT * FROM candidate_events WHERE category <> 'sports_placebo'
        UNION ALL
        SELECT * FROM (SELECT * FROM candidate_events WHERE category = 'sports_placebo'
                       ORDER BY random() LIMIT {N_PLACEBO})
    )
    ORDER BY category, volume DESC
""").df()
con.close()

out = RESULTS_DIR / "candidate_events.csv"
events.to_csv(out, index=False, encoding="utf-8-sig")
print(events.groupby(["info_type", "category"]).agg(
    n_events=("event_id", "count"),
    volume_millions=("volume", lambda v: round(v.sum() / 1e6, 1))).to_string())
print(f"\n{len(events)} events exported to {out}")

preview = events.assign(winner=events["winner"].str.slice(0, 70))
for cat in preview["category"].unique():
    print(f"\n=== {cat} ===")
    print(preview[preview["category"] == cat].head(10)[
        ["event_title", "volume", "scheduled_close", "winner"]].to_string(index=False))
