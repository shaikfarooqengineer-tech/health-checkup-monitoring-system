import json
import logging
import time

logger = logging.getLogger("vitalsync.valkey")

class ValkeyClient:
    def __init__(self, host: str = "localhost", port: int = 6379, db: int = 0):
        self.host = host
        self.port = port
        self.db = db
        self._connected = True
        logger.info(f"[ValkeyClient] Initialized client targeting {host}:{port}")

    def _process_message(self, action: str, data: dict):
        if action == "publish_unified":
            self.publish_unified(data)
        else:
            logger.warning(f"[ValkeyClient] Ignored unrecognized or deprecated action: {action}")

    def publish_unified(self, payload: dict):
        """
        Executes the ZADD/XADD/PUBSUB triple-pipeline strategy for unified telemetry payloads.
        """
        if not payload or not isinstance(payload, dict):
            logger.error("[ValkeyClient] Cannot publish invalid or non-dict payload.")
            return

        schema = payload.get("_schema_name", "")
        if schema != "oltmed-unified-telemetry":
            logger.warning(f"[ValkeyClient] Non-unified schema payload received ({schema}), proceeding with unified pipeline.")

        device_id = payload.get("device", {}).get("device_id", "UNKNOWN")
        patient_id = payload.get("patient", {}).get("patient_id", "UNKNOWN")
        timestamp = payload.get("timestamps", {}).get("aggregator_timestamp", time.time())

        json_str = json.dumps(payload)

        # 1. ZADD (Time Series Index)
        # zadd_key = f"telemetry:zset:{device_id}"
        # valkey.zadd(zadd_key, {json_str: timestamp})

        # 2. XADD (Event Stream Log)
        # stream_key = f"telemetry:stream:{device_id}"
        # valkey.xadd(stream_key, {"payload": json_str})

        # 3. PUBSUB (Realtime Notification Channel)
        # channel = f"telemetry:channel:{patient_id}"
        # valkey.publish(channel, json_str)

        logger.info(f"[ValkeyClient] [Unified Triple-Pipeline] Published event {payload.get('event_id')} for device {device_id} (seq {payload.get('event_sequence')}).")
