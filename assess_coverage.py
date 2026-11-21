import json
import urllib.request
import urllib.parse
from datetime import datetime, timezone
from collections import Counter

REGIONS = {
    "Nigeria": "2.0,2.5,9.0,7.5",
    "Rotterdam": "51.5,3.5,52.5,5.0",
    "Singapore Strait": "1.0,103.0,2.0,104.5",
    "English Channel": "49.5,-5.5,51.5,2.0",
}

def assess_region(name, bbox):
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

    with urllib.request.urlopen(request, timeout=60) as response:
        data = json.loads(response.read())

    vessels = data.get("features", [])
    mmsis = {
        v.get("properties", {}).get("mmsi")
        for v in vessels
        if v.get("properties", {}).get("mmsi")
    }

    sources = Counter()
    moving = 0
    stationary = 0
    unknown_speed = 0
    timestamps = []

    for vessel in vessels:
        p = vessel.get("properties", {})
        sources[p.get("source", "unknown")] += 1

        speed = p.get("sog")
        if speed is None:
            unknown_speed += 1
        elif speed > 0.5:
            moving += 1
        else:
            stationary += 1

        seen = p.get("seen")
        if seen:
            try:
                timestamps.append(
                    datetime.fromisoformat(seen.replace("Z", "+00:00"))
                )
            except ValueError:
                pass

    latest_age = "Unavailable"
    if timestamps:
        age = datetime.now(timezone.utc) - max(timestamps)
        latest_age = f"{age.total_seconds() / 60:.1f} minutes"

    print(f"\n--- {name} ---")
    print("Records returned:", len(vessels))
    print("Unique MMSIs:", len(mmsis))
    print("Moving:", moving)
    print("Stationary:", stationary)
    print("Unknown speed:", unknown_speed)
    print("Latest observation age:", latest_age)
    print("Sources:", dict(sources))

for name, bbox in REGIONS.items():
    try:
        assess_region(name, bbox)
    except Exception as error:
        print(f"\n--- {name} ---")
        print("Error:", error)
