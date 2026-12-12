import json
import math
import sqlite3
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

DB_PATH = Path(__file__).parent / "vessel_observations.db"
CACHE_PATH = Path(__file__).parent / "nwb_haven_cache.json"

HARBOUR_URL = (
    "https://geo.rijkswaterstaat.nl/services/ogc/gdr/"
    "fis_vnds/ogc/features/v1/collections/nwb_haven/items"
    "?bbox=4.2,51.85,5.0,52.52&limit=1000"
)

MIN_DURATION_HOURS = 2
MAX_GAP_MINUTES = 30
MAX_DISPLACEMENT_METRES = 50
MAX_HARBOUR_DISTANCE_METRES = 300


def load_harbours():
    if CACHE_PATH.exists():
        age = datetime.now().timestamp() - CACHE_PATH.stat().st_mtime
        if age < 86400:
            return json.loads(CACHE_PATH.read_text())

    request = urllib.request.Request(
        HARBOUR_URL,
        headers={"Accept": "application/geo+json"}
    )

    with urllib.request.urlopen(request, timeout=60) as response:
        data = json.loads(response.read())

    CACHE_PATH.write_text(json.dumps(data))
    return data


def extract_lines(geometry):
    if not geometry:
        return

    kind = geometry.get("type")
    coords = geometry.get("coordinates", [])

    if kind == "LineString":
        yield coords
    elif kind == "MultiLineString":
        yield from coords
    elif kind == "GeometryCollection":
        for item in geometry.get("geometries", []):
            yield from extract_lines(item)


def segment_distance(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    length2 = dx * dx + dy * dy

    if length2 == 0:
        return math.hypot(px - ax, py - ay)

    t = max(0, min(
        1,
        ((px - ax) * dx + (py - ay) * dy) / length2
    ))

    return math.hypot(
        px - (ax + t * dx),
        py - (ay + t * dy)
    )


def distance_to_line(lat, lon, coordinates):
    scale_x = 111320 * math.cos(math.radians(lat))
    scale_y = 111320

    points = [
        ((x - lon) * scale_x, (y - lat) * scale_y)
        for x, y, *_ in coordinates
    ]

    if not points:
        return float("inf")

    if len(points) == 1:
        return math.hypot(*points[0])

    return min(
        segment_distance(0, 0, *a, *b)
        for a, b in zip(points, points[1:])
    )


def prepare_harbours():
    data = load_harbours()
    harbours = []

    for feature in data.get("features", []):
        props = feature.get("properties", {})
        name = props.get("name", "Unnamed")
        city = props.get("city", "")

        for line in extract_lines(feature.get("geometry")):
            if line:
                harbours.append((name, city, line))

    return harbours


def analyse_port_stays():
    harbours = prepare_harbours()

    conn = sqlite3.connect(DB_PATH)

    rows = conn.execute("""
        SELECT
            mmsi,
            vessel_name,
            longitude,
            latitude,
            speed,
            navigation_status,
            observed_at
        FROM observations
        WHERE region = 'Rotterdam'
          AND julianday(observed_at) >= julianday('now', '-24 hours')
        ORDER BY mmsi, observed_at
    """).fetchall()

    conn.close()

    vessels = {}

    for row in rows:
        mmsi = str(row[0])
        vessels.setdefault(mmsi, []).append(row)

    results = []

    for mmsi, records in vessels.items():
        segments = []
        current = []

        for record in records:
            _, _, lon, lat, speed, status, observed_at = record

            stationary = (
                status == 5
                and speed is not None
                and speed <= 0.5
                and lon is not None
                and lat is not None
            )

            if not stationary:
                if current:
                    segments.append(current)
                    current = []
                continue

            timestamp = datetime.fromisoformat(
                observed_at.replace("Z", "+00:00")
            )

            if current:
                previous_time = datetime.fromisoformat(
                    current[-1][6].replace("Z", "+00:00")
                )

                gap = (
                    timestamp - previous_time
                ).total_seconds() / 60

                if gap > MAX_GAP_MINUTES:
                    segments.append(current)
                    current = []

            current.append(record)

        if current:
            segments.append(current)

        for segment in segments:
            if len(segment) < 2:
                continue

            times = [
                datetime.fromisoformat(r[6].replace("Z", "+00:00"))
                for r in segment
            ]

            duration = (
                times[-1] - times[0]
            ).total_seconds() / 3600

            if duration < MIN_DURATION_HOURS:
                continue

            gaps = [
                (b - a).total_seconds() / 60
                for a, b in zip(times, times[1:])
            ]

            if not gaps or max(gaps) > MAX_GAP_MINUTES:
                continue

            first_lat = segment[0][3]
            first_lon = segment[0][2]

            displacements = []

            for record in segment:
                lat, lon = record[3], record[2]

                dy = (lat - first_lat) * 111320
                dx = (
                    (lon - first_lon)
                    * 111320
                    * math.cos(math.radians(first_lat))
                )

                displacements.append(math.hypot(dx, dy))

            max_displacement = max(displacements)

            if max_displacement > MAX_DISPLACEMENT_METRES:
                continue

            centre_lat = sum(r[3] for r in segment) / len(segment)
            centre_lon = sum(r[2] for r in segment) / len(segment)

            matches = []

            for name, city, coordinates in harbours:
                distance = distance_to_line(
                    centre_lat,
                    centre_lon,
                    coordinates
                )
                matches.append((distance, name, city))

            distance, harbour, city = min(matches)

            if distance > MAX_HARBOUR_DISTANCE_METRES:
                continue

            latest_age = (
                datetime.now(timezone.utc) - times[-1]
            ).total_seconds() / 60

            results.append({
                "Vessel": segment[-1][1] or "Unknown",
                "MMSI": mmsi,
                "Harbour feature": harbour,
                "City": city,
                "Distance (m)": round(distance, 1),
                "Duration (hours)": round(duration, 2),
                "Reports": len(segment),
                "Maximum gap (min)": round(max(gaps), 1),
                "Displacement (m)": round(max_displacement, 1),
                "Last report": segment[-1][6],
                "Observation status": (
                    "Current" if latest_age <= 30 else "Last observed"
                ),
            })

    return sorted(
        results,
        key=lambda item: item["Distance (m)"]
    )
