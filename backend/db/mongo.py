# ══════════════════════════════════════════════════════════════════════════════
# FILE: backend/db/mongo.py
# PURPOSE: AsyncIOMotorClient setup, DB handles, and index creation.
# ══════════════════════════════════════════════════════════════════════════════

import os
import logging
from motor.motor_asyncio import AsyncIOMotorClient

logger = logging.getLogger(__name__)

# MongoDB connection - Connects with optimized connection pools
client = None
db = None
telemetry_db = None

try:
    mongo_url = os.environ.get('MONGO_URL')
    db_name = os.environ.get('DB_NAME')
    telemetry_db_name = os.environ.get('TELEMETRY_DB_NAME', 'vitals_monitoring')

    if not mongo_url or not db_name:
        raise ValueError("MONGO_URL and DB_NAME must be set in .env file")

    # OPTIMIZATION: Maximize pool limits and timeout controls for high-speed concurrent routing
    client = AsyncIOMotorClient(
        mongo_url, 
        serverSelectionTimeoutMS=2000,
        maxPoolSize=200,
        minPoolSize=10,
        maxIdleTimeMS=45000,
        waitQueueTimeoutMS=5000
    )
    db = client[db_name]                                    # Main app database context (users, sessions, devices)
    telemetry_db = client[telemetry_db_name]                # IoT telemetry database context (vitals, sleep, alerts)
    logger.info(f"Connected to App DB: {db_name} and Telemetry DB: {telemetry_db_name}")
except Exception as e:
    logger.warning(f"Failed to connect to MongoDB: {e}. Running without database connection.")
    db = None
    telemetry_db = None


async def create_indexes():
    """Create MongoDB Indexes for peak query performance."""
    if db is None:
        return

    try:
        await db.users.create_index("email", unique=True)
        await db.users.create_index([("hospital_id", 1), ("role", 1)])
        await db.user_sessions.create_index("session_token", unique=True)
        await db.user_sessions.create_index("expires_at", expireAfterSeconds=0)  # TTL index
        await db.hospitals.create_index("hospital_id", unique=True)
        await db.devices.create_index("device_id", unique=True)
        await db.devices.create_index("device_serial", unique=True)
        await db.devices.create_index(
            [("assigned_patient_id", 1)], sparse=True, unique=True
        )
        await db.devices.create_index([("hospital_id", 1)])
        await db.devices.create_index([("status", 1)])
        
        if telemetry_db is not None:
            await telemetry_db.vitals.create_index([("device_id", 1), ("ts", -1)])
            await telemetry_db.sleep.create_index([("device_id", 1), ("ts", -1)])
            await telemetry_db.alerts.create_index([("device_id", 1), ("ts", -1)])
            
            # OPTIMIZATION: Compound index to completely eliminate in-memory memory sorting on history queries
            await telemetry_db.vitals.create_index([("device_id", 1), ("epoch", -1)])
            await telemetry_db.sleep.create_index([("device_id", 1), ("epoch", -1)])
            await telemetry_db.alerts.create_index([("device_id", 1), ("epoch", -1)])
            
        logger.info("MongoDB indexes created")
    except Exception as e:
        logger.error(f"Error creating indexes: {e}")
