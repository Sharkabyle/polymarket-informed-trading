"""Step 7: wallet profiles and first diagnostics.

Tables:
- wallets:      one row per wallet, from its full Polymarket history
- wallet_event: one row per (event, wallet), trades BEFORE the announcement only
Ex ante variables (usable in the score): age, stake, timing, taker share.
Ex post variables (evaluation only): winner_exposure_usd, pnl_ex_post.
"""

from config import connect

MAX_AGE_DAYS = 7        # "fresh" wallet
MAX_MARKETS = 5         # "specialised" wallet
CASE_EVENT_ID = "16180"  # case study: "Maduro out by...?"

con = connect()

# Full history of every wallet present in event_trades (full scan of users)
con.execute("""
    CREATE OR REPLACE TABLE wallets AS
    SELECT address,
           MIN(timestamp) AS first_trade_ts,
           COUNT(*) AS n_trades_total,
           COUNT(DISTINCT market_id) AS n_markets_total,
           SUM(usd_amount) AS volume_total
    FROM users
    WHERE address IN (SELECT DISTINCT address FROM event_trades)
    GROUP BY address
""")
print(con.sql("SELECT COUNT(*) AS n_wallets FROM wallets"))

con.execute("""
    CREATE OR REPLACE TABLE wallet_event AS
    WITH agg AS (
        SELECT event_id, cohort, address,
               COUNT(*) AS n_trades,
               SUM(usd_amount) AS stake_usd,
               MIN(timestamp) AS first_event_trade_ts,
               MAX(hours_before) AS first_bet_hours_before,
               MIN(hours_before) AS last_bet_hours_before,
               SUM(CASE WHEN role = 'taker' THEN usd_amount ELSE 0 END) / SUM(usd_amount) AS taker_share,
               SUM(CASE WHEN correct_bet THEN usd_amount ELSE -usd_amount END) AS winner_exposure_usd,
               -- profit if the position is held until resolution
               SUM(CASE WHEN direction = 'BUY' THEN -usd_amount ELSE usd_amount END)
                 + SUM(CASE WHEN is_winning_outcome
                            THEN CASE WHEN direction = 'BUY' THEN token_amount ELSE -token_amount END
                            ELSE 0 END) AS pnl_ex_post
        FROM event_trades
        WHERE hours_before > 0
        GROUP BY event_id, cohort, address
    )
    SELECT a.*,
           (a.first_event_trade_ts - w.first_trade_ts) / 86400.0 AS age_days,
           w.n_markets_total, w.n_trades_total,
           a.stake_usd / w.volume_total AS event_volume_share
    FROM agg a
    JOIN wallets w USING (address)
""")
print(con.sql("SELECT cohort, COUNT(*) AS n_pairs FROM wallet_event GROUP BY cohort ORDER BY cohort"))

# Diagnostic 1: share of taker volume on the correct side, by window
print("\nShare of taker volume on the correct outcome, by window before the announcement:")
print(con.sql("""
    SELECT cohort,
           CASE WHEN hours_before > 168 THEN '1. more than 7 days'
                WHEN hours_before > 24  THEN '2. 1 to 7 days'
                WHEN hours_before > 1   THEN '3. 1 to 24 hours'
                ELSE                         '4. last hour' END AS time_window,
           COUNT(*) AS n_trades,
           ROUND(SUM(CASE WHEN correct_bet THEN usd_amount ELSE 0 END) / SUM(usd_amount), 3) AS correct_share
    FROM event_trades
    WHERE role = 'taker' AND hours_before > 0
    GROUP BY cohort, time_window ORDER BY cohort, time_window
""").df().to_string(index=False))

# Diagnostic 2: fresh and specialised wallets
print(f"\nFresh (< {MAX_AGE_DAYS} days) and specialised (<= {MAX_MARKETS} markets) wallets:")
print(con.sql(f"""
    SELECT cohort,
           COUNT(*) AS n_fresh,
           ROUND(SUM(stake_usd) / 1e3) AS stake_k,
           ROUND(100 * SUM(stake_usd) / ANY_VALUE(cohort_volume), 2) AS pct_cohort_volume,
           ROUND(AVG((winner_exposure_usd > 0)::INT), 3) AS correct_rate,
           ROUND(SUM(pnl_ex_post) / 1e3) AS pnl_k
    FROM wallet_event
    JOIN (SELECT cohort, SUM(stake_usd) AS cohort_volume FROM wallet_event GROUP BY cohort) USING (cohort)
    WHERE age_days < {MAX_AGE_DAYS} AND n_markets_total <= {MAX_MARKETS}
    GROUP BY cohort ORDER BY cohort
""").df().to_string(index=False))

# Diagnostic 3: case study, wallets most exposed to the correct outcome
print("\nCase study: wallets most exposed to the correct outcome before the announcement:")
print(con.sql(f"""
    SELECT left(address, 10) AS wallet, ROUND(age_days, 1) AS age_days, n_markets_total,
           ROUND(stake_usd) AS stake_usd, ROUND(last_bet_hours_before, 1) AS last_bet_h,
           ROUND(taker_share, 2) AS taker_share, ROUND(pnl_ex_post) AS pnl_ex_post
    FROM wallet_event
    WHERE event_id = '{CASE_EVENT_ID}'
    ORDER BY winner_exposure_usd DESC
    LIMIT 15
""").df().to_string(index=False))

con.close()
