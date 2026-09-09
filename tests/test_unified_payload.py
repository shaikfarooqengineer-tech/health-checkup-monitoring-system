import sys
import time
import unittest
from pathlib import Path

src_dir = Path(__file__).resolve().parent.parent / "src"
if str(src_dir) not in sys.path:
    sys.path.insert(0, str(src_dir))

from core.telemetry_aggregator import TelemetryAggregator
from core.valkey_client import ValkeyClient
from core.hivemq_client import HiveMQClient
from core.grpc_client import GrpcClient
from ui.cli import CLIInterface
from ui.gui import GUIInterface

class TestUnifiedPayloadArchitecture(unittest.TestCase):
    def setUp(self):
        self.aggregator = TelemetryAggregator(device_id="DEV-BERRY-TEST", patient_id="PAT-TEST", patient_age=45)
        self.valkey_client = ValkeyClient()
        self.hivemq_client = HiveMQClient()
        self.grpc_client = GrpcClient()

    def test_aggregator_ingestion_and_freshness(self):
        # Ingest vitals
        self.aggregator.ingest_ecg_params(hr=75, rr=16)
        self.aggregator.ingest_spo2_params(spo2=98, pr=75)
        self.aggregator.ingest_temp(temp=36.8)
        self.aggregator.ingest_nibp(sys=120, dia=80, mean=93)
        self.aggregator.ingest_ecg_wave(128)
        self.aggregator.ingest_spo2_wave(64)
        self.aggregator.ingest_clinical_analytics(ri_state="STABLE", hr_status="NORMAL")

        payload = self.aggregator.get_unified_payload()

        self.assertEqual(payload["_schema_name"], "oltmed-unified-telemetry")
        self.assertEqual(payload["vitals"]["hr"], 75)
        self.assertEqual(payload["vitals"]["spo2"], 98)
        self.assertIn("hr_age_sec", payload["signal_quality"]["data_freshness"])
        self.assertEqual(payload["patient"]["thresholds"]["hr_bradycardia"], 60)
        self.assertEqual(len(payload["waveforms"]["ecg"]["samples"]), 1)

    def test_sequence_reset(self):
        self.aggregator.ingest_ecg_wave(100)
        payload1 = self.aggregator.get_unified_payload()
        self.assertGreater(payload1["event_sequence"], 0)

        self.aggregator.reset_sequences()
        payload2 = self.aggregator.get_unified_payload()
        self.assertEqual(payload2["event_sequence"], 1)

    def test_grpc_client_none_handling(self):
        # Test payload with missing/None vitals to ensure Directive 2 strict None checks work
        payload = self.aggregator.get_unified_payload()
        payload["vitals"]["hr"] = None
        proto_msg = self.grpc_client._map_dict_to_proto(payload)
        self.assertIsNotNone(proto_msg)
        # hr should not be set or raise TypeError
        self.assertEqual(proto_msg.vitals.hr, 0)

    def test_transport_clients(self):
        payload = self.aggregator.get_unified_payload()
        # Ensure publish_unified runs without exceptions
        self.valkey_client.publish_unified(payload)
        self.hivemq_client.publish_unified(payload)

if __name__ == "__main__":
    unittest.main()
