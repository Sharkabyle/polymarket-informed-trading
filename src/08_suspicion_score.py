"""Step 8: suspicion score, version 1, per (event, wallet) pair.

Five ex ante criteria, each converted into a percentile rank (1 = most suspicious):
wallet age, markets traded before the bet, stake, time between last bet and
announcement, taker share. The score is their mean; the top 1% are suspects.

Tables: wallet_market_first, features (wallet_event + n_prior_markets), scores
"""

from config import connect

MIN_STAKE = 100          # ignore stakes below $100
SUSPECT_QUANTILE = 0.99  # top 1%
CASE_EVENT_ID = "16180"  # case study: "Maduro out by...?"

con = connect()

# First trade of each wallet on each market (full scan of users)
con.execute("""
    CREATE OR REPLACE TABLE wallet_market_first AS
    SELECT address, market_id, MIN(timestamp) AS first_ts
    FROM users
    WHERE address IN (SELECT DISTINCT address FROM wallet_event)
    GROUP BY address, market_id
""")

# Markets traded before the first bet on the event (no look-ahead)
con.execute("""
    CREATE OR REPLACE TABLE features AS
    SELECT we.*, COUNT(wm.market_id) AS n_prior_markets
    FROM wallet_event we
    LEFT JOIN wallet_market_first wm
           ON wm.address = we.address AND wm.first_ts < we.first_event_trade_ts
    GROUP BY ALL
""")

con.execute(f"""
    CREATE OR REPLACE TABLE scores AS
    WITH r AS (
        SELECT *,
               1 - percent_rank() OVER (ORDER BY age_days)              AS r_age,
               1 - percent_rank() OVER (ORDER BY n_prior_markets)       AS r_specialization,
               percent_rank()     OVER (ORDER BY stake_usd)             AS r_stake,
               1 - percent_rank() OVER (ORDER BY last_bet_hours_before) AS r_timing,
               percent_rank()     OVER (ORDER BY taker_share)           AS r_taker
        FROM features
        WHERE stake_usd >= {MIN_STAKE}
    )
    SELECT *, (r_age + r_specialization + r_stake + r_timing + r_taker) / 5 AS score
    FROM r
""")
threshold = con.execute(f"SELECT quantile_cont(score, {SUSPECT_QUANTILE}) FROM scores").fetchone()[0]
con.execute("ALTER TABLE scores ADD COLUMN suspect BOOLEAN")
con.execute(f"UPDATE scores SET suspect = score >= {threshold}")
print(f"Top {100 * (1 - SUSPECT_QUANTILE):.0f}% threshold: score >= {threshold:.3f}")

print("\nSuspects vs other wallets (ex post variables):")
print(con.sql("""
    SELECT cohort, suspect, COUNT(*) AS n,
           ROUND(AVG((winner_exposure_usd > 0)::INT), 3) AS correct_rate,
           ROUND(SUM(stake_usd) / 1e3) AS stake_k,
           ROUND(SUM(pnl_ex_post) / 1e3) AS pnl_k,
           ROUND(100 * SUM(pnl_ex_post) / SUM(stake_usd), 1) AS return_pct
    FROM scores
    GROUP BY cohort, suspect ORDER BY cohort, suspect
""").df().to_string(index=False))

print("\nCase study: top 10 wallets by score:")
print(con.sql(f"""
    SELECT left(address, 10) AS wallet, ROUND(score, 3) AS score, suspect,
           ROUND(age_days, 1) AS age_days, n_prior_markets, ROUND(stake_usd) AS stake_usd,
           ROUND(last_bet_hours_before, 1) AS last_bet_h, ROUND(taker_share, 2) AS taker_share,
           ROUND(pnl_ex_post) AS pnl_ex_post
    FROM scores
    WHERE event_id = '{CASE_EVENT_ID}'
    ORDER BY score DESC
    LIMIT 10
""").df().to_string(index=False))

print("\nTreatment: 20 most suspicious pairs:")
print(con.sql("""
    SELECT left(e.event_title, 45) AS event, left(s.address, 10) AS wallet,
           ROUND(s.score, 3) AS score, ROUND(s.age_days, 1) AS age_days, s.n_prior_markets,
           ROUND(s.stake_usd) AS stake_usd, ROUND(s.last_bet_hours_before, 1) AS last_bet_h,
           ROUND(s.pnl_ex_post) AS pnl_ex_post
    FROM scores s
    JOIN events e USING (event_id)
    WHERE s.cohort = 'treatment'
    ORDER BY s.score DESC
    LIMIT 20
""").df().to_string(index=False))

con.close()
