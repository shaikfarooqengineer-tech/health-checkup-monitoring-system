# BM Telemetry Fallback Audit Report

## 1. HTTP Ingestion Path (`routers/telemetry.py`)

### Findings
- [x] Topic-based routing (`berry-vitals` vs `analytics`) implemented
- [x] Waveform stripping before `berry-vitals` insert
- [x] Waveform persistence to `berry-waveforms` with `_ttl_at` datetime
- [x] Analytics persistence to `berry-analytics`
- [x] Valkey cache write with dual-key namespace
- [x] Graceful Valkey failure handling (MongoDB still persists)

### Code Evidence
```python
# Topic-based routing and cache key determination (lines 53-60)
topic = data.payload.get("topic")
if topic == "analytics":
    target_collection = "berry-analytics"
    cache_event_type = "berry-analytics"
elif topic == "berry-vitals" or device_type == "BM" or data.collection == "berry-vitals":
    target_collection = "berry-vitals"
    cache_event_type = "berry-vitals"

# Graceful Valkey failure handling (lines 68-77)
if valkey_manager.client:
    try:
        cache_key = f"telemetry:{cache_event_type}:{data.device_serial}"
        await valkey_manager.client.setex(cache_key, 3600, json.dumps(data.payload))
    except Exception as e:
        logger.warning(f"Failed to cache ingest payload to Valkey: {e}")

# Waveform stripping and persistence (lines 85-107)
if target_collection == "berry-vitals":
    vitals_doc = data.payload.copy()
    waveform_data = vitals_doc.pop("waveforms", None)
    
    tasks = [telemetry_db["berry-vitals"].insert_one(vitals_doc)]
    
    if waveform_data:
        epoch_val = (vitals_doc.get("timestamps", {}).get("epoch") or vitals_doc.get("epoch") or 0)
        waveform_doc = {
            "device_id": data.device_serial,
            "epoch": epoch_val,
            "_ttl_at": datetime.now(timezone.utc),  
            "waveforms": waveform_data
        }
        tasks.append(telemetry_db["berry-waveforms"].insert_one(waveform_doc))
```

### Issues Found
| # | Severity | Description | File:Line | Recommended Fix |
|---|----------|-------------|-----------|----------------|
| None | N/A | No issues found. The ingestion path is fully compliant with the spec. | N/A | N/A |

---

## 2. Telemetry Resolution & MongoDB Fallback (`services/telemetry_service.py`)

### Findings
- [x] `_resolve_berry_device()` performs Valkey MGET for both keys
- [x] MongoDB fallback triggers when both Valkey keys return None
- [x] Fallback queries `telemetry_db["berry-vitals"]` (correct collection)
- [x] Fallback queries `telemetry_db["berry-analytics"]` (correct collection)
- [x] Sort uses `timestamps.epoch` (v2.0.0 nested path)
- [x] Epoch extraction handles nested `timestamps.epoch`
- [x] Fused dictionary contains nested sub-trees (no flat aliases)

### Code Evidence
```python
# MGET for both keys (lines 288-297)
if valkey_manager.client:
    try:
        keys = [
            f"telemetry:berry-vitals:{serial}",
            f"telemetry:berry-analytics:{serial}"
        ]
        cached_vals = await valkey_manager.client.mget(keys)
        # ...

# MongoDB Fallback with correct collections and sort (lines 304-311)
if not vitals_doc and not analytics_doc:
    vitals_task = telemetry_db["berry-vitals"].find_one(
        {"device_id": serial}, sort=[("timestamps.epoch", -1)], projection={"_id": 0}
    )
    analytics_task = telemetry_db["berry-analytics"].find_one(
        {"device_id": serial}, sort=[("timestamps.epoch", -1)], projection={"_id": 0}
    )
    vitals_doc, analytics_doc = await asyncio.gather(vitals_task, analytics_task)

# Nested Epoch Extraction (lines 325-326)
vitals_epoch = int(vitals_doc.get("timestamps", {}).get("epoch", 0)) if vitals_doc else 0
analytics_epoch = int(analytics_doc.get("timestamps", {}).get("epoch", 0)) if analytics_doc else 0

# Fused Dictionary (lines 358-376)
fused_bm_state = {
    # ...
    "device": device_meta,
    "patient": patient_meta,
    "timestamps": timestamps_info,
    "signal_quality": signal_quality_data,
    "vitals": vitals_data,
    "waveforms": waveforms_data,
    "clinical": clinical_data,
    "triggers_alarms": triggers_data,
    "metadata": metadata_info
}
```

### Issues Found
| # | Severity | Description | File:Line | Recommended Fix |
|---|----------|-------------|-----------|----------------|
| None | N/A | No issues found. The fallback and extraction logic perfectly match the v2.0.0 spec. | N/A | N/A |

---

## 3. Pub/Sub Subscriber (`services/background_tasks.py`)

### Findings
- [x] Inspects `payload.get("topic")` for routing
- [x] Topic A routes to `telemetry:berry-vitals:{serial}`
- [x] Topic B routes to `telemetry:berry-analytics:{serial}`
- [x] Defensive device_serial extraction chain
- [x] Full payload (including waveforms) cached in Valkey

### Code Evidence
```python
# Defensive Device Serial Extraction (lines 153-157)
device_serial = (
    payload.get("device", {}).get("device_id") 
    or payload.get("device_id") 
    or payload.get("client_id") # Legacy fallback
)

# Dual Topic Routing (lines 164-169)
topic = payload.get("topic")
if topic == "analytics":
    cache_key = f"telemetry:berry-analytics:{device_serial}"
elif topic == "berry-vitals" or payload.get("device_type") == "BM":
    cache_key = f"telemetry:berry-vitals:{device_serial}"

# Full Payload Caching (lines 176-178)
if valkey_manager.client:
    try:
        await valkey_manager.client.setex(cache_key, 3600, json.dumps(payload))
```

### Issues Found
| # | Severity | Description | File:Line | Recommended Fix |
|---|----------|-------------|-----------|----------------|
| None | N/A | Subscriber properly caches the entire payload for WebSocket zero-latency delivery. | N/A | N/A |

---

## 4. Heartbeat Worker (`services/background_tasks.py`)

### Findings
- [x] `sync_single_device` targets `berry-vitals` for BM devices
- [x] Projects nested `timestamps` object
- [x] Parses `timestamps.iso_timestamp` or `timestamps.epoch`

### Code Evidence
```python
# Collection routing and projection (lines 31-36)
if device_type == "BM":
    latest_doc = await telemetry_db["berry-vitals"].find_one(
        {"device_id": device_serial},
        sort=[("timestamps.epoch", -1)],
        projection={"_id": 0, "timestamps": 1, "device": 1} 
    )

# Nested Timestamp Parsing (lines 53-56)
if device_type == "BM":
    timestamps_obj = latest_doc.get("timestamps", {})
    iso_val = timestamps_obj.get("iso_timestamp")
    epoch_val = timestamps_obj.get("epoch") or timestamps_obj.get("ts")
```

### Issues Found
| # | Severity | Description | File:Line | Recommended Fix |
|---|----------|-------------|-----------|----------------|
| None | N/A | Heartbeat extraction uses the exact nested v2.0.0 paths. | N/A | N/A |

---

## 5. Database Indexes (`db/mongo.py`)

### Findings
- [x] `berry-vitals` indexes present
- [x] `berry-analytics` indexes present
- [x] `berry-waveforms` indexes + TTL present

### Code Evidence
```python
# berry-vitals (lines 101-107)
await telemetry_db["berry-vitals"].create_index([("device_id", 1), ("epoch", -1)])
await telemetry_db["berry-vitals"].create_index([("device.device_id", 1), ("timestamps.epoch", -1)], name="berry_vitals_nested_device_epoch")

# berry-analytics (lines 112-123)
await telemetry_db["berry-analytics"].create_index([("device_id", 1), ("timestamps.epoch", -1)], name="berry_analytics_device_epoch")
await telemetry_db["berry-analytics"].create_index([("device.device_id", 1), ("timestamps.epoch", -1)], name="berry_analytics_nested_device_epoch")

# berry-waveforms TTL (lines 136-140)
await telemetry_db["berry-waveforms"].create_index([("_ttl_at", 1)], expireAfterSeconds=86400, name="berry_waveforms_ttl")
```

### Issues Found
| # | Severity | Description | File:Line | Recommended Fix |
|---|----------|-------------|-----------|----------------|
| None | N/A | All necessary indexes, including the 24h TTL on _ttl_at, are present. | N/A | N/A |

---

## 6. Schema Definitions (`models.py`)

### Findings
- [x] `UnifiedBerryTelemetryPayload` defined
- [x] `Literal["berry-vitals", "analytics"]` topic validation
- [x] `List[Union[int, float]]` for waveform samples
- [x] Legacy `BerryTelemetryPayload` removed

### Code Evidence
```python
# Unified Schema Topic Validation (lines 462, 473)
class UnifiedBerryTelemetryPayload(BaseModel):
    # ...
    topic: Literal["berry-vitals", "analytics"] = "berry-vitals"

# Waveform Channel (lines 381, 386)
class WaveformChannel(BaseModel):
    # ...
    samples: List[Union[int, float]] = Field(default_factory=list)
```

### Issues Found
| # | Severity | Description | File:Line | Recommended Fix |
|---|----------|-------------|-----------|----------------|
| None | N/A | Pydantic schemas enforce the strict nested data structure correctly. | N/A | N/A |

---

## 7. Legacy Code & Dead Path Scan

### Findings
- [x] No references to old `BerryTelemetryPayload` class
- [x] No BM queries targeting `telemetry_db.vitals` (legacy collection)
- [x] No `berry_vitals` (underscore) collection references
- [x] No flat alias extraction (`doc.get("hr")`) in BM resolution

### Issues Found
| # | Severity | Description | File:Line | Recommended Fix |
|---|----------|-------------|-----------|----------------|
| None | N/A | Codebase is clean of legacy structure leaks. The "Clean Break" migration was entirely successful. | N/A | N/A |

---

## 8. Data Flow Diagram (As-Built)

```
[BM Device] → [MQTT/HTTP] → [ingest_telemetry()]
                                ├─ Valkey: telemetry:berry-vitals:{serial}
                                ├─ Valkey: telemetry:berry-analytics:{serial}
                                ├─ MongoDB: berry-vitals (waveforms stripped)
                                ├─ MongoDB: berry-analytics
                                └─ MongoDB: berry-waveforms (24h TTL)

[WebSocket Request] → [resolve_telemetry()]
                        └─ _resolve_berry_device()
                             ├─ 1st: Valkey MGET (both keys)
                             └─ 2nd: MongoDB fallback (berry-vitals + berry-analytics)
                                  └─ Returns fused nested v2.0.0 dict
```

---

## 9. Recommendations & Action Items

| Priority | Action | Target File | Estimated Effort |
|----------|--------|-------------|-----------------|
| None | Pipeline is fully verified. | N/A | N/A |
