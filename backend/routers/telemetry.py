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
    """202 means idempotent Mongo persistence AND durable stream acceptance."""
    from backend.services.stream_contract import normalize, identity, aliases, assigned, serial, event_id
    from backend.services.persistence import bifurcate_berry_payload
    from backend.db.valkey_client import channel_for
    if db is None:
        raise HTTPException(503, "Assignment database unavailable")
    raw, topic = data.payload, ""
    if "payload" in raw:
        topic = raw.get("topic", "")
        raw = raw["payload"]
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except ValueError:
                raise HTTPException(400, "Invalid telemetry JSON")
    try:
        payload = normalize(raw, topic)
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, str(exc))
    monitor, _, _, _ = identity(payload)
    if data.device_serial and serial(data.device_serial) != monitor:
        raise HTTPException(409, "Payload monitor differs from ingestion device")
    device = await db.devices.find_one(
        {"$or": [{"device_serial": {"$in": aliases(monitor)}}, {"monitor_id": monitor}]}, {"_id": 0})
    if not device or not assigned(payload, device):
        raise HTTPException(409, "Telemetry does not match an active assignment")
    domain = "berry" if device.get("device_type") == "BM" else "sleep"
    if domain == "sleep" and not payload.get("patient_id"):
        payload["patient_id"] = device["assigned_patient_id"]
    kind = payload["event_type"]
    allowed = ("berry-vitals", "analytics") if domain == "berry" else ("vitals", "sleep", "alerts")
    if kind not in allowed:
        raise HTTPException(400, "Unsupported telemetry topic")
    target = berry_db if domain == "berry" else telemetry_db
    if target is None:
        raise HTTPException(503, "Telemetry database unavailable")
    now = datetime.now(timezone.utc)
    try:
        if kind == "berry-vitals":
            vitals, waveforms = bifurcate_berry_payload(payload, received_at=now)
            await target["berry-vitals"].replace_one({"_id": vitals["_id"]}, {**vitals, "_pair_complete": False}, upsert=True)
            await target["berry-waveforms"].replace_one({"_id": waveforms["_id"]}, waveforms, upsert=True)
            await target["berry-vitals"].update_one({"_id": vitals["_id"]}, {"$set": {"_pair_complete": True}})
        else:
            collection = "berry-analytics" if kind == "analytics" else kind
            document = {**payload, "_id": event_id(payload), "received_at": now}
            await target[collection].replace_one({"_id": document["_id"]}, document, upsert=True)
        if not await valkey_manager.publish_event(channel_for(domain), payload, domain):
            raise HTTPException(503, "Persisted; stream unavailable. Retry with the same event_id")
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Telemetry persistence pending: %s", type(exc).__name__)
        raise HTTPException(503, "Telemetry persistence unavailable; retry the same event")
    return {"status": "persisted", "event_id": payload["event_id"]}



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
    replay_after = {}

    if not auth_token:
        try:
            raw_msg = await asyncio.wait_for(websocket.receive_text(), timeout=5.0)
            msg = json.loads(raw_msg)
            if msg.get("type") == "auth":
                auth_token = msg.get("token")
                replay_after = msg.get("after") if isinstance(msg.get("after"), dict) else {}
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
        from backend.services.telemetry_service import replay_telemetry
        frames, replay_truncated = await replay_telemetry(target_patient_id, replay_after)
        for frame in frames:
            await manager.send_to(websocket, frame)
        initial_snapshot = await resolve_telemetry(target_patient_id)
        if initial_snapshot:
            initial_snapshot["replay_truncated"] = replay_truncated
            await manager.send_to(websocket, wrap_telemetry_frame(target_patient_id, initial_snapshot))
    except Exception as snap_err:
        logger.warning(f"Non-fatal initial snapshot failure for {target_patient_id}: {snap_err}")

    manager.activate(websocket)
    try:
        while True:
            raw = await websocket.receive_text()
            try:
                msg = json.loads(raw)
                if msg.get("type") == "ping":
                    await manager.send_to(websocket, {"type": "pong"})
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
    patient_id: Optional[str] = Query(default=None),
    after: Optional[str] = Query(default=None, max_length=8192)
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
    snapshot = await resolve_telemetry(target_patient_id)
    if after:
        try:
            cursors = json.loads(after)
            if not isinstance(cursors, dict):
                raise ValueError()
        except ValueError:
            raise HTTPException(400, "Invalid telemetry cursor")
        from backend.services.telemetry_service import replay_telemetry
        frames, truncated = await replay_telemetry(target_patient_id, cursors)
        return {"snapshot": snapshot, "frames": frames, "replay_truncated": truncated,
                "mode": "range_recovery_with_latest_snapshot"}
    return snapshot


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
