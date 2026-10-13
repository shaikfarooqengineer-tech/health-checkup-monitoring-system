import asyncio, os, json
from motor.motor_asyncio import AsyncIOMotorClient
from valkey.asyncio import Valkey

async def main():
    mongo_url = os.environ.get('MONGO_URL')
    m = AsyncIOMotorClient(mongo_url)
    db = m[os.environ.get('DB_NAME', 'health_monitoring')]
    print('Devices in db.devices:')
    async for d in db.devices.find():
        print(d)
    
    pwd = os.environ.get('VALKEY_PASSWORD', '25fac5c6f53ce29324bf08855d335a61c204754436a4511843785987d6bc6279')
    r = Valkey(host='localhost', port=6379, password=pwd, decode_responses=True)
    print('route:pi-device-001:', await r.get('route:pi-device-001'))
    print('route:BM-pi-device-001:', await r.get('route:BM-pi-device-001'))
    await m.close()
    await r.aclose()

if __name__ == "__main__":
    asyncio.run(main())
