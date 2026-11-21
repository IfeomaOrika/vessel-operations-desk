import json
import runpy
import sqlite3

# Load the classification dictionary from our existing script.
namespace = runpy.run_path("classify_ais_types.py")
classify = namespace["classify"]
type_labels = namespace["TYPE_LABELS"]

# Add the three valid codes missing from the original dictionary.
type_labels.update({
    11: "FPSO",
    14: "Offshore support vessel",
    18: "Crew boat",
})

db = sqlite3.connect("vessel_observations.db")
cursor = db.cursor()

# Add the new column only if it does not already exist.
columns = {
    row[1] for row in cursor.execute(
        "PRAGMA table_info(observations)"
    )
}

if "vessel_type_label" not in columns:
    cursor.execute(
        "ALTER TABLE observations ADD COLUMN vessel_type_label TEXT"
    )

# Classify and update every stored observation.
rows = cursor.execute(
    "SELECT id, raw_json FROM observations"
).fetchall()

for record_id, raw in rows:
    vessel = json.loads(raw)
    vessel_type = vessel.get("properties", {}).get("type")
    label = classify(vessel_type)

    cursor.execute(
        """
        UPDATE observations
        SET vessel_type_label = ?
        WHERE id = ?
        """,
        (label, record_id)
    )

db.commit()

print(f"Records classified: {len(rows)}")

print("\nSAVED VESSEL CATEGORIES")
for label, count in cursor.execute("""
    SELECT vessel_type_label, COUNT(*)
    FROM observations
    GROUP BY vessel_type_label
    ORDER BY COUNT(*) DESC
"""):
    print(f"{label}: {count}")

db.close()
print("\nVessel classifications saved successfully.")
