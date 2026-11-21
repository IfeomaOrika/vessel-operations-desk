import sqlite3
from pathlib import Path

import pandas as pd
import pydeck as pdk
import streamlit as st
from streamlit_autorefresh import st_autorefresh

DB_PATH = Path(__file__).parent / "vessel_observations.db"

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

now = pd.Timestamp.now(tz="UTC")
latest_time = vessels["observed_at"].max()

age_hours = (
    (now - latest_time).total_seconds() / 3600
    if pd.notna(latest_time) else None
)

st.subheader("Data freshness")

if age_hours is None:
    st.warning("Observation timestamp unavailable.")
elif age_hours > 6:
    st.error(
        f"STALE DATA — latest observation is {age_hours:.1f} hours old."
    )
elif age_hours > 1:
    st.warning(f"Latest observation is {age_hours:.1f} hours old.")
else:
    st.success(
        f"Latest observation is {age_hours * 60:.0f} minutes old."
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
st.dataframe(methods, hide_index=True, use_container_width=True)

st.caption("WebSocket observations by region")
st.dataframe(websocket_regions, hide_index=True, use_container_width=True)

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
    use_container_width=True,
    hide_index=True
)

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
        LIMIT 20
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

        st.markdown("#### Vessel identity")
        c1, c2, c3 = st.columns(3)
        c1.metric("Vessel name", str(details["vessel_name"] or "Unknown"))
        c2.metric("IMO number", str(details["imo_number"] or "Unavailable"))
        c3.metric("MMSI", str(details["mmsi"]))

        c1, c2, c3 = st.columns(3)
        c1.metric("Call sign", str(details["call_sign"] or "Unavailable"))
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
            type_description = vessel_type_labels.get(
                type_code,
                "Other / unclassified AIS type"
            )
            type_display = f"{type_description} (code {type_code})"
        except (TypeError, ValueError):
            type_display = "Unavailable"

        c2.metric("Vessel type", type_display)
        c3.metric("Reported destination", str(details["destination"] or "Unavailable"))

        st.markdown("#### Voyage and vessel particulars")
        c1, c2, c3 = st.columns(3)
        c1.metric("AIS-reported ETA", eta_text)
        draught = ais_message.get("MaximumStaticDraught")
        c2.metric("Maximum static draught", f"{draught} m" if draught is not None else "Unavailable")
        c3.metric("Reported length", f"{length:.1f} m" if length is not None else "Unavailable")

        c1, c2, c3 = st.columns(3)
        c1.metric("Reported beam", f"{beam:.1f} m" if beam is not None else "Unavailable")
        c2.metric("AIS source", str(details["source"] or "Unavailable"))
        c3.metric("Static data updated", str(details["updated_at"] or "Unavailable"))

        st.caption(
            "ETA, destination, draught and dimensions are vessel-reported AIS data. "
            "ETA is shown without a year because the AIS field does not provide one."
        )
    else:
        st.info("No static vessel information is available.")

    st.markdown("#### Recent Vessel Movement")

    if not history.empty:
        track = history.copy()
        track["latitude"] = pd.to_numeric(track["latitude"], errors="coerce")
        track["longitude"] = pd.to_numeric(track["longitude"], errors="coerce")
        track = track.dropna(subset=["latitude", "longitude"])
        track = track.sort_values("observed_at")

        if len(track) >= 2:
            path = [
                [float(row.longitude), float(row.latitude)]
                for row in track.itertuples()
            ]

            track_points = track.copy()
            track_points["position"] = track_points.apply(
                lambda row: [row["longitude"], row["latitude"]], axis=1
            )

            movement_map = pdk.Deck(
                layers=[
                    pdk.Layer(
                        "PathLayer",
                        data=[{"path": path}],
                        get_path="path",
                        get_color=[30, 120, 255],
                        width_min_pixels=3,
                        pickable=True,
                    ),
                    pdk.Layer(
                        "ScatterplotLayer",
                        data=track_points,
                        get_position="position",
                        get_fill_color=[220, 70, 50, 220],
                        get_radius=120,
                        radius_min_pixels=4,
                        pickable=True,
                    ),
                ],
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
                        Reported: {observed_at}
                    """,
                },
            )

            st.pydeck_chart(movement_map, width="stretch", height=450)
            st.caption(
                "The line connects recorded AIS positions in chronological order. "
                "It does not represent a verified continuous route."
            )
        else:
            st.info("At least two valid recorded positions are needed to draw a movement track.")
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
            use_container_width=True
        )
        st.caption("These are recorded AIS reports, not a prediction of the vessel's route.")
    else:
        st.info("No AIS position history is available for this vessel.")

st.divider()

st.subheader("Exception Centre")

if events.empty:
    st.info("No vessel events recorded yet.")

else:
    if "confidence_label" not in events.columns:
        events["confidence_label"] = "Unclassified"

    operational_events = events[
        events["event_type"] != "Other navigation-status change"
    ]
    data_gaps = events[events["confidence_label"] == "Data gap"]

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Events for review", len(operational_events))
    c2.metric("Departures", int((events["event_type"] == "Departure transition").sum()))
    c3.metric("Anchoring events", int(events["event_type"].isin([
        "Anchoring transition", "Leaving anchor transition"
    ]).sum()))
    c4.metric("Data gaps", len(data_gaps))

    st.caption(
        "These are AIS-derived exceptions for operator review. "
        "They do not independently confirm vessel activity or an incident."
    )

    st.markdown("#### Filter exceptions")

    f1, f2, f3 = st.columns(3)

    event_options = ["All event types"] + sorted(events["event_type"].dropna().unique().tolist())
    confidence_options = ["All qualities", "High confidence", "Medium confidence", "Data gap"]
    region_options = ["All regions"] + sorted(events["region"].dropna().unique().tolist())

    with f1:
        selected_event_type = st.selectbox("Event type", event_options)

    with f2:
        selected_quality = st.selectbox("Observation quality", confidence_options)

    with f3:
        selected_region = st.selectbox("Region", region_options)

    event_view = events.copy()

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

    available_columns = [col for col in event_columns if col in event_view.columns]

    st.dataframe(
        event_view[available_columns],
        use_container_width=True,
        hide_index=True
    )

    st.caption(
        "High confidence: up to 30 minutes between observations. "
        "Medium confidence: over 30 and up to 120 minutes. "
        "Data gap: over 120 minutes. These are project monitoring thresholds, "
        "not official maritime standards."
    )

st.caption("Fleet Operations Desk | AIS-based monitoring prototype")
