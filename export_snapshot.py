"""Export a read-only snapshot of the local AIS database to docs/data.json.

The GitHub Pages site (docs/index.html) renders this file, so the dashboard
can be shared as a live link without hosting the 5 GB SQLite database.

Usage:  python export_snapshot.py            (reads vessel_observations.db)
Re-run it whenever you want to refresh the public snapshot, then commit docs/.
"""
import json
import sqlite3
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).parent
DB = ROOT / "vessel_observations.db"
OUT = ROOT / "docs" / "data.json"
RECENT_ROWS = 400_000      # newest observations scanned for latest positions
WINDOW_HOURS = 6           # a vessel appears on the map if seen in this window
MAX_PER_REGION = 900       # keeps data.json small enough for a fast page

NAV = {0: "Under way using engine", 1: "At anchor", 2: "Not under command",
       3: "Restricted manoeuvrability", 4: "Constrained by draught", 5: "Moored",
       6: "Aground", 7: "Engaged in fishing", 8: "Under way sailing",
       14: "AIS-SART active", 15: "Not defined"}


def ts(s):
    s = (s or "").replace("Z", "+00:00")
    if "." in s:  # trim nanoseconds to microseconds
        head, frac = s.split(".", 1)
        tz = frac[frac.find("+"):] if "+" in frac else ""
        digits = frac[: frac.find("+")] if "+" in frac else frac
        s = f"{head}.{digits[:6]}{tz}"
    return datetime.fromisoformat(s)


def main():
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    q = lambda sql, *a: con.execute(sql, a).fetchall()

    max_id = q("select max(id) m from observations")[0]["m"]
    first = q("select observed_at from observations order by id limit 1")[0][0]
    last = q("select observed_at from observations order by id desc limit 1")[0][0]

    static = {(r["region"], r["mmsi"]): r for r in q(
        "select region, mmsi, vessel_name, imo_number, call_sign, vessel_type from vessel_static_data")}

    rows = q("""select region, mmsi, vessel_name, latitude, longitude, speed, course,
                       navigation_status, destination, observed_at, vessel_type_label
                from observations where id > ? order by id""", max_id - RECENT_ROWS)
    latest = {}
    for r in rows:
        if r["latitude"] is None or r["longitude"] is None:
            continue
        latest[(r["region"], r["mmsi"])] = r
    cutoff = ts(last) - timedelta(hours=WINDOW_HOURS)
    by_region = defaultdict(list)
    for (region, mmsi), r in latest.items():
        t = ts(r["observed_at"])
        if t < cutoff:
            continue
        s = static.get((region, mmsi))
        by_region[region].append({
            "region": region, "mmsi": mmsi,
            "name": (r["vessel_name"] or (s and s["vessel_name"]) or "").strip(),
            "imo": s["imo_number"] if s else None,
            "lat": round(r["latitude"], 5), "lon": round(r["longitude"], 5),
            "sog": r["speed"], "cog": r["course"],
            "nav": NAV.get(r["navigation_status"], "Unknown"),
            "dest": (r["destination"] or "").strip(),
            "type": r["vessel_type_label"] or "",
            "t": t.strftime("%Y-%m-%d %H:%M UTC"),
        })
    positions = []
    for region, vs in by_region.items():
        vs.sort(key=lambda v: v["t"], reverse=True)
        positions += vs[:MAX_PER_REGION]

    events = [dict(r) for r in q("""select region, mmsi, vessel_name, event_type,
              previous_status_label, current_status_label, observed_at,
              interval_minutes, latitude, longitude, confidence_label
              from vessel_events order by observed_at desc limit 400""")]
    event_counts = [dict(r) for r in q(
        "select region, event_type, count(*) n from vessel_events group by 1, 2")]
    dest = [dict(r) for r in q("""select region, mmsi, vessel_name, previous_destination,
            new_destination, observed_at from destination_changes
            order by observed_at desc limit 250""")]
    dest_counts = {r["region"]: r["n"] for r in q(
        "select region, count(*) n from destination_changes group by 1")}
    vessels_by_region = {r["region"]: r["n"] for r in q(
        "select region, count(*) n from vessel_static_data group by 1")}
    obs_by_region = {r["region"]: r["n"] for r in q(
        "select region, count(*) n from observations group by 1")}

    data = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "coverage": {"first": ts(first).strftime("%Y-%m-%d"), "last": ts(last).strftime("%Y-%m-%d %H:%M UTC")},
        "window_hours": WINDOW_HOURS,
        "totals": {
            "observations": sum(obs_by_region.values()),
            "vessels": sum(vessels_by_region.values()),
            "events": sum(e["n"] for e in event_counts),
            "destination_changes": sum(dest_counts.values()),
        },
        "regions": {k: {"observations": obs_by_region.get(k, 0), "vessels": vessels_by_region.get(k, 0),
                        "destination_changes": dest_counts.get(k, 0),
                        "on_map": sum(1 for p in positions if p["region"] == k)}
                    for k in sorted(set(obs_by_region) | set(vessels_by_region))},
        "positions": positions,
        "events": events,
        "event_counts": event_counts,
        "destination_changes": dest,
    }
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(data, separators=(",", ":"), default=str))
    print(f"Wrote {OUT} ({OUT.stat().st_size/1e6:.1f} MB): {len(positions)} positions, "
          f"{len(events)} events, {len(dest)} destination changes")


if __name__ == "__main__":
    main()
