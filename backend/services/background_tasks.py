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
async def sync_single_device(device, semaphore: asyncio.Semaphore):
    """Syncs a single device's last_seen timestamp concurrently using device-type collection routing."""
    async with semaphore:
        try:
            device_serial = device["device_serial"]
            device_type = device.get("device_type", "sleep_monitor")

            # Route query to correct collection based on device type
            target_collection = telemetry_db["berry-vitals"] if device_type == "BM" else telemetry_db.vitals

            latest_vitals = await target_collection.find_one(
                {"device_id": device_serial},
                sort=[("ts", -1)],
                projection={"_id": 0, "iso_timestamp": 1, "epoch": 1, "ts": 1}
            )

            if latest_vitals:
                now_iso = datetime.now(timezone.utc).isoformat()
                if latest_vitals.get("iso_timestamp"):
                    iso_val = latest_vitals["iso_timestamp"]
                elif latest_vitals.get("epoch") or latest_vitals.get("ts"):
                    ep = latest_vitals.get("epoch") or latest_vitals.get("ts")
                    if ep > 1e11:  # Convert milliseconds to seconds
                        ep = ep / 1000
                    iso_val = datetime.fromtimestamp(ep, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                else:
                    iso_val = now_iso

                await db.devices.update_one(
                    {"device_serial": device_serial},
                    {"$set": {"last_seen": iso_val, "updated_at": now_iso}}
                )
        except Exception as e:
            logger.error(f"sync_single_device error for {device.get('device_serial')}: {e}")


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
                        
                        # ──────────────────────────────────────────────────────────
                        # CRITICAL DEPENDENCY: DYNAMIC IN-MEMORY TELEMETRY UNWRAPPING
                        # If this message is wrapped in an event envelope, extract the flat inner payload
                        # immediately so React elements do not experience key dropouts.
                        # ──────────────────────────────────────────────────────────
                        is_enveloped = "payload" in payload and "event_type" in payload
                        if is_enveloped:
                            envelope = payload
                            payload = envelope["payload"]
                            
                            # Preserve essential event descriptors and routing parameters
                            payload["event_type"] = envelope.get("event_type")
                            payload["timestamp"] = envelope.get("timestamp")
                            
                            # CRITICAL LOGIC CORRECTION: Device Serial matches our primary database mappings.
                            # Ensure we prioritize the true hardware MAC (e.g. BM-...) from the inner payload
                            inner_id = payload.get("device_id") or payload.get("did")
                            outer_id = envelope.get("device_id")
                            
                            if inner_id and "esp" not in str(inner_id).lower():
                                device_serial = inner_id
                            elif outer_id and "esp" not in str(outer_id).lower():
                                device_serial = outer_id
                            else:
                                device_serial = inner_id or outer_id
                                
                            payload["device_id"] = device_serial
                        else:
                            device_serial = payload.get("device_id") or payload.get("did")
                        
                        if not device_serial:
                            continue
                            
                        # ─── OPTIMIZATION: DYNAMIC RAM CACHE FOR DASHBOARD/CHART HYDRATION ───
                        # Instantly stores flat parsed telemetry representation inside Valkey RAM
                        raw_event_type = payload.get("event_type") or payload.get("schema") or "vitals"
                        
                        # Force cache event type to berry-vitals if payload comes from BM device
                        if payload.get("device_type") == "BM" or raw_event_type == "berry-vitals":
                            event_type = "berry-vitals"
                        else:
                            event_type = raw_event_type
                            
                        if device_serial and valkey_manager.client:
                            cache_key = f"telemetry:{event_type}:{device_serial}"
                            try:
                                await valkey_manager.client.setex(
                                    cache_key, 
                                    3600, # Cache TTL ensures history endpoints fetch real status dynamically
                                    json.dumps(payload)
                                )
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
