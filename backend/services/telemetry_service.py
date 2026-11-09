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
    from backend.services.stream_contract import aliases
    identities = ([device_serial.get("device_serial"), device_serial.get("monitor_id")]
                  if isinstance(device_serial, dict) else [device_serial])
    values = list(dict.fromkeys(value for identity in identities for value in aliases(identity)))
    for client in (valkey_manager.client, valkey_manager.sleep_client):
        if client is None:
            continue
        keys = [f"route:{value}" for value in values]
        for value in values:
            async for key in client.scan_iter(match=f"telemetry:*:{value}:*", count=100):
                keys.append(key)
            keys.extend([f"telemetry:{kind}:{value}" for kind in
                         ("berry-vitals", "berry-analytics", "vitals", "sleep", "alerts")])
        if keys:
            await client.delete(*keys)


async def resolve_telemetry(patient_id: str) -> dict:
    if db is None:
        return {
            "source": "empty",
            "no_device": False,
            "device_type": "BM",
            "assignment_available": False,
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
            return {"source": "empty", "no_device": False, "device_type": "BM",
                    "is_online": False, "assignment_available": False,
                    "reason": "Device assignment lookup unavailable"}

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

    flat["any_device_online"] = any(d.get("is_online") is True for d in resolved_by_type.values())
    flat["devices"] = resolved_by_type
    flat["no_device"] = False
    return flat


def _extract_epoch(doc: dict) -> int:
    """Use source epoch/ISO consistently in live and fallback paths."""
    from backend.services.stream_contract import epoch
    return int(epoch(doc)) if doc else 0


async def _resolve_sleep_monitor_device(device: dict, overrides=None) -> dict:
    """Helper encapsulating 3-key Valkey merge (vitals, sleep, alerts) with Mongo fallback."""
    from backend.services.stream_contract import serial as canonical_serial
    serial = canonical_serial(device.get("monitor_id") or device["device_serial"])
    patient_id = device.get("assigned_patient_id", "")
    device_type = device.get("device_type") or "sleep_monitor"

    vitals_doc, sleep_doc, alerts_doc = None, None, None

    # 1. OPTIMIZATION: Ultra-fast RAM MGET for completely reducing Dashboard Latency
    if valkey_manager.sleep_client:
        try:
            keys = [
                f"telemetry:vitals:{serial}:{patient_id}",
                f"telemetry:sleep:{serial}:{patient_id}",
                f"telemetry:alerts:{serial}:{patient_id}"
            ]
            cached_vals = await valkey_manager.sleep_client.mget(keys)
            if cached_vals[0]: vitals_doc = json.loads(cached_vals[0])
            if cached_vals[1]: sleep_doc = json.loads(cached_vals[1])
            if cached_vals[2]: alerts_doc = json.loads(cached_vals[2])
        except Exception as e:
            logger.warning(f"Valkey cache read failed for {serial}: {e}")

    overrides = overrides or {}
    vitals_doc = overrides.get("vitals", vitals_doc)
    sleep_doc = overrides.get("sleep", sleep_doc)
    alerts_doc = overrides.get("alerts", alerts_doc)
    from backend.services.stream_contract import assigned
    vitals_doc = vitals_doc if vitals_doc and assigned(vitals_doc, device) else None
    sleep_doc = sleep_doc if sleep_doc and assigned(sleep_doc, device) else None
    alerts_doc = alerts_doc if alerts_doc and assigned(alerts_doc, device) else None

    # 2. OPTIMIZATION: Run concurrent MongoDB Fallback Queries if Cache is completely empty
    if not vitals_doc and not sleep_doc and not alerts_doc and telemetry_db is not None:
        vitals_task = telemetry_db.vitals.find_one({"device_id": serial}, sort=[("ts", -1)], projection={"_id": 0})
        sleep_task = telemetry_db.sleep.find_one({"device_id": serial}, sort=[("ts", -1)], projection={"_id": 0})
        alerts_task = telemetry_db.alerts.find_one({"device_id": serial}, sort=[("ts", -1)], projection={"_id": 0})

        vitals_doc, sleep_doc, alerts_doc = await asyncio.gather(vitals_task, sleep_task, alerts_task)

    vitals_doc = vitals_doc if vitals_doc and assigned(vitals_doc, device) else None
    sleep_doc = sleep_doc if sleep_doc and assigned(sleep_doc, device) else None
    alerts_doc = alerts_doc if alerts_doc and assigned(alerts_doc, device) else None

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
        max_epoch = 0

    iso_timestamp = datetime.fromtimestamp(max_epoch, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    # 3. OPTIMIZATION: Real-time latency check for TRUE online/offline Status Tracking
    current_epoch = int(datetime.now(timezone.utc).timestamp())
    is_online = max_epoch > 0 and -5 <= (current_epoch - max_epoch) < 60  # Marked Offline if silent for 60 seconds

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
    merged["source"] = "live" if is_online else "database"
    merged["acquisition_fresh"] = bool(vitals_epoch and -5 <= current_epoch - vitals_epoch < 10)
    merged["last_source_sample_at"] = vitals_epoch or None
    merged["source_available"] = merged["acquisition_fresh"]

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


def berry_cache_key(kind, monitor, patient):
    from backend.services.stream_contract import serial
    return f"telemetry:{kind}:{serial(monitor)}:{patient}"


def project_berry(vitals_doc, analytics_doc=None, origin="live", replay=False):
    """An immutable event projection, never a reread of a later cache value."""
    import copy
    import time
    from backend.services.stream_contract import same_stream, epoch, acquisition, fresh
    v = copy.deepcopy(vitals_doc)
    a = analytics_doc or {}
    observed = acquisition(v)
    valid_analytics = (same_stream(v, a) and observed["acquisition_fresh"] and
                       -5 <= time.time() - epoch(a) <= 600)
    if isinstance(a.get('event_sequence'), int) and isinstance(v.get('event_sequence'), int):
        valid_analytics = valid_analytics and a['event_sequence'] <= v['event_sequence']
    a = a if valid_analytics else {}
    vitals = v.get("vitals") or {}
    waves = v.get("waveforms") or {}
    for batch in waves.values():
        stamp = (batch.get('timing') or {}).get('window_end_ms') or batch.get('batch_timestamp_ms')
        if stamp:
            batch.setdefault('timing', {})['source_age_ms'] = max(0, time.time() * 1000 - stamp)
    # Historical fallback is a snapshot, not an incremental waveform replay.
    if origin == "database" and not replay:
        waves = {name: {**batch, "samples": [], "sample_count": 0}
                 for name, batch in waves.items()}
    history = ((a.get("triggers_alarms") or {}).get("bp_trigger_state") or {}).get("bp_history")
    last_bp = history[-1] if isinstance(history, list) and history and isinstance(history[-1], dict) else {}
    clinical = a.get("clinical") or {}
    timestamps = v.get("timestamps") or {}
    device = v.get("device") or {}
    online = bool(observed["event_fresh"] and observed["acquisition_fresh"])
    iso = timestamps.get("iso_timestamp") or timestamps.get("timestamp")
    return {
        "device_id": v.get("device_id") or device.get("monitor_id") or device.get("device_id"),
        "device_type": "BM", "patient_id": v.get("patient_id") or (v.get("patient") or {}).get("patient_id"),
        "device": device, "patient": v.get("patient") or {},
        "event_id": v.get("event_id"), "event_sequence": v.get("event_sequence"),
        "stream_sequence": v.get("stream_sequence"), "analytics_event_id": a.get("event_id"),
        "timestamps": timestamps, "epoch": int(epoch(v)), "iso_timestamp": iso,
        "source": "live" if origin == "live" and online else "database",
        "origin": origin, "is_online": online, **observed,
        "metadata": v.get("metadata") or {}, "signal_quality": v.get("signal_quality") or {},
        "vitals": vitals, "waveforms": waves, "clinical": clinical,
        "triggers_alarms": a.get("triggers_alarms") or {},
        "analytics_status": "available" if a else "unavailable_or_expired",
        "hr": vitals.get("hr"), "rr": vitals.get("rr"), "spo2": vitals.get("spo2"),
        "sys": vitals.get("sys") if vitals.get("sys") is not None else last_bp.get("sys"),
        "dia": vitals.get("dia") if vitals.get("dia") is not None else last_bp.get("dia"),
        "temp": vitals.get("temp"), "mean_bp": vitals.get("mean_bp"),
        "news2_score": (clinical.get("news2") or {}).get("total_score"),
        "news2_band": (clinical.get("news2") or {}).get("band"),
        "cardiac_risk_label": (clinical.get("fusion") or {}).get("final_condition") or
                              (clinical.get("hrv") or {}).get("label"),
        "ecg_wave_batch": (waves.get("ecg") or {}).get("samples") or [],
        "spo2_wave_batch": (waves.get("spo2") or {}).get("samples") or [],
        "firmware": device.get("firmware"), "hardware": device.get("hardware"),
        "battery_pct": device.get("battery_pct"), "replay": replay,
    }


async def _resolve_berry_device(device) -> dict:
    from backend.services.stream_contract import serial, aliases, assigned, epoch, fresh, identity
    if not isinstance(device, dict) or not device.get("assigned_patient_id"):
        return {"source": "empty", "device_type": "BM", "is_online": False,
                "reason": "Verified device assignment unavailable"}
    monitor = serial(device.get("monitor_id") or device["device_serial"])
    patient = device["assigned_patient_id"]
    vitals_doc = analytics_doc = None
    if valkey_manager.client:
        try:
            keys = [berry_cache_key("berry-vitals", monitor, patient),
                    berry_cache_key("berry-analytics", monitor, patient)]
            values = await valkey_manager.client.mget(keys)
            vitals_doc = json.loads(values[0]) if values[0] else None
            analytics_doc = json.loads(values[1]) if values[1] else None
            # Transitional v2 cache reads are still assignment-validated.
            if not vitals_doc:
                old = await valkey_manager.client.mget([
                    f"telemetry:berry-vitals:{monitor}", f"telemetry:berry-analytics:{monitor}"])
                vitals_doc = json.loads(old[0]) if old[0] else None
                analytics_doc = json.loads(old[1]) if old[1] else None
        except Exception as exc:
            logger.warning("Berry cache read unavailable: %s", type(exc).__name__)
    if vitals_doc and not assigned(vitals_doc, device):
        vitals_doc = None
    if analytics_doc and not assigned(analytics_doc, device):
        analytics_doc = None
    origin = "live"
    if not vitals_doc or not fresh(vitals_doc):
        origin = "database"
        # Use the configured dedicated Berry handle, including a separate URI.
        if berry_db is not None:
            query = {"$and": [
                {"$or": [{"device_id": {"$in": aliases(monitor)}},
                         {"device.device_id": {"$in": aliases(monitor)}}]},
                {"$or": [{"patient_id": patient}, {"patient.patient_id": patient}]},
                {"_pair_complete": {"$ne": False}}]}
            async def latest(names, extra=None):
                q = {"$and": [query, extra]} if extra else query
                docs = await asyncio.gather(*[
                    berry_db[name].find_one(q, sort=[("timestamps.epoch", -1), ("epoch", -1), ("ts", -1)],
                                            projection={"_id": 0}) for name in names])
                docs = [d for d in docs if isinstance(d, dict) and assigned(d, device)]
                return max(docs, key=epoch, default=None)
            try:
                stored = await latest(["berry-vitals", "berry_vitals"])
                if stored and (not vitals_doc or epoch(stored) > epoch(vitals_doc)):
                    vitals_doc = stored
                if vitals_doc:
                    analytics_doc = await latest(["berry-analytics", "analytics", "berry_analytics"],
                        {"metadata.session_id": identity(vitals_doc)[2],
                         "metadata.stream_epoch": identity(vitals_doc)[3]}) or analytics_doc
                    eid = vitals_doc.get("event_id")
                    if eid:
                        pair_query = {"$and": [query, {"event_id": eid}]}
                        pair = await berry_db["berry-waveforms"].find_one(pair_query, {"_id": 0})
                        if pair and pair.get("event_id") == eid and identity(pair)[:2] == identity(vitals_doc)[:2]:
                            vitals_doc = {**vitals_doc, "waveforms": pair.get("waveforms") or {}}
            except Exception as exc:
                logger.warning("Berry snapshot unavailable: %s", type(exc).__name__)
        # No cache rehydration: a slow fallback cannot replace a live arrival.
    if not vitals_doc:
        return {"device_id": monitor, "device_type": "BM", "source": "empty",
                "is_online": False, "reason": "No telemetry for the active assignment"}
    return project_berry(vitals_doc, analytics_doc, origin)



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
    serial = device.get("monitor_id") or device["device_serial"]
    
    window_seconds = HISTORY_WINDOW_MAP.get(window, 900)
    
    # ── CRITICAL FIX: Anchor time window to the LAST KNOWN DATA POINT, not current time ──
    latest_doc = await berry_db["berry-vitals"].find_one(
        {"$and": [{"$or": [{"device_id": serial}, {"device.device_id": serial}]},
                  {"$or": [{"patient_id": patient_id}, {"patient.patient_id": patient_id}]}]},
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
                {"$or": [{"patient_id": patient_id}, {"patient.patient_id": patient_id}]},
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


async def replay_telemetry(patient_id, cursors, limit=256):
    """Recover recent assigned Berry event ranges; never select by Pi alone."""
    import time
    from backend.services.stream_contract import aliases, assigned, identity
    if not cursors or db is None or berry_db is None:
        return [], False
    device = await db.devices.find_one(
        {"assigned_patient_id": patient_id, "device_type": "BM"}, {"_id": 0})
    cursor = cursors.get("BM") or cursors.get("flat")
    if not device or not isinstance(cursor, dict) or not isinstance(cursor.get("sequence"), int):
        return [], False
    parts = str(cursor.get("identity") or "").split("|")
    if len(parts) != 3:
        return [], False
    monitor, session, generation = parts
    if monitor not in aliases(device.get("monitor_id") or device.get("device_serial")):
        return [], False
    try:
        generation = int(generation)
    except ValueError:
        return [], False
    query = {"$and": [
        {"device_id": {"$in": aliases(monitor)}},
        {"$or": [{"patient_id": patient_id}, {"patient.patient_id": patient_id}]},
        {"metadata.session_id": session}, {"metadata.stream_epoch": generation},
        {"event_sequence": {"$gt": cursor["sequence"]}},
        {"_pair_complete": {"$ne": False}},
        {"timestamps.epoch": {"$gte": time.time() - 600}}]}
    docs = await berry_db["berry-vitals"].find(query, {"_id": 0}).sort(
        [("event_sequence", 1)]).limit(limit + 1).to_list(limit + 1)
    truncated = len(docs) > limit
    frames = []
    for document in docs[:limit]:
        if not assigned(document, device):
            continue
        pair = await berry_db["berry-waveforms"].find_one(
            {"event_id": document.get("event_id"), "device_id": {"$in": aliases(monitor)}}, {"_id": 0})
        if pair and identity(pair)[:2] == identity(document)[:2]:
            document = {**document, "waveforms": pair.get("waveforms") or {}}
        projected = project_berry(document, origin="database", replay=True)
        projected["replay_truncated"] = truncated
        frames.append(wrap_telemetry_frame(patient_id, {
            **projected, "devices": {"BM": projected}}))
    return frames, truncated
