import asyncio
import os
import json
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from dotenv import load_dotenv
load_dotenv("backend/.env")

import backend.db.mongo as mongo_module
from backend.db.valkey_client import valkey_manager
from backend.services.telemetry_service import _resolve_berry_device, resolve_telemetry

async def main():
    valkey_manager.connect()

    print("--- Testing _resolve_berry_device directly ---")
    device_input = {"device_serial": "pi-device-001", "device_type": "BM"}
    result = await _resolve_berry_device(device_input)
    print("Resolver Result:")
    print(json.dumps(result, indent=2, default=str))

    print("\n--- Testing resolve_telemetry for user_288a9ac97f66 ---")
    telemetry_result = await resolve_telemetry("user_288a9ac97f66")
    print("Telemetry Result:")
    print(json.dumps(telemetry_result, indent=2, default=str))

if __name__ == "__main__":
    asyncio.run(main())
