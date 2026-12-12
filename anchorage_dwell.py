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

df = pd.read_sql_query("""
SELECT mmsi, latitude, longitude, speed,
       navigation_status, observed_at
FROM observations
WHERE region = 'Singapore Strait'
  AND julianday(observed_at) >= julianday('now', '-3 hours')
ORDER BY mmsi, observed_at
""", db)
db.close()

df["observed_at"] = pd.to_datetime(
    df["observed_at"], utc=True, format="mixed"
)

results = []

for mmsi, group in df.groupby("mmsi"):
    group = group.sort_values("observed_at")
    latest = group.iloc[-1]

    if pd.isna(latest.latitude) or pd.isna(latest.longitude):
        continue

    latest_matches = [
        c for c, p in polygons.items()
        if p.covers(Point(latest.longitude, latest.latitude))
    ]
    if not latest_matches:
        continue

    current_code = latest_matches[0]
    segment = []

    for _, row in group.iterrows():
        if pd.isna(row.latitude) or pd.isna(row.longitude):
            segment = []
            continue

        matches = [
            c for c, p in polygons.items()
            if p.covers(Point(row.longitude, row.latitude))
        ]
        code = matches[0] if matches else None

        if code != current_code:
            segment = []
            continue

        if segment and (
            row.observed_at - segment[-1].observed_at
        ).total_seconds() > 1800:
            segment = []

        segment.append(row)

    if not segment:
        continue

    duration = (
        segment[-1].observed_at - segment[0].observed_at
    ).total_seconds() / 60

    results.append((current_code, mmsi, duration, len(segment)))

print("SINGAPORE ANCHORAGE DWELL-TIME")
print("Vessels currently inside:", len(results))

for code in sorted(polygons):
    rows = [r for r in results if r[0] == code]
    durations = sorted(r[2] for r in rows)
    median = durations[len(durations)//2] if durations else 0
    print(
        f"{code}: {len(rows)} vessels | "
        f"Median observed dwell: {median:.1f} min"
    )

print("\nANCHORAGE CONGESTION SUMMARY")
for code in sorted(polygons):
    durations = [r[2] for r in results if r[0] == code]
    print(
        f"{code}: Vessels={len(durations)} | "
        f"Over 1 hour={sum(d > 60 for d in durations)} | "
        f"Over 2 hours={sum(d > 120 for d in durations)}"
    )

print("\nLONG-DWELL VESSEL WATCHLIST")
for code, mmsi, duration, reports in sorted(
    results, key=lambda r: r[2], reverse=True
):
    if duration >= 120:
        print(
            f"{code} | MMSI {mmsi} | "
            f"{duration:.1f} min | {reports} reports"
        )

print("\nDwell is observed presence within the same anchorage.")
print("History is limited to 3 hours; gaps over 30 minutes reset the clock.")

pd.DataFrame(
    results,
    columns=["anchorage", "mmsi", "observed_dwell_minutes", "ais_reports"]
).to_csv("singapore_anchorage_dwell.csv", index=False)

print("\nExported: singapore_anchorage_dwell.csv")

db = sqlite3.connect(
    "file:vessel_observations.db?mode=ro", uri=True, timeout=30
)
static = pd.read_sql_query("""
SELECT mmsi, vessel_name, imo_number, call_sign,
       vessel_type, destination
FROM vessel_static_data
WHERE region = 'Singapore Strait'
""", db)
db.close()

watchlist = pd.DataFrame(
    results,
    columns=["anchorage", "mmsi", "observed_dwell_minutes", "ais_reports"]
)

watchlist["mmsi"] = watchlist["mmsi"].astype(str)
static["mmsi"] = static["mmsi"].astype(str)

watchlist = watchlist.merge(static, on="mmsi", how="left")
watchlist.to_csv("singapore_anchorage_dwell.csv", index=False)

print("\nEnriched watchlist exported.")
print("Vessels with names:", watchlist["vessel_name"].notna().sum())
print("Vessels with IMO:", watchlist["imo_number"].notna().sum())
