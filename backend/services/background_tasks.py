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

from backend.db.mongo import db, telemetry_db, berry_db
from backend.db.valkey_client import valkey_manager
from backend.core.connection_manager import event_bus
from backend.services.telemetry_service import resolve_telemetry, wrap_telemetry_frame

logger = logging.getLogger(__name__)


# OPTIMIZATION: Processes all device synchronizations concurrently using a Semaphore limits
async def sync_single_device(device, semaphore):
    """last_seen is the last source observation, never a polling/flush heartbeat."""
    from backend.services.stream_contract import aliases, serial, acquisition, epoch, assigned
    device_serial = device["device_serial"]
    monitor = serial(device.get("monitor_id") or device_serial)
    async with semaphore:
        try:
            berry = device.get("device_type") == "BM"
            target = berry_db if berry else telemetry_db
            if target is None:
                return
            collection = "berry-vitals" if berry else "vitals"
            query = {"device_id": {"$in": aliases(monitor)}}
            patient = device.get("assigned_patient_id")
            if patient and berry:
                query = {"$and": [query, {"$or": [
                    {"patient_id": patient}, {"patient.patient_id": patient}]}]}
            if berry:
                query = {"$and": [query, {"_pair_complete": {"$ne": False}}]}
            latest = await target[collection].find_one(
                query, sort=[("timestamps.epoch", -1), ("epoch", -1), ("ts", -1), ("timestamp", -1)],
                projection={"_id": 0})
            if not latest or not assigned(latest, device):
                return
            observed = acquisition(latest)
            stamp = observed["last_source_sample_at"] or (epoch(latest) if not berry else 0)
            values = {"source_available": observed["source_available"],
                      "acquisition_fresh": observed["acquisition_fresh"]}
            if stamp:
                values["last_seen"] = datetime.fromtimestamp(stamp, tz=timezone.utc).isoformat()
            values["last_event_at"] = epoch(latest)
            await db.devices.update_one(
                {"device_serial": device_serial, "assigned_patient_id": patient},
                {"$set": values})
        except Exception as exc:
            logger.warning("Device observation sync unavailable: %s", type(exc).__name__)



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
                {"device_serial": 1, "device_type": 1, "monitor_id": 1, "assigned_patient_id": 1,
                 "telemetry_session_id": 1, "assigned_at": 1, "_id": 0}
            ).to_list(1000)

            if not assigned:
                continue

            # Run all updates concurrently
            tasks = [sync_single_device(device, sem) for device in assigned]
            await asyncio.gather(*tasks, return_exceptions=True)
        except Exception as e:
            logger.warning(f"sync_last_seen scheduler error: {e}")


"""Replayable domain streams, immutable events and assignment-validated routing."""
import asyncio
import json
import logging
import os
import socket
import time
from collections import OrderedDict

from backend.db.mongo import db
from backend.db.valkey_client import valkey_manager, stream_for
from backend.core.connection_manager import event_bus
from backend.services.stream_contract import normalize, identity, aliases, assigned, fresh, epoch, newer, same_stream
from backend.services.telemetry_service import (
    berry_cache_key, project_berry, _resolve_sleep_monitor_device, wrap_telemetry_frame)

logger = logging.getLogger(__name__)
metrics = {domain: {"accepted": 0, "duplicates": 0, "unassigned": 0, "stale": 0,
                    "invalid": 0, "retries": 0, "retention_gaps": 0,
                    "last_received_at": None, "cursor": None} for domain in ("berry", "sleep")}
_locks = {domain: asyncio.Lock() for domain in metrics}
_delivered = {domain: OrderedDict() for domain in metrics}
_last_events = {domain: OrderedDict() for domain in metrics}


async def ingest_event(domain, raw, topic=""):
    payload = normalize(raw, topic)
    monitor, patient, _, _ = identity(payload)
    kind = payload["event_type"]
    allowed = ("berry-vitals", "analytics") if domain == "berry" else ("vitals", "sleep", "alerts", "heartbeat", "status")
    if kind not in allowed:
        metrics[domain]["invalid"] += 1
        return False
    if not fresh(payload):
        metrics[domain]["stale"] += 1
        return False  # durable history remains in Mongo; don't replay it as live
    async with _locks[domain]:
        if db is None:
            raise RuntimeError("Assignment database unavailable")
        device = await db.devices.find_one(
            {"$or": [{"device_serial": {"$in": aliases(monitor)}}, {"monitor_id": monitor}]},
            {"_id": 0})
        if not device or not assigned(payload, device):
            metrics[domain]["unassigned"] += 1
            return False
        patient = device["assigned_patient_id"]
        if domain == "sleep" and not payload.get("patient_id"):
            payload = {**payload, "patient_id": patient}
        slot = "berry-analytics" if kind == "analytics" else kind
        key = berry_cache_key(slot, monitor, patient)
        previous = _last_events[domain].get(key)
        if previous and not newer(payload, previous):
            metrics[domain]['duplicates'] += 1
            return False
        cached = await valkey_manager.cache_payload(domain, key, payload)
        if not cached:
            current_raw = await valkey_manager.for_domain(domain).get(key)
            current = json.loads(current_raw) if current_raw else None
            if current and current.get('event_id') != payload.get('event_id'):
                # Another replica may be ahead in the same waveform stream.
                # Its cache must not erase this replica's incremental ranges;
                # obsolete assignments/epochs and scalar/analytic regressions
                # must still be rejected, including immediately after restart.
                if kind != 'berry-vitals' or not same_stream(payload, current):
                    metrics[domain]['duplicates'] += 1
                    return False
                if payload.get('event_sequence') == current.get('event_sequence'):
                    metrics[domain]['invalid'] += 1
                    return False
        delivery_id = (patient, payload['event_id'])
        if delivery_id in _delivered[domain]:
            metrics[domain]["duplicates"] += 1
            return False
        client = valkey_manager.for_domain(domain)
        if domain == "berry":
            other_slot = "berry-vitals" if kind == "analytics" else "berry-analytics"
            value = await client.get(berry_cache_key(other_slot, monitor, patient))
            other = json.loads(value) if value else None
            vitals, analytics = (other, payload) if kind == "analytics" else (payload, other)
            if not vitals or not assigned(vitals, device):
                return False
            resolved = project_berry(vitals, analytics)
        else:
            resolved = await _resolve_sleep_monitor_device(device, overrides={kind: payload})
        # A per-device partial frame prevents unrelated stale data from being
        # recopied into another device's incremental stream.
        dtype = "BM" if domain == "berry" else "sleep_monitor"
        frame = {**resolved, "devices": {dtype: resolved}, "no_device": False}
        await event_bus.publish(patient, wrap_telemetry_frame(patient, frame))
        _delivered[domain][delivery_id] = True
        _last_events[domain][key] = payload
        while len(_last_events[domain]) > 4096:
            _last_events[domain].popitem(last=False)
        while len(_delivered[domain]) > 10000:
            _delivered[domain].popitem(last=False)
        metrics[domain]["accepted"] += 1
        metrics[domain]["last_received_at"] = time.time()
        return True


async def consume_stream(domain):
    client = valkey_manager.for_domain(domain)
    stream = stream_for(domain)
    consumer = os.getenv("TELEMETRY_CONSUMER_ID", socket.gethostname())
    cursor_key = f"{stream}:cursor:{consumer}"
    cursor = None
    while True:
        try:
            if cursor is None:
                cursor = await client.get(cursor_key) or "0-0"
                info = await client.xinfo_stream(stream) if await client.exists(stream) else {}
                first = (info.get("first-entry") or [None])[0]
                if first and cursor != "0-0" and tuple(map(int, cursor.split("-"))) < tuple(map(int, first.split("-"))):
                    metrics[domain]["retention_gaps"] += 1
                    logger.warning("%s stream retention gap after cursor %s", domain, cursor)
            rows = await client.xread({stream: cursor}, count=128, block=1000)
            for _, records in rows:
                for record_id, fields in records:
                    try:
                        event = json.loads(fields.get("data") or fields.get("payload") or "{}")
                        if not isinstance(event, dict):
                            raise ValueError("Stream envelope must be an object")
                        raw = event.get("payload", event)
                        if isinstance(raw, str):
                            raw = json.loads(raw)
                        await ingest_event(domain, raw, event.get("topic", ""))
                    except (ValueError, TypeError, KeyError) as exc:
                        metrics[domain]["invalid"] += 1
                        logger.warning("Invalid %s event %s: %s", domain, record_id, type(exc).__name__)
                    # ACK only after delivery/explicit rejection. Operational
                    # errors leave cursor unchanged for retry after reconnect.
                    await client.set(cursor_key, record_id)
                    cursor = record_id
                    metrics[domain]["cursor"] = cursor
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            metrics[domain]["retries"] += 1
            logger.warning("%s stream unavailable: %s", domain, type(exc).__name__)
            await asyncio.sleep(1)


async def valkey_telemetry_subscriber():
    # Compatibility entry point, now backed by a replayable stream.
    await consume_stream("berry")


async def sleep_telemetry_subscriber():
    await consume_stream("sleep")
