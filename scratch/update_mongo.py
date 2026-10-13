import asyncio
from motor.motor_asyncio import AsyncIOMotorClient

async def main():
    client = AsyncIOMotorClient("mongodb://localhost:27017")
    db = client.health_monitoring
    res = await db.devices.update_one(
        {"device_serial": "pi-device-001"},
        {"$set": {"assigned_patient_id": "user_288a9ac97f66", "device_type": "BM", "status": "Active"}},
        upsert=True
    )
    print("Matched:", res.matched_count, "Modified:", res.modified_count, "Upserted:", res.upserted_id)

    doc = await db.devices.find_one({"device_serial": "pi-device-001"})
    print("Current Device Record:", doc)

if __name__ == "__main__":
    asyncio.run(main())
