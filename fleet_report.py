import sqlite3
from datetime import datetime, timezone

DB_NAME = "vessel_observations.db"

NAVIGATION_STATUSES = {
    0: "Underway using engine",
    1: "At anchor",
    2: "Not under command",
    3: "Restricted manoeuvrability",
    4: "Constrained by draught",
    5: "Moored",
    6: "Aground",
    7: "Engaged in fishing",
    8: "Underway sailing",
    11: "Towing astern",
    12: "Pushing/towing alongside",
    14: "AIS-SART active",
    15: "Undefined",
}


def format_age(timestamp):
    if not timestamp:
        return "Unknown"

    try:
        value = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)

        minutes = int(
            (datetime.now(timezone.utc) - value).total_seconds() / 60
        )

        if minutes < 0:
            return "Future timestamp"
        if minutes < 60:
            return f"{minutes} minutes ago"
        if minutes < 1440:
            return f"{minutes // 60} hours ago"
        return f"{minutes // 1440} days ago"

    except (ValueError, TypeError):
        return "Unparseable timestamp"


def main():
    connection = sqlite3.connect(DB_NAME)
    connection.row_factory = sqlite3.Row
    cursor = connection.cursor()

    print("\nFLEET OPERATIONS DESK")
    print("=" * 60)

    cursor.execute("""
        SELECT
            region,
            COUNT(*) AS vessel_count,
            SUM(CASE WHEN navigation_status = 0 THEN 1 ELSE 0 END)
                AS underway,
            SUM(CASE WHEN navigation_status = 1 THEN 1 ELSE 0 END)
                AS at_anchor,
            SUM(CASE WHEN navigation_status = 5 THEN 1 ELSE 0 END)
                AS moored,
            SUM(CASE WHEN speed > 0.5 THEN 1 ELSE 0 END)
                AS moving_by_speed,
            SUM(CASE WHEN speed <= 0.5 THEN 1 ELSE 0 END)
                AS low_speed,
            SUM(CASE WHEN speed IS NULL THEN 1 ELSE 0 END)
                AS unknown_speed,
            MAX(observed_at) AS latest_observation
        FROM (
            SELECT *,
                ROW_NUMBER() OVER (
                    PARTITION BY region, mmsi
                    ORDER BY observed_at DESC, id DESC
                ) AS row_number
            FROM observations
        )
        WHERE row_number = 1
        GROUP BY region
        ORDER BY region
    """)

    regions = cursor.fetchall()

    print("\n1. REGIONAL FLEET OVERVIEW")
    print("-" * 60)

    for region in regions:
        print(f"\n{region['region']}")
        print(f"  Vessels recorded:       {region['vessel_count']}")
        print(f"  Underway (AIS status):  {region['underway'] or 0}")
        print(f"  At anchor:              {region['at_anchor'] or 0}")
        print(f"  Moored:                 {region['moored'] or 0}")
        print(f"  Speed above 0.5 kn:     {region['moving_by_speed'] or 0}")
        print(f"  Speed at/below 0.5 kn:  {region['low_speed'] or 0}")
        print(f"  Speed unavailable:     {region['unknown_speed'] or 0}")
        print(
            f"  Latest AIS observation: {region['latest_observation']}"
        )
        print(
            f"  Observation age:        {format_age(region['latest_observation'])}"
        )

    cursor.execute("""
        SELECT
            region, vessel_name, mmsi, longitude, latitude,
            speed, course, navigation_status, observed_at
        FROM (
            SELECT *,
                ROW_NUMBER() OVER (
                    PARTITION BY region, mmsi
                    ORDER BY observed_at DESC, id DESC
                ) AS row_number
            FROM observations
        )
        WHERE row_number = 1
        ORDER BY observed_at DESC
        LIMIT 10
    """)

    vessels = cursor.fetchall()

    print("\n\n2. TEN MOST RECENT VESSEL OBSERVATIONS")
    print("-" * 60)

    for vessel in vessels:
        status = NAVIGATION_STATUSES.get(
            vessel["navigation_status"], "Unknown"
        )

        print(f"\n{vessel['vessel_name'] or 'Name unavailable'}")
        print(f"  Region:     {vessel['region']}")
        print(f"  MMSI:       {vessel['mmsi']}")
        print(
            f"  Position:   {vessel['latitude']}, {vessel['longitude']}"
        )
        print(f"  Speed:      {vessel['speed']} kn")
        print(f"  Course:     {vessel['course']}")
        print(f"  AIS status: {status}")
        print(f"  Observed:   {vessel['observed_at']}")

    cursor.execute("""
        SELECT
            region, vessel_name, mmsi, event_type,
            previous_status_label, current_status_label,
            observed_at, interval_minutes
        FROM vessel_events
        ORDER BY observed_at DESC
        LIMIT 10
    """)

    events = cursor.fetchall()

    print("\n\n3. TEN MOST RECENT VESSEL EVENTS")
    print("-" * 60)

    if not events:
        print("No vessel events recorded yet.")
    else:
        for event in events:
            print(
                f"\n{event['event_type']} — "
                f"{event['vessel_name'] or 'Name unavailable'}"
            )
            print(f"  Region: {event['region']}")
            print(f"  MMSI: {event['mmsi']}")
            print(
                f"  Status: {event['previous_status_label']} "
                f"-> {event['current_status_label']}"
            )
            print(f"  Observed: {event['observed_at']}")
            print(f"  Observation interval: {event['interval_minutes']} minutes")

    print("\n" + "=" * 60)
    print("Report complete. Figures reflect records currently in the database.")
    print("They are not a guarantee of live regional coverage.")

    connection.close()


if __name__ == "__main__":
    main()
