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
        # ── One-time migration: drop legacy single-field unique index if present.
        # Isolated in its own try/except block so a non-fatal failure on restarts 
        # never prevents subsequent index creation statements from running.
        try:
            existing_indexes = await db.devices.index_information()
            for idx_name, idx_spec in existing_indexes.items():
                key_fields = [k for k, _ in idx_spec.get("key", [])]
                if key_fields == ["assigned_patient_id"] and idx_spec.get("unique"):
                    await db.devices.drop_index(idx_name)
                    logger.info(f"Dropped legacy index '{idx_name}' on devices.assigned_patient_id")
        except Exception as e:
            logger.warning(f"Index migration check failed (non-fatal, likely already migrated): {e}")

        await db.users.create_index("email", unique=True)
        await db.users.create_index([("hospital_id", 1), ("role", 1)])
        await db.user_sessions.create_index("session_token", unique=True)
        await db.user_sessions.create_index("expires_at", expireAfterSeconds=0)  # TTL index
        await db.hospitals.create_index("hospital_id", unique=True)
        await db.devices.create_index("device_id", unique=True)
        await db.devices.create_index("device_serial", unique=True)

        # ══════════════════════════════════════════════════════════════════════
        # DEVICE ASSIGNMENT INDEX
        #
        # One patient can have:
        #   - maximum 1 sleep_monitor
        #   - maximum 1 BM
        #
        # But unlimited unassigned devices are allowed because the partial
        # index only includes documents where assigned_patient_id is a string.
        # ══════════════════════════════════════════════════════════════════════
        await db.devices.create_index(
            [("assigned_patient_id", 1), ("device_type", 1)],
            unique=True,
            partialFilterExpression={"assigned_patient_id": {"$type": "string"}},
            name="uniq_patient_device_type"
        )
        await db.devices.create_index([("hospital_id", 1)])
        await db.devices.create_index([("status", 1)])

        # ══════════════════════════════════════════════════════════════════════
        # TELEMETRY DATABASE INDEXES
        # ══════════════════════════════════════════════════════════════════════

        if telemetry_db is not None:
             # ── Non-Contact Sensor Indexes (KEPT EXACTLY AS-IS) ─────────────────
            await telemetry_db.vitals.create_index([("device_id", 1), ("ts", -1)])
            await telemetry_db.sleep.create_index([("device_id", 1), ("ts", -1)])
            await telemetry_db.alerts.create_index([("device_id", 1), ("ts", -1)])
            
              # ── NEW: Dedicated Berry Wearable Sensor Indexes ────────────────
            await telemetry_db["berry-vitals"].create_index([("device_id", 1), ("epoch", -1)])
            await telemetry_db["berry-vitals"].create_index([("device_id", 1), ("ts", -1)])
            await telemetry_db["berry-vitals"].create_index([("iso_timestamp", -1)])
            
        logger.info("MongoDB indexes created")
    except Exception as e:
        logger.error(f"Error creating indexes: {e}")
