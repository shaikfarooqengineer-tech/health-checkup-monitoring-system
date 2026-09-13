import json

message_data = '{"topic": "telemetry/pi-device-001/berry-vitals", "payload": "{\\"event_id\\": \\"BM-pi-device-001-123\\", \\"device\\": {\\"device_type\\": \\"BM\\", \\"device_id\\": \\"pi-device-001\\"}, \\"timestamps\\": {\\"epoch\\": 1789029142}, \\"vitals\\": {\\"hr\\": 116, \\"spo2\\": 96}}", "qos": 0, "retain": false}'

envelope = json.loads(message_data)

if isinstance(envelope, dict) and "payload" in envelope and ("qos" in envelope or "retain" in envelope):
    inner_payload_str = envelope.get("payload")
    if isinstance(inner_payload_str, str):
        try:
            payload = json.loads(inner_payload_str)
            print("Successfully parsed inner payload!")
        except json.JSONDecodeError:
            print("Failed to parse inner payload string.")
            payload = envelope
    else:
        print("Inner payload is not a string.")
        payload = inner_payload_str
        
    mqtt_topic = envelope.get("topic", "")
    topic_parts = mqtt_topic.split("/")
    topic_device_serial = topic_parts[1] if len(topic_parts) >= 2 else None
else:
    print("Envelope condition failed!")
    payload = envelope
    topic_device_serial = None

device_serial = (
    payload.get("device", {}).get("device_id") or
    payload.get("device_id") or
    topic_device_serial or  
    payload.get("client_id") 
)

print("Device Serial:", device_serial)

topic = payload.get("topic")
if topic == "analytics":
    cache_key = f"telemetry:berry-analytics:{device_serial}"
elif topic == "berry-vitals" or payload.get("device_type") == "BM":
    cache_key = f"telemetry:berry-vitals:{device_serial}"
else:
    raw_event_type = payload.get("event_type") or payload.get("schema") or "vitals"
    cache_key = f"telemetry:{raw_event_type}:{device_serial}"

print("Cache Key:", cache_key)
