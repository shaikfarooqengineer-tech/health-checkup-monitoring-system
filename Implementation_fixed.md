# Phase 17 Addendum: Real-time Telemetry WebSocket Data Stale Fixes

## 🎯 Objectives
Resolve the issue where the frontend displays "Data Stale", "Device Offline", and "Last Telemetry: 41m ago" even when the Valkey Pub/Sub cache is correctly receiving and updating 1Hz telemetry.

## 🛠️ Root Cause Analysis

### 1. The Backend Partial Cache-Miss Trap
In `backend/services/telemetry_service.py` (`_resolve_berry_device`), the logic forced `source = "database"` anytime *either* `vitals_doc` or `analytics_doc` was missing from the Valkey cache and fetched from MongoDB.
Since `analytics` is event-driven, its cache routinely expires. The backend was pulling `vitals` from the live Valkey cache and `analytics` from Mongo, but marking the **entire stream** as `"database"`.
The frontend `useTelemetryProcessor.js` strictly checks `if (newDoc.source !== "live") { return; }`, so it discarded every 1Hz vital packet that had a `"database"` source, causing the UI to freeze at the last fully cached packet (e.g., 41m ago).

### 2. The Frontend Epoch Guard Rejecting Status Updates
In `frontend/src/features/patientMonitor/hooks/useConnectionManager.js` (`isFrameAdvancing`), the epoch guard enforced a strict `>` check.
When a device goes offline, the backend evaluates `is_online = False` based on the difference between the current time and `max_epoch`. It then broadcasts this state update using the **same** `epoch` as the last received frame.
Because `epoch > prevEpochs` evaluated to `false`, the frontend discarded the backend's `is_online: False` state update entirely. The frontend was therefore unaware the device went offline from the backend's perspective and only transitioned to "Data Stale" due to its own local watchdog.

## ✅ Fixes Implemented

1. **Backend Source Calculation (`backend/services/telemetry_service.py`)**
   - Updated `_resolve_berry_device` to track `vitals_was_missing` and `analytics_was_missing`.
   - Now, `source` is only forced to `"database"` if **both** documents were fetched from MongoDB. A partial hit (where 1Hz vitals are still coming from Valkey) preserves the `"live"` source status, ensuring the frontend accepts the data.

2. **Frontend Epoch Guard (`frontend/src/features/patientMonitor/hooks/useConnectionManager.js`)**
   - Changed the `isFrameAdvancing` checks from strictly greater than (`>`) to greater than or equal to (`>=`).
   - This allows frames with identical epochs to pass through if they contain critical state updates (like `is_online: False` or newly triggered backend alarms) without breaking the deduplication logic (which is handled safely in `useTelemetryProcessor.js`).

## 🧪 Verification
The `test_resolver.py` scratch test confirmed that partial cache misses now correctly preserve `source: live`. The UI will now consistently stream 1Hz vitals even when analytics data falls back to MongoDB.
