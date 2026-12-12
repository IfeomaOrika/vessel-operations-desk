import sqlite3
import pandas as pd
from shapely.geometry import Polygon, Point

refs = pd.read_csv("singapore_anchorage_geofences.csv")
polygons = {
    code: Polygon(list(zip(g.longitude, g.latitude)))
    for code, g in refs.groupby("code")
}

db = sqlite3.connect(
    "file:vessel_observations.db?mode=ro", uri=True, timeout=30
)

sql = """
WITH ranked AS (
    SELECT *, ROW_NUMBER() OVER (
        PARTITION BY mmsi ORDER BY observed_at DESC, rowid DESC
    ) AS rn
    FROM observations
    WHERE region = 'Singapore Strait'
      AND observed_at >= datetime('now', '-60 minutes')
)
SELECT mmsi, latitude, longitude, speed, navigation_status
FROM ranked WHERE rn = 1
"""
df = pd.read_sql_query(sql, db)
db.close()

counts = {c: {"stationary": 0, "moving": 0, "review": 0}
          for c in polygons}
seen = set()

for _, v in df.iterrows():
    if pd.isna(v.latitude) or pd.isna(v.longitude):
        continue
    matches = [c for c, p in polygons.items()
               if p.covers(Point(v.longitude, v.latitude))]
    if not matches:
        continue

    code = matches[0]
    if v.mmsi in seen:
        continue
    seen.add(v.mmsi)

    status, speed = v.navigation_status, v.speed
    if status in (1, 5) and pd.notna(speed) and speed <= 1:
        category = "stationary"
    elif status in (1, 5) and pd.notna(speed) and speed > 2:
        category = "review"
    elif pd.notna(speed) and speed > 1:
        category = "moving"
    else:
        category = "review"

    counts[code][category] += 1

print("ANCHORAGE VESSEL CLASSIFICATION")
for code, values in counts.items():
    print(code, values)
print("TOTAL", {
    k: sum(v[k] for v in counts.values())
    for k in ("stationary", "moving", "review")
})
