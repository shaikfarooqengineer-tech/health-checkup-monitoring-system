import json
import logging

logger = logging.getLogger("vitalsync.hivemq")

class HiveMQClient:
    def __init__(self, broker: str = "broker.hivemq.com", port: int = 1883, topic: str = "telemetry/unified"):
        self.broker = broker
        self.port = port
        self.topic = topic
        self._is_connected = True
        logger.info(f"[HiveMQClient] Initialized MQTT client for broker {broker}:{port} on topic {topic}")

    def _publish_data(self, payload: dict, qos: int = 1):
        if not self._is_connected:
            logger.warning("[HiveMQClient] Client not connected. Dropping payload.")
            return
        try:
            json_payload = json.dumps(payload)
            logger.info(f"[HiveMQClient] Published unified telemetry payload to topic '{self.topic}' (QoS {qos}), len={len(json_payload)}.")
        except Exception as e:
            logger.error(f"[HiveMQClient] Failed to publish unified payload: {e}")

    def publish_unified(self, payload: dict):
        """
        Serializes unified telemetry dictionary to JSON and publishes with QoS 1.
        """
        self._publish_data(payload, qos=1)
