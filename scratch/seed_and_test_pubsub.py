import asyncio, os, json
from valkey.asyncio import Valkey

async def main():
    pwd = os.environ.get('VALKEY_PASSWORD', '25fac5c6f53ce29324bf08855d335a61c204754436a4511843785987d6bc6279')
    r = Valkey(host='localhost', port=6379, password=pwd, decode_responses=True)
    
    # 1. Seed route cache for pi-device-001 and BM-pi-device-001
    route_data = json.dumps({"patient_id": "user_288a9ac97f66", "device_type": "BM"})
    await r.set("route:pi-device-001", route_data, ex=86400)
    await r.set("route:BM-pi-device-001", route_data, ex=86400)
    print("Seeded route cache for pi-device-001 & BM-pi-device-001 in Valkey.")

    # 2. Publish a live telemetry event to hivemq.telemetry.events
    telemetry_payload = {
        "topic": "berry-vitals",
        "device": {
            "device_id": "pi-device-001",
            "device_type": "BM"
        },
        "vitals": {
            "heart_rate": 72,
            "spo2": 99,
            "temperature": 36.8,
            "respiration_rate": 16,
            "blood_pressure": {"systolic": 118, "diastolic": 78}
        },
        "timestamps": {
            "iso_timestamp": "2026-09-20T21:10:00Z",
            "epoch": 1790025000
        }
    }
    
    mqtt_envelope = json.dumps({
        "topic": "telemetry/pi-device-001/berry-vitals",
        "qos": 0,
        "retain": False,
        "payload": json.dumps(telemetry_payload)
    })
    
    subscribers_received = await r.publish("hivemq.telemetry.events", mqtt_envelope)
    print(f"Published telemetry envelope to 'hivemq.telemetry.events'. Subscribers received count: {subscribers_received}")

    await r.aclose()

if __name__ == "__main__":
    asyncio.run(main())
