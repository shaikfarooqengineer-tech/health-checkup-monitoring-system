import json
import logging
from typing import Any

logger = logging.getLogger("vitalsync.bridge")

class MqttValkeyBridge:
    def __init__(self, valkey_client: Any = None):
        self.valkey_client = valkey_client
        logger.info("[MqttValkeyBridge] Bridge initialized.")

    def _on_message(self, topic: str, raw_payload: bytes):
        try:
            payload = json.loads(raw_payload.decode("utf-8"))
        except Exception as e:
            logger.error(f"[MqttValkeyBridge] Failed to parse JSON message from topic {topic}: {e}")
            return

        # Phase 3.3 Check: Unified telemetry schema validation
        if payload.get("_schema_name") == "oltmed-unified-telemetry":
            if self.valkey_client and hasattr(self.valkey_client, "publish_unified"):
                self.valkey_client.publish_unified(payload)
            else:
                logger.warning("[MqttValkeyBridge] Valkey client not configured or missing publish_unified.")
        else:
            logger.debug(f"[MqttValkeyBridge] Ignored non-unified legacy message schema: {payload.get('_schema_name')}")
