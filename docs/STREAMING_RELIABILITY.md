# Dashboard streaming reliability

This implements dashboard changes for findings F01-F17 from the 9 November 2026
pipeline report. Coordinate deployment with the device and bridge changes.

1. Configure backend/.env.example using actual endpoints and credentials.
   BERRY_MONGO_URI and SLEEP_MONGO_URI may be independent of MONGO_URL
   (the assignment database). Berry DB must match the bridge's berry_data name.
   For host access to bridge Compose, Valkey ports are 6380/6381 and Mongo 27018.
   Clients inside the Compose network use service DNS and internal ports.
2. Match the Berry/Sleep Valkey channels and streams to the bridge. Plaintext is
   the private Compose default; TLS and CA settings must match actual servers.
   Use a stable, distinct TELEMETRY_CONSUMER_ID per dashboard replica.
3. Register each monitor's physical monitor_id and optional gateway_id; assign
   the actual patient. Assignments may pin telemetry_session_id. Failed lookup
   and mismatched patient/session telemetry are unavailable, never substituted
   with a hardcoded Pi or another patient's cache.
4. Deploy readers before enabling TELEMETRY_WIRE_VERSION=3 on the Pi. Mongo
   split records are exact event pairs. Snapshot fallback is read-only and never
   inserts historical waveform samples into the live cache. Analytics must
   match the monitor, patient, session and epoch and pass age/causality checks.
5. Inspect GET /health/telemetry for both domain endpoints, database pings, index
   readiness, cursors, retries, rejected events and retention gaps. Equivalent
   indexes are accepted; incompatible TTL/unique/partial specs require an
   explicit migration. No automatic data migration accompanies this patch.

The subscribers use replayable Valkey streams instead of lossy Pub/Sub reads.
Viewer sends are ordered and bounded; slow clients close with 1013. Reconnect
and polling cursors recover up to 256 recent Berry events (ten-minute window),
with explicit truncation. Browser consumers process each accepted range once,
even if React batches replay renders. Waveform history deduplicates sequences;
live canvas playback is bounded to two seconds and declares gaps/trimming.
Polling has deadlines, no overlapping requests, and periodic WebSocket recovery.
Patient changes reset histories, dedupe state and cursors.

Acquisition freshness uses source observations independently of transport
heartbeats and the other device's traffic. Unknown lead/probe status is shown as
unknown; no manufacturer status bits have been guessed.

## Regression tests

Install backend/requirements.txt plus backend/requirements-test.txt, then run:

    python -m pytest tests/test_pipeline_reliability.py -q

In frontend:

    npm test -- --watchAll=false --runInBand --no-cache
    npm run build

The backend tests use fake stores; no live patient database or broker is used.
See the device repository's docs/STREAMING_V3_ROLLOUT.md for the complete
finding-to-change map, delivery contracts and hardware qualification boundary.
