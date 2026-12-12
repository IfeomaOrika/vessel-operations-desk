import csv
import math
import sqlite3
from datetime import datetime, timezone, timedelta
from pathlib import Path

DB = Path(__file__).parent / "vessel_observations.db"
REFERENCE = Path(__file__).parent / "singapore_pilot_boarding_reference.csv"

WINDOW_MINUTES = 30
MIN_POSITIONS = 3
MAX_GAP_MINUTES = 10
MOVEMENT_THRESHOLD_KM = 0.2
MAX_AGE_MINUTES = 60

STATUS_LABELS = {
    0: "Underway using engine",
    1: "At anchor",
    2: "Not under command",
    3: "Restricted manoeuvrability",
    4: "Constrained by draught",
    5: "Moored",
    6: "Aground",
    7: "Engaged in fishing",
    8: "Underway sailing",
    9: "Reserved",
    10: "Reserved",
    11: "Towing astern",
    12: "Pushing / towing alongside",
    13: "Reserved",
    14: "AIS-SART",
    15: "Undefined",
}


def distance_km(lat1, lon1, lat2, lon2):
    radius = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = (
        math.sin(dp / 2) ** 2
        + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    )
    return radius * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def parse_time(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def movement_for(history, ground_lat, ground_lon):
    if len(history) < MIN_POSITIONS:
        return "Insufficient movement data", None, None

    oldest = history[-1]
    latest = history[0]

    try:
        elapsed = (parse_time(latest["observed_at"]) -
                   parse_time(oldest["observed_at"])).total_seconds() / 60

        if elapsed < 5:
            return "Insufficient movement data", None, elapsed
        for newer, older in zip(history, history[1:]):
            gap = (
                parse_time(newer["observed_at"]) -
                parse_time(older["observed_at"])
            ).total_seconds() / 60
            if gap > MAX_GAP_MINUTES:
                return "Insufficient movement data", None, elapsed

        old_distance = distance_km(
            float(oldest["latitude"]), float(oldest["longitude"]),
            ground_lat, ground_lon
        )
        new_distance = distance_km(
            float(latest["latitude"]), float(latest["longitude"]),
            ground_lat, ground_lon
        )
    except (TypeError, ValueError, KeyError):
        return "Insufficient movement data", None, None

    change = new_distance - old_distance

    if change <= -MOVEMENT_THRESHOLD_KM:
        label = "Moving closer"
    elif change >= MOVEMENT_THRESHOLD_KM:
        label = "Moving away"
    else:
        label = "No significant movement"

    return label, change, elapsed


with open(REFERENCE, newline="") as f:
    grounds = list(csv.DictReader(f))

now = datetime.now(timezone.utc)
cutoff = (now - timedelta(minutes=WINDOW_MINUTES)).strftime("%Y-%m-%dT%H:%M:%S")

conn = sqlite3.connect(DB)
conn.row_factory = sqlite3.Row

latest_rows = conn.execute("""
    WITH latest AS (
        SELECT mmsi, MAX(observed_at) AS latest_seen
        FROM observations
        WHERE region = 'Singapore Strait'
        GROUP BY mmsi
    )
    SELECT o.vessel_name, o.mmsi, o.destination, o.latitude,
           o.longitude, o.speed, o.navigation_status, o.observed_at
    FROM latest l
    JOIN observations o
      ON o.region = 'Singapore Strait'
     AND o.mmsi = l.mmsi
     AND o.observed_at = l.latest_seen
""").fetchall()

histories = {}
for row in latest_rows:
    mmsi = row["mmsi"]
    histories[mmsi] = conn.execute("""
        SELECT latitude, longitude, observed_at
        FROM observations
        WHERE region = 'Singapore Strait'
          AND mmsi = ?
          AND observed_at >= ?
        ORDER BY observed_at DESC
    """, (mmsi, cutoff)).fetchall()

conn.close()

vessels = []

for row in latest_rows:
    try:
        observed = parse_time(row["observed_at"])
        age = (now - observed).total_seconds() / 60
        lat = float(row["latitude"])
        lon = float(row["longitude"])

        if age < 0 or age > MAX_AGE_MINUTES:
            continue
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            continue
    except (TypeError, ValueError, AttributeError):
        continue

    try:
        speed = float(row["speed"]) if row["speed"] is not None else None
    except (TypeError, ValueError):
        speed = None

    try:
        status = int(row["navigation_status"]) if row["navigation_status"] is not None else None
    except (TypeError, ValueError):
        status = None

    history = histories.get(row["mmsi"], [])

    for ground in grounds:
        ground_lat = float(ground["latitude"])
        ground_lon = float(ground["longitude"])
        d = distance_km(lat, lon, ground_lat, ground_lon)

        if d > 10:
            continue

        zone = (
            "Within 2 km" if d <= 2
            else "Near ground" if d <= 5
            else "Within 5–10 km"
        )

        movement, change, elapsed = movement_for(
            history, ground_lat, ground_lon
        )

        vessels.append({
            "name": row["vessel_name"] or "Unknown",
            "mmsi": row["mmsi"],
            "ground": ground["code"],
            "distance": d,
            "zone": zone,
            "movement": movement,
            "change": change,
            "elapsed": elapsed,
            "speed": speed,
            "status": STATUS_LABELS.get(status, "Unknown"),
            "age": age,
            "anomaly": speed is not None and speed > 40,
"status_warning": status in (1, 5) and speed is not None and speed > 2,
            "destination": row["destination"] or "",
        })

nearest = {}
for vessel in vessels:
    mmsi = vessel["mmsi"]
    if mmsi not in nearest or vessel["distance"] < nearest[mmsi]["distance"]:
        nearest[mmsi] = vessel
vessels = list(nearest.values())

print("SINGAPORE PILOT BOARDING GROUND OPERATIONAL WATCHLIST")
print(f"Latest AIS positions no older than {MAX_AGE_MINUTES} minutes")
print(f"Movement window: {WINDOW_MINUTES} minutes")
print(f"Minimum positions: {MIN_POSITIONS}")
print(f"Significant distance change: {MOVEMENT_THRESHOLD_KM:.1f} km")
print()
print("OPERATIONAL SUMMARY")
print(f"Vessels monitored: {len(vessels)}")
print(f"Within 2 km: {sum(v['zone'] == 'Within 2 km' for v in vessels)}")
print(f"Moving closer: {sum(v['movement'] == 'Moving closer' for v in vessels)}")
print(f"Speed/status review alerts: {sum(v['status_warning'] for v in vessels)}")
print()

for ground in grounds:
    matches = [v for v in vessels if v["ground"] == ground["code"]]

    print(f'{ground["code"]} — {ground["name"]}')
    print(
        f'  Within 2 km: {sum(v["zone"] == "Within 2 km" for v in matches)} | '
        f'Near ground: {sum(v["zone"] == "Near ground" for v in matches)} | '
        f'Within 5–10 km: {sum(v["zone"] == "Within 5–10 km" for v in matches)} | '
        f'Review alerts: {sum(v["status_warning"] for v in matches)}'
    )

    for v in sorted(matches, key=lambda x: x["distance"]):
        speed_text = (
            f'{v["speed"]:.1f} kn'
            if v["speed"] is not None else "Unknown speed"
        )
        change_text = (
            f'{v["change"]:+.2f} km over {v["elapsed"]:.0f} min'
            if v["change"] is not None else "Change unavailable"
        )
        flag = " | SPEED ANOMALY" if v["anomaly"] else ""
        if v["status_warning"]:
            flag += " | REVIEW: speed conflicts with anchor/moored status"

        print(
            f'  {v["zone"]}: {v["name"]} | MMSI {v["mmsi"]} | '
            f'{v["distance"]:.2f} km | {speed_text} | '
            f'{v["status"]} | {v["movement"]} ({change_text}) | '
            f'{v["age"]:.0f} min old{flag} | '
            f'Destination: {v["destination"]}'
        )

    print()
