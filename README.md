# Vessel Operations Desk

**Live page:** [ifeomaorika.github.io/vessel-operations-desk](https://ifeomaorika.github.io/vessel-operations-desk/) · **Live app:** [vessel-operations-desk.streamlit.app](https://vessel-operations-desk.streamlit.app) (frozen sample of real AIS data)

An AIS-powered vessel monitoring and operational intelligence prototype built with Python, Streamlit, SQLite and PyDeck.

## Features

- Interactive vessel map.
- Fleet monitoring across selected maritime regions.
- Vessel search by name, MMSI and IMO.
- Individual vessel profiles and AIS particulars.
- Historical vessel positions and movement maps.
- Navigation-status event detection.
- Exception Centre with event and data-gap filters.
- HTTP and WebSocket AIS data collection.
- Automatic dashboard refresh.

## Technology

- Python
- Streamlit
- Pandas
- PyDeck
- SQLite
- WebSockets
- Open Waters AIS

## Maritime regions

The current configuration includes Nigeria, Rotterdam, Singapore Strait and the English Channel.

AIS coverage varies by region and upstream data availability. Inclusion of a region does not guarantee continuous coverage.

## Installation

Requirements: Python, Git and an internet connection.

Clone the repository:

    git clone https://github.com/IfeomaOrika/vessel-operations-desk.git
    cd vessel-operations-desk

Create a virtual environment:

    python3 -m venv .venv
    source .venv/bin/activate

Install dependencies:

    pip install -r requirements.txt

## Running the application

Start the HTTP collector:

    python collect_ais.py

Start the WebSocket collector in a separate terminal:

    python collect_ais_stream.py

Build the event register:

    python build_event_register.py

Start the dashboard:

    streamlit run app.py

Open http://localhost:8501 in your browser.

The collectors must be running to receive new AIS observations. Dashboard refresh does not start data collection.

## Data limitations

AIS data may be incomplete, delayed or inaccurate. Vessel particulars, destination and ETA may be missing or outdated.

The movement map connects recorded positions. It does not establish a continuously verified route.

Detected navigation-status changes are AIS-derived events, not independently confirmed maritime operations or incidents.

The project is a monitoring prototype, not a certified vessel traffic management system.

## Data licensing

Open Waters aggregates observations from multiple upstream sources with potentially different licence terms. Check the applicable source licence before redistributing AIS records or using them commercially.

The local SQLite database is not included in this repository.

## Project status

An actively developed maritime operations prototype.
