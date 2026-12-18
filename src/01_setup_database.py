"""Step 1: create DuckDB views on the Parquet files and print their schemas.

Views read the files on demand (nothing is copied). Rerun only if the files move.
"""

from config import connect, RAW_DIR, PARQUET_FILES

con = connect()

for name in PARQUET_FILES:
    path = (RAW_DIR / f"{name}.parquet").as_posix()
    con.execute(f"CREATE OR REPLACE VIEW {name} AS SELECT * FROM read_parquet('{path}')")

for name in PARQUET_FILES:
    print(f"\n=== {name} ===")
    print(con.sql(f"DESCRIBE {name}"))
    print(con.sql(f"SELECT COUNT(*) AS n FROM {name}"))

con.close()
