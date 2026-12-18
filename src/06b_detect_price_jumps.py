"""Step 6b: date the arrival of information from price jumps and update the event file.

For each selected event, the price of the winning outcome is tracked minute by minute on
its main market. The information time (t_info) is the first minute at which the price
exceeds HIGH and never falls back below FLOOR until resolution.

Outputs: results/price_jumps.csv and results/prices/<event_id>.png
Event file update (a backup is made first):
- new columns spike_utc, price_24h_before_spike, price_1h_before_spike
- empty announcement_utc is filled with the spike (confidence = polymarket_spike);
  existing announcement times are kept
"""

import shutil
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd
from openpyxl import load_workbook
from openpyxl.styles import Font

from config import connect, EVENTS_FILE, RESULTS_DIR

HIGH, FLOOR = 0.90, 0.80
PLOT_BEFORE, PLOT_AFTER = pd.Timedelta(days=3), pd.Timedelta(hours=6)
PLOT_DIR = RESULTS_DIR / "prices"
PLOT_DIR.mkdir(parents=True, exist_ok=True)

ev = pd.read_excel(EVENTS_FILE, sheet_name="events")
ev = ev[ev["status"] == "selected"].copy()
ev["event_id"] = ev["event_id"].astype(str)
ev["declared"] = pd.to_datetime(ev["announcement_utc"], errors="coerce")
ev = ev[["event_id", "event_title", "declared"]]

con = connect()
con.register("ev_df", ev)

# Main market: the one won by an outcome other than "No", else the largest market
con.execute("""
    CREATE OR REPLACE TABLE main_market AS
    WITH m AS (
        SELECT e.event_id, mk.id AS market_id, mk.question, mk.volume,
               CASE mk.outcome_prices WHEN '[''1'', ''0'']' THEN 'token1'
                                      WHEN '[''0'', ''1'']' THEN 'token2' END AS winning_side,
               CASE mk.outcome_prices WHEN '[''1'', ''0'']' THEN mk.answer1
                                      WHEN '[''0'', ''1'']' THEN mk.answer2 END AS winning_outcome
        FROM ev_df e
        JOIN markets mk ON mk.event_id = e.event_id
    )
    SELECT * FROM m
    WHERE winning_side IS NOT NULL
    QUALIFY row_number() OVER (PARTITION BY event_id ORDER BY (winning_outcome = 'No'), volume DESC) = 1
""")

# Volume-weighted price of the winning outcome per minute (trade price converted to winner's side)
prices = con.sql("""
    SELECT mm.event_id, (t.timestamp // 60) * 60 AS minute_ts,
           SUM(CASE WHEN t.nonusdc_side = mm.winning_side THEN t.price ELSE 1 - t.price END
               * t.usd_amount) / SUM(t.usd_amount) AS price
    FROM trades t
    JOIN main_market mm ON t.market_id = mm.market_id
    WHERE t.usd_amount > 0
    GROUP BY mm.event_id, minute_ts
""").df()
main = con.sql("SELECT event_id, question, winning_outcome FROM main_market").df()
con.close()

prices["minute"] = pd.to_datetime(prices["minute_ts"], unit="s")
prices = prices.sort_values(["event_id", "minute"])


def price_at(series, t):
    """Last known price at time t (None if no trade before)."""
    before = series[series.index <= t]
    return round(before.iloc[-1], 3) if len(before) else None


rows = []
for _, e in ev.merge(main, on="event_id", how="left").iterrows():
    s = prices.loc[prices["event_id"] == e["event_id"]].set_index("minute")["price"]
    if s.empty:
        rows.append({"event_id": e["event_id"], "event_title": e["event_title"],
                     "remark": "no trade on main market"})
        continue

    future_min = s[::-1].cummin()[::-1]
    hit = (s >= HIGH) & (future_min >= FLOOR)
    t_info = hit.idxmax() if hit.any() else None
    declared = e["declared"]
    rows.append({
        "event_id": e["event_id"], "event_title": e["event_title"],
        "main_market": e["question"], "winning_outcome": e["winning_outcome"],
        "t_info_utc": t_info, "declared_utc": declared,
        "gap_minutes": round((declared - t_info).total_seconds() / 60)
                       if t_info is not None and pd.notna(declared) else None,
        "price_24h_before": price_at(s, t_info - pd.Timedelta(hours=24)) if t_info is not None else None,
        "price_1h_before": price_at(s, t_info - pd.Timedelta(hours=1)) if t_info is not None else None,
        "remark": "" if t_info is not None else "no clear jump",
    })

    center = t_info if t_info is not None else declared
    if center is None or pd.isna(center):
        continue
    window = s[(s.index >= center - PLOT_BEFORE) & (s.index <= center + PLOT_AFTER)]
    if window.empty:
        continue
    fig, ax = plt.subplots(figsize=(10, 4))
    ax.plot(window.index, window.values, color="black", linewidth=1)
    if t_info is not None:
        ax.axvline(t_info, color="black", linestyle="--", linewidth=1, label="t_info (price jump)")
    if pd.notna(declared):
        ax.axvline(declared, color="grey", linestyle=":", linewidth=1.5, label="declared time")
    ax.set_ylim(0, 1)
    ax.set_ylabel("Price of the winning outcome")
    ax.set_title(f"{e['event_title'][:70]}\n{str(e['question'])[:90]}", fontsize=9)
    ax.legend(loc="upper left", fontsize=8)
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(PLOT_DIR / f"{e['event_id']}.png", dpi=120)
    plt.close(fig)

res = pd.DataFrame(rows)
res.to_csv(RESULTS_DIR / "price_jumps.csv", index=False, encoding="utf-8-sig")
print(res.assign(event_title=res["event_title"].str.slice(0, 45))[
    ["event_title", "t_info_utc", "declared_utc", "gap_minutes",
     "price_24h_before", "price_1h_before", "remark"]].to_string(index=False))

# Update the event file cell by cell (keeps formatting)
backup = EVENTS_FILE.with_name(EVENTS_FILE.stem + "_backup.xlsx")
try:
    shutil.copy(EVENTS_FILE, backup)
    wb = load_workbook(EVENTS_FILE)
except PermissionError:
    sys.exit("Cannot open the event file: close it in Excel and run again.")

ws = wb["events"]
cols = {c.value: c.column for c in ws[1]}
for name in ["spike_utc", "price_24h_before_spike", "price_1h_before_spike"]:
    if name not in cols:
        cols[name] = ws.max_column + 1
        ws.cell(row=1, column=cols[name], value=name).font = Font(bold=True)

spikes = res.dropna(subset=["t_info_utc"]).set_index("event_id")
n_filled = n_kept = 0
for r in range(2, ws.max_row + 1):
    eid = str(ws.cell(r, cols["event_id"]).value)
    if ws.cell(r, cols["status"]).value != "selected" or eid not in spikes.index:
        continue
    sp = spikes.loc[eid]
    spike = pd.Timestamp(sp["t_info_utc"]).strftime("%Y-%m-%d %H:%M")
    ws.cell(r, cols["spike_utc"], spike)
    ws.cell(r, cols["price_24h_before_spike"], sp["price_24h_before"])
    ws.cell(r, cols["price_1h_before_spike"], sp["price_1h_before"])
    cell = ws.cell(r, cols["announcement_utc"])
    if cell.value in (None, ""):
        cell.value = spike
        ws.cell(r, cols["announcement_date"], spike[:10])
        ws.cell(r, cols["confidence"], "polymarket_spike")
        n_filled += 1
    else:
        n_kept += 1

try:
    wb.save(EVENTS_FILE)
except PermissionError:
    sys.exit("Cannot save the event file: close it in Excel and run again.")
print(f"\nEvent file updated: {n_filled} missing times filled from spikes, {n_kept} existing times kept.")
print(f"Backup: {backup}")
