"""Build a small, frozen demo copy of the AIS database for Streamlit Cloud.

Keeps the newest ROWS position reports (without the raw JSON payloads),
plus all vessel particulars, status events, destination changes and notes.
Output: demo/vessel_observations_demo.db  (committed to the repo; the full
database stays on this machine).
"""
import sqlite3
from pathlib import Path

ROOT = Path(__file__).parent
SRC = ROOT / "vessel_observations.db"
import os
OUT = Path(os.environ.get("DEMO_OUT", ROOT / "demo" / "ais_demo.db"))
ROWS = 100_000

OUT.parent.mkdir(exist_ok=True)
if OUT.exists():
    OUT.unlink()

src = sqlite3.connect(f"file:{SRC}?mode=ro", uri=True)
con = sqlite3.connect(OUT)
for (name, sql) in src.execute(
        "SELECT name, sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
    con.execute(sql)
for (sql,) in src.execute("SELECT sql FROM sqlite_master WHERE type='index' AND sql IS NOT NULL").fetchall():
    con.execute(sql)

hi = src.execute("SELECT max(id) FROM observations").fetchone()[0]
lo = src.execute("SELECT min(id) FROM observations").fetchone()[0]
lo = max(lo, hi - ROWS + 1)  # newest ROWS position reports
cols = [r[1] for r in src.execute("PRAGMA table_info(observations)")]
sel = ", ".join("''" if c == "raw_json" else c for c in cols)
ph = ", ".join("?" * len(cols))
cur = src.execute(f"SELECT {sel} FROM observations WHERE id >= ? ORDER BY id", (lo,))
while True:
    batch = cur.fetchmany(20000)
    if not batch:
        break
    con.executemany(f"INSERT INTO observations ({', '.join(cols)}) VALUES ({ph})", batch)
for t in ("vessel_static_data", "vessel_events", "destination_changes", "vessel_watchlist", "operator_notes"):
    rows = src.execute(f"SELECT * FROM {t}").fetchall()
    if rows:
        con.executemany(f"INSERT INTO {t} VALUES ({', '.join('?' * len(rows[0]))})", rows)
con.commit()
src.close()
con.execute("VACUUM")
n = con.execute("SELECT count(*), min(observed_at), max(observed_at) FROM observations").fetchone()
con.close()
print(f"{OUT}: {OUT.stat().st_size/1e6:.1f} MB, {n[0]:,} observations from {n[1]} to {n[2]}")
