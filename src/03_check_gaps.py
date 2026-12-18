"""Step 3: detect data gaps from results/trades_per_day.csv (no database access)."""

import matplotlib.pyplot as plt
import pandas as pd

from config import RESULTS_DIR, MIGRATION_DATE

df = pd.read_csv(RESULTS_DIR / "trades_per_day.csv", parse_dates=["day"])

plt.figure(figsize=(14, 5))
plt.plot(df["day"], df["n_trades"], color="black", linewidth=0.8)
plt.axvline(pd.Timestamp(MIGRATION_DATE), color="grey", linestyle="--", label="Contract migration")
plt.yscale("log")
plt.title("Trades per day")
plt.legend()
plt.tight_layout()
plt.savefig(RESULTS_DIR / "trades_per_day.png", dpi=150)
plt.show()

all_days = pd.date_range(df["day"].min(), df["day"].max())
missing = all_days.difference(df["day"])
print("Days without any trade:", len(missing))
print(list(missing.strftime("%Y-%m-%d")))

# Days below 20% of the 30-day rolling median
threshold = df["n_trades"].rolling(30).median() * 0.2
print("\nAbnormally low days:")
print(df[df["n_trades"] < threshold].to_string(index=False))
