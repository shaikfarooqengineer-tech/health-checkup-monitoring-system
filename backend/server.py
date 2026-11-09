# ══════════════════════════════════════════════════════════════════════════════
# FILE: backend/server.py
# PURPOSE: Main FastAPI app entry point, gateway router assembly, CORS configuration,
#          and startup/shutdown lifecycle task registration.
# ══════════════════════════════════════════════════════════════════════════════

import os
import asyncio
import logging
import valkey.asyncio as valkey
from fastapi import FastAPI, APIRouter
from starlette.middleware.cors import CORSMiddleware

from backend.config import _allowed_origins, logger
from backend.db.mongo import client, db, create_indexes
from backend.db.valkey_client import valkey_manager
from backend.services.background_tasks import sync_last_seen, valkey_telemetry_subscriber

# Import feature routers
from backend.routers import auth, hospitals, users, devices, telemetry

# Create the main FastAPI application instance
app = FastAPI(title="VitalSync Health Monitoring System API")

# Create the master API gateway router with the /api prefix
api_router = APIRouter(prefix="/api")


# ─── Root Route ───────────────────────────────────────────────────────────────
@api_router.get("/")
async def root():
    return {"message": "VitalSync Health Monitoring API"}


# ─── Attach CORS Middleware ───────────────────────────────────────────────────
logger.info(f"CORS allowed_origins={_allowed_origins}")

app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"https://.*\.vercel\.app",
    allow_credentials=True,
    allow_origins=_allowed_origins,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
)


# ─── Include Feature Routers ──────────────────────────────────────────────────
api_router.include_router(auth.router)
api_router.include_router(hospitals.router)
api_router.include_router(users.router)
api_router.include_router(devices.router)
api_router.include_router(telemetry.router)

# Mount master gateway router onto main application
app.include_router(api_router)


# ─── Startup Lifecycle Handlers ───────────────────────────────────────────────

@app.on_event("startup")
async def startup_create_indexes():
    """Create MongoDB indexes on application startup."""
    await create_indexes()


@app.on_event("startup")
async def start_background_tasks():
    """Initialize Valkey client pool and spawn async background subscriber and sync workers."""
    if db is None:
        logger.warning("start_background_tasks: db not ready, skipping background workers")
        return

    try:
        if not valkey_manager.client:
            valkey_kwargs = {
                "host": os.environ.get("VALKEY_HOST", "localhost"),
                "port": int(os.environ.get("VALKEY_PORT", 6379)),
                "decode_responses": True,
                "health_check_interval": 30,
                "retry_on_timeout": True
            }
            raw_pwd = os.environ.get("VALKEY_PASSWORD")
            if raw_pwd and isinstance(raw_pwd, str):
                clean_pwd = raw_pwd.strip()
                if clean_pwd and clean_pwd.lower() not in ["none", "null"]:
                    valkey_kwargs["password"] = clean_pwd
                    
            valkey_manager.client = valkey.Valkey(**valkey_kwargs)
        
        asyncio.create_task(sync_last_seen())
        logger.info("sync_last_seen background task started")

        asyncio.create_task(valkey_telemetry_subscriber())
        logger.info("Valkey Telemetry Subscriber background task started successfully.")

    except Exception as e:
        logger.error(f"Error starting background tasks: {e}")


# ─── Shutdown Lifecycle Handlers ──────────────────────────────────────────────

@app.on_event("shutdown")
async def shutdown_db_client():
    """Close MongoDB client connection pool and Valkey pool on application shutdown."""
    if client:
        client.close()
        logger.info("MongoDB client pool closed.")
    if valkey_manager:
        await valkey_manager.close()