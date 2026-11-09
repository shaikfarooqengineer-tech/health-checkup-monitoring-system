"""Versioned telemetry identity, ordering and freshness shared by the three hops.

v3 uses device_id/monitor_id for the physical monitor and gateway_id for the Pi.
v2 remains readable; absence of a patient/session never authorizes Berry routing.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import time
from datetime import datetime, timezone

CLOCK_SKEW_S = 5
EVENT_MAX_AGE_S = 60
WAVEFORM_MAX_AGE_MS = 2500


def serial(value):
    value = str(value or "").strip()
    return value[3:] if value.upper().startswith("BM-") else value


def aliases(value):
    key = serial(value)
    return list(dict.fromkeys([key, f"BM-{key}"])) if key else []


def epoch(payload):
    ts = payload.get("timestamps") or {}
    value = ts.get("epoch") or payload.get("epoch") or payload.get("ts") or payload.get("ep")
    if isinstance(value, dict):
        value = value.get("$numberLong")
    try:
        value = float(value)
        if not math.isfinite(value):
            return 0
        return value / 1000 if value > 1e11 else value
    except (TypeError, ValueError):
        # ISO-only Sleep payloads must retain source time, never receipt time.
        value = (ts.get("timestamp") or ts.get("iso_timestamp") or payload.get("iso_timestamp")
                 or payload.get("iso") or payload.get("timestamp"))
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.timestamp()
        except (TypeError, ValueError, OverflowError):
            return 0


def identity(payload):
    device = payload.get("device") or {}
    patient = payload.get("patient") or {}
    metadata = payload.get("metadata") or {}
    return (serial(device.get("monitor_id") or device.get("monitor_device_id") or
                   device.get("device_id") or payload.get("device_id")),
            str(patient.get("patient_id") or payload.get("patient_id") or ""),
            str(metadata.get("session_id") or ""),
            int(metadata.get("stream_epoch") or 0))


def event_id(payload):
    if payload.get("event_id"):
        return str(payload["event_id"])
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode()).hexdigest()


def normalize(payload, topic=""):
    if not isinstance(payload, dict):
        raise ValueError("Telemetry must be an object")
    for field in ("device", "patient", "metadata", "timestamps", "signal_quality", "waveforms"):
        if payload.get(field) is not None and not isinstance(payload[field], dict):
            raise ValueError(f"Telemetry {field} must be an object")
    out = copy.deepcopy(payload)
    parts = [p for p in topic.split("/") if p]
    kind = out.get("topic") or out.get("event_type") or (parts[-1] if parts else "vitals")
    if not isinstance(kind, str):
        raise ValueError("Telemetry event type must be a string")
    if "/" in kind:
        kind = kind.rsplit("/", 1)[-1]
    kind = {"vitals_waveforms": "berry-vitals", "berry-analytics": "analytics",
            "waveform": "waveforms", "alert": "alerts", "vital": "vitals"}.get(kind, kind)
    device = out.get("device") or {}
    monitor = serial(device.get("monitor_id") or device.get("monitor_device_id") or
                     device.get("device_id") or out.get("device_id") or out.get("did") or
                     (parts[1] if len(parts) > 1 and parts[0] == "telemetry" else ""))
    if not monitor:
        raise ValueError("Telemetry has no monitor identity")
    out["device_id"] = monitor
    out["event_type"] = kind
    if device:
        device["device_id"] = monitor
        out["device"] = device
    patient = (out.get("patient") or {}).get("patient_id") or out.get("patient_id")
    if patient:
        out["patient_id"] = str(patient)
    if str(out.get("_schema_version", "")).startswith("3."):
        mid, pid, sid, _ = identity(out)
        if not mid or not pid or not sid or not device.get("gateway_id"):
            raise ValueError("v3 requires monitor, gateway, patient and session identity")
        for batch in (out.get("waveforms") or {}).values():
            if not isinstance(batch, dict):
                raise ValueError("Waveform channel must be an object")
            samples = batch.get("samples", [])
            if not isinstance(samples, list) or len(samples) > 260:
                raise ValueError("v3 waveform batch exceeds its 260-sample contract")
    out["event_id"] = event_id(out)
    return out


def newer(incoming, current):
    if not current:
        return True
    if event_id(incoming) == event_id(current):
        return False
    a, b = identity(incoming), identity(current)
    if a[:2] != b[:2]:
        return False  # assignments must be invalidated explicitly
    if a[2] == b[2]:
        if a[3] != b[3]:
            return a[3] > b[3]
        x, y = incoming.get("event_sequence"), current.get("event_sequence")
        if isinstance(x, int) and isinstance(y, int):
            return x > y
        return epoch(incoming) > epoch(current)
    x = (incoming.get("metadata") or {}).get("session_started_at_ms") or epoch(incoming) * 1000
    y = (current.get("metadata") or {}).get("session_started_at_ms") or epoch(current) * 1000
    return x > y


def same_stream(a, b):
    return bool(a and b and identity(a)[1] and identity(a)[2] and identity(a) == identity(b))


def assigned(payload, device):
    mid, pid, session, _ = identity(payload)
    expected = str(device.get("assigned_patient_id") or "")
    if not mid or mid not in aliases(device.get("monitor_id") or device.get("device_serial")):
        return False
    berry = device.get("device_type") == "BM"
    if berry and (not pid or pid != expected):
        return False
    if pid and pid != expected:
        return False
    expected_session = device.get("telemetry_session_id")
    if expected_session and session != expected_session:
        return False
    assigned_at = device.get("assigned_at")
    if assigned_at:
        try:
            stamp = datetime.fromisoformat(assigned_at.replace("Z", "+00:00")).timestamp()
            if epoch(payload) + CLOCK_SKEW_S < stamp:
                return False
        except (TypeError, ValueError):
            return False
    return bool(expected)


def fresh(payload, now=None):
    now = time.time() if now is None else now
    age = now - epoch(payload)
    return epoch(payload) > 0 and -CLOCK_SKEW_S <= age < EVENT_MAX_AGE_S


def acquisition(payload, now=None):
    now = time.time() if now is None else now
    quality = payload.get("signal_quality") or {}
    observed = []
    for stamp in (quality.get("waveform_observed_at_ms") or {}).values():
        if stamp:
            observed.append(float(stamp) / 1000)
    for channel in (payload.get("waveforms") or {}).values():
        stamp = (channel.get("timing") or {}).get("window_end_ms") or channel.get("batch_timestamp_ms")
        if stamp:
            observed.append(float(stamp) / 1000)
    for value in (quality.get("data_freshness") or {}).values():
        if isinstance(value, dict) and value.get("observed_at_ms"):
            observed.append(float(value["observed_at_ms"]) / 1000)
    source = max(observed, default=0)
    available = quality.get("source_available") is not False
    # Legacy Sleep packets have no separate observation clock.
    if not payload.get("waveforms") and not quality:
        source = epoch(payload)
    return {"source_available": available,
            "last_source_sample_at": source or None,
            "acquisition_fresh": bool(available and source and -CLOCK_SKEW_S <= now - source < 10),
            "event_fresh": fresh(payload, now)}
