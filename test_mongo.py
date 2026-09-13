import asyncio, motor.motor_asyncio

async def run():
    client = motor.motor_asyncio.AsyncIOMotorClient('mongodb://localhost:27017')
    db = client['health_monitoring']
    print(await db.devices.find_one({'device_serial': 'pi-device-001'}))

asyncio.run(run())
