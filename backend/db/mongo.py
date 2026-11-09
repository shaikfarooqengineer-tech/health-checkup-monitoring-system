from backend.db.indexes import ensure_index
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
berry_db = None
berry_client = None
sleep_client = None
indexes_ready = False

try:
    mongo_url = os.environ.get('MONGO_URL')
    berry_mongo_uri = os.environ.get('BERRY_MONGO_URI') or mongo_url
    sleep_mongo_uri = os.environ.get('SLEEP_MONGO_URI') or mongo_url
    db_name = os.environ.get('DB_NAME')
    telemetry_db_name = os.environ.get('TELEMETRY_DB_NAME', 'vitals_monitoring')
    berry_db_name = os.environ.get('BERRY_MONGO_DB_NAME', 'berry_data')  # <--- NEW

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
    if sleep_mongo_uri != mongo_url:
        sleep_client = AsyncIOMotorClient(sleep_mongo_uri, serverSelectionTimeoutMS=2000)
        telemetry_db = sleep_client[telemetry_db_name]
    else:
        telemetry_db = client[telemetry_db_name]
    
    if berry_mongo_uri != mongo_url:
        berry_client = AsyncIOMotorClient(
            berry_mongo_uri,
            serverSelectionTimeoutMS=2000,
            maxPoolSize=200,
            minPoolSize=10,
            maxIdleTimeMS=45000,
            waitQueueTimeoutMS=5000
        )
        berry_db = berry_client[berry_db_name]
    else:
        berry_db = client[berry_db_name]                        # <--- NEW: Logical DB handle
    
    logger.info(f"Connected to App DB: {db_name}, Telemetry DB: {telemetry_db_name}, Berry DB: {berry_db_name}")
except Exception as e:
    logger.warning(f"Failed to connect to MongoDB: {e}. Running without database connection.")
    db = None
    telemetry_db = None
    berry_db = None


async def create_indexes():
    """Create MongoDB Indexes for peak query performance."""
    global indexes_ready
    indexes_ready = False
    if db is None:
        return

    try:
        # Do not silently mutate deployed uniqueness constraints on startup.
        existing_indexes = await db.devices.index_information()
        for idx_name, idx_spec in existing_indexes.items():
            key_fields = [k for k, _ in idx_spec.get("key", [])]
            if key_fields == ["assigned_patient_id"] and idx_spec.get("unique"):
                raise RuntimeError(f"Legacy devices index {idx_name} requires an explicit assignment-index migration")

        await ensure_index(db.users, "email", unique=True)
        await ensure_index(db.users, [("hospital_id", 1), ("role", 1)])
        await ensure_index(db.user_sessions, "session_token", unique=True)
        await ensure_index(db.user_sessions, "expires_at", expireAfterSeconds=0)  # TTL index
        await ensure_index(db.hospitals, "hospital_id", unique=True)
        await ensure_index(db.devices, "device_id", unique=True)
        await ensure_index(db.devices, "device_serial", unique=True)
        await ensure_index(db.devices, "monitor_id", unique=True,
            partialFilterExpression={"monitor_id": {"$type": "string"}}, name="uniq_monitor_id")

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
        await ensure_index(db.devices,
            [("assigned_patient_id", 1), ("device_type", 1)],
            unique=True,
            partialFilterExpression={"assigned_patient_id": {"$type": "string"}},
            name="uniq_patient_device_type"
        )
        await ensure_index(db.devices, [("hospital_id", 1)])
        await ensure_index(db.devices, [("status", 1)])

        # ══════════════════════════════════════════════════════════════════════
        # TELEMETRY DATABASE INDEXES
        # ══════════════════════════════════════════════════════════════════════

        if telemetry_db is not None:
             # ── Non-Contact Sensor Indexes (KEPT EXACTLY AS-IS) ─────────────────
            await ensure_index(telemetry_db.vitals, [("device_id", 1), ("ts", -1)])
            await ensure_index(telemetry_db.sleep, [("device_id", 1), ("ts", -1)])
            await ensure_index(telemetry_db.alerts, [("device_id", 1), ("ts", -1)])
            
        # ══════════════════════════════════════════════════════════════════════
        # BERRY WEARABLE DATABASE INDEXES (Physical Isolation)
        # ══════════════════════════════════════════════════════════════════════
        if berry_db is not None:
            # ── Berry Wearable: Vitals Indexes (1 Hz, waveforms stripped) ───────
            await ensure_index(berry_db["berry-vitals"], [("device_id", 1), ("epoch", -1)])
            await ensure_index(berry_db["berry-vitals"], [("device_id", 1), ("ts", -1)])
            await ensure_index(berry_db["berry-vitals"], [("iso_timestamp", -1)])
            
            # Nested v2.0.0 path index
            await ensure_index(berry_db["berry-vitals"],
                [("device.device_id", 1), ("timestamps.epoch", -1)],
                name="berry_vitals_nested_device_epoch"
            )
            
            # PHASE 1 OPTIMIZATION: Single-Scan Fallback Index
            try:
                await ensure_index(berry_db["berry-vitals"],
                    [("device_id", 1), ("timestamps.epoch", -1)],
                    name="idx_berry_vitals_device_epoch"
                )
            except Exception as idx_err:
                raise

            # ── Berry Wearable: Clinical Analytics Indexes (Event-driven) ───────
            await ensure_index(berry_db["berry-analytics"],
                [("device_id", 1), ("timestamps.epoch", -1)],
                name="berry_analytics_device_epoch"
            )
            await ensure_index(berry_db["berry-analytics"],
                [("device.device_id", 1), ("timestamps.epoch", -1)],
                name="berry_analytics_nested_device_epoch"
            )
            await ensure_index(berry_db["berry-analytics"],
                [("clinical.news2.total_score", -1)],
                name="berry_analytics_news2_score"
            )
            try:
                await ensure_index(berry_db["berry-analytics"],
                    [("device_id", 1), ("timestamps.epoch", -1)],
                    name="berry_analytics_flat_device_epoch_fallback",
                    background=True
                )
            except Exception as idx_err:
                raise

            # ── Berry Wearable: Waveform Indexes (High-frequency, 24h TTL) ──────
            # Flat device_id + top-level epoch (for direct epoch queries)
            await ensure_index(berry_db["berry-waveforms"],
                [("device_id", 1), ("epoch", -1)],
                name="berry_waveforms_device_epoch"
            )
            # ★ NEW: Nested v2.0.0 path index for fallback sort alignment
            try:
                await ensure_index(berry_db["berry-waveforms"],
                    [("device_id", 1), ("timestamps.epoch", -1)],
                    name="berry_waveforms_flat_device_epoch_fallback",
                    background=True
                )
            except Exception as idx_err:
                raise
            # ★ NEW: Nested device.device_id path for v2.0.0 schema queries
            await ensure_index(berry_db["berry-waveforms"],
                [("device.device_id", 1), ("timestamps.epoch", -1)],
                name="berry_waveforms_nested_device_epoch"
            )
            # 24-Hour TTL Auto-Purge
            await ensure_index(berry_db["berry-waveforms"],
                [("_ttl_at", 1)],
                expireAfterSeconds=86400,
                name="berry_waveforms_ttl"
            )


        indexes_ready = True
        logger.info("MongoDB indexes created across all 3 databases")
    except Exception as e:
        logger.error(f"Error creating indexes: {e}")
