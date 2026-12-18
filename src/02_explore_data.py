"""Step 2: data coverage, categorical values and daily trade counts.

Output: results/trades_per_day.csv (full scan of trades, a few minutes).
"""

from config import connect, RESULTS_DIR

RESULTS_DIR.mkdir(parents=True, exist_ok=True)
con = connect()

# Time coverage (timestamps are Unix seconds)
print(con.sql("""
    SELECT to_timestamp(MIN(timestamp)) AS start, to_timestamp(MAX(timestamp)) AS end
    FROM trades
"""))

# Values of categorical columns, on a one-million-row sample
for col in ["role", "direction", "nonusdc_side"]:
    print(con.sql(f"""
        SELECT {col}, COUNT(*) AS n
        FROM (SELECT {col} FROM users LIMIT 1000000)
        GROUP BY {col}
    """))

# Format of outcome_prices on resolved markets
print(con.sql("""
    SELECT question, answer1, answer2, outcome_prices, end_date, volume
    FROM markets
    WHERE closed = 1 AND volume > 1000000
    LIMIT 5
""").df().to_string())

out = RESULTS_DIR / "trades_per_day.csv"
con.sql("""
    SELECT CAST(to_timestamp(timestamp) AS DATE) AS day, COUNT(*) AS n_trades
    FROM trades
    GROUP BY day
    ORDER BY day
""").df().to_csv(out, index=False)
print("Saved:", out)

con.close()
