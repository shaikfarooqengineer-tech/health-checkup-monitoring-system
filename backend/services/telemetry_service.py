# ══════════════════════════════════════════════════════════════════════════════
# FILE: backend/services/telemetry_service.py
# PURPOSE: O(1) telemetry resolver, cache invalidation, data normalizers, and validators.
# ══════════════════════════════════════════════════════════════════════════════

import json
import logging
import asyncio
from datetime import datetime, timezone
from fastapi import HTTPException

from backend.models import User, UserRole
from backend.db.mongo import db, telemetry_db
from backend.db.valkey_client import valkey_manager

logger = logging.getLogger(__name__)

# Time window constant mapping for telemetry history queries
WINDOW_MAP = {
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "1h": 3600,
    "3h": 10800,
    "6h": 21600,
    "12h": 43200,
    "24h": 86400
}


async def invalidate_device_cache(device_serial: str):
    """
    Clears the distributed Valkey cache whenever a device is assigned or unassigned.
    Forces all AWS nodes/containers to pull the fresh assignment from MongoDB.
    """
    if valkey_manager.client:
        try:
            await valkey_manager.client.delete(f"route:{device_serial}")
            logger.info(f"Cleared distributed routing cache for device: {device_serial}")
        except Exception as e:
            logger.error(f"Failed to clear cache for {device_serial}: {e}")


async def resolve_telemetry(patient_id: str) -> dict:
    """
    Resolves telemetry across all devices assigned to a patient.
    Preserves top-level flat fields for legacy sleep_monitor devices (zero frontend regression)
    and introduces an additive 'devices' dictionary mapping device_type to state.
    """
    if db is None or telemetry_db is None:
        return {
            "source": "empty",
            "no_device": True,
            "device_type": "sleep_monitor",
            "reason": "Database unavailable",
        }

    devices = await db.devices.find(
        {"assigned_patient_id": patient_id}, {"_id": 0}
    ).to_list(10)

    if not devices:
        return {
            "source": "empty",
            "no_device": True,
            "device_type": "sleep_monitor",
            "reason": "No device assigned to this patient",
        }

    resolved_by_type = {}
    for device in devices:
        dtype = device.get("device_type") or "sleep_monitor"
        if dtype == "BM":
            resolved_by_type["BM"] = await _resolve_berry_device(device)
        else:
            resolved_by_type[dtype] = await _resolve_sleep_monitor_device(device)

    sleep_monitor_resolved = resolved_by_type.get("sleep_monitor")

    # Additive Contract: flat keys mirror exact legacy behavior sourced from sleep_monitor
    if sleep_monitor_resolved:
        flat = dict(sleep_monitor_resolved)
    else:
        # Dynamic fallback: derives is_online and source across assigned devices for BM-only patients
        any_online = any(d.get("is_online", False) for d in resolved_by_type.values())
        any_live = any(d.get("source") == "live" for d in resolved_by_type.values())
        flat = {
            "source": "live" if any_live else "empty",
            "no_device": False,
            "reason": "No sleep_monitor telemetry received yet",
            "is_online": any_online,
        }

    flat["devices"] = resolved_by_type
    flat["no_device"] = False
    return flat


def _extract_epoch(doc: dict) -> int:
    """Shared epoch extraction — handles raw int/float epoch, $numberLong-wrapped
    ts, and ms-vs-seconds detection."""
    if not doc:
        return 0
    epoch = doc.get("epoch")
    if epoch is None:
        ts_val = doc.get("ts")
        if isinstance(ts_val, dict) and "$numberLong" in ts_val:
            epoch = int(ts_val["$numberLong"])
        elif isinstance(ts_val, (int, float)):
            epoch = int(ts_val)
        else:
            epoch = 0

    if epoch > 1e11:  # Convert milliseconds to seconds
        epoch = int(epoch / 1000)
    return int(epoch)


async def _resolve_sleep_monitor_device(device: dict) -> dict:
    """Helper encapsulating 3-key Valkey merge (vitals, sleep, alerts) with Mongo fallback."""
    serial = device["device_serial"]
    device_type = device.get("device_type") or "sleep_monitor"

    vitals_doc, sleep_doc, alerts_doc = None, None, None

    # 1. OPTIMIZATION: Ultra-fast RAM MGET for completely reducing Dashboard Latency
    if valkey_manager.client:
        try:
            keys = [
                f"telemetry:vitals:{serial}",
                f"telemetry:sleep:{serial}",
                f"telemetry:alerts:{serial}"
            ]
            cached_vals = await valkey_manager.client.mget(keys)
            if cached_vals[0]: vitals_doc = json.loads(cached_vals[0])
            if cached_vals[1]: sleep_doc = json.loads(cached_vals[1])
            if cached_vals[2]: alerts_doc = json.loads(cached_vals[2])
        except Exception as e:
            logger.warning(f"Valkey cache read failed for {serial}: {e}")

    # 2. OPTIMIZATION: Run concurrent MongoDB Fallback Queries if Cache is completely empty
    if not vitals_doc and not sleep_doc and not alerts_doc:
        vitals_task = telemetry_db.vitals.find_one({"device_id": serial}, sort=[("ts", -1)], projection={"_id": 0})
        sleep_task = telemetry_db.sleep.find_one({"device_id": serial}, sort=[("ts", -1)], projection={"_id": 0})
        alerts_task = telemetry_db.alerts.find_one({"device_id": serial}, sort=[("ts", -1)], projection={"_id": 0})

        vitals_doc, sleep_doc, alerts_doc = await asyncio.gather(vitals_task, sleep_task, alerts_task)

    # ──────────────────────────────────────────────────────────────────────────
    # CRITICAL DEPENDENCY: DYNAMIC MONGO/VALKEY UNWRAPPING GUARD
    # If the documents are wrapped in our Event Envelope pattern, we unwrap them
    # concurrently here to ensure extraction logic and chart history remain 100% flat.
    # ──────────────────────────────────────────────────────────────────────────
    if vitals_doc and "payload" in vitals_doc:
        vitals_doc = {**vitals_doc["payload"], "event_type": vitals_doc.get("event_type"), "device_id": vitals_doc.get("device_id") or serial}
    if sleep_doc and "payload" in sleep_doc:
        sleep_doc = {**sleep_doc["payload"], "event_type": sleep_doc.get("event_type"), "device_id": sleep_doc.get("device_id") or serial}
    if alerts_doc and "payload" in alerts_doc:
        alerts_doc = {**alerts_doc["payload"], "event_type": alerts_doc.get("event_type"), "device_id": alerts_doc.get("device_id") or serial}

    # Trigger safe early return overlay if no telemetry frames exist across any collection
    if not vitals_doc and not sleep_doc and not alerts_doc:
        return {
            "device_id": serial,
            "device_type": device_type,
            "source": "empty",
            "is_online": False,
            "reason": "Device assigned but no telemetry received yet",
        }

    vitals_epoch = _extract_epoch(vitals_doc)
    sleep_epoch = _extract_epoch(sleep_doc)
    alerts_epoch = _extract_epoch(alerts_doc)

    # Establish the most recent active epoch
    max_epoch = max(vitals_epoch, sleep_epoch, alerts_epoch)
    if max_epoch <= 0:
        max_epoch = int(datetime.now(timezone.utc).timestamp())

    iso_timestamp = datetime.fromtimestamp(max_epoch, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    # 3. OPTIMIZATION: Real-time latency check for TRUE online/offline Status Tracking
    current_epoch = int(datetime.now(timezone.utc).timestamp())
    is_online = (current_epoch - max_epoch) < 60  # Marked Offline if silent for 60 seconds

    # Map fields safely into the frontend contract dictionary
    merged = {
        "device_id": serial,
        "device_type": device_type,  
        "epoch": max_epoch,
        "iso_timestamp": iso_timestamp,
        "schema": "vitals",
        "is_online": is_online,
        
        # Existing Vital Fields...
        "hr": vitals_doc.get("hr") if vitals_doc else None,
        "br": vitals_doc.get("br") if vitals_doc and vitals_doc.get("br") is not None else (vitals_doc.get("rr") if vitals_doc else None),
        "bp": vitals_doc.get("bp") if vitals_doc and vitals_doc.get("bp") is not None else ({"systolic": vitals_doc.get("sys"), "diastolic": vitals_doc.get("dia")} if vitals_doc and (vitals_doc.get("sys") is not None or vitals_doc.get("dia") is not None) else None),
        "temp": vitals_doc.get("temp") if vitals_doc else None,
        "spo2": vitals_doc.get("spo2") if vitals_doc and vitals_doc.get("spo2") is not None else (vitals_doc.get("bh") if vitals_doc else None),
        "lx": vitals_doc.get("lux") if vitals_doc and vitals_doc.get("lux") is not None else (vitals_doc.get("lx", 0.0) if vitals_doc else 0.0),
        "human_detected": vitals_doc.get("human_detected") if vitals_doc and vitals_doc.get("human_detected") is not None else (vitals_doc.get("hu", False) if vitals_doc else False),
        "distance": vitals_doc.get("distance") if vitals_doc and vitals_doc.get("distance") is not None else (vitals_doc.get("di", 0.0) if vitals_doc else 0.0),
        "uptime_ms": vitals_doc.get("uptime_ms", 0) if vitals_doc else 0,
        
        # Alert Payload Fields Mapping
        "al": alerts_doc.get("al", "OK") if alerts_doc else "OK",
        "fl": alerts_doc.get("fl", False) if alerts_doc else False,
        "fs": alerts_doc.get("fs", "NONE") if alerts_doc else "NONE",
        "bx": alerts_doc.get("bx", False) if alerts_doc else False,
        "im": alerts_doc.get("im", False) if alerts_doc else False,
        "po": alerts_doc.get("po", False) if alerts_doc else False,
        "dt": alerts_doc.get("dt", False) if alerts_doc else False,
        "rl": alerts_doc.get("rl", False) if alerts_doc else False,
        "mp": alerts_doc.get("mp", False) if alerts_doc else False,
        
        # Sleep Payload Fields Mapping
        "sa": sleep_doc.get("sa", False) if sleep_doc else False,
        "sg": sleep_doc.get("sg", "UNKNOWN") if sleep_doc else "UNKNOWN",
        "qq": sleep_doc.get("qq") if sleep_doc else (sleep_doc.get("bb") if sleep_doc else None),
        "di": sleep_doc.get("di", False) if sleep_doc else False,
        "sr": sleep_doc.get("sr", False) if sleep_doc else False,
        "sleeping": False,
    }

    # Order our available collection documents chronologically to overlay values sequentially
    docs_with_epochs = []
    if vitals_doc:
        docs_with_epochs.append((vitals_epoch, vitals_doc))
    if sleep_doc:
        docs_with_epochs.append((sleep_epoch, sleep_doc))
    if alerts_doc:
        docs_with_epochs.append((alerts_epoch, alerts_doc))

    # Sort ascending so newest documents' properties overwrite older ones
    docs_with_epochs.sort(key=lambda x: x[0])

    for _, doc in docs_with_epochs:
        for k, v in doc.items():
            if k == "_id":
                continue
            # Let the outer frame construct and own timestamps
            if k in ["epoch", "ts", "iso_timestamp", "iso"]:
                continue
            merged[k] = v

    # Post-merge key validation checks (Specifically guard device_type)
    final_device_type = merged.get("device_type") or merged.get("dv") or device_type
    if not isinstance(final_device_type, str) or not final_device_type.strip():
        final_device_type = "sleep_monitor"
    merged["device_type"] = final_device_type

    # Force fallback support for nested structures
    if "bp" not in merged and "bp" in (vitals_doc or {}):
        merged["bp"] = vitals_doc["bp"]
    if "temp" not in merged and "temp" in (vitals_doc or {}):
        merged["temp"] = vitals_doc["temp"]
    if "spo2" not in merged and "spo2" in (vitals_doc or {}):
        merged["spo2"] = vitals_doc["spo2"]

    # Normalize state triggers
    if "sg" in merged:
        merged["sleeping"] = merged["sg"] != "AWAKE"

    merged["heartbeat_confidence"] = float(merged.get("heartbeat_confidence", merged.get("cf", 90.0)))
    merged["breath_confidence"] = float(merged.get("breath_confidence", merged.get("cf", 85.0)))
    merged["confidence"] = float(merged.get("confidence", merged.get("cf", 0.95)))
    
    if "sleep_quality" not in merged and "sq" in merged:
        merged["sleep_quality"] = merged["sq"]
    merged["source"] = "live"

    return merged


async def _resolve_berry_device(device: dict) -> dict:
    """
    Helper resolving dual-topic Berry telemetry from Valkey (MGET) or MongoDB fallback.
    Fuses Topic A (berry-vitals) and Topic B (analytics) into a unified state envelope.
    """
    serial = device["device_serial"]
    vitals_doc = None
    analytics_doc = None

    # 1. OPTIMIZATION: Ultra-fast RAM MGET for both topics
    if valkey_manager.client:
        try:
            keys = [
                f"telemetry:berry-vitals:{serial}",
                f"telemetry:berry-analytics:{serial}"
            ]
            cached_vals = await valkey_manager.client.mget(keys)
            if cached_vals[0]: vitals_doc = json.loads(cached_vals[0])
            if cached_vals[1]: analytics_doc = json.loads(cached_vals[1])
        except Exception as e:
            logger.warning(f"Valkey cache read failed for BM {serial}: {e}")

    # 2. OPTIMIZATION: Run concurrent MongoDB Fallback Queries if Cache is completely empty
    if not vitals_doc and not analytics_doc:
        vitals_task = telemetry_db["berry-vitals"].find_one(
            {"device_id": serial}, sort=[("timestamps.epoch", -1)], projection={"_id": 0}
        )
        analytics_task = telemetry_db["berry-analytics"].find_one(
            {"device_id": serial}, sort=[("timestamps.epoch", -1)], projection={"_id": 0}
        )
        vitals_doc, analytics_doc = await asyncio.gather(vitals_task, analytics_task)

    # 3. Empty state (Explicitly nullify timestamps to prevent sleep_monitor leakage)
    if not vitals_doc and not analytics_doc:
        return {
            "device_id": serial,
            "device_type": "BM",
            "source": "empty",
            "is_online": False,
            "reason": "No telemetry received yet",
            "epoch": 0,
            "timestamps": {"iso_timestamp": None, "epoch": None},
            "iso_timestamp": None,
        }

    # 4. Epoch Extraction from NESTED timestamps
    vitals_epoch = int(vitals_doc.get("timestamps", {}).get("epoch", 0)) if vitals_doc else 0
    analytics_epoch = int(analytics_doc.get("timestamps", {}).get("epoch", 0)) if analytics_doc else 0
    
    max_epoch = max(vitals_epoch, analytics_epoch)
    current_epoch = int(datetime.now(timezone.utc).timestamp())
    is_online = (current_epoch - max_epoch) < 60 if max_epoch > 0 else False

    # 5. Fused Dictionary (Strictly nested v2.0.0 contract)
    return {
        "device_id": serial,
        "device_type": "BM",
        "is_online": is_online,
        "source": "live",
        "epoch": max_epoch,
        "iso_timestamp": (vitals_doc or analytics_doc or {}).get("timestamps", {}).get("iso_timestamp"),
        "device": (vitals_doc or analytics_doc or {}).get("device", {}),
        "patient": (vitals_doc or analytics_doc or {}).get("patient", {}),
        "timestamps": (vitals_doc or analytics_doc or {}).get("timestamps", {}),
        "signal_quality": vitals_doc.get("signal_quality", {}) if vitals_doc else {},
        "vitals": vitals_doc.get("vitals", {}) if vitals_doc else {},
        "waveforms": vitals_doc.get("waveforms", {}) if vitals_doc else {},
        "clinical": analytics_doc.get("clinical", {}) if analytics_doc else {},
        "triggers_alarms": analytics_doc.get("triggers_alarms", {}) if analytics_doc else {},
        "metadata": (vitals_doc or analytics_doc or {}).get("metadata", {}),
    }


def validate_device_available(device_doc: dict):
    """Raises 409 if device is already assigned to a patient."""
    if device_doc.get("assigned_patient_id") is not None:
        raise HTTPException(
            status_code=409,
            detail=f"Device is already assigned to patient {device_doc['assigned_patient_id']}"
        )


async def validate_patient_has_no_device(patient_id: str, device_type: str):
    """
    Raises 409 Conflict ONLY if the patient already has an assigned device of
    the SAME device_type. Allows co-existence of 'sleep_monitor' and 'BM'.
    Handles legacy devices without explicit device_type in MongoDB.
    """
    if db is None:
        return

    query = {"assigned_patient_id": patient_id}
    if device_type == "sleep_monitor":
        query["$or"] = [{"device_type": "sleep_monitor"}, {"device_type": {"$exists": False}}]
    else:
        query["device_type"] = device_type

    existing = await db.devices.find_one(
        query,
        {"_id": 0, "device_serial": 1, "device_type": 1}
    )
    if existing:
        raise HTTPException(
            status_code=409,
            detail=f"Patient already has an assigned device of type '{device_type}': {existing['device_serial']}"
        )


def validate_hospital_match(current_user: User, device_doc: dict):
    """Raises 403 if non-superadmin user's hospital doesn't match the device's hospital."""
    if current_user.role == UserRole.SUPERADMIN:
        return
    if device_doc.get("hospital_id") != current_user.hospital_id:
        raise HTTPException(
            status_code=403,
            detail="Device does not belong to your hospital"
        )


def can_assign_devices_check(user: User):
    """Raises 403 unless user is superadmin, hospital_admin, or staff with can_assign_devices=True."""
    if user.role in [UserRole.SUPERADMIN, UserRole.HOSPITAL_ADMIN]:
        return
    if user.role == UserRole.STAFF and user.can_assign_devices:
        return
    raise HTTPException(
        status_code=403,
        detail="You do not have permission to assign devices to patients"
    )


def normalize_telemetry_point(doc: dict) -> dict:
    """Standardizes disparate hardware shortcodes into clean output formats including Zeros."""
    iso_val = doc.get("iso_timestamp") or doc.get("iso")
    if not iso_val and doc.get("ts"):
        ts_val = doc["ts"]
        if isinstance(ts_val, dict) and "$numberLong" in ts_val:
            ts_val = int(ts_val["$numberLong"])
        iso_val = datetime.fromtimestamp(ts_val / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    return {
        "event_id": doc.get("event_id"),
        "epoch": doc.get("epoch"),
        "timestamp": iso_val or datetime.now(timezone.utc).isoformat(),
        "iso_timestamp": iso_val,
        "hr": doc.get("hr") or doc.get("heart_rate") or doc.get("pulse") or 0,
        "spo2": doc.get("spo2") or doc.get("oxygen") or 0,
        "br": doc.get("br") or doc.get("rr") or doc.get("resp_rate") or 0,
        "temp": doc.get("temp") or doc.get("temperature") or 0,
        "al": doc.get("al") or "OK",
        "heartbeat_confidence": doc.get("heartbeat_confidence") or 0,
        "breath_confidence": doc.get("breath_confidence") or 0,
        "sleep_quality": doc.get("sleep_quality") or 0
    }


def wrap_telemetry_frame(patient_id: str, resolved: dict) -> dict:
    """
    Wraps a resolve_telemetry() result in the standard WebSocket telemetry envelope.
    Used by both ingestion paths (direct HTTP and Valkey pub/sub) and the WS route's 
    initial snapshot, so every frame a client receives shares an identical envelope shape.

    IMPORTANT: Wrapper fields (type, patient_id, timestamp) are spread LAST, 
    intentionally overriding any same-named keys that leaked into `resolved` 
    from raw hardware payloads (e.g. patient_id: null).
    """
    return {
        **resolved,
        "type": "telemetry_update",
        "patient_id": patient_id,
        "timestamp": resolved.get("iso_timestamp") or datetime.now(timezone.utc).isoformat(),
    }
