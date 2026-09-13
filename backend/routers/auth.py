# ══════════════════════════════════════════════════════════════════════════════
# FILE: backend/routers/auth.py
# PURPOSE: Authentication, registration, password resets, and session management.
# ══════════════════════════════════════════════════════════════════════════════

import uuid
import httpx
from datetime import datetime, timezone, timedelta
from fastapi import APIRouter, Request, Response, HTTPException, status
from starlette.concurrency import run_in_threadpool
from pymongo.errors import DuplicateKeyError

from backend.config import _SECURE_COOKIES
from backend.models import (
    User, UserRole, UserCreate, AdminRegister, LoginRequest,
    PasswordResetRequest, PasswordResetConfirm, ROLE_CREATE_PERMISSIONS
)
from backend.db.mongo import db
from backend.core.security import (
    hash_password, verify_password, get_current_user,
    log_activity, send_email, get_password_reset_email
)

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register-admin")
async def register_admin(admin_data: AdminRegister, response: Response):
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    existing_check = await db.users.find_one({
        "$or": [
            {"role": UserRole.SUPERADMIN.value},
            {"username": admin_data.username}
        ]
    })   
    
    if existing_check:
        if existing_check.get("role") == UserRole.SUPERADMIN.value:
            raise HTTPException(status_code=400, detail="Admin already exists")
        raise HTTPException(status_code=400, detail="Username already taken")
    
    admin_id = f"olt_{uuid.uuid4().hex[:12]}"
    session_token = f"session_{uuid.uuid4().hex}"
    now = datetime.now(timezone.utc)
    
    user_doc = {
        "user_id": admin_id,
        "username": admin_data.username,
        "password": hash_password(admin_data.password),
        "email": admin_data.email,
        "name": admin_data.name,
        "picture": None,
        "role": UserRole.SUPERADMIN.value,
        "created_at": now.isoformat(),
        "is_default": True if not existing_check else False
    }
    
    session_doc = {
        "user_id": admin_id,
        "session_token": session_token,
        "expires_at": now + timedelta(days=7),
        "created_at": now
    }

    try:
        await db.users.insert_one(user_doc)
        await db.user_sessions.insert_one(session_doc)
        await db.company_settings.insert_one({
            "company_name": admin_data.company_name,
            "created_at": now
        })
    except DuplicateKeyError:
        await db.users.delete_one({"user_id": admin_id})
        await db.user_sessions.delete_one({"session_token": session_token})
        raise HTTPException(status_code=400, detail="User or Admin already exists")
    except Exception as e:
        await db.users.delete_one({"user_id": admin_id})
        await db.user_sessions.delete_one({"session_token": session_token})
        raise HTTPException(status_code=500, detail=f"Registration failed: {str(e)}")
    
    response.set_cookie(
        key="session_token",
        value=session_token,
        httponly=True,
        secure=_SECURE_COOKIES,
        samesite="none" if _SECURE_COOKIES else "lax",
        path="/",
        max_age=7 * 24 * 60 * 60
    )
    
    user_doc.pop("password", None)
    user_doc.pop("_id", None)
    return {**user_doc, "session_token": session_token}


@router.post("/login")
async def login(login_data: LoginRequest, response: Response):
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    user_doc = await db.users.find_one({
        "$or": [
            {"username": login_data.username},
            {"email": login_data.username}
        ]
    }, {"_id": 0})
    
    dummy_hash = "$2b$12$EixZaYVK1fsbw1ZfbX3OXePaWxn96p36Xvyw162v.zfeC3N9EaC.i"
    db_hash = user_doc["password"] if user_doc else dummy_hash
    
    is_password_correct = await run_in_threadpool(verify_password, login_data.password, db_hash)
    
    if not user_doc or not is_password_correct:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, 
            detail="Invalid email/username or password"
        )

    session_token = f"session_{uuid.uuid4().hex}"
    now = datetime.now(timezone.utc)
    
    await db.user_sessions.insert_one({
        "user_id": user_doc["user_id"],
        "session_token": session_token,
        "expires_at": now + timedelta(days=7),
        "created_at": now
    })
    
    response.set_cookie(
        key="session_token",
        value=session_token,
        httponly=True,
        secure=_SECURE_COOKIES,
        samesite="none" if _SECURE_COOKIES else "lax",
        path="/",
        max_age=7 * 24 * 60 * 60
    )
    
    if isinstance(user_doc['created_at'], str):
        user_doc['created_at'] = datetime.fromisoformat(user_doc['created_at'])
    
    user_doc.pop("password", None)
    user_response = User(**user_doc).model_dump()
    user_response['session_token'] = session_token
    return user_response


@router.post("/create-user")
async def create_team_member(user_data: UserCreate, request: Request):
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    current_user = await get_current_user(request)

    allowed_to_create = ROLE_CREATE_PERMISSIONS.get(current_user.role, [])
    if user_data.role not in allowed_to_create:
        raise HTTPException(status_code=403, detail=f"Role '{current_user.role}' cannot create users with role '{user_data.role}'")

    if current_user.role == UserRole.STAFF and user_data.role == UserRole.PATIENT:
        staff_doc = await db.users.find_one(
            {"user_id": current_user.user_id}, {"_id": 0, "can_create_patients": 1}
        )
        if staff_doc and staff_doc.get("can_create_patients") is False:
            raise HTTPException(
                status_code=403,
                detail="You have not been granted permission to create patient accounts. Contact your hospital admin."
            )
    
    if current_user.role == UserRole.SUPERADMIN:
        if user_data.role == UserRole.HOSPITAL_ADMIN:
            if not user_data.hospital_id:
                raise HTTPException(status_code=400, detail="hospital_id is required when creating a hospital_admin")
            hospital = await db.hospitals.find_one({"hospital_id": user_data.hospital_id}, {"_id": 0})
            if not hospital:
                raise HTTPException(status_code=404, detail="Hospital not found")
            target_hospital_id = user_data.hospital_id
        else:
            target_hospital_id = None
    else:
        target_hospital_id = current_user.hospital_id
        if not target_hospital_id:
            raise HTTPException(status_code=400, detail="Your account has no hospital_id assigned")

    if await db.users.find_one({"username": user_data.username}, {"_id": 0}):
        raise HTTPException(status_code=400, detail="Username already taken")
    
    if await db.users.find_one({"email": user_data.email}, {"_id": 0}):
        raise HTTPException(status_code=400, detail="Email already taken")
    
    user_id = f"user_{uuid.uuid4().hex[:12]}"
    now = datetime.now(timezone.utc)
    
    user_doc = {
        "user_id": user_id,
        "username": user_data.username,
        "password": hash_password(user_data.password),
        "email": user_data.email,
        "name": user_data.name,
        "picture": None,
        "role": user_data.role.value,
        "hospital_id": target_hospital_id,
        "created_at": now.isoformat()
    }
    
    await db.users.insert_one(user_doc)
    await log_activity(current_user.user_id, current_user.name, "created", "user", user_data.name, f"Created user account: {user_data.username}")
    
    user_doc['created_at'] = now
    del user_doc['password']
    return User(**user_doc)


@router.get("/check-admin")
async def check_admin_exists():
    if db is None:
        return {"admin_exists": False}
    admin = await db.users.find_one({"role": UserRole.SUPERADMIN.value}, {"_id": 0})
    return {"admin_exists": admin is not None}


@router.post("/change-password")
async def change_password(request: Request):
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    user = await get_current_user(request)
    
    body = await request.json()
    current_password = body.get("current_password")
    new_password = body.get("new_password")
    
    if not current_password or not new_password:
        raise HTTPException(status_code=400, detail="Current and new password required")
    
    if len(new_password) < 6:
        raise HTTPException(status_code=400, detail="New password must be at least 6 characters")
    
    user_doc = await db.users.find_one({"user_id": user.user_id}, {"_id": 0})
    
    if not verify_password(current_password, user_doc["password"]):
        raise HTTPException(status_code=401, detail="Current password is incorrect")
    
    new_hashed = hash_password(new_password)
    await db.users.update_one(
        {"user_id": user.user_id},
        {"$set": {"password": new_hashed}}
    )
    
    await log_activity(user.user_id, user.name, "updated", "password", "Password", "Changed password")
    
    return {"message": "Password changed successfully"}


@router.post("/admin-reset-password")
async def admin_reset_password(request: Request):
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    current_user = await get_current_user(request)
    
    if current_user.role not in [UserRole.SUPERADMIN, UserRole.HOSPITAL_ADMIN]:
        raise HTTPException(status_code=403, detail="Only hospital admins and superadmins can reset passwords")
    
    body = await request.json()
    target_user_id = body.get("user_id")
    new_password = body.get("new_password")
    
    if not target_user_id or not new_password:
        raise HTTPException(status_code=400, detail="User ID and new password required")
    
    if len(new_password) < 6:
        raise HTTPException(status_code=400, detail="New password must be at least 6 characters")
    
    target_user = await db.users.find_one({"user_id": target_user_id}, {"_id": 0})
    if not target_user:
        raise HTTPException(status_code=404, detail="User not found")
    
    if current_user.role == UserRole.HOSPITAL_ADMIN:
        if target_user.get("hospital_id") != current_user.hospital_id:
            raise HTTPException(status_code=403, detail="Cannot reset password for a user in a different hospital")

    await db.users.update_one(
        {"user_id": target_user_id},
        {"$set": {"password": hash_password(new_password)}}
    )
    
    await log_activity(
        current_user.user_id, 
        current_user.name, 
        "reset", 
        "password", 
        target_user["name"], 
        f"Admin reset password for {target_user['name']}"
    )
    
    return {"message": f"Password reset successfully for {target_user['name']}"}


@router.post("/request-password-reset")
async def request_password_reset(reset_request: PasswordResetRequest):
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    user = await db.users.find_one({"username": reset_request.username}, {"_id": 0})
    
    if not user:
        user = await db.users.find_one({"email": reset_request.username}, {"_id": 0})
    
    if not user:
        return {"message": "If this email/username exists, a reset token has been generated. Please contact your administrator for the token."}
    
    reset_token = f"reset_{uuid.uuid4().hex}"
    expires_at = datetime.now(timezone.utc) + timedelta(hours=1)
    
    await db.password_resets.delete_many({"user_id": user["user_id"]})
    await db.password_resets.insert_one({
        "user_id": user["user_id"],
        "username": user["username"],
        "token": reset_token,
        "expires_at": expires_at,
        "created_at": datetime.now(timezone.utc)
    })
    
    await log_activity(user["user_id"], user["name"], "requested", "password_reset", "Password Reset", f"Password reset requested for {user['username']}")
    
    email_html = get_password_reset_email(user["name"], reset_token)
    await send_email(user["email"], "Password Reset - OLT Innovations", email_html)
    
    return {
        "message": "Password reset token generated and sent to your email.",
        "token": reset_token,
        "expires_in": "1 hour",
        "note": "Check your email for the reset token."
    }


@router.post("/reset-password")
async def reset_password_with_token(reset_data: PasswordResetConfirm):
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    if len(reset_data.new_password) < 6:
        raise HTTPException(status_code=400, detail="Password must be at least 6 characters")
    
    reset_record = await db.password_resets.find_one({"token": reset_data.token}, {"_id": 0})
    
    if not reset_record:
        raise HTTPException(status_code=400, detail="Invalid or expired reset token")
    
    expires_at = reset_record["expires_at"]
    if isinstance(expires_at, str):
        expires_at = datetime.fromisoformat(expires_at)
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    
    if expires_at < datetime.now(timezone.utc):
        await db.password_resets.delete_one({"token": reset_data.token})
        raise HTTPException(status_code=400, detail="Reset token has expired. Please request a new one.")
    
    new_hashed = hash_password(reset_data.new_password)
    await db.users.update_one(
        {"user_id": reset_record["user_id"]},
        {"$set": {"password": new_hashed}}
    )
    
    await db.password_resets.delete_one({"token": reset_data.token})
    
    user = await db.users.find_one({"user_id": reset_record["user_id"]}, {"_id": 0})
    if user:
        await log_activity(user["user_id"], user["name"], "reset", "password", "Password", f"Password reset via token for {user['username']}")
    
    return {"message": "Password reset successfully. You can now login with your new password."}


@router.get("/pending-resets")
async def get_pending_resets(request: Request):
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    current_user = await get_current_user(request)
    
    if current_user.role not in [UserRole.SUPERADMIN, UserRole.SUPERADMIN.value, "admin"]:
        raise HTTPException(status_code=403, detail="Only admins can view pending resets")
    
    resets = await db.password_resets.find({}, {"_id": 0}).to_list(100)
    
    now = datetime.now(timezone.utc)
    result = []
    for reset in resets:
        expires_at = reset["expires_at"]
        if isinstance(expires_at, str):
            expires_at = datetime.fromisoformat(expires_at)
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        
        if expires_at > now:
            result.append({
                "username": reset["username"],
                "token": reset["token"],
                "expires_at": reset["expires_at"],
                "created_at": reset["created_at"]
            })
        else:
            await db.password_resets.delete_one({"token": reset["token"]})
    
    return result


@router.post("/session")
async def create_session(request: Request, response: Response):
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    body = await request.json()
    session_id = body.get("session_id")
    
    if not session_id:
        raise HTTPException(status_code=400, detail="session_id required")
    
    async with httpx.AsyncClient() as client:
        auth_response = await client.get(
            "https://demobackend.emergentagent.com/auth/v1/env/oauth/session-data",
            headers={"X-Session-ID": session_id}
        )
    
    if auth_response.status_code != 200:
        raise HTTPException(status_code=401, detail="Invalid session_id")
    
    user_data = auth_response.json()
    session_token = user_data["session_token"]
    
    existing_user = await db.users.find_one(
        {"email": user_data["email"]},
        {"_id": 0}
    )
    
    if existing_user:
        user_id = existing_user["user_id"]
        await db.users.update_one(
            {"user_id": user_id},
            {"$set": {
                "name": user_data["name"],
                "picture": user_data.get("picture")
            }}
        )
    else:
        user_id = f"user_{uuid.uuid4().hex[:12]}"
        user_count = await db.users.count_documents({})
        default_role = UserRole.SUPERADMIN if user_count == 0 else UserRole.PATIENT
        
        await db.users.insert_one({
            "user_id": user_id,
            "email": user_data["email"],
            "name": user_data["name"],
            "picture": user_data.get("picture"),
            "role": default_role.value,
            "hospital_id": None,
            "created_at": datetime.now(timezone.utc).isoformat()
        })
    
    await db.user_sessions.insert_one({
        "user_id": user_id,
        "session_token": session_token,
        "expires_at": datetime.now(timezone.utc) + timedelta(days=7),
        "created_at": datetime.now(timezone.utc)
    })
    
    response.set_cookie(
        key="session_token",
        value=session_token,
        httponly=True,
        secure=_SECURE_COOKIES,
        samesite="none" if _SECURE_COOKIES else "lax",
        path="/",
        max_age=7 * 24 * 60 * 60
    )
    
    user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0, "password": 0})
    if isinstance(user_doc['created_at'], str):
        user_doc['created_at'] = datetime.fromisoformat(user_doc['created_at'])
    
    user_response = User(**user_doc).model_dump()
    user_response['session_token'] = session_token
    return user_response


@router.get("/me", response_model=User)
async def get_me(request: Request):
    return await get_current_user(request)


@router.post("/logout")
async def logout(request: Request, response: Response):
    session_token = request.cookies.get("session_token")
    if not session_token:
        auth_header = request.headers.get("Authorization")
        if auth_header and auth_header.startswith("Bearer "):
            session_token = auth_header.replace("Bearer ", "")
    if session_token and db is not None:
        await db.user_sessions.delete_one({"session_token": session_token})
    
    response.delete_cookie("session_token", path="/")
    return {"message": "Logged out successfully"}
