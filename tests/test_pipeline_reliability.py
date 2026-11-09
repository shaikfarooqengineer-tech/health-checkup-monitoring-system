import asyncio
import copy
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.conftest import packet


async def assign(db, monitor="monitor-a", patient="patient-a", dtype="BM"):
    await db.devices.insert_one({"device_serial": monitor, "assigned_patient_id": patient,
                                "device_type": dtype})
    return await db.devices.find_one({"device_serial": monitor})


@pytest.mark.asyncio
async def test_lookup_failure_never_substitutes_a_device(monkeypatch):
    from backend.services import telemetry_service as service
    query = SimpleNamespace(to_list=AsyncMock(side_effect=TimeoutError))
    monkeypatch.setattr(service, "db", SimpleNamespace(devices=SimpleNamespace(find=lambda *a: query)))
    resolver = AsyncMock()
    monkeypatch.setattr(service, "_resolve_berry_device", resolver)
    result = await service.resolve_telemetry("unverified-patient")
    assert result["source"] == "empty"
    assert result["assignment_available"] is False
    resolver.assert_not_called()


@pytest.mark.asyncio
async def test_three_monitors_on_one_gateway_remain_patient_scoped(pipeline, monkeypatch):
    from backend.services import background_tasks as worker
    from backend.services.telemetry_service import resolve_telemetry
    db, _, _, _, _ = pipeline
    delivered = []
    async def publish(patient, frame):
        delivered.append((patient, frame))
    monkeypatch.setattr(worker.event_bus, "publish", publish)
    for n in range(3):
        await assign(db, f"monitor-{n}", f"patient-{n}")
        await worker.ingest_event("berry", packet(f"monitor-{n}", f"patient-{n}"))
    assert [pid for pid, _ in delivered] == ["patient-0", "patient-1", "patient-2"]
    for n in range(3):
        result = await resolve_telemetry(f"patient-{n}")
        assert result["devices"]["BM"]["device_id"] == f"monitor-{n}"
    # A claimed patient cannot override an active assignment.
    assert not await worker.ingest_event("berry", packet("monitor-0", "patient-2", 2))


@pytest.mark.asyncio
async def test_burst_preserves_events_and_duplicate_replay_is_idempotent(pipeline, monkeypatch):
    from backend.services import background_tasks as worker
    db, _, _, _, _ = pipeline
    await assign(db)
    sequences = []
    async def publish(patient, frame):
        sequences.append(frame["devices"]["BM"]["event_sequence"])
    monkeypatch.setattr(worker.event_bus, "publish", publish)
    a, b = packet(sequence=1), packet(sequence=2)
    await asyncio.gather(worker.ingest_event("berry", a), worker.ingest_event("berry", b))
    await worker.ingest_event("berry", b)
    assert sequences == [1, 2]


@pytest.mark.asyncio
async def test_failed_broadcast_retries_without_cache_losing_the_event(pipeline, monkeypatch):
    from backend.services import background_tasks as worker
    db, _, _, _, _ = pipeline
    await assign(db)
    publish = AsyncMock(side_effect=[RuntimeError("interrupted"), None])
    monkeypatch.setattr(worker.event_bus, "publish", publish)
    data = packet()
    with pytest.raises(RuntimeError):
        await worker.ingest_event("berry", data)
    assert await worker.ingest_event("berry", data)
    assert publish.await_count == 2


@pytest.mark.asyncio
async def test_fallback_joins_only_the_exact_event_and_never_rehydrates(pipeline):
    from backend.services.telemetry_service import _resolve_berry_device, berry_cache_key
    db, berry, _, redis, _ = pipeline
    device = await assign(db)
    raw = packet()
    raw["timestamps"]["epoch"] = time.time()-70
    raw["waveforms"] = {}
    await berry["berry-vitals"].insert_one(raw)
    wrong = packet(sequence=2, session="wrong")
    await berry["berry-waveforms"].insert_one(wrong)
    result = await _resolve_berry_device(device)
    assert result["source"] == "database"
    assert result["ecg_wave_batch"] == []
    assert await redis.get(berry_cache_key("berry-vitals", "monitor-a", "patient-a")) is None


@pytest.mark.asyncio
async def test_empty_bp_and_missing_hr_remain_valid_and_old_analytics_do_not_merge(pipeline):
    from backend.services.telemetry_service import _resolve_berry_device, berry_cache_key
    db, _, _, redis, _ = pipeline
    device = await assign(db)
    raw = packet()
    raw["vitals"]["hr"] = None
    await redis.set(berry_cache_key("berry-vitals", "monitor-a", "patient-a"), json.dumps(raw))
    old = packet(session="previous-assignment")
    old.update(topic="analytics", clinical={"news2": {"total_score": 7}},
               triggers_alarms={"bp_trigger_state": {"bp_history": []}})
    await redis.set(berry_cache_key("berry-analytics", "monitor-a", "patient-a"), json.dumps(old))
    result = await _resolve_berry_device(device)
    assert result["source"] == "live"
    assert result["sys"] is None
    assert result["news2_score"] is None


@pytest.mark.asyncio
async def test_sleep_stream_uses_its_own_endpoint_and_pushes_without_berry(pipeline, monkeypatch):
    from backend.services import background_tasks as worker
    db, _, _, redis, sleep_redis = pipeline
    await assign(db, "sleep-a", "patient-a", "sleep_monitor")
    push = AsyncMock()
    monkeypatch.setattr(worker.event_bus, "publish", push)
    raw = {"device_id": "sleep-a", "event_type": "vitals", "epoch": time.time(),
           "event_id": "sleep-event-1", "hr": 70, "rr": 16}
    assert await worker.ingest_event("sleep", raw)
    assert push.await_args.args[1]["devices"]["sleep_monitor"]["hr"] == 70
    assert await redis.get("telemetry:vitals:sleep-a:patient-a") is None
    assert await sleep_redis.get("telemetry:vitals:sleep-a:patient-a")


@pytest.mark.asyncio
async def test_redis_cas_rejects_cache_regression_and_invalidates_all_aliases(pipeline):
    from backend.db.valkey_client import valkey_manager
    from backend.services.telemetry_service import invalidate_device_cache, berry_cache_key
    db, _, _, redis, _ = pipeline
    key = berry_cache_key("berry-vitals", "monitor-a", "patient-a")
    assert await valkey_manager.cache_payload("berry", key, packet(sequence=2))
    assert not await valkey_manager.cache_payload("berry", key, packet(sequence=1))
    await redis.set("route:BM-monitor-a", "old-patient")
    await redis.set("route:monitor-a", "old-patient")
    await invalidate_device_cache("BM-monitor-a")
    assert await redis.get("route:BM-monitor-a") is None
    assert await redis.get("route:monitor-a") is None
    assert await redis.get(key) is None
    await redis.set(key, "old-cache")
    await invalidate_device_cache({"device_serial": "inventory-tag", "monitor_id": "monitor-a"})
    assert await redis.get(key) is None


@pytest.mark.asyncio
async def test_http_ingestion_persists_before_202_and_retries_idempotently(pipeline):
    from backend.routers import telemetry as router
    from backend.services.stream_contract import normalize
    db, berry, _, redis, _ = pipeline
    await assign(db)
    app = FastAPI()
    app.include_router(router.router)
    payload = packet()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for _ in range(2):
            response = await client.post("/telemetry/ingest", json={"payload": payload})
            assert response.status_code == 202, response.text
    assert await berry["berry-vitals"].count_documents({}) == 1
    assert await berry["berry-waveforms"].count_documents({}) == 1
    assert await redis.xlen("hivemq.telemetry.events:stream") == 1


@pytest.mark.asyncio
async def test_replay_returns_only_the_active_patient_and_requested_session(pipeline):
    from backend.services.telemetry_service import replay_telemetry
    db, berry, _, _, _ = pipeline
    await assign(db)
    for seq in range(1, 4):
        raw = packet(sequence=seq)
        await berry["berry-vitals"].insert_one(raw)
        await berry["berry-waveforms"].insert_one(copy.deepcopy(raw))
    await berry["berry-vitals"].insert_one(packet(patient="other-patient", sequence=4))
    cursor = {"BM": {"identity": "monitor-a|session-a|1", "sequence": 1}}
    frames, truncated = await replay_telemetry("patient-a", cursor)
    assert not truncated
    assert [f["devices"]["BM"]["event_sequence"] for f in frames] == [2, 3]
    assert all(f["devices"]["BM"]["ecg_wave_batch"] for f in frames)


@pytest.mark.asyncio
async def test_slow_socket_is_disconnected_instead_of_silently_dropping_ranges():
    from backend.core.connection_manager import ConnectionManager
    manager = ConnectionManager()
    ws = SimpleNamespace(send_json=AsyncMock(), close=AsyncMock())
    # Real websockets are hashable.
    class Socket:
        send_json = AsyncMock()
        close = AsyncMock()
    ws = Socket()
    await manager.connect_patient("patient", ws)
    for n in range(33):
        await manager.broadcast_to_patient("patient", {"sequence": n})
    assert manager.slow_disconnects == 1
    assert ws.close.await_args.kwargs["code"] == 1013
    await manager.close()


@pytest.mark.asyncio
async def test_incomplete_split_is_excluded_from_database_fallback(pipeline):
    from backend.services.telemetry_service import _resolve_berry_device
    db, berry, _, _, _ = pipeline
    device = await assign(db)
    raw = packet()
    raw["_pair_complete"] = False
    await berry["berry-vitals"].insert_one(raw)
    result = await _resolve_berry_device(device)
    assert result["source"] == "empty"


@pytest.mark.asyncio
async def test_equivalent_indexes_are_reused_but_incompatible_ttl_requires_migration(pipeline):
    from backend.db.indexes import ensure_index
    _, berry, _, _, _ = pipeline
    collection = berry["index-test"]
    await collection.create_index("_ttl_at", name="existing_ttl", expireAfterSeconds=86400)
    assert await ensure_index(collection, "_ttl_at", expireAfterSeconds=86400) == "existing_ttl"
    with pytest.raises(RuntimeError, match="migration required"):
        await ensure_index(collection, "_ttl_at", expireAfterSeconds=3600)


@pytest.mark.asyncio
async def test_older_replica_can_deliver_ranges_but_cannot_regress_analytics(pipeline, monkeypatch):
    from backend.services import background_tasks as worker
    from backend.services.telemetry_service import berry_cache_key
    db, _, _, redis, _ = pipeline
    await assign(db)
    push = AsyncMock()
    monkeypatch.setattr(worker.event_bus, "publish", push)
    await redis.set(berry_cache_key("berry-vitals", "monitor-a", "patient-a"), json.dumps(packet(sequence=3)))
    assert await worker.ingest_event("berry", packet(sequence=1))
    assert push.await_args.args[1]["devices"]["BM"]["event_sequence"] == 1
    later = packet(sequence=3)
    later.update(topic="analytics", event_type="analytics", event_id="analytics-3")
    await redis.set(berry_cache_key("berry-analytics", "monitor-a", "patient-a"), json.dumps(later))
    earlier = packet(sequence=2)
    earlier.update(topic="analytics", event_type="analytics", event_id="analytics-2")
    assert not await worker.ingest_event("berry", earlier)


@pytest.mark.asyncio
async def test_last_seen_uses_each_device_domain_and_source_observation(pipeline):
    from backend.services.background_tasks import sync_single_device
    from backend.services.telemetry_service import _extract_epoch
    db, berry, sleep, _, _ = pipeline
    bm = await assign(db)
    sm = await assign(db, "sleep-a", "patient-a", "sleep_monitor")
    now = time.time()
    raw = packet()
    raw["waveforms"] = {}  # canonical vitals records do not store sample arrays
    raw["signal_quality"] = {"waveform_observed_at_ms": {"ecg": (now-2)*1000}}
    await berry["berry-vitals"].insert_one(raw)
    await sleep.vitals.insert_one({"device_id": "sleep-a", "epoch": int(now), "hr": 70})
    await sync_single_device(bm, asyncio.Semaphore(1))
    await sync_single_device(sm, asyncio.Semaphore(1))
    for serial in ("monitor-a", "sleep-a"):
        result = await db.devices.find_one({"device_serial": serial})
        assert result["last_seen"]
        assert result["acquisition_fresh"] is True
    assert _extract_epoch({"iso_timestamp": "2026-11-09T00:00:00Z"}) == 1794182400
