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
from backend.services.background_tasks import sync_last_seen, valkey_telemetry_subscriber, sleep_telemetry_subscriber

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
    valkey_manager.connect()
    app.state.telemetry_tasks = [
        asyncio.create_task(sync_last_seen()),
        asyncio.create_task(valkey_telemetry_subscriber()),
        asyncio.create_task(sleep_telemetry_subscriber()),
    ]


# ─── Shutdown Lifecycle Handlers ──────────────────────────────────────────────

@app.on_event("shutdown")
async def shutdown_db_client():
    """Close MongoDB client connection pool and Valkey pool on application shutdown."""
    for task in getattr(app.state, "telemetry_tasks", []):
        task.cancel()
    await asyncio.gather(*getattr(app.state, "telemetry_tasks", []), return_exceptions=True)
    from backend.core.connection_manager import manager
    await manager.close()
    if client:
        client.close()
        logger.info("MongoDB client pool closed.")
    from backend.db import mongo
    if mongo.berry_client is not None:
        mongo.berry_client.close()
    if mongo.sleep_client is not None:
        mongo.sleep_client.close()
    if valkey_manager:
        await valkey_manager.close()

@app.get("/health/telemetry")
async def telemetry_health():
    import time
    from fastapi.responses import JSONResponse
    from backend.db import mongo
    from backend.services.background_tasks import metrics
    checks = {}
    for domain in ("berry", "sleep"):
        client = valkey_manager.for_domain(domain)
        try:
            checks[domain] = bool(client and await asyncio.wait_for(client.ping(), 2))
        except Exception:
            checks[domain] = False
    databases = {}
    for name, database in (("assignment", mongo.db), ("berry", mongo.berry_db), ("sleep", mongo.telemetry_db)):
        try:
            databases[name] = bool(database is not None and await asyncio.wait_for(database.command("ping"), 2))
        except Exception:
            databases[name] = False
    ready = all(checks.values()) and all(databases.values()) and mongo.indexes_ready
    domains = {}
    for domain, values in metrics.items():
        domains[domain] = {**values, "last_received_age_s":
            time.time() - values["last_received_at"] if values["last_received_at"] else None}
    return JSONResponse({"ready": ready, "valkey": checks, "mongo": databases, "indexes_ready": mongo.indexes_ready,
                         "domains": domains}, status_code=200 if ready else 503)
