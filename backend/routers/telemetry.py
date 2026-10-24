# ══════════════════════════════════════════════════════════════════════════════
# FILE: backend/routers/telemetry.py
# PURPOSE: Ingest API, WebSocket real-time endpoint, Dashboard hydration, & Chart history.
# ══════════════════════════════════════════════════════════════════════════════

import json
import logging
import asyncio
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Request, Response, Query, WebSocket, WebSocketDisconnect, HTTPException, status

from backend.models import (
    IngestionPayload, DashboardData, Patient, Vitals, RoomStatus,
    DeviceStatus, Alert, SleepQuality, ActivityLevel, UserRole
)
from backend.db.mongo import db, telemetry_db, berry_db
from backend.db.valkey_client import valkey_manager
from backend.core.security import get_current_user
from backend.core.connection_manager import manager, event_bus
from backend.services.telemetry_service import (
    resolve_telemetry, normalize_telemetry_point, WINDOW_MAP, wrap_telemetry_frame, get_vitals_history
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["telemetry"])


# ══════════════════════════════════════════════════════════════════════════════
# INGESTION GATEWAY DIRECT API
# ══════════════════════════════════════════════════════════════════════════════

@router.post("/telemetry/ingest", status_code=202)
async def ingest_telemetry(data: IngestionPayload):
    """Direct high-speed HTTP telemetry ingest endpoint with dedicated BM routing."""
    if db is None or telemetry_db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    # ── 0. MQTT ENVELOPE UNWRAPPING (Schema Shock Absorber) ──
    raw_payload = data.payload
    if isinstance(raw_payload, dict) and "payload" in raw_payload and ("qos" in raw_payload or "retain" in raw_payload):
        inner = raw_payload.get("payload")
        if isinstance(inner, str):
            try:
                inner = json.loads(inner)
            except json.JSONDecodeError:
                inner = raw_payload
        
        # Extract device_serial from MQTT topic if missing at root
        if not data.device_serial:
            mqtt_topic = inner.get("topic", "")
            parts = mqtt_topic.split("/")
            if len(parts) >= 2:
                data.device_serial = parts[1]
                
        # Extract collection/event_type if missing
        if not data.collection:
            data.collection = inner.get("event_type") or "berry-vitals"
            
        data.payload = inner

    if not data.device_serial:
        raise HTTPException(status_code=400, detail="device_serial could not be resolved from payload")

    device = await db.devices.find_one(
        {"device_serial": data.device_serial},
        {"_id": 0, "assigned_patient_id": 1, "device_type": 1}
    )
    patient_id = device.get("assigned_patient_id") if device else None
    device_type = device.get("device_type", "sleep_monitor") if device else "sleep_monitor"

    data.payload["device_id"] = data.device_serial
    server_ts = datetime.now(timezone.utc).isoformat()
    data.payload["server_ts"] = server_ts

    # 1. DYNAMIC COLLECTION & CACHE KEY DETERMINATION (v2.0.0 Dual-Topic)
    topic = data.payload.get("topic")
    nested_device_type = data.payload.get("device", {}).get("device_type") or data.payload.get("device_type")
    
    if topic == "analytics":
        target_collection = "berry-analytics"
        cache_event_type = "berry-analytics"
    elif topic == "berry-vitals" or device_type == "BM" or nested_device_type == "BM" or data.collection == "berry-vitals":
        target_collection = "berry-vitals"
        cache_event_type = "berry-vitals"
    else:
        allowed_collections = ["vitals", "sleep", "alerts"]
        target_collection = data.collection if data.collection in allowed_collections else "vitals"
        cache_event_type = data.payload.get("event_type") or data.payload.get("schema") or target_collection

    # 2. VALKEY CACHE WRITE FIRST (TTL 3600s)
    if valkey_manager.client:
        try:
            cache_key = f"telemetry:{cache_event_type}:{data.device_serial}"
            await valkey_manager.client.setex(cache_key, 3600, json.dumps(data.payload))
        except Exception as e:
            logger.warning(f"Failed to cache ingest payload to Valkey: {e}")

    # 3. RESOLVE & PUBLISH FULL AGGREGATE ENVELOPE TO WEBSOCKET BUS
    if patient_id:
        resolved = await resolve_telemetry(patient_id)
        await event_bus.publish(patient_id, wrap_telemetry_frame(patient_id, resolved))

    # 4. PERSIST TO DEDICATED MONGO COLLECTION (WITH WAVEFORM STRIPPING)
    if target_collection == "berry-vitals":
        vitals_doc = data.payload.copy()
        waveform_data = vitals_doc.pop("waveforms", None)
        
        tasks = [berry_db["berry-vitals"].insert_one(vitals_doc)]
        
        if waveform_data:
            epoch_val = vitals_doc.get("timestamps", {}).get("epoch") or vitals_doc.get("epoch") or 0
            waveform_doc = {
                "device_id": data.device_serial,
                "epoch": epoch_val,
                "_ttl_at": datetime.now(timezone.utc),  # Native datetime for MongoDB TTL
                "waveforms": waveform_data
            }
            tasks.append(berry_db["berry-waveforms"].insert_one(waveform_doc))
            
        asyncio.create_task(asyncio.gather(*tasks))
        
    elif target_collection == "berry-analytics":
        asyncio.create_task(berry_db["berry-analytics"].insert_one(data.payload))
    else:
        asyncio.create_task(telemetry_db[target_collection].insert_one(data.payload))

    # 5. ASYNC DEVICE LAST_SEEN TIMESTAMP UPDATE
    if patient_id:
        asyncio.create_task(db.devices.update_one(
            {"device_serial": data.device_serial},
            {"$set": {"last_seen": server_ts, "updated_at": server_ts}}
        ))

    return {"status": "broadcasted" if patient_id else "queued"}


# ══════════════════════════════════════════════════════════════════════════════
# WEBSOCKET STREAM HANDLERS (AUTHENTICATED - PATIENT ROOM BINDINGS)
# ══════════════════════════════════════════════════════════════════════════════

@router.websocket("/ws")
async def websocket_endpoint(
    websocket: WebSocket,
    token: Optional[str] = Query(default=None),
    patient_id: Optional[str] = Query(default=None),
):
    """
    WebSocket real-time telemetry pipeline.
    Uses room isolation for patient scoping to avoid multi-device message leakages.
    """
    logger.info(f"WS connection attempt: patient_id={patient_id}")

    if db is None:
        await websocket.close(code=status.WS_1011_INTERNAL_ERROR, reason="Database unavailable")
        return

    await websocket.accept()

    # ── Auth Phase ──
    auth_token = token

    if not auth_token:
        try:
            raw_msg = await asyncio.wait_for(websocket.receive_text(), timeout=5.0)
            msg = json.loads(raw_msg)
            if msg.get("type") == "auth":
                auth_token = msg.get("token")
            else:
                await websocket.send_json({"type": "auth_fail", "reason": "Expected auth frame"})
                await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Expected auth frame")
                return
        except asyncio.TimeoutError:
            await websocket.send_json({"type": "auth_fail", "reason": "Authentication timeout"})
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Auth timeout")
            return
        except Exception as e:
            logger.warning(f"WS Auth Exception: {e}")
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Auth error")
            return

    if not auth_token:
        await websocket.send_json({"type": "auth_fail", "reason": "Missing token"})
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Missing token")
        return

    session_doc = await db.user_sessions.find_one({"session_token": auth_token}, {"_id": 0})
    if not session_doc:
        await websocket.send_json({"type": "auth_fail", "reason": "Invalid token"})
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Invalid token")
        return

    expires_at = session_doc.get("expires_at")
    if isinstance(expires_at, str):
        expires_at = datetime.fromisoformat(expires_at)
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at < datetime.now(timezone.utc):
        await websocket.send_json({"type": "auth_fail", "reason": "Token expired"})
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Token expired")
        return

    await websocket.send_json({"type": "auth_ok"})
    target_patient_id = patient_id or session_doc.get("user_id")

    await manager.connect_patient(target_patient_id, websocket)

    # DEFENSIVE INITIAL SNAPSHOT (Never let snapshot failure drop the socket with 1006)
    try:
        initial_snapshot = await resolve_telemetry(target_patient_id)
        if initial_snapshot:
            await websocket.send_json(wrap_telemetry_frame(target_patient_id, initial_snapshot))
    except Exception as snap_err:
        logger.warning(f"Non-fatal initial snapshot failure for {target_patient_id}: {snap_err}")

    try:

        while True:
            raw = await websocket.receive_text()
            try:
                msg = json.loads(raw)
                if msg.get("type") == "ping":
                    await websocket.send_json({"type": "pong"})
            except json.JSONDecodeError:
                pass

    except WebSocketDisconnect:
        logger.info(f"WS Client disconnected cleanly from patient room {target_patient_id}.")
    except Exception as e:
        logger.error(f"WS Exception in patient room {target_patient_id}: {e}")
    finally:
        manager.disconnect_patient(target_patient_id, websocket)


# ══════════════════════════════════════════════════════════════════════════════
# DASHBOARD & HTTP BOOTSTRAP ENDPOINTS
# ══════════════════════════════════════════════════════════════════════════════

@router.get("/dashboard", response_model=DashboardData)
async def get_dashboard(request: Request):
    """
    HTTP GET /api/dashboard endpoint populated 100% dynamically from the database.
    Used for dashboard bootstrap, SSR hydration, and initial mount renders.
    """
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    current_user = await get_current_user(request)
    
    telemetry = await resolve_telemetry(current_user.user_id)
    
    patient_info = Patient(
        id=current_user.user_id,
        name=current_user.name,
        room="Room N/A",
        age=0,
        status="Online" if telemetry.get("is_online") else "Offline"
    )
    
    user_doc = await db.users.find_one({"user_id": current_user.user_id})
    if user_doc:
        patient_info.room = user_doc.get("room") or "Room N/A"
        patient_info.age = user_doc.get("age") or 0
        user_status = user_doc.get("status")
        if user_status not in ["Admitted", "Online", "Offline"]:
            patient_info.status = user_status or patient_info.status

    if telemetry.get("source") == "empty":
        return DashboardData(
            patient=patient_info,
            vitals=Vitals(
                heart_rate=0,
                heart_rate_status="Unknown",
                respiration_rate=0,
                respiration_status="Unknown",
                sleep_status="Unknown",
                sleep_quality="Unknown",
                fall_detected=False,
                fall_status="Safe"
            ),
            room_status=RoomStatus(
                presence_detected=False,
                distance=0.0,
                light=0,
                temperature=0.0,
                motion="None"
            ),
            device_status=DeviceStatus(
                radar_sensor="Disconnected",
                signal="Offline",
                battery=0
            ),
            alerts=[],
            sleep_quality=SleepQuality(
                total_hours=0.0,
                total_minutes=0,
                deep_sleep_hours=0.0,
                deep_sleep_minutes=0,
                quality_percentage=0,
                quality_label="Unknown"
            ),
            activity_level=ActivityLevel(
                movement="None",
                steps=0
            ),
            heart_rate_history=[],
            respiration_history=[],
            timestamp=datetime.now(timezone.utc).isoformat()
        )
    
    hr_history = []
    rr_history = []
    device = await db.devices.find_one({"assigned_patient_id": current_user.user_id})
    if device and telemetry_db is not None:
        cursor = telemetry_db.vitals.find(
            {"device_id": device["device_serial"]},
            projection={"_id": 0, "epoch": 1, "hr": 1, "br": 1, "payload": 1}
        ).sort("epoch", -1).limit(24)
        history_logs = await cursor.to_list(24)
        history_logs.reverse()
        for log in history_logs:
            target_log = log["payload"] if "payload" in log else log
            epoch = target_log.get("epoch") or log.get("epoch") or 0
            time_label = datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%H:%M")
            hr_history.append({"time": time_label, "value": target_log.get("hr") or 0})
            rr_history.append({"time": time_label, "value": target_log.get("br") or target_log.get("rr") or 0})
    
    return DashboardData(
        patient=patient_info,
        vitals=Vitals(
            heart_rate=telemetry.get("hr") or 0,
            heart_rate_status="Normal" if 60 <= (telemetry.get("hr") or 0) <= 90 else "Warning",
            respiration_rate=telemetry.get("br") or telemetry.get("rr") or 0,
            respiration_status="Steady" if 12 <= (telemetry.get("br") or telemetry.get("rr") or 0) <= 20 else "Warning",
            sleep_status="Deep Sleep" if telemetry.get("sleeping") else "Awake",
            sleep_quality=telemetry.get("sleep_quality_label") or "Stable",
            fall_detected=telemetry.get("fl") or False,
            fall_status="Fall Detected" if telemetry.get("fl") else "Safe"
        ),
        room_status=RoomStatus(
            presence_detected=telemetry.get("human_detected") or False,
            distance=telemetry.get("distance") or 0.0,
            light=int(telemetry.get("lux") or 0),
            temperature=telemetry.get("temp") or 0.0,
            motion="Active" if telemetry.get("human_detected") else "None"
        ),
        device_status=DeviceStatus(
            radar_sensor="Connected",
            signal="Online" if telemetry.get("is_online") else "Offline",
            battery=int(telemetry.get("bb") or 100)
        ),
        alerts=[],
        sleep_quality=SleepQuality(
            total_hours=0.0,
            total_minutes=0,
            deep_sleep_hours=0.0,
            deep_sleep_minutes=0,
            quality_percentage=int((telemetry.get("sleep_quality") or telemetry.get("qq") or 0.0)),
            quality_label="Good" if (telemetry.get("sleep_quality") or telemetry.get("qq") or 0.0) > 70.0 else "Fair"
        ),
        activity_level=ActivityLevel(
            movement="Low" if telemetry.get("sleeping") else "Moderate",
            steps=0
        ),
        heart_rate_history=hr_history,
        respiration_history=rr_history,
        timestamp=telemetry.get("iso_timestamp") or datetime.now(timezone.utc).isoformat()
    )


@router.get("/patients")
async def get_patients(request: Request):
    if db is None:
        return []

    current_user = await get_current_user(request)
    if current_user.role == UserRole.PATIENT:
        patients = await db.users.find(
            {"user_id": current_user.user_id, "role": UserRole.PATIENT.value},
            {"_id": 0, "password": 0}
        ).to_list(1)
    elif current_user.role == UserRole.SUPERADMIN:
        patients = await db.users.find(
            {"role": UserRole.PATIENT.value},
            {"_id": 0, "password": 0}
        ).to_list(1000)
    else:
        patients = await db.users.find(
            {"role": UserRole.PATIENT.value, "hospital_id": current_user.hospital_id},
            {"_id": 0, "password": 0}
        ).to_list(1000)

    for p in patients:
        if isinstance(p.get("created_at"), str):
            p["created_at"] = datetime.fromisoformat(p["created_at"])
    return patients


@router.get("/dashboard-stream")
async def get_dashboard_stream(
    request: Request,
    patient_id: Optional[str] = Query(default=None)
):
    """
    Polling fallback: returns real telemetry from vitals_monitoring via resolve_telemetry().
    """
    current_user = await get_current_user(request)
    target_patient_id = (
        patient_id
        if patient_id and current_user.role != UserRole.PATIENT
        else current_user.user_id
    )
    return await resolve_telemetry(target_patient_id)


# ═════════════════════════════════════════════════════════════════════════
# INFINITE REALTIME CHART HISTORY ENDPOINT
# ═════════════════════════════════════════════════════════════════════════

@router.get("/patients/{patient_id}/telemetry-history")
@router.get("/patients/{patient_id}/chart-history")
async def get_patient_telemetry_history(
    patient_id: str,
    request: Request,
    limit: int = Query(default=200, le=1000),
    window: Optional[str] = Query(default=None),
    device_type: Optional[str] = Query(default=None),
):
    """
    Fetches historical telemetry logs for a patient's assigned device.
    Supports Infinite Realtime Chart architecture mapping and dynamic collection routing
    ('berry-vitals' for BM devices vs 'vitals' for Non-Contact devices).
    """
    if db is None or telemetry_db is None:
        return {"success": True, "count": 0, "history": []}

    current_user = await get_current_user(request)
    if current_user.role != UserRole.SUPERADMIN:
        target_patient = await db.users.find_one({"user_id": patient_id})
        if target_patient and target_patient.get("hospital_id") != current_user.hospital_id:
            raise HTTPException(status_code=403, detail="Unauthorized access to patient history")

    # 1. RESOLVE TARGET DEVICE BASED ON DEVICE_TYPE QUERY PARAMETER
    if device_type:
        device = await db.devices.find_one(
            {"assigned_patient_id": patient_id, "device_type": device_type}
        )
    else:
        # Default to sleep_monitor, fallback to any assigned device if sleep_monitor is absent
        device = await db.devices.find_one(
            {"assigned_patient_id": patient_id, "device_type": "sleep_monitor"}
        )
        if not device:
            device = await db.devices.find_one({"assigned_patient_id": patient_id})

    if not device:
        return {"success": True, "count": 0, "history": []}

    target_device_type = device.get("device_type", "sleep_monitor")
    device_serial = device["device_serial"]

    # 2. SELECT MONGO COLLECTION DYNAMICALLY
    if target_device_type == "BM":
        history_collection = berry_db["berry-vitals"]
    else:
        history_collection = telemetry_db.vitals

    # 3. BUILD QUERY & TIME WINDOW CUTOFF FILTER
    query = {"device_id": device_serial}
    if window and window in WINDOW_MAP:
        cutoff_epoch = int(datetime.now(timezone.utc).timestamp()) - WINDOW_MAP[window]
        query["$or"] = [
            {"epoch": {"$gte": cutoff_epoch}},
            {"ts": {"$gte": cutoff_epoch}}
        ]

    # 4. EXECUTE MONGO QUERY AND NORMALIZE POINTS
    cursor = history_collection.find(query, {"_id": 0}).sort("ts", -1).limit(limit)
    raw_history = await cursor.to_list(length=limit)

    normalized = [normalize_telemetry_point(doc) for doc in reversed(raw_history)]
    return {"success": True, "count": len(normalized), "history": normalized}


@router.get("/patients/{patient_id}/vitals-history")
async def get_patient_vitals_history_endpoint(
    patient_id: str,
    request: Request,
    window: str = Query(default="15m", pattern="^(5m|15m|30m|1h|4h|8h|12h|24h)$"),
    device_type: str = Query(default="BM"),
):
    """
    Medical-Grade Historical Vitals API.
    Retrieves persistent telemetry data from berry-vitals with automatic downsampling for windows > 1h.
    """
    current_user = await get_current_user(request)
    if current_user.role != UserRole.SUPERADMIN:
        target_patient = await db.users.find_one({"user_id": patient_id})
        if target_patient and target_patient.get("hospital_id") != current_user.hospital_id:
            raise HTTPException(status_code=403, detail="Unauthorized access to patient history")

    return await get_vitals_history(patient_id=patient_id, window=window, device_type=device_type)

