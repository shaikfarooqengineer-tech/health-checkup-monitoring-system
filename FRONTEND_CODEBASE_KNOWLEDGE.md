
## Phase 17: Ghost Data Paradox & WebSocket Live State
- The UI stuck on Device Offline / Data Stale was not a frontend state machine bug, but an accurate reflection of the backend receiving invalid MQTT payloads and serving a static stale snapshot from MongoDB (berry_berry_vitals).
- Once valid MQTT payloads with qos are provided, the WebSocket streams them correctly, bmAdvancing transitions to true, and the UI reliably transitions to Live.
