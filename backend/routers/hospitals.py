# ══════════════════════════════════════════════════════════════════════════════
# FILE: backend/routers/hospitals.py
# PURPOSE: Hospital CRUD operations and administration.
# ══════════════════════════════════════════════════════════════════════════════

import uuid
from datetime import datetime, timezone
from fastapi import APIRouter, Request, Depends, HTTPException

from backend.models import Hospital, HospitalCreate, User, UserRole
from backend.db.mongo import db
from backend.core.security import RoleChecker, get_current_user, require_same_hospital, log_activity

router = APIRouter(prefix="/hospitals", tags=["hospitals"])


@router.post("", response_model=Hospital)
@router.post("/", response_model=Hospital, include_in_schema=False)
async def create_hospital(
    hospital_data: HospitalCreate,
    current_user: User = Depends(RoleChecker([UserRole.SUPERADMIN]))
):
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    hospital_id = f"hospital_{uuid.uuid4().hex[:12]}"
    now = datetime.now(timezone.utc)
 
    doc = {
        "hospital_id": hospital_id,
        "name": hospital_data.name,
        "address": hospital_data.address,
        "created_by": current_user.user_id,
        "created_at": now.isoformat(),
        "is_active": True
    }
    await db.hospitals.insert_one(doc)
    await log_activity(
        current_user.user_id, current_user.name,
        "created", "hospital", hospital_data.name, f"Created hospital: {hospital_data.name}"
    )
    doc["created_at"] = now
    return Hospital(**doc)


@router.get("")
@router.get("/", include_in_schema=False)
async def list_hospitals(
    current_user: User = Depends(RoleChecker([UserRole.SUPERADMIN]))
):
    if db is None:
        return []

    hospitals = await db.hospitals.find({}, {"_id": 0}).to_list(1000)
    for h in hospitals:
        if isinstance(h.get("created_at"), str):
            h["created_at"] = datetime.fromisoformat(h["created_at"])
    return hospitals


@router.get("/{hospital_id}")
async def get_hospital(hospital_id: str, request: Request):
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    current_user = await get_current_user(request)
    require_same_hospital(current_user, hospital_id)
 
    hospital = await db.hospitals.find_one({"hospital_id": hospital_id}, {"_id": 0})
    if not hospital:
        raise HTTPException(status_code=404, detail="Hospital not found")
    if isinstance(hospital.get("created_at"), str):
        hospital["created_at"] = datetime.fromisoformat(hospital.get("created_at"))
    return hospital


@router.patch("/{hospital_id}")
async def update_hospital(
    hospital_id: str,
    request: Request,
    current_user: User = Depends(RoleChecker([UserRole.SUPERADMIN]))
):
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    body = await request.json()
    allowed_fields = {"is_active", "name", "address"}
    update_data = {k: v for k, v in body.items() if k in allowed_fields}

    if not update_data:
        raise HTTPException(status_code=400, detail="No valid fields to update")

    hospital = await db.hospitals.find_one({"hospital_id": hospital_id}, {"_id": 0})
    if not hospital:
        raise HTTPException(status_code=404, detail="Hospital not found")

    await db.hospitals.update_one(
        {"hospital_id": hospital_id},
        {"$set": update_data}
    )
    await log_activity(
        current_user.user_id, current_user.name,
        "updated", "hospital", hospital["name"],
        f"Updated hospital {hospital_id}: {update_data}"
    )

    updated = await db.hospitals.find_one({"hospital_id": hospital_id}, {"_id": 0})
    if isinstance(updated.get("created_at"), str):
        updated["created_at"] = datetime.fromisoformat(updated["created_at"])
    return updated


@router.delete("/{hospital_id}")
async def delete_hospital(
    hospital_id: str,
    current_user: User = Depends(RoleChecker([UserRole.SUPERADMIN]))
):
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    hospital = await db.hospitals.find_one({"hospital_id": hospital_id}, {"_id": 0})
    if not hospital:
        raise HTTPException(status_code=404, detail="Hospital not found")

    await db.hospitals.delete_one({"hospital_id": hospital_id})
    await log_activity(
        current_user.user_id, current_user.name,
        "deleted", "hospital", hospital["name"],
        f"Deleted hospital: {hospital['name']} ({hospital_id})"
    )
    return {"message": f"Hospital '{hospital['name']}' deleted successfully"}
