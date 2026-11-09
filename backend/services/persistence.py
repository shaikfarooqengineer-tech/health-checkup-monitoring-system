"""Berry MongoDB payload bifurcation.

This module operates only at the MongoDB persistence boundary.  It does not
publish to Valkey, alter MQTT events, or access the Sleep pipeline.
"""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any


def _document_id(kind: str, payload: dict[str, Any]) -> str:
    """Return a deterministic identity so MQTT redelivery is idempotent."""
    identity = {
        "kind": kind,
        "event_id": payload.get("event_id"),
        "event_sequence": payload.get("event_sequence"),
        "device_id": payload.get("device_id"),
        "timestamp": payload.get("timestamps", {}).get("timestamp"),
    }
    encoded = json.dumps(identity, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def bifurcate_berry_payload(
    payload: dict[str, Any], *, received_at: datetime
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Create distinct vitals and waveform documents from one Berry event.

    The vitals document deliberately retains clinical context but never the
    waveform. The waveform document retains identity, timestamps and session
    metadata but never vitals or signal quality. The source is not mutated.
    """
    if not isinstance(payload, dict):
        raise TypeError("Berry payload must be a dictionary")
    if received_at.tzinfo is None:
        raise ValueError("received_at must be timezone-aware")

    source = deepcopy(payload)
    received_at = received_at.astimezone(timezone.utc)
    device = source.get("device") if isinstance(source.get("device"), dict) else {}
    patient = source.get("patient") if isinstance(source.get("patient"), dict) else {}
    common = {
        "event_id": source.get("event_id"),
        "event_sequence": source.get("event_sequence"),
        "device_id": source.get("device_id") or device.get("device_id"),
        "patient_id": source.get("patient_id") or patient.get("patient_id"),
        "device": source.get("device", {}),
        "patient": source.get("patient", {}),
        "timestamps": source.get("timestamps", {}),
        "event_type": source.get("event_type"),
        "topic": source.get("topic"),
        "stream_sequence": source.get("stream_sequence"),
        "received_at": received_at,
        "_ttl_at": received_at,
        "metadata": source.get("metadata", {}),
        "_schema_version": source.get("_schema_version"),
        "_schema_name": source.get("_schema_name"),
    }

    vitals_document = {
        **common,
        "_id": _document_id("vitals", source),
        "vitals": source.get("vitals", {}),
        "signal_quality": source.get("signal_quality", {}),
        "metadata": source.get("metadata", {}),
    }
    waveform_document = {
        **common,
        "_id": _document_id("waveforms", source),
        "waveforms": source.get("waveforms", {}),
    }
    return vitals_document, waveform_document
