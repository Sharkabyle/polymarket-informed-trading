"""Step 10: real-time universe and signal candidates (Part II).

Nothing depends on outcomes or announcement times:
- universe: ALL resolved markets in the selected categories, whether the event happened or not
- each taker trade is described only with information available at its timestamp
- follow_price: price at which a follower could enter (first trade >= 60 s after the signal)

Two full scans of users. Run once.
Tables: universe_markets, universe_trades, universe_wallet_market_first, wallet_first,
signal_candidates
"""

from config import connect

START, END = "2024-01-01", "2026-09-30"
MIN_VOLUME = 20_000
CATEGORIES = [  # (category, regex): the first match wins
    ("geopolitics", r"strike|airstrike|military|invade|invasion|missile|capture|ceasefire|troops"
                    r"|attack on|bomb|nuclear|sanction|tariff|coup|regime|blockade|war with"
                    r"|out as|out by|out in"),
    ("corporate", r"acquire|acquisition|merger|ipo |announce|launch|release|partnership|next ceo"
                  r"|microstrategy|layoff|bankrupt|delist|approve"),
    ("nominations", r"nominat|appoint|pick for|secretary of|fed chair|pope|running mate|cabinet"
                    r"|ambassador|attorney general|replace .* as"),
    ("justice", r"pardon|sentenced|sentence|verdict|indict|convicted|ruling|supreme court|scotus"),
    ("awards", r"nobel|oscar|academy award|person of the year|ballon d.or|grammy|golden globe|emmy"
               r"|eurovision|game awards|pulitzer"),
]
EXCLUSIONS = r" vs\.? |price of|above \$|below \$|reach \$|hit \$|up or down|o/u|over/under"

MIN_CANDIDATE_STAKE = 500   # dollars (finer rules are applied in the backtests)
MAX_CANDIDATE_AGE = 30      # days
FOLLOW_DELAY = 60           # seconds between the signal and the follower's entry

con = connect()

case_category = " ".join(f"WHEN regexp_matches(txt, '{p}') THEN '{c}'" for c, p in CATEGORIES)
any_category = " OR ".join(f"regexp_matches(txt, '{p}')" for _, p in CATEGORIES)
con.execute(f"""
    CREATE OR REPLACE TABLE universe_markets AS
    SELECT id AS market_id, event_id, question, event_title, volume, created_at, end_date,
           CASE outcome_prices WHEN '[''1'', ''0'']' THEN 'token1' ELSE 'token2' END AS winning_side,
           CASE {case_category} END AS category
    FROM (SELECT *, lower(question || ' ' || coalesce(event_title, '')) AS txt FROM markets)
    WHERE closed = 1
      AND volume >= {MIN_VOLUME}
      AND end_date BETWEEN '{START}' AND '{END}'
      AND outcome_prices IN ('[''1'', ''0'']', '[''0'', ''1'']')
      AND ({any_category})
      AND NOT regexp_matches(txt, '{EXCLUSIONS}')
""")
print(con.sql("""
    SELECT category, COUNT(*) AS n_markets, ROUND(SUM(volume) / 1e6) AS volume_millions
    FROM universe_markets GROUP BY category ORDER BY category
"""))

# Taker trades (scan 1). bet_side: outcome the taker bets on (buy a token or sell the other one)
con.execute("""
    CREATE OR REPLACE TABLE universe_trades AS
    SELECT u.timestamp AS ts, u.transaction_hash, u.log_index, u.market_id, u.address,
           u.direction, u.nonusdc_side, u.price, u.usd_amount,
           CASE WHEN u.direction = 'BUY' THEN u.price ELSE 1 - u.price END AS p_eff,
           CASE WHEN u.direction = 'BUY' THEN u.nonusdc_side
                WHEN u.nonusdc_side = 'token1' THEN 'token2' ELSE 'token1' END AS bet_side
    FROM users u
    JOIN universe_markets m USING (market_id)
    WHERE u.role = 'taker' AND u.usd_amount > 0 AND u.price > 0 AND u.price < 1
""")
print(con.sql("SELECT COUNT(*) AS n_taker_trades, COUNT(DISTINCT address) AS n_wallets FROM universe_trades"))

# History of large bettors (scan 2)
con.execute(f"""
    CREATE OR REPLACE TABLE universe_wallet_market_first AS
    SELECT address, market_id, MIN(timestamp) AS first_ts
    FROM users
    WHERE address IN (SELECT DISTINCT address FROM universe_trades
                      WHERE usd_amount >= {MIN_CANDIDATE_STAKE})
    GROUP BY address, market_id
""")
con.execute("""
    CREATE OR REPLACE TABLE wallet_first AS
    SELECT address, MIN(first_ts) AS first_ts FROM universe_wallet_market_first GROUP BY address
""")

# Candidates: large trades from recent wallets, history measured at the time of the trade
con.execute(f"""
    CREATE OR REPLACE TABLE signal_candidates_raw AS
    WITH c AS (
        SELECT t.*, (t.ts - w.first_ts) / 86400.0 AS age_days
        FROM universe_trades t JOIN wallet_first w USING (address)
        WHERE t.usd_amount >= {MIN_CANDIDATE_STAKE}
          AND t.ts - w.first_ts <= {MAX_CANDIDATE_AGE} * 86400
    ),
    nm AS (
        SELECT c.transaction_hash, c.log_index,
               COUNT(DISTINCT wm.market_id) FILTER (WHERE wm.market_id <> c.market_id) AS n_prior_markets
        FROM c
        LEFT JOIN universe_wallet_market_first wm ON wm.address = c.address AND wm.first_ts < c.ts
        GROUP BY c.transaction_hash, c.log_index
    )
    SELECT c.*, nm.n_prior_markets FROM c JOIN nm USING (transaction_hash, log_index)
""")

# Market context: volume over the previous 24 h and follower's entry price
con.execute("""
    CREATE OR REPLACE TABLE volume_24h AS
    SELECT c.transaction_hash, c.log_index, COALESCE(SUM(t.usd_amount), 0) AS volume_24h_before
    FROM signal_candidates_raw c
    LEFT JOIN universe_trades t ON t.market_id = c.market_id AND t.ts >= c.ts - 86400 AND t.ts < c.ts
    GROUP BY c.transaction_hash, c.log_index
""")
con.execute(f"""
    CREATE OR REPLACE TABLE signal_candidates AS
    WITH follow AS (
        SELECT c.transaction_hash, c.log_index, t.ts AS follow_ts,
               CASE WHEN t.nonusdc_side = c.bet_side THEN t.price ELSE 1 - t.price END AS follow_price
        FROM (SELECT *, ts + {FOLLOW_DELAY} AS ts_min FROM signal_candidates_raw) c
        ASOF LEFT JOIN universe_trades t ON t.market_id = c.market_id AND t.ts >= c.ts_min
    )
    SELECT c.*, v.volume_24h_before,
           c.usd_amount / (v.volume_24h_before + c.usd_amount) AS volume_share_24h,
           f.follow_ts, f.follow_price,
           m.category, m.event_id, m.question, m.end_date, m.created_at,
           c.bet_side = m.winning_side AS bet_won
    FROM signal_candidates_raw c
    JOIN volume_24h v USING (transaction_hash, log_index)
    LEFT JOIN follow f USING (transaction_hash, log_index)
    JOIN universe_markets m USING (market_id)
""")

print(con.sql("""
    SELECT category, COUNT(*) AS n_candidates, COUNT(DISTINCT address) AS n_wallets,
           COUNT(DISTINCT market_id) AS n_markets,
           ROUND(AVG(bet_won::INT), 3) AS win_rate, ROUND(AVG(p_eff), 3) AS avg_price
    FROM signal_candidates GROUP BY category ORDER BY category
"""))
con.close()
