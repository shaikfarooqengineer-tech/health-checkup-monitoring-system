# ══════════════════════════════════════════════════════════════════════════════
# FILE: backend/services/background_tasks.py
# PURPOSE: Background sync workers (last seen device sync) and Valkey PubSub subscriber loop.
# ══════════════════════════════════════════════════════════════════════════════

import os
import json
import logging
import asyncio
from datetime import datetime, timezone
import valkey.asyncio as valkey
from valkey.exceptions import TimeoutError

from backend.db.mongo import db, telemetry_db
from backend.db.valkey_client import valkey_manager
from backend.core.connection_manager import event_bus
from backend.services.telemetry_service import resolve_telemetry, wrap_telemetry_frame

logger = logging.getLogger(__name__)


# OPTIMIZATION: Processes all device synchronizations concurrently using a Semaphore limits
async def sync_single_device(device: dict, semaphore: asyncio.Semaphore):
    """Syncs a single device's last_seen timestamp concurrently using device-type collection routing."""
    device_serial = device["device_serial"]
    device_type = device.get("device_type", "sleep_monitor")

    async with semaphore:
        try:
            # 1. TARGET CORRECT COLLECTION & PROJECTION
            if device_type == "BM":
                latest_doc = await telemetry_db["berry-vitals"].find_one(
                    {"device_id": device_serial},
                    sort=[("timestamps.epoch", -1)],
                    # Project the nested timestamps object for v2.0.0 schema
                    projection={"_id": 0, "timestamps": 1, "device": 1} 
                )
            else:
                latest_doc = await telemetry_db.vitals.find_one(
                    {"device_id": device_serial},
                    sort=[("ts", -1)],
                    projection={"_id": 0, "iso_timestamp": 1, "epoch": 1, "ts": 1}
                )

            if not latest_doc:
                return

            # 2. PARSE TIMESTAMPS DEFENSIVELY
            iso_val = None
            epoch_val = 0

            if device_type == "BM":
                # v2.0.0 Nested Timestamp Extraction
                timestamps_obj = latest_doc.get("timestamps", {})
                iso_val = timestamps_obj.get("iso_timestamp")
                epoch_val = timestamps_obj.get("epoch") or timestamps_obj.get("ts")
            else:
                # Legacy Flat Timestamp Extraction
                iso_val = latest_doc.get("iso_timestamp")
                epoch_val = latest_doc.get("epoch") or latest_doc.get("ts")

            # 3. NORMALIZE EPOCH (Handle $numberLong and ms-to-s conversion)
            if not iso_val and epoch_val:
                if isinstance(epoch_val, dict) and "$numberLong" in epoch_val:
                    epoch_val = int(epoch_val["$numberLong"])
                elif isinstance(epoch_val, (int, float)):
                    epoch_val = int(epoch_val)
                else:
                    epoch_val = 0

                if epoch_val > 1e11:  # Convert milliseconds to seconds
                    epoch_val = int(epoch_val / 1000)

                if epoch_val > 0:
                    iso_val = datetime.fromtimestamp(epoch_val, tz=timezone.utc).isoformat()

            # 4. UPDATE LAST_SEEN
            if iso_val:
                await db.devices.update_one(
                    {"device_serial": device_serial},
                    {"$set": {"last_seen": iso_val, "updated_at": datetime.now(timezone.utc).isoformat()}}
                )
        except Exception as e:
            logger.error(f"Failed to sync last_seen for {device_serial}: {e}")


async def sync_last_seen():
    """
    Background task: every 10s syncs devices.last_seen from latest vitals_monitoring doc.
    OPTIMIZATION: Re-architected task queue to run concurrent gather cycles.
    """
    sem = asyncio.Semaphore(50)  # Limit concurrent tasks to avoid DB execution bottlenecking
    while True:
        try:
            await asyncio.sleep(10)
            if db is None or telemetry_db is None:
                continue

            assigned = await db.devices.find(
                {"assigned_patient_id": {"$ne": None}},
                {"device_serial": 1, "_id": 0}
            ).to_list(1000)

            if not assigned:
                continue

            # Run all updates concurrently
            tasks = [sync_single_device(device, sem) for device in assigned]
            await asyncio.gather(*tasks, return_exceptions=True)
        except Exception as e:
            logger.warning(f"sync_last_seen scheduler error: {e}")


async def valkey_telemetry_subscriber():
    """
    AWS-SCALABLE: Uses an isolated Valkey client for Pub/Sub wire listening, 
    and the global valkey_manager.client for ultra-fast distributed caching.
    Includes memory caching for `/dashboard` hydration and robust retry-sentinel looping.
    """
    logger.info("Starting Valkey Telemetry Subscriber...")
    channel = os.environ.get("VALKEY_CHANNEL", "hospital.telemetry.events")
    
    valkey_kwargs = {
        "host": os.environ.get("VALKEY_HOST", "localhost"),
        "port": int(os.environ.get("VALKEY_PORT", 6379)),
        "decode_responses": True,
        "health_check_interval": 30,
        "retry_on_timeout": True
    }
    
    # Secure Password Checking: Bypasses blank/null AUTH attempts
    raw_pwd = os.environ.get("VALKEY_PASSWORD")
    if raw_pwd and isinstance(raw_pwd, str):
        clean_pwd = raw_pwd.strip()
        if clean_pwd and clean_pwd.lower() not in ["none", "null"]:
            valkey_kwargs["password"] = clean_pwd
            
    while True:
        pubsub_client = None
        try:
            pubsub_client = valkey.Valkey(**valkey_kwargs)
            pubsub = pubsub_client.pubsub()
            await pubsub.subscribe(channel)
            
            logger.info(f"Successfully subscribed to Valkey channel: {channel}")
            
            async for message in pubsub.listen():
                if message["type"] == "message":
                    try:
                        payload = json.loads(message["data"])
                        
                        # 1. DEFENSIVE DEVICE SERIAL EXTRACTION (Matches Phase 3 Ingest)
                        device_serial = (
                            payload.get("device", {}).get("device_id") 
                            or payload.get("device_id") 
                            or payload.get("client_id") # Legacy fallback
                        )
                        
                        if not device_serial:
                            logger.warning("Pub/Sub message missing device_serial, skipping.")
                            continue

                        # 2. DUAL-TOPIC NAMESPACE ROUTING
                        topic = payload.get("topic")
                        
                        if topic == "analytics":
                            cache_key = f"telemetry:berry-analytics:{device_serial}"
                        elif topic == "berry-vitals" or payload.get("device_type") == "BM":
                            cache_key = f"telemetry:berry-vitals:{device_serial}"
                        else:
                            # Legacy non-contact sensor routing
                            raw_event_type = payload.get("event_type") or payload.get("schema") or "vitals"
                            cache_key = f"telemetry:{raw_event_type}:{device_serial}"

                        # 3. CACHE WRITE & WEBSOCKET BROADCAST
                        if valkey_manager.client:
                            try:
                                await valkey_manager.client.setex(cache_key, 3600, json.dumps(payload))
                            except Exception as ce:
                                logger.debug(f"Failed to cache payload in Valkey RAM: {ce}")
                            
                        # ─── ENTERPRISE DISTRIBUTED CACHE LOOKUP ───
                        cache_key = f"route:{device_serial}"
                        routing_info = None
                        
                        # 1. Ask Valkey Global Client for the routing map (Ultra-fast, shared across AWS)
                        if valkey_manager.client:
                            cached_route_str = await valkey_manager.client.get(cache_key)
                            if cached_route_str:
                                routing_info = json.loads(cached_route_str)
                        
                        # 2. Cache Miss: Query MongoDB ONCE using the resolved true unique hardware serial
                        if not routing_info and db is not None:
                            device_doc = await db.devices.find_one(
                                {"device_serial": device_serial}, 
                                {"assigned_patient_id": 1, "device_type": 1}
                            )
                            
                            if device_doc and device_doc.get("assigned_patient_id"):
                                routing_info = {
                                    "patient_id": device_doc["assigned_patient_id"],
                                    "device_type": device_doc.get("device_type", "sleep_monitor")
                                }
                                # 3. Save to Valkey with a Time-To-Live (TTL) of 24 hours
                                if valkey_manager.client:
                                    await valkey_manager.client.set(
                                        cache_key, 
                                        json.dumps(routing_info), 
                                        ex=86400 
                                    )
                        
                        # 4. Route instantly to WebSocket memory
                        if routing_info:
                            patient_id = routing_info["patient_id"]
                            
                            # Fetch the completely normalized, mapped, and epoch-injected state
                            resolved_payload = await resolve_telemetry(patient_id)
                            
                            # Publish the fully integrated UI-ready document instead of the raw MQTT tuple
                            await event_bus.publish(patient_id, wrap_telemetry_frame(patient_id, resolved_payload))
                    except Exception as e:
                        logger.error(f"Error processing Valkey message payload: {e}")
                        
        except TimeoutError:
            # Idle channels trigger timeout in python drivers. Loop back to prevent listener death.
            logger.debug("Valkey subscription channel idle. Resuming...")
            await asyncio.sleep(0.5)
            continue
        except asyncio.CancelledError:
            logger.info("Valkey subscriber task cancelled cleanly.")
            break
        except Exception as e:
            logger.error(f"Valkey Subscriber Connection Interrupted. Retrying in 5s... {e}")
            await asyncio.sleep(5)
        finally:
            if pubsub_client:
                try:
                    await pubsub_client.aclose()
                except Exception:
                    pass
