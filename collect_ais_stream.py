import asyncio
import hashlib
import json
import sqlite3
from pathlib import Path
from datetime import datetime, timezone

import websockets

DATABASE = Path(__file__).resolve().parent / "vessel_observations.db"
URL = "wss://ais.openwaters.io/v1/stream"
REGIONS = {
    "Nigeria": (2.0, 2.5, 9.0, 7.5),
    "Rotterdam": (51.5, 3.5, 52.5, 5.0),
    "Singapore Strait": (1.0, 103.0, 2.0, 104.5),
    "English Channel": (49.5, -5.5, 51.5, 2.0),
}

SUBSCRIPTION = {
    "type": "subscribe",
    "bbox": [list(bounds) for bounds in REGIONS.values()]
}

def region_for(data):
    lat = data.get("lat")
    lon = data.get("lon")
    if lat is None or lon is None:
        return None

    for name, (min_lat, min_lon, max_lat, max_lon) in REGIONS.items():
        if min_lat <= lat <= max_lat and min_lon <= lon <= max_lon:
            return name
    return None

POSITION_TYPES = {
    "PositionReport",
    "StandardClassBPositionReport"
}


def setup_database():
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

        db.execute("""
            CREATE TABLE IF NOT EXISTS vessel_static_data (
                region TEXT,
                mmsi TEXT,
                vessel_name TEXT,
                imo_number INTEGER,
                call_sign TEXT,
                vessel_type INTEGER,
                destination TEXT,
                source TEXT,
                updated_at TEXT,
                raw_json TEXT,
                PRIMARY KEY (region, mmsi)
            )
        """)


def save_static(data):
    region = region_for(data)
    if not region:
        return
    msg = data.get("message", {})
    mmsi = str(data.get("mmsi") or msg.get("UserID") or "")
    if not mmsi:
        return

    with sqlite3.connect(DATABASE) as db:
        db.execute("""
            INSERT INTO vessel_static_data (
                region, mmsi, vessel_name, imo_number,
                call_sign, vessel_type, destination,
                source, updated_at, raw_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(region, mmsi) DO UPDATE SET
                vessel_name = COALESCE(excluded.vessel_name, vessel_name),
                imo_number = COALESCE(excluded.imo_number, imo_number),
                call_sign = COALESCE(excluded.call_sign, call_sign),
                vessel_type = COALESCE(excluded.vessel_type, vessel_type),
                destination = COALESCE(excluded.destination, destination),
                source = excluded.source,
                updated_at = excluded.updated_at,
                raw_json = excluded.raw_json
            WHERE excluded.updated_at >= updated_at
        """, (
            region,
            mmsi,
            msg.get("Name"),
            msg.get("ImoNumber"),
            msg.get("CallSign"),
            msg.get("Type"),
            msg.get("Destination"),
            data.get("source"),
            data.get("time"),
            json.dumps(data, sort_keys=True)
        ))


def save_position(data):
    region = region_for(data)
    if not region:
        return 0
    msg = data.get("message", {})
    mmsi = str(data.get("mmsi") or msg.get("UserID") or "")
    lat = data.get("lat")
    lon = data.get("lon")
    observed_at = data.get("time")

    if not mmsi or lat is None or lon is None or not observed_at:
        return 0

    raw_json = json.dumps(data, sort_keys=True)
    dedup_key = hashlib.sha256(
        (data.get("id", "") + raw_json).encode("utf-8")
    ).hexdigest()

    with sqlite3.connect(DATABASE) as db:
        static = db.execute("""
            SELECT vessel_name, destination
            FROM vessel_static_data
            WHERE region = ? AND mmsi = ?
        """, (region, mmsi)).fetchone()

        name, destination = static if static else (None, None)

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
            region,
            mmsi,
            name,
            lon,
            lat,
            msg.get("Sog"),
            msg.get("Cog"),
            msg.get("TrueHeading"),
            msg.get("NavigationalStatus"),
            destination,
            observed_at,
            data.get("source"),
            datetime.now(timezone.utc).isoformat(),
            dedup_key,
            raw_json,
            'Open Waters WebSocket'
        ))

        return cursor.rowcount


async def main():
    setup_database()
    saved = 0
    received = 0

    print("Connecting to Open Waters...")
    print("Regions: " + ", ".join(REGIONS.keys()))
    print("Press Ctrl+C to stop.\n")

    try:
        async with websockets.connect(URL) as ws:
            await ws.recv()
            await ws.send(json.dumps(SUBSCRIPTION))
            print("Connected. Listening for AIS messages...\n")

            while True:
                data = json.loads(await ws.recv())

                if data.get("type") != "event":
                    continue

                kind = data.get("msg_type")

                if kind == "ShipStaticData":
                    save_static(data)

                elif kind in POSITION_TYPES:
                    received += 1
                    saved += save_position(data)

                    if received % 25 == 0:
                        print(
                            f"Position reports: {received} | "
                            f"New records saved: {saved}"
                        )

    except KeyboardInterrupt:
        print("\nCollector stopped.")

    finally:
        print(f"Position reports received: {received}")
        print(f"New observations saved: {saved}")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
