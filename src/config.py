"""Shared configuration: paths and DuckDB connection."""

import sys
from pathlib import Path

import duckdb

sys.stdout.reconfigure(encoding="utf-8")  # correct display of DuckDB tables on Windows

# Raw data and database live outside the repository (about 60 GB)
DATA_DIR = Path("C:/polymarket_data")
RAW_DIR = DATA_DIR / "raw"
TMP_DIR = DATA_DIR / "tmp"
DB_PATH = DATA_DIR / "polymarket.duckdb"

# Repository folders
PROJECT_DIR = Path(__file__).resolve().parent.parent
EVENTS_FILE = PROJECT_DIR / "data" / "events_annotated.xlsx"  # manually annotated events
RESULTS_DIR = PROJECT_DIR / "results"

MIGRATION_DATE = "2026-04-28"  # Polymarket exchange contract migration
PARQUET_FILES = ["markets", "users", "trades"]


def connect():
    """Open the DuckDB database with the project's memory settings."""
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(DB_PATH))
    con.execute("SET memory_limit = '6GB'")
    con.execute(f"SET temp_directory = '{TMP_DIR.as_posix()}'")
    return con
