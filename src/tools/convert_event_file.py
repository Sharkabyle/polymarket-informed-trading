"""One-off: convert the French annotated event file into the English format used by the scripts.

Usage (from the repository root):
  python src/tools/convert_event_file.py results/markets_polymarkets_annote.xlsx
Writes data/events_annotated.xlsx. Column names and coded values are translated;
free-text notes are left unchanged.
"""

import sys
from pathlib import Path

from openpyxl import load_workbook

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config import EVENTS_FILE  # noqa: E402

COLUMNS = {
    "categorie": "category", "type_info": "info_type", "retenu": "status",
    "date_annonce": "announcement_date", "heure_annonce_utc": "announcement_utc",
    "confiance": "confidence", "doublon_de": "duplicate_of", "actif": "asset", "sens": "asset_sign",
    "gagnant": "winner", "n_marches": "n_markets", "creation": "created_at",
    "cloture_prevue": "scheduled_close", "heure_spike_utc": "spike_utc",
    "prix_24h_avant_spike": "price_24h_before_spike", "prix_1h_avant_spike": "price_1h_before_spike",
}
VALUES = {
    "status": {"oui": "selected", "controle": "control", "a_verifier": "to_check",
               "non": "excluded", "placebo": "placebo"},
    "category": {"geopolitique": "geopolitics", "entreprises": "corporate",
                 "prix_distinctions": "awards", "sport_placebo": "sports_placebo"},
    "info_type": {"decision_secrete": "secret_decision", "info_publique": "public_info",
                  "hors_sujet": "off_topic", "a_verifier": "to_check"},
    "confidence": {"planifiée": "scheduled", "sourcée": "sourced", "approximative": "approximate",
                   "à vérifier": "to_check", "spike Polymarket": "polymarket_spike"},
}

if len(sys.argv) < 2:
    sys.exit(__doc__)
wb = load_workbook(Path(sys.argv[1]))
ws = wb["evenements"]
ws.title = "events"

cols = {}
for cell in ws[1]:
    cell.value = COLUMNS.get(cell.value, cell.value)
    cols[cell.value] = cell.column

for name, mapping in VALUES.items():
    if name in cols:
        for r in range(2, ws.max_row + 1):
            c = ws.cell(r, cols[name])
            c.value = mapping.get(c.value, c.value)

if "legende" in wb.sheetnames:
    del wb["legende"]
legend = wb.create_sheet("legend")
legend.append(["column", "meaning"])
for row in [
    ("status", "selected: treatment event; control: central bank decision; to_check; "
               "excluded (see note); placebo: sports match, sampled later"),
    ("announcement_utc", "time of the public announcement, UTC"),
    ("confidence", "scheduled, sourced, approximate, polymarket_spike or to_check"),
    ("duplicate_of", "event_id of the main event when several markets refer to the same announcement"),
    ("asset / asset_sign", "related financial asset (Yahoo Finance ticker) and expected direction if the event occurs"),
    ("spike_utc", "first minute the winning outcome exceeds 0.90 and never falls below 0.80 (step 06b)"),
]:
    legend.append(list(row))

EVENTS_FILE.parent.mkdir(parents=True, exist_ok=True)
wb.save(EVENTS_FILE)
print(f"Saved {EVENTS_FILE}")
