# ══════════════════════════════════════════════════════════════════════════════
# FILE: backend/core/security.py
# PURPOSE: Password hashing, authentication dependencies, RBAC enforcement,
#          audit logging, and email utility stubs.
# ══════════════════════════════════════════════════════════════════════════════

import uuid
import logging
import bcrypt
from datetime import datetime, timezone
from fastapi import Request, HTTPException
from backend.models import User, UserRole
from backend.db.mongo import db

logger = logging.getLogger(__name__)


# ─── Password Utilities ──────────────────────────────────────────────────────

def hash_password(password: str) -> str:
    """Hashes a plaintext password using bcrypt."""
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(password.encode('utf-8'), salt).decode('utf-8')


def verify_password(password: str, hashed: str) -> bool:
    """Verifies a plaintext password against a bcrypt hash."""
    return bcrypt.checkpw(password.encode('utf-8'), hashed.encode('utf-8'))


# ─── Authentication Dependency ───────────────────────────────────────────────

async def get_current_user(request: Request) -> User:
    """
    Reads session_token from cookie first, then Authorization header,
    then ?token= query param (for WebSocket upgrade requests).
    """
    session_token = request.cookies.get("session_token")
    if not session_token:
        auth_header = request.headers.get("Authorization")
        if auth_header and auth_header.startswith("Bearer "):
            session_token = auth_header.replace("Bearer ", "")
        
    if not session_token:
        raise HTTPException(status_code=401, detail="Not authenticated")
    
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")
    
    # Find session
    session_doc = await db.user_sessions.find_one(
        {"session_token": session_token},
        {"_id": 0}
    )
    
    if not session_doc:
        raise HTTPException(status_code=401, detail="Invalid session")
    
    # Check expiry
    expires_at = session_doc["expires_at"]
    if isinstance(expires_at, str):
        expires_at = datetime.fromisoformat(expires_at)
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    
    if expires_at < datetime.now(timezone.utc):
        raise HTTPException(status_code=401, detail="Session expired")
    
    # Get user
    user_doc = await db.users.find_one(
        {"user_id": session_doc["user_id"]},
        {"_id": 0, "password": 0}
    )
    
    if not user_doc:
        raise HTTPException(status_code=404, detail="User not found")
    
    # Convert datetime if needed
    if isinstance(user_doc['created_at'], str):
        user_doc['created_at'] = datetime.fromisoformat(user_doc['created_at'])
    
    return User(**user_doc)


# ─── RBAC Helper ──────────────────────────────────────────────────────────────

class RoleChecker:
    """
    Dependency that enforces role access on a route.
    Usage:
        @router.get("/hospitals")
        async def list_hospitals(user = Depends(RoleChecker([UserRole.SUPERADMIN]))):
            ...
    """
    def __init__(self, allowed_roles: list[UserRole]):
        self.allowed_roles = allowed_roles

    async def __call__(self, request: Request) -> User:
        user = await get_current_user(request)
        if user.role not in self.allowed_roles:
            raise HTTPException(
                status_code=403,
                detail=f"Role '{user.role}' is not permitted for this action"
            )
        return user


# ─── Hospital Scoping Guard ───────────────────────────────────────────────────

def require_same_hospital(user: User, hospital_id: str):
    """
    For patients and admins: must belong to the same hospital.
    Superadmins can access any hospital.
    """
    if user.role == UserRole.SUPERADMIN:
        return
    if user.hospital_id != hospital_id:
        raise HTTPException(status_code=403, detail="You do not belong to this hospital")


# ─── Audit Logger ─────────────────────────────────────────────────────────────

async def log_activity(user_id: str, user_name: str, action: str, entity_type: str, entity_name: str, description: str):
    """Logs administrative and security actions into MongoDB activities collection."""
    if db is None:
        return
    activity_id = f"act_{uuid.uuid4().hex[:12]}"
    await db.activities.insert_one({
        "activity_id": activity_id,
        "user_id": user_id,
        "user_name": user_name,
        "action": action,
        "entity_type": entity_type,
        "entity_name": entity_name,
        "description": description,
        "created_at": datetime.now(timezone.utc).isoformat()
    })


# ─── Email Sender Stubs & Email Templates ─────────────────────────────────────

async def send_email(to_email: str, subject: str, html_content: str):
    """Stub function for email dispatching."""
    logger.warning("Email sending not configured")
    return None


def get_password_reset_email(user_name: str, reset_token: str) -> str:
    """Generates password reset HTML template."""
    return f"""
    <html>
    <body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333;">
        <div style="max-width: 600px; margin: 0 auto; padding: 20px;">
            <h2 style="color: #4F46E5;">Password Reset Request</h2>
            <p>Hello {user_name},</p>
            <p>You requested a password reset for your OLT Innovations account.</p>
            <p>Your reset token is:</p>
            <div style="background: #F3F4F6; padding: 15px; border-radius: 8px; margin: 20px 0;">
                <code style="font-size: 14px; word-break: break-all;">{reset_token}</code>
            </div>
            <p>This token expires in <strong>1 hour</strong>.</p>
            <p>To reset your password:</p>
            <ol>
                <li>Go to the login page</li>
                <li>Click "Forgot Password?"</li>
                <li>Click "Already have a token? Enter it here"</li>
                <li>Enter the token above and your new password</li>
            </ol>
            <p>If you didn't request this reset, please ignore this email.</p>
            <hr style="border: none; border-top: 1px solid #E5E7EB; margin: 20px 0;">
            <p style="color: #6B7280; font-size: 12px;">OLT Innovations - Operations Management System</p>
        </div>
    </body>
    </html>
    """
