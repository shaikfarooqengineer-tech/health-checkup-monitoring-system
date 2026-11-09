import os
import sys
from pathlib import Path
import asyncio
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["PYTHON_DOTENV_DISABLED"] = "true"
os.environ["MONGO_URL"] = "mongodb://127.0.0.1:1"
os.environ["DB_NAME"] = "pipeline_tests"
os.environ["BERRY_MONGO_DB_NAME"] = "berry_tests"


@pytest.fixture
def pipeline(monkeypatch):
    from fakeredis import FakeAsyncValkey
    from mongomock_motor import AsyncMongoMockClient
    from backend.services import telemetry_service as service, background_tasks as worker
    from backend.db.valkey_client import valkey_manager
    from backend.routers import telemetry as router
    mongo = AsyncMongoMockClient()
    db, berry, sleep = mongo["app_tests"], mongo["berry_tests"], mongo["sleep_tests"]
    redis, sleep_redis = FakeAsyncValkey(decode_responses=True), FakeAsyncValkey(decode_responses=True)
    for module in (service, worker, router):
        monkeypatch.setattr(module, "db", db)
    monkeypatch.setattr(service, "berry_db", berry)
    monkeypatch.setattr(router, "berry_db", berry)
    monkeypatch.setattr(service, "telemetry_db", sleep)
    monkeypatch.setattr(router, "telemetry_db", sleep)
    monkeypatch.setattr(worker, "berry_db", berry)
    monkeypatch.setattr(worker, "telemetry_db", sleep)
    monkeypatch.setattr(valkey_manager, "client", redis)
    monkeypatch.setattr(valkey_manager, "sleep_client", sleep_redis)
    for domain in ("berry", "sleep"):
        worker._locks[domain] = asyncio.Lock()
        worker._delivered[domain].clear()
        worker._last_events[domain].clear()
    return db, berry, sleep, redis, sleep_redis


def packet(monitor="monitor-a", patient="patient-a", sequence=1, session="session-a", generation=1):
    import time
    now = time.time()
    return {"_schema_version": "3.0.0", "_schema_name": "oltmed-unified-telemetry",
            "event_id": f"{monitor}-{session}-{generation}-{sequence}", "event_sequence": sequence,
            "topic": "berry-vitals", "event_type": "berry-vitals",
            "device": {"device_type": "BM", "device_id": monitor, "monitor_id": monitor,
                       "gateway_id": "pi-device-001"},
            "patient": {"patient_id": patient}, "device_id": monitor, "patient_id": patient,
            "metadata": {"session_id": session, "stream_epoch": generation,
                         "session_started_at_ms": int(now * 1000) - 10000},
            "timestamps": {"epoch": now, "iso_timestamp": "2026-11-09T00:00:00Z"},
            "vitals": {"hr": 75, "sys": None, "dia": None},
            "signal_quality": {"source_available": True},
            "waveforms": {"ecg": {"samples": [128, 130], "sample_count": 2,
                                   "sequence_start": (sequence-1)*2, "sequence_end": sequence*2-1,
                                   "sample_rate_hz": 250, "batch_timestamp_ms": now*1000,
                                   "gaps": []}}}
