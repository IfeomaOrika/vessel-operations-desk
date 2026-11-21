import sqlite3
from collections import Counter

TYPE_LABELS = {
    1: "Science / research vessel",
    2: "Training vessel",
    3: "Government-operated vessel",
    4: "Icebreaker",
    5: "Buoy / aids-to-navigation tender",
    6: "Cable layer",
    7: "Pipe layer",
    8: "Reserved",
    9: "Special-purpose vessel, unspecified",

    10: "Reserved",
    11: "FPSO",
    12: "Fish factory ship",
    13: "Fish farm support vessel",
    14: "Offshore support vessel",
    15: "Reserved",
    16: "Reserved",
    17: "Construction vessel",
    18: "Crew boat",
    19: "Support vessel, unspecified",

    20: "Wing-in-ground vessel",
    21: "Wing-in-ground, hazardous cargo category X",
    22: "Wing-in-ground, hazardous cargo category Y",
    23: "Wing-in-ground, hazardous cargo category Z",
    24: "Wing-in-ground, hazardous cargo category OS",
    25: "Reserved",
    26: "Reserved",
    27: "Reserved",
    28: "Reserved",
    29: "Wing-in-ground, unspecified",

    30: "Fishing vessel",
    31: "Towing vessel",
    32: "Towing vessel, large tow",
    33: "Dredger",
    34: "Diving vessel",
    35: "Warship / naval auxiliary",
    36: "Sailing vessel",
    37: "Pleasure motor craft",
    38: "Trawler",
    39: "Patrol vessel",

    40: "High-speed craft",
    41: "High-speed craft, hazardous cargo category X",
    42: "High-speed craft, hazardous cargo category Y",
    43: "High-speed craft, hazardous cargo category Z",
    44: "High-speed craft, hazardous cargo category OS",
    45: "High-speed passenger craft",
    46: "High-speed Ro-Ro craft",
    47: "Reserved",
    48: "Reserved",
    49: "High-speed craft, unspecified",

    50: "Pilot vessel",
    51: "Search and rescue vessel",
    52: "Tug",
    53: "Port / fish tender",
    54: "Anti-pollution / firefighting vessel",
    55: "Law enforcement vessel",
    56: "Local-use spare code",
    57: "Local-use spare code",
    58: "Medical transport",
    59: "Vessel of a state not party to an armed conflict",

    60: "Passenger ship",
    61: "Passenger ship, hazardous cargo category X",
    62: "Passenger ship, hazardous cargo category Y",
    63: "Passenger ship, hazardous cargo category Z",
    64: "Passenger ship, hazardous cargo category OS",
    65: "Cruise ship",
    66: "Passenger ferry",
    67: "Passenger excursion vessel",
    68: "Reserved",
    69: "Passenger ship, unspecified",

    70: "Cargo ship",
    71: "Cargo ship, hazardous cargo category X",
    72: "Cargo ship, hazardous cargo category Y",
    73: "Cargo ship, hazardous cargo category Z",
    74: "Cargo ship, hazardous cargo category OS",
    75: "Bulk carrier",
    76: "Container ship",
    77: "Ro-Ro cargo ship",
    78: "Landing craft",
    79: "Cargo ship, unspecified",

    80: "Tanker",
    81: "Tanker, hazardous cargo category X",
    82: "Tanker, hazardous cargo category Y",
    83: "Tanker, hazardous cargo category Z",
    84: "Tanker, hazardous cargo category OS",
    85: "Non-hazardous / non-pollutant tanker",
    86: "Integrated tug and tank barge",
    87: "Reserved",
    88: "Reserved",
    89: "Tanker, unspecified",

    90: "Other vessel",
    91: "Other vessel, hazardous cargo category X",
    92: "Other vessel, hazardous cargo category Y",
    93: "Other vessel, hazardous cargo category Z",
    94: "Other vessel, hazardous cargo category OS",
    95: "Reserved",
    96: "Reserved",
    97: "Reserved",
    98: "Reserved",
    99: "Other vessel, unspecified",
}


def classify(value):
    if value is None:
        return "Unknown — no type supplied"

    try:
        code = int(value)
    except (TypeError, ValueError):
        return "Unknown — invalid type value"

    if code == 0:
        return "Unknown — AIS type unavailable"
    if 100 <= code <= 199:
        return "Reserved — regional use"
    if 200 <= code <= 255:
        return "Reserved — future use"

    return TYPE_LABELS.get(code, "Unknown — unrecognised code")


db = sqlite3.connect("vessel_observations.db")

rows = db.execute("""
    SELECT region, raw_json
    FROM observations
""")

counts = Counter()

import json

for region, raw in rows:
    vessel = json.loads(raw)
    vessel_type = vessel.get("properties", {}).get("type")
    label = classify(vessel_type)
    counts[(region, label)] += 1

print("\nVESSEL CATEGORY DISTRIBUTION")
print("=" * 75)

for (region, label), count in sorted(counts.items()):
    print(f"{region:20} | {label:48} | {count:5}")

db.close()
