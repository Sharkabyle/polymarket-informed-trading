"""Search markets by keyword in their question (case-insensitive).

Usage (from the repository root):
  python src/tools/search_markets.py maduro
  python src/tools/search_markets.py "nobel peace" 50
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config import connect  # noqa: E402

if len(sys.argv) < 2:
    sys.exit(__doc__)
keyword = sys.argv[1].lower()
limit = int(sys.argv[2]) if len(sys.argv) > 2 else 20

con = connect()
print(con.execute("""
    SELECT event_id, event_title, question, ROUND(volume) AS volume, end_date
    FROM markets
    WHERE lower(question) LIKE '%' || ? || '%'
    ORDER BY volume DESC
    LIMIT ?
""", [keyword, limit]).df().to_string(index=False))
con.close()
