import asyncio
import json
import websockets
from collections import Counter

URL = "wss://ais.openwaters.io/v1/stream"

SUBSCRIPTION = {
    "type": "subscribe",
    "bbox": [[49.5, -5.5, 51.5, 2.0]]
}

async def main():
    counts = Counter()
    sources = Counter()
    samples = []

    async with websockets.connect(URL) as ws:
        await ws.recv()
        await ws.send(json.dumps(SUBSCRIPTION))

        print("Connected to English Channel.")
        print("Collecting AIS messages for 60 seconds...\n")

        try:
            async with asyncio.timeout(60):
                while True:
                    data = json.loads(await ws.recv())

                    if data.get("type") != "event":
                        continue

                    counts[data.get("msg_type", "Unknown")] += 1
                    sources[data.get("source", "Unknown")] += 1

                    if len(samples) < 10:
                        msg = data.get("message", {})
                        samples.append({
                            "time": data.get("time"),
                            "mmsi": data.get("mmsi"),
                            "name": msg.get("Name") or msg.get("ReportA", {}).get("Name"),
                            "type": data.get("msg_type"),
                            "lat": data.get("lat"),
                            "lon": data.get("lon"),
                            "speed": msg.get("Sog"),
                            "course": msg.get("Cog"),
                            "source": data.get("source")
                        })

        except TimeoutError:
            pass

    print("SAMPLE AIS MESSAGES")
    for sample in samples:
        print(sample)

    print("\nMESSAGE TYPES")
    for kind, total in counts.items():
        print(f"{kind}: {total}")

    print("\nDATA SOURCES")
    for source, total in sources.items():
        print(f"{source}: {total}")

    print(f"\nTOTAL AIS MESSAGES: {sum(counts.values())}")

asyncio.run(main())
