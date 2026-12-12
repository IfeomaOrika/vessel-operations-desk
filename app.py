import sqlite3
from pathlib import Path

import pandas as pd
import pydeck as pdk
import streamlit as st
from streamlit_autorefresh import st_autorefresh

DB_PATH = Path(__file__).parent / "vessel_observations.db"
DEMO_DB_PATH = Path(__file__).parent / "demo" / "ais_demo.db"

# On a hosted copy (e.g. Streamlit Community Cloud) the full database is not
# present, so the app runs on a frozen sample and treats the newest stored
# report as "now", so freshness and port-call windows still make sense.
DEMO_MODE = not DB_PATH.exists() and DEMO_DB_PATH.exists()
if DEMO_MODE:
    DB_PATH = DEMO_DB_PATH


def current_time():
    if DEMO_MODE:
        with sqlite3.connect(DB_PATH) as demo_conn:
            newest = demo_conn.execute(
                "SELECT MAX(observed_at) FROM observations"
            ).fetchone()[0]
        return pd.to_datetime(newest, utc=True)
    return pd.Timestamp.now(tz="UTC")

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
    14: "AIS-SART active",
    15: "Undefined",
}

st_autorefresh(interval=30_000, key="vessel_desk_refresh")

st.set_page_config(
    page_title="Fleet Operations Desk",
    page_icon="🚢",
    layout="wide"
)

st.title("Fleet Operations Desk")
st.caption("Vessel monitoring and operational intelligence")

if DEMO_MODE:
    st.info(
        "Demo mode: this hosted copy runs on a frozen sample of real AIS data "
        "(the latest 100,000 position reports plus all vessel particulars, "
        "status events and destination changes). The live collectors run "
        "locally, so times shown are relative to the newest report in the sample."
    )

if not DB_PATH.exists():
    st.error("Database not found.")
    st.stop()


@st.cache_data(ttl=30)
def load_data():
    conn = sqlite3.connect(DB_PATH)

    latest = pd.read_sql_query("""
        WITH ranked AS (
            SELECT *,
                ROW_NUMBER() OVER (
                    PARTITION BY region, mmsi
                    ORDER BY observed_at DESC, id DESC
                ) AS rn
            FROM observations
        )
        SELECT * FROM ranked WHERE rn = 1
        ORDER BY observed_at DESC
    """, conn)

    events = pd.read_sql_query("""
        SELECT *
        FROM vessel_events
        ORDER BY observed_at DESC
    """, conn)

    conn.close()
    return latest, events


try:
    vessels, events = load_data()
except Exception as error:
    st.error(f"Could not read the database: {error}")
    st.stop()

if vessels.empty:
    st.warning("No vessel observations found.")
    st.stop()

vessels["status_label"] = vessels["navigation_status"].map(
    STATUS_LABELS
).fillna("Unknown")

vessels["speed"] = pd.to_numeric(
    vessels["speed"], errors="coerce"
)

vessels["observed_at"] = pd.to_datetime(
    vessels["observed_at"], utc=True, errors="coerce"
)

now = current_time()

vessels["report_age_hours"] = (
    now - vessels["observed_at"]
).dt.total_seconds() / 3600

valid_ages = vessels["report_age_hours"].dropna()

latest_time = vessels["observed_at"].max()

collector_age_minutes = (
    (now - latest_time).total_seconds() / 60
    if pd.notna(latest_time) else None
)

fresh_count = (valid_ages <= 1).sum()
delayed_count = ((valid_ages > 1) & (valid_ages <= 6)).sum()
stale_count = (valid_ages > 6).sum()

st.subheader("Data freshness")

if collector_age_minutes is None:
    st.warning("Observation timestamp unavailable.")
else:
    st.caption(
        f"Newest AIS report received: "
        f"{collector_age_minutes:.0f} minutes ago."
    )

col1, col2, col3 = st.columns(3)

col1.metric("Reporting within 1 hour", f"{fresh_count:,}")
col2.metric("Last report 1–6 hours ago", f"{delayed_count:,}")
col3.metric("Last report over 6 hours ago", f"{stale_count:,}")

st.caption(
    "Vessel freshness is calculated from each vessel's latest recorded "
    "AIS position. These figures describe reporting recency, not whether "
    "a vessel is currently underway, stopped or at its destination."
)

st.caption(
    "These figures represent the latest stored AIS observation per vessel "
    "and region. They are not guaranteed to be live."
)

st.divider()

st.subheader("Collection Methods")

conn = sqlite3.connect(DB_PATH)

methods = pd.read_sql_query("""
    SELECT collection_method, COUNT(*) AS observations
    FROM observations
    GROUP BY collection_method
    ORDER BY collection_method
""", conn)

websocket_regions = pd.read_sql_query("""
    SELECT region,
           COUNT(*) AS observations,
           COUNT(DISTINCT mmsi) AS unique_vessels,
           MAX(observed_at) AS latest_observation
    FROM observations
    WHERE collection_method = 'Open Waters WebSocket'
    GROUP BY region
    ORDER BY region
""", conn)

conn.close()

st.caption("Total observations by collection method")
st.dataframe(methods, hide_index=True, width="stretch")

st.caption("WebSocket observations by region")
st.dataframe(websocket_regions, hide_index=True, width="stretch")

st.subheader("Regional Fleet Overview")

for region in sorted(vessels["region"].dropna().unique()):
    data = vessels[vessels["region"] == region]

    underway = (data["navigation_status"] == 0).sum()
    anchored = (data["navigation_status"] == 1).sum()
    moored = (data["navigation_status"] == 5).sum()
    moving = (data["speed"] > 0.5).sum()

    with st.container(border=True):
        st.markdown(f"### {region}")

        c1, c2, c3, c4, c5 = st.columns(5)

        c1.metric("Vessels", len(data))
        c2.metric("Underway", int(underway))
        c3.metric("At anchor", int(anchored))
        c4.metric("Moored", int(moored))
        c5.metric("Speed > 0.5 kn", int(moving))

st.divider()

st.subheader("Live Vessel Map")
st.caption("Showing the latest recorded AIS position for each vessel. Positions depend on incoming AIS reports.")

map_data = vessels.copy()
map_data["latitude"] = pd.to_numeric(map_data["latitude"], errors="coerce")
map_data["longitude"] = pd.to_numeric(map_data["longitude"], errors="coerce")
map_data = map_data.dropna(subset=["latitude", "longitude"])
map_data = map_data[
    map_data["latitude"].between(-90, 90)
    & map_data["longitude"].between(-180, 180)
].copy()

if map_data.empty:
    st.info("No vessel positions with valid coordinates are available.")
else:
    regions = ["All regions"] + sorted(map_data["region"].dropna().unique().tolist())
    selected_region = st.selectbox("Filter map by region", regions)

    if selected_region != "All regions":
        map_data = map_data[map_data["region"] == selected_region].copy()

    if selected_region == "All regions":
        view_latitude = 20
        view_longitude = 30
        view_zoom = 1.2
    else:
        view_latitude = float(map_data["latitude"].median())
        view_longitude = float(map_data["longitude"].median())
        view_zoom = {
            "English Channel": 5,
            "Rotterdam": 7,
            "Singapore Strait": 7,
            "Nigeria": 5,
        }.get(selected_region, 6)

    region_colors = {
        "English Channel": [30, 120, 255, 190],
        "Rotterdam": [255, 145, 30, 190],
        "Singapore Strait": [0, 170, 120, 190],
        "Nigeria": [170, 90, 210, 190],
    }

    map_data["marker_color"] = map_data["region"].map(region_colors)
    map_data["marker_color"] = map_data["marker_color"].apply(
        lambda value: value if isinstance(value, list) else [120, 120, 120, 180]
    )

    map_data["selection_label"] = (
        map_data["vessel_name"].fillna("Unknown vessel").astype(str)
        + " | "
        + map_data["mmsi"].astype(str)
        + " | "
        + map_data["region"].astype(str)
    )

    deck = pdk.Deck(
        layers=[
            pdk.Layer(
                "ScatterplotLayer",
                data=map_data,
                get_position="[longitude, latitude]",
                get_fill_color="marker_color",
                get_radius=500,
                radius_min_pixels=3,
                radius_max_pixels=10,
                pickable=True,
                auto_highlight=True,
            )
        ],
        views=[
            pdk.View(
                type="MapView",
                controller={"scrollZoom": True}
            )
        ],
        initial_view_state=pdk.ViewState(
            latitude=view_latitude,
            longitude=view_longitude,
            zoom=view_zoom,
            pitch=0,
        ),
        map_style="https://basemaps.cartocdn.com/gl/positron-gl-style/style.json",
        tooltip={
            "html": """
                <b>{vessel_name}</b><br/>
                MMSI: {mmsi}<br/>
                Region: {region}<br/>
                Status: {status_label}<br/>
                Speed: {speed} kn<br/>
                Course: {course}°<br/>
                Last report: {observed_at}
            """,
            "style": {"backgroundColor": "white", "color": "black"},
        },
    )

    st.write("Vessels being plotted:", len(map_data))
    st.write(map_data["region"].value_counts())
    st.pydeck_chart(deck, width="stretch", height=550)

    st.caption("Hover over a vessel marker to inspect its AIS details.")

    selected_label = st.selectbox(
        "Select a vessel to view its details",
        map_data["selection_label"].tolist(),
    )

    selected_vessel = map_data[
        map_data["selection_label"] == selected_label
    ].iloc[0]

    st.markdown("#### Selected Vessel")

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Vessel", str(selected_vessel["vessel_name"]) if pd.notna(selected_vessel["vessel_name"]) else "Unknown vessel")
    c2.metric("MMSI", str(selected_vessel["mmsi"]))
    c3.metric("Speed", f"{selected_vessel['speed']} kn" if pd.notna(selected_vessel["speed"]) else "Unavailable")
    c4.metric("Region", str(selected_vessel["region"]))

    st.write(f"**Navigation status:** {selected_vessel['status_label']}")
    st.write(f"**Position:** {selected_vessel['latitude']}, {selected_vessel['longitude']}")
    st.write(f"**Last AIS report:** {selected_vessel['observed_at']}")

st.divider()

st.subheader("Vessel Search")

search = st.text_input(
    "Search by vessel name, MMSI or IMO",
    placeholder="Enter a vessel name or identification number"
)

filtered = vessels.copy()

# Attach IMO numbers from the static vessel records.
conn = sqlite3.connect(DB_PATH)
static_data = pd.read_sql_query("""
    SELECT region, mmsi, imo_number
    FROM vessel_static_data
""", conn)
conn.close()

filtered["mmsi_key"] = filtered["mmsi"].astype(str)
static_data["mmsi_key"] = static_data["mmsi"].astype(str)

static_data = static_data.drop_duplicates(
    subset=["region", "mmsi_key"]
)

filtered = filtered.merge(
    static_data[["region", "mmsi_key", "imo_number"]],
    on=["region", "mmsi_key"],
    how="left"
)

if search:
    mask = (
        filtered["vessel_name"].fillna("").astype(str).str.contains(
            search, case=False, na=False
        )
        | filtered["mmsi_key"].str.contains(
            search, case=False, na=False
        )
        | filtered["imo_number"].fillna("").astype(str).str.contains(
            search, case=False, na=False
        )
    )
    filtered = filtered[mask]

display_columns = [
    "vessel_name", "mmsi", "imo_number", "region", "status_label",
    "speed", "course", "latitude", "longitude", "observed_at"
]

st.dataframe(
    filtered[display_columns],
    width="stretch",
    hide_index=True
)

st.divider()
st.subheader("Fleet ETA Watchlist")

conn = sqlite3.connect(DB_PATH)
eta_records = pd.read_sql_query("""
    WITH ranked AS (
        SELECT *,
            ROW_NUMBER() OVER (
                PARTITION BY region, mmsi
                ORDER BY updated_at DESC
            ) AS rn
        FROM vessel_static_data
    )
    SELECT region, mmsi, vessel_name, destination,
           updated_at, raw_json
    FROM ranked
    WHERE rn = 1
""", conn)
conn.close()

import json

def extract_eta_watchlist(raw):
    try:
        message = json.loads(raw or "{}").get("message", {})
        eta = message.get("Eta") or {}
        day, month, hour, minute = [
            eta.get(key) for key in ("Day", "Month", "Hour", "Minute")
        ]

        if None in (day, month, hour, minute):
            return None

        day, month, hour, minute = map(
            int, (day, month, hour, minute)
        )

        if not (
            1 <= day <= 31 and 1 <= month <= 12
            and 0 <= hour <= 23 and 0 <= minute <= 59
        ):
            return None

        return f"{day:02d}/{month:02d} {hour:02d}:{minute:02d} UTC"

    except (ValueError, TypeError, AttributeError):
        return None

eta_records["AIS-reported ETA"] = eta_records["raw_json"].apply(
    extract_eta_watchlist
)

eta_records["destination"] = eta_records["destination"].fillna("").astype(str).str.strip()

eta_watchlist = eta_records[
    eta_records["AIS-reported ETA"].notna()
    & eta_records["destination"].ne("")
].copy()

latest_positions = vessels[
    ["region", "mmsi", "observed_at"]
].copy()

latest_positions["mmsi"] = latest_positions["mmsi"].astype(str)
eta_watchlist["mmsi"] = eta_watchlist["mmsi"].astype(str)

eta_watchlist = eta_watchlist.merge(
    latest_positions,
    on=["region", "mmsi"],
    how="left"
)

eta_watchlist = eta_watchlist.rename(columns={
    "vessel_name": "Vessel",
    "mmsi": "MMSI",
    "region": "Region",
    "destination": "Reported destination",
    "updated_at": "Static data updated",
    "observed_at": "Last AIS position"
})

eta_watchlist = eta_watchlist[[
    "Vessel",
    "MMSI",
    "Region",
    "Reported destination",
    "AIS-reported ETA",
    "Static data updated",
    "Last AIS position"
]]

eta_regions = ["All regions"] + sorted(
    eta_watchlist["Region"].dropna().unique().tolist()
)

eta_region = st.selectbox(
    "Filter ETA watchlist by region",
    eta_regions,
    key="eta_watchlist_region"
)

if eta_region != "All regions":
    eta_watchlist = eta_watchlist[
        eta_watchlist["Region"] == eta_region
    ]

eta_search = st.text_input(
    "Search ETA watchlist",
    placeholder="Vessel name, MMSI or destination",
    key="eta_watchlist_search"
)

if eta_search:
    mask = eta_watchlist.astype(str).apply(
        lambda column: column.str.contains(
            eta_search, case=False, na=False
        )
    ).any(axis=1)
    eta_watchlist = eta_watchlist[mask]

st.metric("Vessels with destination and valid AIS ETA", len(eta_watchlist))

st.dataframe(
    eta_watchlist,
    width="stretch",
    hide_index=True
)

st.caption(
    "ETAs are vessel-reported and displayed without a year. "
    "This watchlist does not establish actual arrival times or delays."
)


st.divider()
st.subheader("Destination Change History")
st.caption(
    "AIS-reported destination changes collected prospectively. "
    "These are not independently verified voyage instructions."
)

with sqlite3.connect(DB_PATH) as db:
    destination_history = pd.read_sql_query("""
        SELECT vessel_name, mmsi, region,
               previous_destination, new_destination, observed_at
        FROM destination_changes
        ORDER BY observed_at DESC
        LIMIT 500
    """, db)

if destination_history.empty:
    st.info("No destination changes have been recorded yet.")
else:
    st.metric("Recorded destination changes", len(destination_history))

    history_regions = ["All regions"] + sorted(
        destination_history["region"].dropna().unique().tolist()
    )

    history_region = st.selectbox(
        "Filter destination changes by region",
        history_regions,
        key="destination_history_region"
    )

    if history_region != "All regions":
        destination_history = destination_history[
            destination_history["region"] == history_region
        ]

    history_search = st.text_input(
        "Search destination history",
        placeholder="Vessel, MMSI or destination",
        key="destination_history_search"
    )

    if history_search:
        mask = destination_history.astype(str).apply(
            lambda column: column.str.contains(
                history_search, case=False, na=False
            )
        ).any(axis=1)
        destination_history = destination_history[mask]

    destination_history = destination_history.rename(columns={
        "vessel_name": "Vessel",
        "mmsi": "MMSI",
        "region": "Region",
        "previous_destination": "Previous destination",
        "new_destination": "New destination",
        "observed_at": "Change observed at"
    })

    st.dataframe(
        destination_history,
        width="stretch",
        hide_index=True
    )


st.divider()
st.subheader("Destination and Movement Monitor")
st.caption(
    "Current vessel-reported destinations compared with the latest "
    "available AIS positions. This is a monitoring view, not a "
    "route-deviation determination."
)

destination_records = eta_records.copy()
destination_records["mmsi"] = destination_records["mmsi"].astype(str)
destination_records["destination"] = (
    destination_records["destination"]
    .fillna("")
    .astype(str)
    .str.strip()
)

destination_records = destination_records[
    destination_records["destination"].ne("")
].copy()

movement_positions = vessels[[
    "region", "mmsi", "latitude", "longitude",
    "speed", "course", "status_label",
    "observed_at", "report_age_hours"
]].copy()

movement_positions["mmsi"] = movement_positions["mmsi"].astype(str)

destination_monitor = destination_records.merge(
    movement_positions,
    on=["region", "mmsi"],
    how="left"
)

def position_freshness(hours):
    if pd.isna(hours):
        return "Unavailable"
    if hours <= 1:
        return "Fresh (under 1 hour)"
    if hours <= 6:
        return "Delayed (1–6 hours)"
    return "Stale (over 6 hours)"

destination_monitor["Position freshness"] = (
    destination_monitor["report_age_hours"].apply(position_freshness)
)

destination_monitor = destination_monitor.rename(columns={
    "vessel_name": "Vessel",
    "mmsi": "MMSI",
    "region": "Region",
    "destination": "Reported destination",
    "latitude": "Latitude",
    "longitude": "Longitude",
    "speed": "Speed (knots)",
    "course": "Course",
    "status_label": "AIS navigation status",
    "observed_at": "Last position reported"
})

monitor_regions = ["All regions"] + sorted(
    destination_monitor["Region"].dropna().unique().tolist()
)

monitor_region = st.selectbox(
    "Filter movement monitor by region",
    monitor_regions,
    key="destination_movement_region"
)

if monitor_region != "All regions":
    destination_monitor = destination_monitor[
        destination_monitor["Region"] == monitor_region
    ]

monitor_search = st.text_input(
    "Search destination and movement monitor",
    placeholder="Vessel, MMSI or destination",
    key="destination_movement_search"
)

if monitor_search:
    mask = destination_monitor.astype(str).apply(
        lambda column: column.str.contains(
            monitor_search, case=False, na=False
        )
    ).any(axis=1)
    destination_monitor = destination_monitor[mask]

monitor_columns = [
    "Vessel", "MMSI", "Region", "Reported destination",
    "Latitude", "Longitude", "Speed (knots)", "Course",
    "AIS navigation status", "Last position reported",
    "Position freshness"
]

st.metric("Vessels with reported destinations", len(destination_monitor))

st.dataframe(
    destination_monitor[monitor_columns],
    width="stretch",
    hide_index=True
)

st.caption(
    "AIS destinations are manually reported and may be abbreviated or "
    "outdated. Position freshness measures the age of the latest "
    "observation, not the accuracy of the reported destination."
)


st.divider()
st.subheader("Suspected Port Calls")

st.caption(
    "Provisional AIS-based detection for the Rotterdam collection region, "
    "including Amsterdam. These are suspected port stays, not confirmed calls."
)

import json
import math

def port_distance_to_segment(px, py, ax, ay, bx, by):
    scale_x = 111320 * math.cos(math.radians(py))
    scale_y = 110574

    px, ax, bx = px * scale_x, ax * scale_x, bx * scale_x
    py, ay, by = py * scale_y, ay * scale_y, by * scale_y

    dx, dy = bx - ax, by - ay
    length_sq = dx * dx + dy * dy

    if length_sq == 0:
        return math.hypot(px - ax, py - ay)

    t = max(
        0,
        min(1, ((px - ax) * dx + (py - ay) * dy) / length_sq)
    )

    return math.hypot(
        px - (ax + t * dx),
        py - (ay + t * dy)
    )


harbour_file = Path(__file__).parent / "nwb_haven_cache.json"

if not harbour_file.exists():
    st.warning("Harbour reference cache not found.")
else:
    with open(harbour_file, encoding="utf-8") as f:
        harbour_features = json.load(f).get("features", [])

    port_conn = sqlite3.connect(DB_PATH)

    port_observations = pd.read_sql_query("""
        SELECT region, mmsi, vessel_name, observed_at,
               latitude, longitude, speed, navigation_status
        FROM observations
        WHERE region = 'Rotterdam'
          AND julianday(observed_at) >= julianday(?, '-6 hours')
        ORDER BY mmsi, observed_at
    """, port_conn, params=(current_time().strftime("%Y-%m-%d %H:%M:%S"),))

    port_conn.close()

    suspected_calls = []

    if not port_observations.empty:
        port_observations["obs_time"] = pd.to_datetime(
            port_observations["observed_at"],
            utc=True,
            errors="coerce"
        )

        now_utc = current_time()

        for (region, mmsi), group in port_observations.groupby(
            ["region", "mmsi"]
        ):
            group = group.sort_values("obs_time")
            current_segment = []
            segments = []

            def save_port_segment():
                if current_segment:
                    segments.append(current_segment.copy())
                    current_segment.clear()

            for row in group.itertuples(index=False):
                valid = (
                    pd.notna(row.obs_time)
                    and pd.notna(row.speed)
                    and pd.notna(row.navigation_status)
                    and pd.notna(row.latitude)
                    and pd.notna(row.longitude)
                    and float(row.speed) <= 0.5
                    and int(row.navigation_status) in (1, 5)
                )

                if not valid:
                    save_port_segment()
                    continue

                if current_segment:
                    gap = (
                        row.obs_time - current_segment[-1]["time"]
                    ).total_seconds() / 60

                    if gap > 30:
                        save_port_segment()

                current_segment.append({
                    "time": row.obs_time,
                    "name": row.vessel_name,
                    "latitude": float(row.latitude),
                    "longitude": float(row.longitude),
                    "speed": float(row.speed),
                    "status": int(row.navigation_status)
                })

            save_port_segment()

            for segment in segments:
                duration = (
                    segment[-1]["time"] - segment[0]["time"]
                ).total_seconds() / 3600

                freshness = (
                    now_utc - segment[-1]["time"]
                ).total_seconds() / 60

                if duration < 2 or freshness > 30:
                    continue

                lat = segment[-1]["latitude"]
                lon = segment[-1]["longitude"]

                nearby = []

                for feature in harbour_features:
                    geometry = feature.get("geometry") or {}

                    if geometry.get("type") != "LineString":
                        continue

                    coordinates = geometry.get("coordinates", [])

                    if len(coordinates) < 2:
                        continue

                    distance = min(
                        port_distance_to_segment(
                            lon, lat,
                            *coordinates[i],
                            *coordinates[i + 1]
                        )
                        for i in range(len(coordinates) - 1)
                    )

                    if distance <= 500:
                        properties = feature.get("properties") or {}
                        nearby.append((
                            distance,
                            properties.get("name", "Unknown"),
                            properties.get("city", "Unknown")
                        ))

                if not nearby:
                    continue

                nearest = min(nearby, key=lambda x: x[0])

                gaps = [
                    (
                        segment[i]["time"] - segment[i - 1]["time"]
                    ).total_seconds() / 60
                    for i in range(1, len(segment))
                ]

                suspected_calls.append({
                    "Vessel": segment[-1]["name"] or "Unknown",
                    "MMSI": mmsi,
                    "Region": region,
                    "Nearest harbour reference": nearest[1],
                    "City": nearest[2],
                    "Distance to reference (m)": round(nearest[0], 1),
                    "Dwell time (hours)": round(duration, 2),
                    "AIS reports": len(segment),
                    "Longest reporting gap (min)": round(max(gaps, default=0), 1),
                    "Last observation (UTC)": segment[-1]["time"].strftime(
                        "%Y-%m-%d %H:%M:%S"
                    )
                })

    if suspected_calls:
        port_df = pd.DataFrame(suspected_calls).sort_values(
            "Dwell time (hours)",
            ascending=False
        )

        st.metric("Suspected port calls", len(port_df))

        st.dataframe(
            port_df,
            width="stretch",
            hide_index=True
        )
    else:
        st.info(
            "No current suspected port calls meet all detection criteria."
        )

st.caption(
    "Detection rules: speed ≤ 0.5 knots; AIS navigation status anchored "
    "or moored; at least 2 hours of continuous qualifying observations; "
    "no reporting gap over 30 minutes; within 500 metres of a cached "
    "harbour reference. Harbour lines do not establish berth boundaries. "
    "All results require operator verification."
)

st.divider()

# PORT REFERENCE DIRECTORY
st.divider()
st.subheader("Port Reference Directory")
st.caption(
    "Harbour reference data from the cached Dutch waterways dataset. "
    "A harbour reference is not necessarily an individual berth or terminal."
)

import json

PORT_CACHE = Path(__file__).parent / "nwb_haven_cache.json"

if PORT_CACHE.exists():
    with open(PORT_CACHE, encoding="utf-8") as port_file:
        port_data = json.load(port_file)

    port_rows = []

    for feature in port_data.get("features", []):
        p = feature.get("properties", {})
        port_rows.append({
            "Harbour": p.get("name"),
            "City": p.get("city"),
            "UN/LOCODE": p.get("unlocationcode"),
            "Harbour ID": p.get("id"),
            "Route ID": p.get("routeid"),
            "Route Start (km)": p.get("routekmbegin"),
            "Route End (km)": p.get("routekmend"),
            "Notes": p.get("note"),
            "Condition": p.get("condition"),
        })

    ports_df = pd.DataFrame(port_rows)

    search_col, city_col = st.columns(2)

    with search_col:
        port_search = st.text_input(
            "Search harbour, city or UN/LOCODE",
            key="port_directory_search"
        )

    with city_col:
        city_options = ["All cities"] + sorted(
            ports_df["City"].dropna().unique().tolist()
        )
        selected_city = st.selectbox(
            "Filter by city",
            city_options,
            key="port_directory_city"
        )

    filtered_ports = ports_df.copy()

    if selected_city != "All cities":
        filtered_ports = filtered_ports[
            filtered_ports["City"] == selected_city
        ]

    if port_search.strip():
        searchable = filtered_ports.astype(str).apply(
            lambda column: column.str.contains(
                port_search.strip(), case=False, regex=False
            )
        ).any(axis=1)
        filtered_ports = filtered_ports[searchable]

    metric_a, metric_b, metric_c = st.columns(3)
    metric_a.metric("Harbour references", len(ports_df))
    metric_b.metric("Cities covered", ports_df["City"].nunique())
    metric_c.metric(
        "References with UN/LOCODE",
        ports_df["UN/LOCODE"].notna().sum()
    )

    st.dataframe(
        filtered_ports,
        use_container_width=True,
        hide_index=True
    )

    st.caption(
        f"Showing {len(filtered_ports)} of {len(ports_df)} harbour references. "
        "Coverage is limited to the cached Dutch waterways dataset."
    )
else:
    st.warning("Port reference cache not found.")



# SINGAPORE ANCHORAGE MONITOR

st.divider()
st.subheader("Singapore Anchorage Monitoring")
st.caption(
    "AIS-based monitoring of vessels inside nine Singapore anchorage "
    "geofences. Observed dwell is not necessarily actual waiting time."
)

ANCHORAGE_FILE = Path(__file__).parent / "singapore_anchorage_dwell.csv"

if ANCHORAGE_FILE.exists():
    anchorage_df = pd.read_csv(ANCHORAGE_FILE)

    if not anchorage_df.empty:
        anchorage_df["observed_dwell_minutes"] = pd.to_numeric(
            anchorage_df["observed_dwell_minutes"], errors="coerce"
        )

        metric_a, metric_b, metric_c, metric_d = st.columns(4)
        metric_a.metric("Vessels detected", len(anchorage_df))
        metric_b.metric(
            "Observed dwell over 1 hour",
            int((anchorage_df["observed_dwell_minutes"] >= 60).sum())
        )
        metric_c.metric(
            "Observed dwell over 2 hours",
            int((anchorage_df["observed_dwell_minutes"] >= 120).sum())
        )
        metric_d.metric(
            "Unidentified vessels",
            int(anchorage_df["vessel_name"].isna().sum())
        )

        st.markdown("#### Vessel distribution by anchorage")

        congestion_chart = (
            anchorage_df.groupby("anchorage")
            .agg(
                vessels=("mmsi", "nunique"),
                over_1_hour=("observed_dwell_minutes",
                             lambda x: (x >= 60).sum()),
                over_2_hours=("observed_dwell_minutes",
                              lambda x: (x >= 120).sum())
            )
            .sort_values("vessels", ascending=False)
        )

        st.bar_chart(congestion_chart[["vessels"]])

        st.markdown("#### Long-dwell vessels by anchorage")
        st.bar_chart(
            congestion_chart[["over_1_hour", "over_2_hours"]]
        )

        filter_col, search_col = st.columns(2)

        with filter_col:
            anchorage_options = ["All anchorages"] + sorted(
                anchorage_df["anchorage"].dropna().unique().tolist()
            )
            selected_anchorage = st.selectbox(
                "Filter by anchorage",
                anchorage_options,
                key="singapore_anchorage_filter"
            )

        with search_col:
            anchorage_search = st.text_input(
                "Search vessel name, MMSI or IMO",
                key="singapore_anchorage_search"
            )

        filtered_anchorage = anchorage_df.copy()

        if selected_anchorage != "All anchorages":
            filtered_anchorage = filtered_anchorage[
                filtered_anchorage["anchorage"] == selected_anchorage
            ]

        if anchorage_search.strip():
            search_columns = [
                c for c in ["vessel_name", "mmsi", "imo_number"]
                if c in filtered_anchorage.columns
            ]
            matches = filtered_anchorage[search_columns].astype(str).apply(
                lambda col: col.str.contains(
                    anchorage_search.strip(), case=False, regex=False
                )
            ).any(axis=1)
            filtered_anchorage = filtered_anchorage[matches]

        display_columns = [
            c for c in [
                "anchorage", "vessel_name", "mmsi", "imo_number",
                "call_sign", "vessel_type", "destination",
                "observed_dwell_minutes", "ais_reports"
            ] if c in filtered_anchorage.columns
        ]

        filtered_anchorage = filtered_anchorage.sort_values(
            "observed_dwell_minutes", ascending=False
        )

        st.dataframe(
            filtered_anchorage[display_columns],
            use_container_width=True,
            hide_index=True
        )

        st.caption(
            f"Showing {len(filtered_anchorage)} of {len(anchorage_df)} "
            "vessels. Dwell is calculated from the available three-hour "
            "AIS history; reporting gaps over 30 minutes reset the clock."
        )
    else:
        st.info("The anchorage dwell file contains no vessel records.")
else:
    st.warning("Singapore anchorage dwell file not found. Run anchorage_dwell.py.")

st.subheader("Vessel Watchlist")

st.caption(
    "Select vessels for continued monitoring. Adding a vessel does not "
    "change its AIS collection or operational status."
)

vessel_choices = {}

for _, row in vessels.iterrows():
    name = row["vessel_name"] if pd.notna(row["vessel_name"]) else "Unknown vessel"
    label = f"{name} | MMSI {row['mmsi']} | {row['region']}"
    vessel_choices[label] = row

if vessel_choices:
    selected_watch_label = st.selectbox(
        "Select vessel to monitor",
        list(vessel_choices.keys()),
        key="watchlist_vessel_select"
    )

    watch_reason = st.text_input(
        "Reason for monitoring",
        placeholder="e.g. Unusual movement, arrival monitoring",
        key="watchlist_reason"
    )

    watch_priority = st.selectbox(
        "Monitoring priority",
        ["Normal", "High", "Urgent"],
        key="watchlist_priority"
    )

    if st.button("Add to Vessel Watchlist", key="add_watchlist_vessel"):
        selected_row = vessel_choices[selected_watch_label]
        conn = sqlite3.connect(DB_PATH)
        conn.execute("""
            INSERT INTO vessel_watchlist
                (region, mmsi, vessel_name, reason, priority, active)
            VALUES (?, ?, ?, ?, ?, 1)
            ON CONFLICT(region, mmsi) DO UPDATE SET
                vessel_name = excluded.vessel_name,
                reason = excluded.reason,
                priority = excluded.priority,
                active = 1
        """, (
            str(selected_row["region"]),
            str(selected_row["mmsi"]),
            str(selected_row["vessel_name"]),
            watch_reason.strip(),
            watch_priority
        ))
        conn.commit()
        conn.close()
        st.success("Vessel added to the watchlist.")
else:
    st.info("No vessels are available to add.")

conn = sqlite3.connect(DB_PATH)
watchlist = pd.read_sql_query("""
    SELECT id, region, mmsi, vessel_name, reason, priority, added_at
    FROM vessel_watchlist
    WHERE active = 1
    ORDER BY
        CASE priority
            WHEN 'Urgent' THEN 1
            WHEN 'High' THEN 2
            ELSE 3
        END,
        added_at DESC
""", conn)
conn.close()

if not watchlist.empty:
    current_positions = vessels[
        ["region", "mmsi", "status_label", "speed", "observed_at"]
    ].copy()
    current_positions["mmsi"] = current_positions["mmsi"].astype(str)

    watchlist["mmsi"] = watchlist["mmsi"].astype(str)
    watch_display = watchlist.merge(
        current_positions,
        on=["region", "mmsi"],
        how="left"
    )

    st.metric("Active vessels being monitored", len(watchlist))

    st.dataframe(
        watch_display[
            [
                "vessel_name", "mmsi", "region", "priority",
                "reason", "status_label", "speed", "observed_at"
            ]
        ],
        width="stretch",
        hide_index=True
    )

    deactivate_choices = {
        f"{row['vessel_name']} | MMSI {row['mmsi']} | {row['region']}": row["id"]
        for _, row in watchlist.iterrows()
    }

    selected_deactivate = st.selectbox(
        "Select a vessel to remove from active monitoring",
        list(deactivate_choices.keys()),
        key="deactivate_watchlist_select"
    )

    if st.button("Deactivate Watchlist Entry", key="deactivate_watchlist_entry"):
        conn = sqlite3.connect(DB_PATH)
        conn.execute(
            "UPDATE vessel_watchlist SET active = 0 WHERE id = ?",
            (deactivate_choices[selected_deactivate],)
        )
        conn.commit()
        conn.close()
        st.success("Vessel removed from active monitoring.")
else:
    st.info("Your Vessel Watchlist is currently empty.")

st.subheader("Individual Vessel Profile")

if filtered.empty:
    st.info("Search for a vessel to view its profile.")
else:
    profile_lookup = {}

    for _, row in filtered.iterrows():
        name = row["vessel_name"] if pd.notna(row["vessel_name"]) else "Unknown vessel"
        label = f"{name} | MMSI {row['mmsi']} | {row['region']}"
        profile_lookup[label] = (str(row["region"]), str(row["mmsi"]))

    selected_profile_label = st.selectbox(
        "Choose a vessel for its full profile",
        list(profile_lookup.keys()),
        key="individual_vessel_profile"
    )

    profile_region, profile_mmsi = profile_lookup[selected_profile_label]

    conn = sqlite3.connect(DB_PATH)

    static_profile = pd.read_sql_query("""
        SELECT vessel_name, mmsi, imo_number, call_sign,
               vessel_type, destination, source, updated_at, raw_json
        FROM vessel_static_data
        WHERE region = ? AND mmsi = ?
        ORDER BY updated_at DESC
        LIMIT 1
    """, conn, params=(profile_region, profile_mmsi))

    history = pd.read_sql_query("""
        SELECT observed_at, latitude, longitude, speed,
               course, navigation_status, source
        FROM observations
        WHERE region = ? AND mmsi = ?
        ORDER BY observed_at DESC, id DESC
        LIMIT 500
    """, conn, params=(profile_region, profile_mmsi))

    conn.close()

    if not static_profile.empty:
        import json
        details = static_profile.iloc[0]
        raw_record = json.loads(details["raw_json"]) if pd.notna(details["raw_json"]) else {}
        ais_message = raw_record.get("message", {})
        eta = ais_message.get("Eta") or {}
        dimensions = ais_message.get("Dimension") or {}

        eta_text = "Unavailable"
        day = eta.get("Day")
        month = eta.get("Month")
        hour = eta.get("Hour")
        minute = eta.get("Minute")

        if (
            all(v is not None for v in (day, month, hour, minute))
            and 1 <= int(day) <= 31
            and 1 <= int(month) <= 12
            and 0 <= int(hour) <= 23
            and 0 <= int(minute) <= 59
        ):
            eta_text = (
                f"{int(day):02d}/{int(month):02d} "
                f"{int(hour):02d}:{int(minute):02d} UTC"
            )

        length = None
        beam = None
        if dimensions.get("A") is not None and dimensions.get("B") is not None:
            length = float(dimensions["A"]) + float(dimensions["B"])
        if dimensions.get("C") is not None and dimensions.get("D") is not None:
            beam = float(dimensions["C"]) + float(dimensions["D"])
        draught = ais_message.get("MaximumStaticDraught")

        def display_profile_fields(fields):
            left, right = st.columns(2)

            for index, (label, value) in enumerate(fields):
                column = left if index % 2 == 0 else right

                with column:
                    st.markdown(f"**{label}**")
                    st.write(str(value) if value is not None else "Unavailable")

        def profile_value(value):
            if pd.isna(value):
                return "Unavailable"
            return str(value)

        vessel_type_labels = {
            30: "Fishing",
            31: "Towing",
            32: "Towing (large or wide)",
            33: "Dredging or underwater operations",
            34: "Diving operations",
            35: "Military operations",
            36: "Sailing",
            37: "Pleasure craft",
            50: "Pilot vessel",
            51: "Search and rescue",
            52: "Tug",
            53: "Port tender",
            54: "Anti-pollution",
            55: "Law enforcement",
            56: "Spare",
            57: "Spare",
            58: "Medical transport",
            59: "Non-combatant ship",
            60: "Passenger",
            70: "Cargo",
            80: "Tanker",
            90: "Other",
        }

        try:
            type_code = int(details["vessel_type"])
            type_display = (
                f"{vessel_type_labels.get(type_code, 'Other / unclassified AIS type')} "
                f"(code {type_code})"
            )
        except (TypeError, ValueError):
            type_display = "Unavailable"

        st.markdown("#### Vessel identity")

        display_profile_fields([
            ("Vessel name", profile_value(details["vessel_name"])),
            ("IMO number", profile_value(details["imo_number"])),
            ("MMSI", profile_value(details["mmsi"])),
            ("Call sign", profile_value(details["call_sign"])),
            ("Vessel type", type_display),
            ("Reported destination", profile_value(details["destination"])),
        ])

        st.divider()
        st.markdown("#### Voyage and vessel particulars")

        display_profile_fields([
            ("AIS-reported ETA", eta_text),
            (
                "Maximum static draught",
                f"{draught} m" if draught is not None else "Unavailable"
            ),
            (
                "Reported length",
                f"{length:.1f} m" if length is not None else "Unavailable"
            ),
            (
                "Reported beam",
                f"{beam:.1f} m" if beam is not None else "Unavailable"
            ),
            ("AIS source", profile_value(details["source"])),
            ("Static data updated", profile_value(details["updated_at"])),
        ])

        st.caption(
            "ETA, destination, draught and dimensions are vessel-reported AIS data. "
            "ETA is shown without a year because the AIS field does not provide one."
        )

    else:
        st.info("No static vessel information is available.")

    st.markdown("#### Voyage Timeline")

    conn = sqlite3.connect(DB_PATH)
    timeline_events = pd.read_sql_query("""
        SELECT
            event_type,
            previous_status_label,
            current_status_label,
            previous_observed_at,
            observed_at,
            interval_minutes,
            confidence_label
        FROM vessel_events
        WHERE region = ? AND mmsi = ?
          AND event_type != 'Other navigation-status change'
        ORDER BY observed_at ASC
    """, conn, params=(profile_region, profile_mmsi))
    conn.close()

    if timeline_events.empty:
        st.info("No recorded operational transitions are available for this vessel.")
    else:
        timeline_events["observed_at"] = pd.to_datetime(
            timeline_events["observed_at"],
            utc=True,
            errors="coerce"
        )
        timeline_events["previous_observed_at"] = pd.to_datetime(
            timeline_events["previous_observed_at"],
            utc=True,
            errors="coerce"
        )

        timeline_events["interval_minutes"] = pd.to_numeric(
            timeline_events["interval_minutes"],
            errors="coerce"
        ).round(1)

        timeline_view = timeline_events.rename(columns={
            "event_type": "Operational event",
            "previous_status_label": "Previous status",
            "current_status_label": "New status",
            "previous_observed_at": "Previous AIS report (UTC)",
            "observed_at": "First observed (UTC)",
            "interval_minutes": "Observation interval (minutes)",
            "confidence_label": "Observation quality"
        })

        st.dataframe(
            timeline_view,
            width="stretch",
            hide_index=True
        )

        gap_events = int(
            (timeline_events["confidence_label"] == "Data gap").sum()
        )

        st.caption(
            f"{len(timeline_events)} operational transitions recorded. "
            f"{gap_events} were detected after reporting gaps. "
            "The first-observed timestamp does not establish the exact "
            "time the underlying transition occurred."
        )

    st.divider()

    st.markdown("#### Recent Vessel Movement")
    if not history.empty:
        track = history.copy()
        track["observed_at"] = pd.to_datetime(
            track["observed_at"], format="ISO8601",
            utc=True, errors="coerce"
        )
        track["latitude"] = pd.to_numeric(track["latitude"], errors="coerce")
        track["longitude"] = pd.to_numeric(track["longitude"], errors="coerce")
        track["speed"] = pd.to_numeric(track["speed"], errors="coerce")
        track = track.dropna(
            subset=["observed_at", "latitude", "longitude"]
        ).sort_values("observed_at").reset_index(drop=True)

        if len(track) >= 2:
            track["gap_minutes"] = (
                track["observed_at"].diff().dt.total_seconds() / 60
            )
            track["segment"] = (
                track["gap_minutes"].gt(30).cumsum()
            )

            track_points = track.copy()
            track_points["position"] = track_points.apply(
                lambda row: [row["longitude"], row["latitude"]], axis=1
            )

            path_data = []
            for segment_id, group in track.groupby("segment"):
                if len(group) >= 2:
                    path_data.append({
                        "segment": int(segment_id),
                        "path": [
                            [float(row.longitude), float(row.latitude)]
                            for row in group.itertuples()
                        ]
                    })

            layers = []
            if path_data:
                layers.append(
                    pdk.Layer(
                        "PathLayer",
                        data=path_data,
                        get_path="path",
                        get_color=[30, 120, 255],
                        width_min_pixels=3,
                        pickable=True,
                    )
                )

            layers.append(
                pdk.Layer(
                    "ScatterplotLayer",
                    data=track_points,
                    get_position="position",
                    get_fill_color=[220, 70, 50, 220],
                    get_radius=120,
                    radius_min_pixels=4,
                    pickable=True,
                )
            )

            movement_map = pdk.Deck(
                layers=layers,
                initial_view_state=pdk.ViewState(
                    latitude=float(track["latitude"].mean()),
                    longitude=float(track["longitude"].mean()),
                    zoom=10,
                    pitch=0,
                ),
                tooltip={
                    "html": """
                        <b>Recorded AIS position</b><br/>
                        Latitude: {latitude}<br/>
                        Longitude: {longitude}<br/>
                        Speed: {speed} kn<br/>
                        Reported: {observed_at}<br/>
                        Gap before report: {gap_minutes} minutes
                    """,
                },
            )
            st.pydeck_chart(movement_map, width="stretch", height=450)

            gap_count = int(track["gap_minutes"].gt(30).sum())
            st.caption(
                f"{len(track)} recorded positions displayed. "
                f"{gap_count} reporting gaps exceeded 30 minutes. "
                "Track segments are separated across these gaps; "
                "the lines do not represent verified continuous routes."
            )

            st.markdown("##### Reporting gaps")
            gaps = track.loc[
                track["gap_minutes"].gt(30),
                ["observed_at", "gap_minutes"]
            ].copy()
            if not gaps.empty:
                gaps["observed_at"] = gaps["observed_at"].dt.strftime(
                    "%Y-%m-%d %H:%M UTC"
                )
                gaps["gap_minutes"] = gaps["gap_minutes"].round(1)
                st.dataframe(
                    gaps.rename(columns={
                        "observed_at": "Report after gap",
                        "gap_minutes": "Gap (minutes)"
                    }),
                    hide_index=True,
                    width="stretch"
                )
            else:
                st.info("No reporting gaps exceeded 30 minutes.")
        else:
            st.info(
                "At least two valid recorded positions are needed "
                "to draw a movement track."
            )
    else:
        st.info("No AIS position history is available for this vessel.")

    st.markdown("#### Recent AIS position history")

    if not history.empty:
        history["navigation_status"] = (
            history["navigation_status"]
            .map(STATUS_LABELS)
            .fillna("Unknown")
        )

        st.dataframe(
            history,
            hide_index=True,
            width="stretch"
        )
        st.caption("These are recorded AIS reports, not a prediction of the vessel's route.")
    else:
        st.info("No AIS position history is available for this vessel.")

st.divider()


st.divider()
st.subheader("Operator Notes")

if not filtered.empty:
    st.caption(
        f"Record observations and follow-up actions for "
        f"{selected_profile_label}."
    )

    with st.form("operator_note_form"):
        note_type = st.selectbox(
            "Record type",
            ["Observation", "Incident", "Follow-up", "Operational update"],
            key="operator_note_type"
        )

        note_text = st.text_area(
            "Note details",
            placeholder="Record what was observed, investigated or done.",
            key="operator_note_text"
        )

        save_note = st.form_submit_button("Save Operator Note")

    if save_note:
        if note_text.strip():
            conn = sqlite3.connect(DB_PATH)
            conn.execute(
                """
                INSERT INTO operator_notes
                    (region, mmsi, vessel_name, note_type, note)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    profile_region,
                    profile_mmsi,
                    selected_profile_label.split(" | MMSI ", 1)[0],
                    note_type,
                    note_text.strip()
                )
            )
            conn.commit()
            conn.close()
            st.success("Operator note saved.")
        else:
            st.warning("Enter note details before saving.")

    conn = sqlite3.connect(DB_PATH)
    note_history = pd.read_sql_query(
        """
        SELECT note_type, note, created_at
        FROM operator_notes
        WHERE region = ? AND mmsi = ?
        ORDER BY created_at DESC, id DESC
        """,
        conn,
        params=(profile_region, profile_mmsi)
    )
    conn.close()

    st.markdown("#### Note History")

    if not note_history.empty:
        st.dataframe(
            note_history.rename(columns={
                "note_type": "Record type",
                "note": "Details",
                "created_at": "Recorded at (UTC)"
            }),
            width="stretch",
            hide_index=True
        )
    else:
        st.info("No operator notes recorded for this vessel yet.")
else:
    st.info("Select a vessel in Individual Vessel Profile to record notes.")

st.divider()

st.subheader("Exception Centre")

if events.empty:
    st.info("No vessel events recorded yet.")
else:
    if "confidence_label" not in events.columns:
        events["confidence_label"] = "Unclassified"

    # Exclude ordinary navigation-status changes from operational exceptions.
    operational_events = events[
        events["event_type"] != "Other navigation-status change"
    ].copy()

    data_gaps = operational_events[
        operational_events["confidence_label"] == "Data gap"
    ]

    c1, c2, c3, c4 = st.columns(4)

    c1.metric("Events for review", len(operational_events))
    c2.metric(
        "Departures",
        int((operational_events["event_type"] == "Departure transition").sum())
    )
    c3.metric(
        "Anchoring events",
        int(operational_events["event_type"].isin([
            "Anchoring transition",
            "Leaving anchor transition"
        ]).sum())
    )
    c4.metric("Data gaps", len(data_gaps))

    st.caption(
        "Counts cover operational AIS status transitions only. "
        "They are exceptions for operator review and do not independently "
        "confirm vessel activity or an incident."
    )

    st.markdown("#### Filter exceptions")

    f1, f2, f3 = st.columns(3)

    event_options = [
        "All event types"
    ] + sorted(operational_events["event_type"].dropna().unique().tolist())

    confidence_options = [
        "All qualities",
        "High confidence",
        "Medium confidence",
        "Data gap"
    ]

    region_options = [
        "All regions"
    ] + sorted(operational_events["region"].dropna().unique().tolist())

    with f1:
        selected_event_type = st.selectbox("Event type", event_options)

    with f2:
        selected_quality = st.selectbox("Observation quality", confidence_options)

    with f3:
        selected_region = st.selectbox("Region", region_options)

    event_view = operational_events.copy()

    if selected_event_type != "All event types":
        event_view = event_view[
            event_view["event_type"] == selected_event_type
        ]

    if selected_quality != "All qualities":
        event_view = event_view[
            event_view["confidence_label"] == selected_quality
        ]

    if selected_region != "All regions":
        event_view = event_view[
            event_view["region"] == selected_region
        ]

    st.markdown(f"#### Matching records: {len(event_view)}")

    event_columns = [
        "event_type",
        "vessel_name",
        "mmsi",
        "region",
        "previous_status_label",
        "current_status_label",
        "interval_minutes",
        "confidence_label",
        "observed_at",
    ]

    available_columns = [
        col for col in event_columns if col in event_view.columns
    ]

    st.dataframe(
        event_view[available_columns],
        width="stretch",
        hide_index=True
    )

    st.caption(
        "High confidence: up to 30 minutes between observations. "
        "Medium confidence: over 30 and up to 120 minutes. "
        "Data gap: over 120 minutes. These are project monitoring thresholds, "
        "not official maritime standards."
    )


st.divider()
st.subheader("Daily Operations Report")

report_date = st.date_input(
    "Report date",
    value=pd.Timestamp.now(tz="UTC").date(),
    key="daily_report_date"
)

report_start = pd.Timestamp(report_date, tz="UTC")
report_end = report_start + pd.Timedelta(days=1)

report_events = events.copy()
report_events["observed_at"] = pd.to_datetime(
    report_events["observed_at"], utc=True, errors="coerce"
)
report_events = report_events[
    (report_events["observed_at"] >= report_start)
    & (report_events["observed_at"] < report_end)
    & (report_events["event_type"] != "Other navigation-status change")
].copy()

conn = sqlite3.connect(DB_PATH)

report_watchlist = pd.read_sql_query(
    """
    SELECT vessel_name, mmsi, region, priority, reason, added_at
    FROM vessel_watchlist
    WHERE active = 1
    ORDER BY
        CASE priority
            WHEN 'Urgent' THEN 1
            WHEN 'High' THEN 2
            ELSE 3
        END,
        added_at DESC
    """,
    conn
)

report_notes = pd.read_sql_query(
    """
    SELECT vessel_name, mmsi, region, note_type, note, created_at
    FROM operator_notes
    WHERE created_at >= ? AND created_at < ?
    ORDER BY created_at DESC
    """,
    conn,
    params=(
        report_start.strftime("%Y-%m-%d %H:%M:%S"),
        report_end.strftime("%Y-%m-%d %H:%M:%S")
    )
)

conn.close()

event_count = len(report_events)
note_count = len(report_notes)
gap_count = int(
    (report_events["confidence_label"] == "Data gap").sum()
) if "confidence_label" in report_events.columns else 0

r1, r2, r3, r4 = st.columns(4)
r1.metric("Operational events", event_count)
r2.metric("Operator notes", note_count)
r3.metric("Active watchlist", len(report_watchlist))
r4.metric("Events with data gaps", gap_count)

st.markdown("#### Operational events")

if not report_events.empty:
    report_event_columns = [
        "event_type", "vessel_name", "mmsi", "region",
        "previous_status_label", "current_status_label",
        "confidence_label", "observed_at"
    ]
    report_event_columns = [
        col for col in report_event_columns
        if col in report_events.columns
    ]
    st.dataframe(
        report_events[report_event_columns],
        hide_index=True,
        width="stretch"
    )
else:
    st.info("No operational events were recorded on this date.")

st.markdown("#### Active vessel watchlist")

if not report_watchlist.empty:
    st.dataframe(
        report_watchlist,
        hide_index=True,
        width="stretch"
    )
else:
    st.info("There are no active vessels on the watchlist.")

st.markdown("#### Operator notes")

if not report_notes.empty:
    st.dataframe(
        report_notes.rename(columns={
            "vessel_name": "Vessel",
            "mmsi": "MMSI",
            "region": "Region",
            "note_type": "Record type",
            "note": "Details",
            "created_at": "Recorded at (UTC)"
        }),
        hide_index=True,
        width="stretch"
    )
else:
    st.info("No operator notes were recorded on this date.")

st.caption(
    "This report summarises records stored in the dashboard. "
    "AIS status transitions and reporting gaps require operator review; "
    "they do not independently establish incidents, delays or arrivals. "
    "The active watchlist reflects its current state, not necessarily "
    "the state it had on the selected report date."
)

st.caption("Fleet Operations Desk | AIS-based monitoring prototype")
