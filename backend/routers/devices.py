# ══════════════════════════════════════════════════════════════════════════════
# FILE: backend/routers/devices.py
# PURPOSE: Device registration, hospital & patient assignment lifecycle, and querying.
# ══════════════════════════════════════════════════════════════════════════════

import uuid
from datetime import datetime, timezone
from typing import Optional
from fastapi import APIRouter, Request, Depends, HTTPException
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError as MongoDuplicateKeyError

from backend.models import (
    Device, DeviceCreate, DeviceAssign, DeviceAssignToPatient,
    User, UserRole
)
from backend.db.mongo import db
from backend.core.security import RoleChecker, get_current_user, log_activity
from backend.services.telemetry_service import (
    invalidate_device_cache, validate_device_available,
    validate_hospital_match, can_assign_devices_check,
    validate_patient_has_no_device,
)

router = APIRouter(tags=["devices"])


@router.post("/devices", status_code=201)
async def register_device(
    device_data: DeviceCreate,
    current_user: User = Depends(RoleChecker([UserRole.SUPERADMIN]))
):
    """Register a new device into the unassigned pool. SuperAdmin only."""
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    from backend.services.stream_contract import serial
    device_data.device_serial = serial(device_data.device_serial)
    if device_data.monitor_id:
        device_data.monitor_id = serial(device_data.monitor_id)
    device_id = f"device_{uuid.uuid4().hex[:16]}"
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()

    doc = {
        "device_id": device_id,
        "device_serial": device_data.device_serial,
        "monitor_id": device_data.monitor_id,
        "gateway_id": device_data.gateway_id,
        "device_type": device_data.device_type,
        "firmware_version": device_data.firmware_version,
        "hospital_id": None,
        "assigned_patient_id": None,
        "status": "available",
        "last_seen": None,
        "created_at": now_iso,
        "updated_at": now_iso,
    }

    try:
        await db.devices.insert_one(doc)
    except MongoDuplicateKeyError:
        raise HTTPException(
            status_code=409,
            detail=f"A device with serial '{device_data.device_serial}' already exists"
        )

    await log_activity(
        current_user.user_id, current_user.name,
        "created", "device", device_data.device_serial,
        f"Registered device: {device_data.device_serial} (type={device_data.device_type})"
    )

    doc["created_at"] = now
    doc["updated_at"] = now
    doc.pop("_id", None)
    return Device(**doc)


@router.get("/devices")
async def list_devices(
    request: Request,
    hospital_id: Optional[str] = None
):
    """List devices. SuperAdmin=all; HospitalAdmin+Staff=hospital-scoped; Patient=403."""
    if db is None:
        return []

    current_user = await get_current_user(request)

    if current_user.role == UserRole.PATIENT:
        raise HTTPException(status_code=403, detail="Patients cannot access device management")

    if current_user.role == UserRole.SUPERADMIN:
        query = {"hospital_id": hospital_id} if hospital_id else {}
    else:
        query = {"hospital_id": current_user.hospital_id}

    devices = await db.devices.find(query, {"_id": 0}).to_list(1000)

    result = []
    for d in devices:
        if isinstance(d.get("created_at"), str):
            d["created_at"] = datetime.fromisoformat(d["created_at"])
        if isinstance(d.get("updated_at"), str):
            d["updated_at"] = datetime.fromisoformat(d["updated_at"])
        result.append(Device(**d).model_dump())
    return result


@router.get("/devices/{device_id}")
async def get_device(device_id: str, request: Request):
    """Get a single device. SuperAdmin=any; HospitalAdmin+Staff=hospital-scoped."""
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    current_user = await get_current_user(request)

    if current_user.role == UserRole.PATIENT:
        raise HTTPException(status_code=403, detail="Access denied")

    device = await db.devices.find_one({"device_id": device_id}, {"_id": 0})
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")

    if current_user.role != UserRole.SUPERADMIN:
        if device.get("hospital_id") != current_user.hospital_id:
            raise HTTPException(status_code=403, detail="Device does not belong to your hospital")

    if isinstance(device.get("created_at"), str):
        device["created_at"] = datetime.fromisoformat(device["created_at"])
    if isinstance(device.get("updated_at"), str):
        device["updated_at"] = datetime.fromisoformat(device["updated_at"])
    return Device(**device)


@router.patch("/devices/{device_id}/assign-hospital")
async def assign_hospital(
    device_id: str,
    body: DeviceAssign,
    current_user: User = Depends(RoleChecker([UserRole.SUPERADMIN]))
):
    """Assign a device to a hospital. SuperAdmin only."""
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    device = await db.devices.find_one({"device_id": device_id}, {"_id": 0})
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")

    hospital = await db.hospitals.find_one({"hospital_id": body.hospital_id}, {"_id": 0})
    if not hospital:
        raise HTTPException(status_code=404, detail="Hospital not found")

    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()
    updated = await db.devices.find_one_and_update(
        {"device_id": device_id},
        {"$set": {
            "hospital_id": body.hospital_id,
            "status": "assigned_to_hospital",
            "updated_at": now_iso
        }},
        return_document=True,
        projection={"_id": 0}
    )

    await log_activity(
        current_user.user_id, current_user.name,
        "assigned", "device", device["device_serial"],
        f"Assigned device {device['device_serial']} to hospital {body.hospital_id}"
    )

    if isinstance(updated.get("created_at"), str):
        updated["created_at"] = datetime.fromisoformat(updated["created_at"])
    updated["updated_at"] = now
    return Device(**updated)


@router.patch("/devices/{device_id}/assign-patient")
async def assign_patient(device_id: str, body: DeviceAssignToPatient, request: Request):
    """Assign a device to a patient."""
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    current_user = await get_current_user(request)
    can_assign_devices_check(current_user)

    device = await db.devices.find_one({"device_id": device_id}, {"_id": 0})
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")

    validate_hospital_match(current_user, device)
    validate_device_available(device)

    patient = await db.users.find_one(
        {"user_id": body.patient_id, "role": UserRole.PATIENT.value},
        {"_id": 0, "name": 1, "hospital_id": 1}
    )
    if not patient:
        raise HTTPException(status_code=404, detail="Patient not found")

    if current_user.role != UserRole.SUPERADMIN:
        if patient.get("hospital_id") != current_user.hospital_id:
            raise HTTPException(status_code=403, detail="Patient is in a different hospital")

    device_type = device.get("device_type", "sleep_monitor")
    await validate_patient_has_no_device(body.patient_id, device_type)

    now_iso = datetime.now(timezone.utc).isoformat()

    try:
        updated = await db.devices.find_one_and_update(
            {"device_id": device_id, "assigned_patient_id": None},
            {"$set": {
                "assigned_patient_id": body.patient_id,
                "assigned_at": now_iso,
                "telemetry_session_id": body.telemetry_session_id,
                "status": "assigned_to_patient",
                "updated_at": now_iso
            }},
            return_document=ReturnDocument.AFTER,
            projection={"_id": 0}
        )
    except MongoDuplicateKeyError:
        # Race-condition backstop if two requests pass validation simultaneously
        raise HTTPException(
            status_code=409,
            detail=f"Patient already has an active device of type '{device_type}' assigned"
        )

    if updated is None:
        raise HTTPException(status_code=409, detail="Device was just assigned by another request")

    await invalidate_device_cache(device)
    await log_activity(
        current_user.user_id, current_user.name,
        "assigned", "device", device["device_serial"],
        f"Assigned {device_type} device {device['device_serial']} to patient {body.patient_id}"
    )

    return {"message": "Device assigned to patient successfully", "device": updated}


@router.patch("/devices/{device_id}/unassign")
async def unassign_device(device_id: str, request: Request):
    """Unassign device from its patient."""
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    current_user = await get_current_user(request)

    if current_user.role not in [UserRole.SUPERADMIN, UserRole.HOSPITAL_ADMIN]:
        raise HTTPException(
            status_code=403,
            detail="Only superadmins and hospital admins can unassign devices"
        )

    device = await db.devices.find_one({"device_id": device_id}, {"_id": 0})
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")

    validate_hospital_match(current_user, device)

    new_status = "assigned_to_hospital" if device.get("hospital_id") else "available"
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()

    updated = await db.devices.find_one_and_update(
        {"device_id": device_id, "assigned_patient_id": {"$ne": None}},
        {"$set": {
            "assigned_patient_id": None,
            "assigned_at": None,
            "telemetry_session_id": None,
            "status": new_status,
            "updated_at": now_iso
        }},
        return_document=True,
        projection={"_id": 0}
    )

    if updated is None:
        raise HTTPException(status_code=409, detail="Device is not currently assigned to any patient")

    await log_activity(
        current_user.user_id, current_user.name,
        "unassigned", "device", device["device_serial"],
        f"Unassigned device {device['device_serial']} from patient"
    )

    await invalidate_device_cache(device)

    if isinstance(updated.get("created_at"), str):
        updated["created_at"] = datetime.fromisoformat(updated["created_at"])
    updated["updated_at"] = now
    return Device(**updated)


@router.delete("/devices/{device_id}")
async def delete_device(
    device_id: str,
    current_user: User = Depends(RoleChecker([UserRole.SUPERADMIN]))
):
    """Delete a registered device. SuperAdmin only. Relational sanity check enforced."""
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    device = await db.devices.find_one({"device_id": device_id}, {"_id": 0})
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")

    if device.get("assigned_patient_id") is not None:
        raise HTTPException(
            status_code=400,
            detail="Cannot delete device while assigned to a patient. Please unassign it first."
        )

    await db.devices.delete_one({"device_id": device_id})
    await log_activity(
        current_user.user_id, current_user.name,
        "deleted", "device", device["device_serial"],
        f"Deleted registered device serial: {device['device_serial']}"
    )
    return {"message": f"Device '{device['device_serial']}' deleted successfully"}


@router.get("/patient/device")
async def get_patient_device(
    request: Request,
    patient_id: Optional[str] = None
):
    """
    Get device(s) assigned to a patient. Any authenticated user.
    Returns 'devices' (all assigned) and 'device' (backward-compatible
    primary — prefers sleep_monitor for existing single-device callers).
    """
    if db is None:
        return {"device": None, "devices": []}

    current_user = await get_current_user(request)
    target_patient_id = (
        current_user.user_id if current_user.role == UserRole.PATIENT
        else (patient_id or current_user.user_id)
    )

    cursor = db.devices.find({"assigned_patient_id": target_patient_id}, {"_id": 0})
    assigned_devices = await cursor.to_list(length=10)

    for d in assigned_devices:
        if not d.get("device_type"):
            d["device_type"] = "sleep_monitor"
        if isinstance(d.get("created_at"), str):
            d["created_at"] = datetime.fromisoformat(d["created_at"])
        if isinstance(d.get("updated_at"), str):
            d["updated_at"] = datetime.fromisoformat(d["updated_at"])

    devices_out = [Device(**d).model_dump(mode="json") for d in assigned_devices]

    primary = next((d for d in devices_out if d["device_type"] == "sleep_monitor"), None)
    if primary is None and devices_out:
        primary = devices_out[0]

    return {"device": primary, "devices": devices_out}
