"""Step 4: check the markets/trades join and coverage before and after the contract migration.

- n_found close to n_markets: markets.id = trades.market_id works
- similar volume ratios before and after: no trades lost after the migration
"""

from config import connect, MIGRATION_DATE

con = connect()

# Filter first, then sample (USING SAMPLE would be applied before the WHERE clause)
con.execute(f"""
    CREATE OR REPLACE TABLE join_sample AS
    SELECT id, question, volume,
           CASE WHEN end_date < '{MIGRATION_DATE}' THEN 'before' ELSE 'after' END AS period
    FROM markets
    WHERE closed = 1 AND volume > 500000
      AND end_date BETWEEN '2025-11-01' AND '2026-09-30'
    ORDER BY random()
    LIMIT 200
""")
print(con.sql("SELECT period, COUNT(*) AS n FROM join_sample GROUP BY period"))

print(con.sql("""
    WITH vol AS (
        SELECT market_id, SUM(usd_amount) AS computed_volume
        FROM trades
        WHERE market_id IN (SELECT id FROM join_sample)
        GROUP BY market_id
    )
    SELECT s.period,
           COUNT(*) AS n_markets,
           COUNT(v.market_id) AS n_found,
           SUM(v.computed_volume) / SUM(s.volume) AS volume_ratio,
           MEDIAN(v.computed_volume / s.volume) AS median_ratio
    FROM join_sample s
    LEFT JOIN vol v ON v.market_id = s.id
    GROUP BY s.period
""").df().to_string())

con.close()
