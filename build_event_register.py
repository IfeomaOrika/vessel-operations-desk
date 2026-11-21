import sqlite3

from datetime import datetime, timezone

DB_PATH = "vessel_observations.db"

STATUS_LABELS = {
    0: "Under way using engine",
    1: "At anchor",
    2: "Not under command",
    3: "Restricted manoeuvrability",
    4: "Constrained by draught",
    5: "Moored",
    6: "Aground",
    7: "Engaged in fishing",
    8: "Under way sailing",
    9: "Reserved",
    10: "Reserved",
    11: "Power-driven vessel towing astern",
    12: "Power-driven vessel pushing ahead or towing alongside",
    13: "Reserved",
    14: "AIS-SART active",
    15: "Undefined"
}


def classify_event(previous_status, current_status):
    if previous_status == 5 and current_status == 0:
        return "Departure transition"

    if previous_status == 0 and current_status == 5:
        return "Moored transition"

    if previous_status == 1 and current_status == 0:
        return "Leaving anchor transition"

    if previous_status == 0 and current_status == 1:
        return "Anchoring transition"

    return "Other navigation-status change"


def classify_confidence(interval):
    if interval <= 30:
        return "High confidence"

    if interval <= 120:
        return "Medium confidence"

    return "Data gap"


def main():
    db = sqlite3.connect(DB_PATH)

    db.execute("""
        CREATE TABLE IF NOT EXISTS vessel_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            region TEXT NOT NULL,
            mmsi TEXT NOT NULL,
            vessel_name TEXT,
            event_type TEXT NOT NULL,
            previous_status INTEGER NOT NULL,
            current_status INTEGER NOT NULL,
            previous_status_label TEXT,
            current_status_label TEXT,
            previous_observed_at TEXT NOT NULL,
            observed_at TEXT NOT NULL,
            interval_minutes REAL NOT NULL,
            previous_longitude REAL,
            previous_latitude REAL,
            longitude REAL,
            latitude REAL,
            source TEXT,
            created_at TEXT NOT NULL,
            UNIQUE (
                region, mmsi, previous_observed_at,
                observed_at, previous_status, current_status
            )
        )
    """)

    # Add the new field to existing databases without deleting records.
    columns = {
        row[1]
        for row in db.execute("PRAGMA table_info(vessel_events)")
    }

    if "confidence_label" not in columns:
        db.execute("""
            ALTER TABLE vessel_events
            ADD COLUMN confidence_label TEXT
        """)

    # Classify all previously stored events.
    db.execute("""
        UPDATE vessel_events
        SET confidence_label = CASE
            WHEN interval_minutes <= 30 THEN 'High confidence'
            WHEN interval_minutes <= 120 THEN 'Medium confidence'
            ELSE 'Data gap'
        END
    """)

    query = """
    WITH ordered AS (
        SELECT
            region,
            mmsi,
            vessel_name,
            observed_at,
            navigation_status,
            longitude,
            latitude,
            source,

            LAG(navigation_status) OVER (
                PARTITION BY region, mmsi
                ORDER BY observed_at, id
            ) AS previous_status,

            LAG(observed_at) OVER (
                PARTITION BY region, mmsi
                ORDER BY observed_at, id
            ) AS previous_observed_at,

            LAG(longitude) OVER (
                PARTITION BY region, mmsi
                ORDER BY observed_at, id
            ) AS previous_longitude,

            LAG(latitude) OVER (
                PARTITION BY region, mmsi
                ORDER BY observed_at, id
            ) AS previous_latitude

        FROM observations
    )

    SELECT
        region, mmsi, vessel_name,
        previous_status, navigation_status,
        previous_observed_at, observed_at,
        previous_longitude, previous_latitude,
        longitude, latitude, source

    FROM ordered

    WHERE previous_status IS NOT NULL
      AND navigation_status IS NOT NULL
      AND previous_status != navigation_status
      AND previous_observed_at IS NOT NULL
      AND observed_at > previous_observed_at

    ORDER BY observed_at
    """

    rows = db.execute(query).fetchall()
    inserted = 0

    for row in rows:
        (
            region, mmsi, name,
            old_status, new_status,
            old_time, new_time,
            old_lon, old_lat,
            lon, lat, source
        ) = row

        old_dt = datetime.fromisoformat(
            old_time.replace("Z", "+00:00")
        )

        new_dt = datetime.fromisoformat(
            new_time.replace("Z", "+00:00")
        )

        interval = (
            new_dt - old_dt
        ).total_seconds() / 60

        event_type = classify_event(old_status, new_status)
        confidence = classify_confidence(interval)

        old_label = STATUS_LABELS.get(
            old_status, "Unrecognised status"
        )

        new_label = STATUS_LABELS.get(
            new_status, "Unrecognised status"
        )

        cursor = db.execute("""
            INSERT OR IGNORE INTO vessel_events (
                region, mmsi, vessel_name, event_type,
                previous_status, current_status,
                previous_status_label, current_status_label,
                previous_observed_at, observed_at, interval_minutes,
                previous_longitude, previous_latitude,
                longitude, latitude, source, created_at,
                confidence_label
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            region, mmsi, name, event_type,
            old_status, new_status,
            old_label, new_label,
            old_time, new_time, round(interval, 2),
            old_lon, old_lat, lon, lat, source,
            datetime.now(timezone.utc).isoformat(),
            confidence
        ))

        inserted += cursor.rowcount

    db.commit()

    total = db.execute(
        "SELECT COUNT(*) FROM vessel_events"
    ).fetchone()[0]

    print("VESSEL EVENT REGISTER")
    print("New events added:", inserted)
    print("Total events stored:", total)

    print("\nEVENTS BY REGION")

    for row in db.execute("""
        SELECT region, COUNT(*)
        FROM vessel_events
        GROUP BY region
        ORDER BY region
    """):
        print(row)

    print("\nEVENTS BY CONFIDENCE")

    for row in db.execute("""
        SELECT confidence_label, COUNT(*)
        FROM vessel_events
        GROUP BY confidence_label
        ORDER BY confidence_label
    """):
        print(row)

    print("\nLATEST EVENTS")

    for row in db.execute("""
        SELECT
            region,
            vessel_name,
            mmsi,
            event_type,
            previous_status_label,
            current_status_label,
            interval_minutes,
            confidence_label,
            observed_at
        FROM vessel_events
        ORDER BY observed_at DESC
        LIMIT 15
    """):
        print(row)

    db.close()


if __name__ == "__main__":
    main()
