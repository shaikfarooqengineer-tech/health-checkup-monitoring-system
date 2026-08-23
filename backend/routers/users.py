# ══════════════════════════════════════════════════════════════════════════════
# FILE: backend/routers/users.py
# PURPOSE: User management, permission updates, and device assignment permission guards.
# ══════════════════════════════════════════════════════════════════════════════

from typing import List, Optional
from datetime import datetime
from fastapi import APIRouter, Request, HTTPException

from backend.models import User, UserRole, StaffPermissionUpdate, DevicePermissionUpdate
from backend.db.mongo import db
from backend.core.security import get_current_user, log_activity

router = APIRouter(prefix="/users", tags=["users"])


@router.get("", response_model=List[User])
@router.get("/", response_model=List[User], include_in_schema=False)
async def get_users(
    request: Request,
    hospital_id: Optional[str] = None
):
    if db is None:
        return []

    current_user = await get_current_user(request)
    
    if current_user.role == UserRole.SUPERADMIN:
        query = {"hospital_id": hospital_id} if hospital_id else {}
    elif current_user.role == UserRole.HOSPITAL_ADMIN or current_user.role == UserRole.STAFF:
        query = {"hospital_id": current_user.hospital_id}
    else:
        raise HTTPException(status_code=403, detail="Only admins can view all users")
        
    users = await db.users.find(query, {"_id": 0, "password": 0}).to_list(1000)
    
    for u in users:
        if isinstance(u.get('created_at'), str):
            u['created_at'] = datetime.fromisoformat(u['created_at'])
    
    return users


@router.get("/{user_id}", response_model=User)
async def get_user(user_id: str, request: Request):
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    current_user = await get_current_user(request)
 
    if current_user.role == UserRole.PATIENT and current_user.user_id != user_id:
        raise HTTPException(status_code=403, detail="Access denied")
 
    user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0, "password": 0})
    if not user_doc:
        raise HTTPException(status_code=404, detail="User not found")
 
    if current_user.role in [UserRole.HOSPITAL_ADMIN, UserRole.STAFF]:
        if user_doc.get("hospital_id") != current_user.hospital_id:
            raise HTTPException(status_code=403, detail="Access denied: different hospital")
 
    if isinstance(user_doc.get('created_at'), str):
        user_doc['created_at'] = datetime.fromisoformat(user_doc['created_at'])
    return User(**user_doc)


@router.delete("/{user_id}")
async def delete_user(user_id: str, request: Request):
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    current_user = await get_current_user(request)

    if current_user.role not in [UserRole.SUPERADMIN, UserRole.HOSPITAL_ADMIN]:
        raise HTTPException(status_code=403, detail="Not authorized")

    user = await db.users.find_one({"user_id": user_id})
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    if user.get("is_default"):
        raise HTTPException(
            status_code=403,
            detail="Default Super Admin cannot be deleted"
        )

    if current_user.role == UserRole.HOSPITAL_ADMIN:
        if user.get("hospital_id") != current_user.hospital_id:
            raise HTTPException(status_code=403, detail="Different hospital")

    await db.users.delete_one({"user_id": user_id})

    return {"message": "User deleted successfully"}


@router.patch("/{user_id}/permissions")
async def update_permissions(user_id: str, data: StaffPermissionUpdate, request: Request):
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    current_user = await get_current_user(request)

    if current_user.role not in [UserRole.SUPERADMIN, UserRole.HOSPITAL_ADMIN]:
        raise HTTPException(status_code=403, detail="Not authorized")

    user = await db.users.find_one({"user_id": user_id})
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    if current_user.role == UserRole.HOSPITAL_ADMIN:
        if user.get("hospital_id") != current_user.hospital_id:
            raise HTTPException(status_code=403, detail="Different hospital")

    await db.users.update_one(
        {"user_id": user_id},
        {"$set": {"can_create_patients": data.can_create_patients}}
    )

    return {"message": "Permissions updated"}


@router.patch("/{user_id}/device-permissions")
async def update_device_permissions(
    user_id: str,
    data: DevicePermissionUpdate,
    request: Request
):
    """Update can_assign_devices for a user. SuperAdmin + HospitalAdmin (hospital-scoped)."""
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    current_user = await get_current_user(request)

    if current_user.role not in [UserRole.SUPERADMIN, UserRole.HOSPITAL_ADMIN]:
        raise HTTPException(status_code=403, detail="Not authorized")

    target_user = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not target_user:
        raise HTTPException(status_code=404, detail="User not found")

    if current_user.role == UserRole.HOSPITAL_ADMIN:
        if target_user.get("hospital_id") != current_user.hospital_id:
            raise HTTPException(status_code=403, detail="User is in a different hospital")

    await db.users.update_one(
        {"user_id": user_id},
        {"$set": {"can_assign_devices": data.can_assign_devices}}
    )

    await log_activity(
        current_user.user_id, current_user.name,
        "updated", "user_permissions", target_user.get("name", user_id),
        f"Set can_assign_devices={data.can_assign_devices} for user {user_id}"
    )

    return {"message": "Device permissions updated"}
