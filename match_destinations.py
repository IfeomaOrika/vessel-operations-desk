import csv
import re
import sqlite3
from collections import defaultdict
from pathlib import Path

DB_PATH = Path("vessel_observations.db")
REFERENCE_PATH = Path("unlocode_reference.csv")
ALIAS_PATH = Path("destination_aliases.csv")
ANCHORAGE_PATH = Path("singapore_anchorage_reference.csv")
PILOT_PATH = Path("singapore_pilot_boarding_reference.csv")


def normalise(value):
    return re.sub(r"[^A-Z0-9]", "", (value or "").upper())


# Load international port reference.
ports_by_code = {}
ports_by_name = defaultdict(list)

with REFERENCE_PATH.open(encoding="utf-8", newline="") as f:
    for row in csv.DictReader(f):
        if not row["function"].startswith("1"):
            continue

        code = normalise(row["unlocode"])
        if not code:
            continue

        ports_by_code[code] = row

        for name_field in ("name", "name_ascii"):
            name = normalise(row[name_field])
            if name and row not in ports_by_name[name]:
                ports_by_name[name].append(row)


# Load and validate manually reviewed UN/LOCODE aliases.
aliases = {}

with ALIAS_PATH.open(encoding="utf-8", newline="") as f:
    for line_number, alias_row in enumerate(csv.DictReader(f), start=2):
        alias = normalise(alias_row.get("alias"))
        code = normalise(alias_row.get("unlocode"))
        reason = (alias_row.get("reason") or "").strip()

        if not alias or not code or not reason:
            raise ValueError(
                f"Invalid alias entry on line {line_number}: "
                "alias, unlocode and reason are required."
            )

        if alias in aliases:
            raise ValueError(
                f"Duplicate alias on line {line_number}: {alias}"
            )

        if code not in ports_by_code:
            raise ValueError(
                f"Alias {alias} points to {code}, "
                "which is not a recognised port UN/LOCODE."
            )

        aliases[alias] = {
            "row": ports_by_code[code],
            "reason": reason
        }


# Load and validate Singapore anchorage reference.
anchorages = {}

with ANCHORAGE_PATH.open(encoding="utf-8", newline="") as f:
    for line_number, row in enumerate(csv.DictReader(f), start=2):
        code = normalise(row.get("code"))
        name = (row.get("name") or "").strip()
        source = (row.get("source") or "").strip()

        if not code or not name or not source:
            raise ValueError(
                f"Invalid anchorage entry on line {line_number}: "
                "code, name and source are required."
            )

        if code in anchorages:
            raise ValueError(
                f"Duplicate anchorage code on line {line_number}: {code}"
            )

        anchorages[code] = {
            "name": name,
            "source": source
        }


# Load and validate Singapore pilot boarding ground reference.
pilot_grounds = {}

with PILOT_PATH.open(encoding="utf-8", newline="") as f:
    for line_number, row in enumerate(csv.DictReader(f), start=2):
        code = normalise(row.get("code"))
        name = (row.get("name") or "").strip()
        latitude = (row.get("latitude") or "").strip()
        longitude = (row.get("longitude") or "").strip()
        purpose = (row.get("purpose") or "").strip()
        source = (row.get("source") or "").strip()

        if not all([
            code, name, latitude, longitude, purpose, source
        ]):
            raise ValueError(
                f"Invalid pilot boarding ground entry on line "
                f"{line_number}: all fields are required."
            )

        if code in pilot_grounds:
            raise ValueError(
                f"Duplicate pilot boarding ground code "
                f"on line {line_number}: {code}"
            )

        try:
            float(latitude)
            float(longitude)
        except ValueError:
            raise ValueError(
                f"Invalid coordinates for pilot boarding ground {code}."
            )

        pilot_grounds[code] = {
            "name": name,
            "latitude": latitude,
            "longitude": longitude,
            "purpose": purpose,
            "source": source
        }


# Read reported destinations and vessel-record counts.
conn = sqlite3.connect(DB_PATH)

destinations = conn.execute("""
    SELECT TRIM(destination), COUNT(*)
    FROM vessel_static_data
    WHERE destination IS NOT NULL
      AND TRIM(destination) != ''
    GROUP BY TRIM(destination)
    ORDER BY COUNT(*) DESC
""").fetchall()

conn.close()


results = []
totals = defaultdict(int)
distinct = defaultdict(int)

for destination, vessel_count in destinations:
    key = normalise(destination)

    candidates = []
    alias_reason = ""

    anchorage_name = ""
    anchorage_source = ""

    pilot_ground_name = ""
    pilot_ground_latitude = ""
    pilot_ground_longitude = ""
    pilot_ground_purpose = ""
    pilot_ground_source = ""

    # Priority 1: exact UN/LOCODE.
    if key in ports_by_code:
        candidates = [ports_by_code[key]]
        category = "UN/LOCODE code"

    # Priority 2: reviewed UN/LOCODE alias.
    elif key in aliases:
        alias_entry = aliases[key]
        candidates = [alias_entry["row"]]
        alias_reason = alias_entry["reason"]
        category = "Reviewed alias"

    # Priority 3: recognised Singapore anchorage code, including embedded codes.
    else:
        raw_destination = (destination or "").upper()
        anchorage_code_matches = [
            code for code in anchorages
            if re.search(rf"(?<![A-Z0-9_]){re.escape(code)}(?![A-Z0-9_])", raw_destination)
        ]

        # AEPB/C is shorthand with an unresolved second designation.
        shorthand_ambiguous = re.search(
            r"(?<![A-Z0-9])AEPB\s*/\s*C(?![A-Z0-9])",
            raw_destination
        )

        if shorthand_ambiguous or len(anchorage_code_matches) > 1:
            category = "Ambiguous Singapore anchorage"

        elif len(anchorage_code_matches) == 1:
            anchorage_entry = anchorages[anchorage_code_matches[0]]
            anchorage_name = anchorage_entry["name"]
            anchorage_source = anchorage_entry["source"]
            category = "Singapore anchorage"

        else:
            # Priority 4: recognised Singapore pilot boarding ground code.
            pilot_code_matches = [
                code for code in pilot_grounds
                if code in key
            ]

            if len(pilot_code_matches) == 1:
                pilot_entry = pilot_grounds[pilot_code_matches[0]]
                pilot_ground_name = pilot_entry["name"]
                pilot_ground_latitude = pilot_entry["latitude"]
                pilot_ground_longitude = pilot_entry["longitude"]
                pilot_ground_purpose = pilot_entry["purpose"]
                pilot_ground_source = pilot_entry["source"]
                category = "Singapore pilot boarding ground"

            elif len(pilot_code_matches) > 1:
                category = "Ambiguous Singapore pilot boarding ground"

            # Priority 5: exact official port name.
            else:
                candidates = ports_by_name.get(key, [])

                if len(candidates) == 1:
                    category = "Exact port name"
                elif len(candidates) > 1:
                    category = "Ambiguous port name"
                else:
                    category = "Unmatched"

    totals[category] += vessel_count
    distinct[category] += 1

    results.append({
        "destination": destination,
        "vessel_records": vessel_count,
        "classification": category,
        "candidate_unlocodes": "; ".join(
            row["unlocode"] for row in candidates
        ),
        "candidate_port_names": "; ".join(
            row["name"] for row in candidates
        ),
        "candidate_countries": "; ".join(
            row["country"] for row in candidates
        ),
        "alias_reason": alias_reason,
        "anchorage_name": anchorage_name,
        "anchorage_source": anchorage_source,
        "pilot_ground_name": pilot_ground_name,
        "pilot_ground_latitude": pilot_ground_latitude,
        "pilot_ground_longitude": pilot_ground_longitude,
        "pilot_ground_purpose": pilot_ground_purpose,
        "pilot_ground_source": pilot_ground_source
    })


# Export all destination classifications.
output_fields = [
    "destination",
    "vessel_records",
    "classification",
    "candidate_unlocodes",
    "candidate_port_names",
    "candidate_countries",
    "alias_reason",
    "anchorage_name",
    "anchorage_source",
    "pilot_ground_name",
    "pilot_ground_latitude",
    "pilot_ground_longitude",
    "pilot_ground_purpose",
    "pilot_ground_source"
]

with open(
    "destination_matching_results.csv",
    "w",
    encoding="utf-8-sig",
    newline=""
) as f:
    writer = csv.DictWriter(f, fieldnames=output_fields)
    writer.writeheader()
    writer.writerows(results)


# Export unmatched destinations for manual review.
unmatched = [
    row for row in results
    if row["classification"] == "Unmatched"
]

with open(
    "unmatched_destinations.csv",
    "w",
    encoding="utf-8-sig",
    newline=""
) as f:
    writer = csv.DictWriter(f, fieldnames=output_fields)
    writer.writeheader()
    writer.writerows(unmatched)


# Export recognised Singapore anchorages separately.
anchorage_results = [
    row for row in results
    if row["classification"] == "Singapore anchorage"
]

with open(
    "singapore_anchorage_matches.csv",
    "w",
    encoding="utf-8-sig",
    newline=""
) as f:
    writer = csv.DictWriter(f, fieldnames=output_fields)
    writer.writeheader()
    writer.writerows(anchorage_results)


# Export recognised Singapore pilot boarding grounds separately.
pilot_results = [
    row for row in results
    if row["classification"] == "Singapore pilot boarding ground"
]

with open(
    "singapore_pilot_boarding_matches.csv",
    "w",
    encoding="utf-8-sig",
    newline=""
) as f:
    writer = csv.DictWriter(f, fieldnames=output_fields)
    writer.writeheader()
    writer.writerows(pilot_results)


# Report results.
print("\nDESTINATION MATCHING RESULTS\n")

for category in [
    "Exact port name",
    "UN/LOCODE code",
    "Reviewed alias",
    "Singapore anchorage",
    "Ambiguous Singapore anchorage",
    "Singapore pilot boarding ground",
    "Ambiguous Singapore pilot boarding ground",
    "Ambiguous port name",
    "Unmatched"
]:
    print(
        f"{category}: {totals[category]:,} vessel records; "
        f"{distinct[category]:,} distinct destinations"
    )

print("\nTOTAL VESSEL RECORDS:", sum(totals.values()))
print("TOTAL DISTINCT DESTINATIONS:", len(results))

print("\nSINGAPORE ANCHORAGE MATCHES\n")

for row in anchorage_results:
    print(
        f"{row['destination']}: "
        f"{row['anchorage_name']} "
        f"({row['vessel_records']} records)"
    )

print("\nSINGAPORE PILOT BOARDING GROUND MATCHES\n")

for row in pilot_results:
    print(
        f"{row['destination']}: "
        f"{row['pilot_ground_name']} "
        f"({row['vessel_records']} records)"
    )

print("\nTOP 30 UNMATCHED DESTINATIONS\n")

for row in sorted(
    unmatched,
    key=lambda x: x["vessel_records"],
    reverse=True
)[:30]:
    print(
        f"{row['destination']}: "
        f"{row['vessel_records']} records"
    )

print("\nFiles created:")
print("- destination_matching_results.csv")
print("- unmatched_destinations.csv")
print("- singapore_anchorage_matches.csv")
print("- singapore_pilot_boarding_matches.csv")
