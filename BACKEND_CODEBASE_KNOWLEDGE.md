
## Phase 17: Ghost Data Paradox & Collection Naming Fix
- The simulator unified-monitoring-backend had a bug writing Berry events to berry_berry_vitals instead of berry-vitals. Patched writer.py.
- Valkey pub/sub listener requires strict envelope wrappers (qos or retain). Missing this drops the payload and triggers MongoDB rehydration logic (the Ghost Data Paradox).
