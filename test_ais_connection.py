import asyncio
import json
import os
import websockets
from dotenv import load_dotenv

load_dotenv()

API_KEY = os.getenv("AISSTREAM_API_KEY")
URL = "wss://stream.aisstream.io/v0/stream"

BOUNDING_BOXES = [
    [[2.5, 2.0], [7.5, 9.0]],
    [[25.835, -80.208], [25.603, -79.879]]
]

async def main():
    if not API_KEY:
        print("ERROR: API key not found.")
        return

    subscription = {
        "APIKey": API_KEY,
        "BoundingBoxes": BOUNDING_BOXES
    }

    print("Connecting to AISStream...")

    try:
        async with websockets.connect(
            URL,
            compression="deflate",
            ping_interval=20,
            ping_timeout=20,
            max_size=None
        ) as ws:

            await ws.send(json.dumps(subscription))
            print("Subscription sent.")
            print("Waiting for AIS messages from Nigeria and Miami...\n")

            received = 0

            while received < 5:
                raw = await asyncio.wait_for(ws.recv(), timeout=90)

                if isinstance(raw, bytes):
                    raw = raw.decode("utf-8")

                event = json.loads(raw)
                message_type = event.get("MessageType")

                if message_type == "SubscriptionConfirmation":
                    print("Subscription confirmed.")
                    continue

                received += 1

                metadata = event.get("MetaData", {})
                payload = event.get("Message", {}).get(message_type, {})

                print(f"\n--- MESSAGE {received} ---")
                print("Type:", message_type)
                print("MMSI:", metadata.get("MMSI"))
                print("Vessel:", metadata.get("ShipName"))
                print("Latitude:", metadata.get("Latitude"))
                print("Longitude:", metadata.get("Longitude"))
                print("Payload fields:", list(payload.keys()))

            print("\nSuccessfully received five AIS messages.")

    except asyncio.TimeoutError:
        print("\nNo messages received within 90 seconds.")
    except Exception as error:
        print(f"\nConnection error: {type(error).__name__}: {error}")

if __name__ == "__main__":
    asyncio.run(main())
