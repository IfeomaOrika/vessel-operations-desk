import json
import sqlite3
import urllib.request
import urllib.parse
import hashlib
from datetime import datetime, timezone

DATABASE = "vessel_observations.db"

REGIONS = {
    "Nigeria": "2.0,2.5,9.0,7.5",
    "Rotterdam": "51.5,3.5,52.5,5.0",
    "Singapore Strait": "1.0,103.0,2.0,104.5",
    "English Channel": "49.5,-5.5,51.5,2.0",
}

def create_database():
    with sqlite3.connect(DATABASE) as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS observations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                region TEXT NOT NULL,
                mmsi TEXT,
                vessel_name TEXT,
                longitude REAL,
                latitude REAL,
                speed REAL,
                course REAL,
                heading REAL,
                navigation_status INTEGER,
                destination TEXT,
                observed_at TEXT,
                source TEXT,
                collected_at TEXT NOT NULL,
                dedup_key TEXT NOT NULL,
                raw_json TEXT NOT NULL,
                collection_method TEXT,
                UNIQUE(region, dedup_key)
            )
        """)

        columns = {
            row[1] for row in db.execute(
                "PRAGMA table_info(observations)"
            )
        }
        if "collection_method" not in columns:
            db.execute(
                "ALTER TABLE observations ADD COLUMN collection_method TEXT"
            )


def collect_region(name, bbox):
    params = urllib.parse.urlencode({
        "bbox": bbox,
        "max_age": "2h",
        "max_age_moving": "2h"
    })

    url = "https://ais.openwaters.io/v1/vessels?" + params
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "vessel-operations-desk/0.1"}
    )

    with urllib.request.urlopen(request, timeout=90) as response:
        data = json.loads(response.read())

    features = data.get("features", [])
    collected_at = datetime.now(timezone.utc).isoformat()

    inserted = 0

    with sqlite3.connect(DATABASE) as db:
        for vessel in features:
            p = vessel.get("properties", {})
            coordinates = vessel.get("geometry", {}).get("coordinates", [])

            longitude = coordinates[0] if len(coordinates) >= 2 else None
            latitude = coordinates[1] if len(coordinates) >= 2 else None

            raw_json = json.dumps(vessel, sort_keys=True)
            dedup_key = hashlib.sha256(
                (name + raw_json).encode("utf-8")
            ).hexdigest()

            cursor = db.execute("""
                INSERT OR IGNORE INTO observations (
                    region, mmsi, vessel_name,
                    longitude, latitude, speed, course,
                    heading, navigation_status, destination,
                    observed_at, source, collected_at,
                    dedup_key, raw_json, collection_method
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                name,
                str(p.get("mmsi")) if p.get("mmsi") is not None else None,
                p.get("name"),
                longitude,
                latitude,
                p.get("sog"),
                p.get("cog"),
                p.get("heading"),
                p.get("nav_status"),
                p.get("destination"),
                p.get("seen"),
                p.get("source"),
                collected_at,
                dedup_key,
                raw_json,
                'Open Waters HTTP'
            ))

            inserted += cursor.rowcount

    print(
        f"{name}: {len(features)} records retrieved; "
        f"{inserted} new records saved"
    )

def main():
    create_database()
    print("Collecting AIS observations...\n")

    for name, bbox in REGIONS.items():
        try:
            collect_region(name, bbox)
        except Exception as error:
            print(f"{name}: collection failed - {error}")

    with sqlite3.connect(DATABASE) as db:
        total = db.execute(
            "SELECT COUNT(*) FROM observations"
        ).fetchone()[0]

    print(f"\nCollection complete. Total stored observations: {total}")
    print(f"Database: {DATABASE}")

if __name__ == "__main__":
    main()
