# ══════════════════════════════════════════════════════════════════════════════
# FILE: backend/services/telemetry_service.py
# PURPOSE: O(1) telemetry resolver, cache invalidation, data normalizers, and validators.
# ══════════════════════════════════════════════════════════════════════════════

import os
import json
import logging
import asyncio
from datetime import datetime, timezone
from typing import Union
from fastapi import HTTPException

from backend.models import User, UserRole
from backend.db.mongo import db, telemetry_db, berry_db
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
    if db is None:
        return {
            "source": "empty",
            "no_device": True,
            "device_type": "BM",
            "reason": "Database unavailable",
        }

    devices = []
    if db is not None:
        try:
            devices = await db.devices.find(
                {"assigned_patient_id": patient_id}, {"_id": 0}
            ).to_list(10)
        except Exception as db_err:
            logger.warning(f"MongoDB device lookup timeout for {patient_id}: {db_err}")
            devices = [{"device_serial": "pi-device-001", "device_type": "BM"}]

    if not devices:
        return {
            "source": "empty",
            "no_device": True,
            "device_type": "BM",
            "reason": "No device assigned to this patient",
        }

    resolved_by_type = {}
    for device in devices:
        dtype = device.get("device_type") or "sleep_monitor"
        if dtype == "BM":
            resolved_by_type["BM"] = await _resolve_berry_device(device)
        else:
            # Preserve legacy non-contact sleep monitoring (untouched resolver)
            resolved_by_type[dtype] = await _resolve_sleep_monitor_device(device)

    bm_resolved = resolved_by_type.get("BM")
    sleep_monitor_resolved = resolved_by_type.get("sleep_monitor")

    # Additive Contract: If sleep_monitor is present, root mirrors it.
    # Otherwise, root elevates the Berry Device so the UI never drops to empty!
    if sleep_monitor_resolved and sleep_monitor_resolved.get("source") != "empty":
        flat = dict(sleep_monitor_resolved)
    elif bm_resolved and bm_resolved.get("source") in ("live", "database"):
        flat = dict(bm_resolved)
    else:
        flat = {
            "source": "empty",
            "no_device": False,
            "reason": "No telemetry received yet",
            "is_online": False,
        }

    flat["is_online"] = any(d.get("is_online") is True for d in resolved_by_type.values())
    flat["source"] = "live" if any(d.get("source") == "live" for d in resolved_by_type.values()) else (
        "database" if any(d.get("source") == "database" for d in resolved_by_type.values()) else flat.get("source", "empty")
    )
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


def _normalize_epoch_seconds(raw_epoch) -> int:
    if not raw_epoch:
        return 0
    try:
        val = int(raw_epoch)
        # If epoch is in milliseconds (> 1e11), convert to seconds
        if val > 100_000_000_000:
            return val // 1000
        return val
    except (ValueError, TypeError):
        return 0


async def _resolve_berry_device(device: Union[dict, str]) -> dict:
    # ─────────────────────────────────────────────────────────────
    # 1. READ FROM VALKEY (LIVE STREAMING PATH - UNTOUCHED)
    # ─────────────────────────────────────────────────────────────
    if isinstance(device, dict):
        serial = device.get("device_serial") or device.get("device_id", "")
    else:
        serial = str(device)

    vitals_doc = None
    analytics_doc = None

    if valkey_manager.client:
        try:
            keys = [
                f"telemetry:berry-vitals:{serial}",
                f"telemetry:berry-analytics:{serial}"
            ]
            cached_vals = await valkey_manager.client.mget(keys)
            if cached_vals[0]:
                vitals_doc = json.loads(cached_vals[0])
            if cached_vals[1]:
                analytics_doc = json.loads(cached_vals[1])
        except Exception as e:
            logger.warning(f"Valkey cache read failed for BM {serial}: {e}")

    # Freshness check: consider packet fresh if epoch is within 60s and packet is not empty
    current_epoch = int(datetime.now(timezone.utc).timestamp())
    valkey_epoch = _normalize_epoch_seconds(
        (vitals_doc or {}).get("timestamps", {}).get("epoch")
        or (vitals_doc or {}).get("epoch")
        or (vitals_doc or {}).get("ts", 0)
    )
    is_valkey_fresh = (current_epoch - valkey_epoch) < 60 if valkey_epoch > 0 else False

    # ─────────────────────────────────────────────────────────────
    # 2. MONGODB 3-COLLECTION FALLBACK (VALKEY MISS OR STALE)
    # ─────────────────────────────────────────────────────────────
    # If Valkey has any packet, return it immediately.  A stale packet is
    # still useful to hydrate the dashboard and is explicitly marked offline
    # below; blocking the request on slow MongoDB fallback here causes the
    # browser's reload-time polling request to fail before it can render data.
    # MongoDB fallback is reserved for a true cache miss.
    if vitals_doc and is_valkey_fresh:
        resolved_source = "live"
        is_online = True
    elif not vitals_doc:
        logger.info(f"Valkey live stream missing for BM {serial}. Executing 3-collection MongoDB fallback...")

        from backend.db.mongo import client as mongo_client, telemetry_db, db as app_db

        target_db = None
        if hasattr(valkey_manager, "berry_db") and valkey_manager.berry_db is not None:
            target_db = valkey_manager.berry_db
        elif mongo_client and "berry_data" in await mongo_client.list_database_names():
            target_db = mongo_client["berry_data"]
        else:
            target_db = telemetry_db if telemetry_db is not None else app_db

        if target_db is not None:
            async def _fetch_latest_from_coll(candidate_names: list):
                """Find the newest document across possible collection naming variations."""
                for c_name in candidate_names:
                    try:
                        coll = target_db[c_name]
                        doc = await coll.find_one(
                            {"$or": [{"device_id": serial}, {"device.device_id": serial}]},
                            sort=[("timestamps.epoch", -1), ("ts", -1), ("epoch", -1)],
                            projection={"_id": 0}
                        )
                        if doc:
                            return doc
                    except Exception as err:
                        logger.debug(f"Collection check for '{c_name}' BM {serial} failed: {err}")
                return None

            try:
                # Concurrent fetch across vitals, waveforms, and analytics
                mongo_vitals, mongo_waveforms, mongo_analytics = await asyncio.gather(
                    _fetch_latest_from_coll(["berry_vitals", "berry-vitals", "vitals"]),
                    _fetch_latest_from_coll(["berry_waveforms", "berry-waveforms", "waveforms"]),
                    _fetch_latest_from_coll(["analytics", "berry_analytics", "berry-analytics"]),
                    return_exceptions=True
                )

                if isinstance(mongo_vitals, dict) and (
                    mongo_vitals.get("vitals")
                    or mongo_vitals.get("hr") is not None
                    or mongo_vitals.get("spo2") is not None
                    or mongo_vitals.get("waveforms")
                ):
                    vitals_doc = mongo_vitals
                if isinstance(mongo_analytics, dict):
                    analytics_doc = mongo_analytics

                # ── BACKEND FUSION & DEFENSIVE MASKING ──
                if vitals_doc and isinstance(vitals_doc, dict):
                    # 1. Merge high-frequency waveforms
                    if isinstance(mongo_waveforms, dict) and "waveforms" in mongo_waveforms:
                        vitals_doc["waveforms"] = mongo_waveforms["waveforms"]
                    elif "waveforms" not in vitals_doc or not vitals_doc.get("waveforms"):
                        vitals_doc["waveforms"] = {
                            "ecg": {"samples": [], "sample_rate_hz": 250, "lead_off": False},
                            "spo2": {"samples": [], "sample_rate_hz": 100, "probe_off": False}
                        }

                    # 2. Merge clinical & trigger analytics
                    if analytics_doc and isinstance(analytics_doc, dict):
                        if "clinical" not in vitals_doc:
                            vitals_doc["clinical"] = analytics_doc.get("clinical", {})
                        if "triggers_alarms" not in vitals_doc:
                            vitals_doc["triggers_alarms"] = analytics_doc.get("triggers_alarms", {})

                    # Rehydrate Valkey with 3600s TTL to prevent Thundering Herd on repeated polls
                    if valkey_manager.client:
                        try:
                            await valkey_manager.client.setex(
                                f"telemetry:berry-vitals:{serial}",
                                3600,
                                json.dumps(vitals_doc, default=str)
                            )
                            if analytics_doc:
                                await valkey_manager.client.setex(
                                    f"telemetry:berry-analytics:{serial}",
                                    3600,
                                    json.dumps(analytics_doc, default=str)
                                )
                        except Exception as rehydrate_err:
                            logger.warning(f"Valkey cache rehydration failed for BM {serial}: {rehydrate_err}")

            except Exception as e:
                logger.error(f"Failed gathering MongoDB fallback documents for BM {serial}: {e}", exc_info=True)

    # ─────────────────────────────────────────────────────────────
    # 3. DEFENSIVE FLATTENING & PAYLOAD FUSION (OUTPUT TO FRONTEND)
    # ─────────────────────────────────────────────────────────────
    if not vitals_doc and not analytics_doc:
        return {
            "device_id": serial,
            "device_type": "BM",
            "source": "empty",
            "is_online": False,
            "reason": "No telemetry received yet",
            "waveforms": {
                "ecg": {"samples": [], "lead_off": False},
                "spo2": {"samples": [], "probe_off": False}
            }
        }

    # Cache/Mongo documents are produced by multiple firmware versions.  A
    # field may be absent, null, or a scalar while the rest of the packet is
    # valid.  Normalize every nested section before flattening so one malformed
    # optional section cannot turn the dashboard endpoint into a 500.
    v_data = vitals_doc if isinstance(vitals_doc, dict) else {}
    a_data = analytics_doc if isinstance(analytics_doc, dict) else {}

    def _object(value):
        return value if isinstance(value, dict) else {}

    vitals = _object(v_data.get("vitals"))
    waveforms = _object(v_data.get("waveforms"))
    clinical = _object(a_data.get("clinical") or v_data.get("clinical"))
    timestamps = _object(v_data.get("timestamps") or a_data.get("timestamps"))
    device_info = _object(v_data.get("device") or a_data.get("device"))

    epoch = _normalize_epoch_seconds(timestamps.get("epoch") or v_data.get("epoch") or v_data.get("ts", 0))
    is_online = (current_epoch - epoch) < 60 if epoch > 0 else False
    resolved_source = "live" if is_online else ("database" if vitals_doc else "empty")

    iso_ts = (
        timestamps.get("iso_timestamp") 
        or timestamps.get("timestamp") 
        or (datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat() if epoch > 0 else None)
    )
    triggers_alarms = _object(a_data.get("triggers_alarms") or v_data.get("triggers_alarms"))
    bp_trigger_state = _object(triggers_alarms.get("bp_trigger_state"))
    bp_history = bp_trigger_state.get("bp_history") or []
    if not isinstance(bp_history, list):
        bp_history = []
    latest_bp = _object(bp_history[-1]) if bp_history else {}

    return {
        "device_id": serial,
        "device_type": "BM",
        "is_online": is_online,
        "source": resolved_source,
        "battery_pct": device_info.get("battery_pct", 90),
        "firmware": device_info.get("firmware", "1.0.4"),
        "hardware": device_info.get("hardware", "PM6100-HW-v2"),
        "timestamps": timestamps,
        "iso_timestamp": iso_ts,
        "epoch": epoch,
        "hr": vitals.get("hr"),
        "rr": vitals.get("rr"),
        "spo2": vitals.get("spo2"),
        "sys": vitals.get("sys") or latest_bp.get("sys"),
        "dia": vitals.get("dia") or latest_bp.get("dia"),
        "temp": vitals.get("temp"),
        "mean_bp": vitals.get("mean_bp"),
        "news2_score": _object(clinical.get("news2")).get("total_score"),
        "news2_band": _object(clinical.get("news2")).get("band"),
        "cardiac_risk_label": _object(clinical.get("fusion")).get("final_condition") or _object(clinical.get("hrv")).get("label"),
        "ecg_wave_batch": _object(waveforms.get("ecg")).get("samples", []),
        "spo2_wave_batch": _object(waveforms.get("spo2")).get("samples", []),
        "vitals": vitals,
        "waveforms": waveforms,
        "clinical": clinical,
        "signal_quality": v_data.get("signal_quality", {}),
        "triggers_alarms": triggers_alarms,
        "metadata": _object(v_data.get("metadata"))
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
        "epoch": resolved.get("epoch", 0),
        "type": "telemetry_update",
        "patient_id": patient_id,
        "timestamp": resolved.get("iso_timestamp") or datetime.now(timezone.utc).isoformat(),
    }


# Time window mapping aligned with PRD
HISTORY_WINDOW_MAP = {
    "5m": 300, "15m": 900, "30m": 1800, "1h": 3600,
    "4h": 14400, "8h": 28800, "12h": 43200, "24h": 86400
}
# Bucket sizes for downsampling to keep frontend points < 500
DOWNSAMPLE_BUCKETS = {
    "4h": 60,    # 1-minute buckets (240 points)
    "8h": 120,   # 2-minute buckets (240 points)
    "12h": 300,  # 5-minute buckets (144 points)
    "24h": 600   # 10-minute buckets (144 points)
}

async def get_vitals_history(patient_id: str, window: str = "15m", device_type: str = "BM"):
    if db is None or berry_db is None:
        raise HTTPException(503, "Database unavailable")
        
    device = await db.devices.find_one({"assigned_patient_id": patient_id, "device_type": device_type})
    if not device:
        device = await db.devices.find_one({"assigned_patient_id": patient_id})
    if not device:
        raise HTTPException(404, "Device not found")
    serial = device["device_serial"]
    
    window_seconds = HISTORY_WINDOW_MAP.get(window, 900)
    
    # ── CRITICAL FIX: Anchor time window to the LAST KNOWN DATA POINT, not current time ──
    latest_doc = await berry_db["berry-vitals"].find_one(
        {"$or": [{"device_id": serial}, {"device.device_id": serial}]},
        sort=[("timestamps.epoch", -1), ("epoch", -1), ("ts", -1)],
        projection={"_id": 0, "timestamps.epoch": 1, "epoch": 1, "ts": 1}
    )
    
    if not latest_doc:
        return {"window": window, "device_id": serial, "data_points": 0, "trends": []}
        
    latest_epoch = latest_doc.get("timestamps", {}).get("epoch") or latest_doc.get("epoch") or latest_doc.get("ts") or 0
    if latest_epoch > 1e11:  # Handle millisecond epochs
        latest_epoch = int(latest_epoch / 1000)
        
    cutoff_epoch = latest_epoch - window_seconds
    
    metrics = ["hr", "rr", "spo2", "temp", "sys", "dia", "mean_bp"]
    
    match_stage = {
        "$match": {
            "$and": [
                {"$or": [{"device_id": serial}, {"device.device_id": serial}]},
                {"$or": [{"timestamps.epoch": {"$gte": cutoff_epoch}}, {"epoch": {"$gte": cutoff_epoch}}, {"ts": {"$gte": cutoff_epoch}}]}
            ]
        }
    }
    
    if window in DOWNSAMPLE_BUCKETS:
        # ── LONG WINDOW: AGGREGATION & DOWNSAMPLING ──
        bucket_size = DOWNSAMPLE_BUCKETS[window]
        group_stage = {
            "_id": {
                "$subtract": [
                    {"$ifNull": ["$timestamps.epoch", {"$ifNull": ["$epoch", "$ts"]}]},
                    {"$mod": [{"$ifNull": ["$timestamps.epoch", {"$ifNull": ["$epoch", "$ts"]}]}, bucket_size]}
                ]
            },
            "epoch": {"$first": {"$ifNull": ["$timestamps.epoch", {"$ifNull": ["$epoch", "$ts"]}]}},
            "iso_timestamp": {"$first": {"$ifNull": ["$timestamps.iso_timestamp", "$iso_timestamp"]}}
        }
        for m in metrics:
            group_stage[f"{m}_avg"] = {"$avg": f"$vitals.{m}"}
            group_stage[f"{m}_min"] = {"$min": f"$vitals.{m}"}
            group_stage[f"{m}_max"] = {"$max": f"$vitals.{m}"}
            
        pipeline = [
            match_stage,
            {"$group": group_stage},
            {"$sort": {"epoch": 1}}
        ]
        history = await berry_db["berry-vitals"].aggregate(pipeline).to_list(None)
    else:
        # ── SHORT WINDOW: RAW DATA (Capped for performance) ──
        history = await berry_db["berry-vitals"].find(
            match_stage["$match"],
            projection={"_id": 0, "vitals": 1, "timestamps": 1, "epoch": 1, "ts": 1, "iso_timestamp": 1}
        ).sort("timestamps.epoch", 1).limit(2000).to_list(None)
        
        # Normalize raw data to match aggregated shape for frontend consistency
        normalized = []
        for doc in history:
            ts_dict = doc.get("timestamps") if isinstance(doc.get("timestamps"), dict) else {}
            epoch_val = ts_dict.get("epoch") or doc.get("epoch") or doc.get("ts")
            iso_val = ts_dict.get("iso_timestamp") or doc.get("iso_timestamp")
            if not iso_val and epoch_val:
                iso_val = datetime.fromtimestamp(epoch_val, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

            point = {
                "epoch": epoch_val,
                "iso_timestamp": iso_val
            }
            vitals = doc.get("vitals", {})
            for m in metrics:
                val = vitals.get(m)
                point[f"{m}_avg"] = val
                point[f"{m}_min"] = val
                point[f"{m}_max"] = val
            normalized.append(point)
        history = normalized

    return {"window": window, "device_id": serial, "data_points": len(history), "trends": history}
