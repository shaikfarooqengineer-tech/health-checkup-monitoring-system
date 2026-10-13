import asyncio, os, json
from valkey.asyncio import Valkey

async def main():
    pwd = os.environ.get('VALKEY_PASSWORD', '25fac5c6f53ce29324bf08855d335a61c204754436a4511843785987d6bc6279')
    r = Valkey(host='localhost', port=6379, password=pwd, decode_responses=True)
    
    val = await r.get("telemetry:berry-vitals:pi-device-001")
    print("Valkey cached vitals for pi-device-001:")
    print(val)
    
    await r.aclose()

if __name__ == "__main__":
    asyncio.run(main())
