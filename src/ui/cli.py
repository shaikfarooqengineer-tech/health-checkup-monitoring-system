import time
import logging
import threading
import sys
from pathlib import Path

src_dir = Path(__file__).resolve().parent.parent
if str(src_dir) not in sys.path:
    sys.path.insert(0, str(src_dir))

from core.telemetry_aggregator import TelemetryAggregator

logger = logging.getLogger("vitalsync.cli")

class CLIInterface:
    def __init__(self, aggregator: TelemetryAggregator = None, grpc_client=None, hivemq_client=None):
        self.aggregator = aggregator or TelemetryAggregator()
        self.grpc_client = grpc_client
        self.hivemq_client = hivemq_client
        self.demo_mode = False
        self.connected = False
        self._running = True

    def _safe_on_connected(self):
        self.connected = True
        self.aggregator.reset_sequences()
        logger.info("[CLI] Connected to telemetry broker. Sequences reset.")

    def _safe_on_disconnected(self):
        self.connected = False
        self.aggregator.reset_sequences()
        logger.info("[CLI] Disconnected from telemetry broker. Sequences reset.")

    def toggle_demo_mode(self, enabled: bool = None):
        if enabled is None:
            self.demo_mode = not self.demo_mode
        else:
            self.demo_mode = enabled
        self.aggregator.reset_sequences()
        logger.info(f"[CLI] Demo mode set to {self.demo_mode}. Sequences reset.")

    # 2.1 Sensor Callbacks Rewired
    def on_ecg_wave_received(self, val: int):
        self.aggregator.ingest_ecg_wave(val)

    def on_spo2_wave_received(self, val: int):
        self.aggregator.ingest_spo2_wave(val)

    def on_ecg_received(self, hr: int, rr: int, status: str = "OK"):
        self.aggregator.ingest_ecg_params(hr=hr, rr=rr, status=status)

    def on_spo2_received(self, spo2: int, pr: int, status: str = "OK"):
        self.aggregator.ingest_spo2_params(spo2=spo2, pr=pr, status=status)

    def on_temp_received(self, temp: float):
        self.aggregator.ingest_temp(temp=temp)

    def on_nibp_received(self, sys: int, dia: int, mean: int = None):
        self.aggregator.ingest_nibp(sys=sys, dia=dia, mean=mean)

    # 2.2 Inference Pipeline Rewired
    def _run_inference_pipeline(self, hrv_result=None, news2_result=None, fusion_result=None, ri_state=None, hr_status=None, alarm=None, triggers=None):
        self.aggregator.ingest_clinical_analytics(
            hrv_result=hrv_result,
            news2_result=news2_result,
            fusion_result=fusion_result,
            ri_state=ri_state,
            hr_status=hr_status,
            alarm=alarm,
            triggers=triggers
        )

    # 2.3 Background Loop (Legacy publish loops eliminated)
    def _background_loop(self):
        while self._running:
            now = time.time()
            # Periodically emit unified payload via HiveMQ / gRPC if available
            payload = self.aggregator.get_unified_payload()
            if self.hivemq_client and hasattr(self.hivemq_client, "publish_unified"):
                self.hivemq_client.publish_unified(payload)
            if self.grpc_client and hasattr(self.grpc_client, "queue_unified_payload"):
                self.grpc_client.queue_unified_payload(payload)
            time.sleep(1.0)

    def stop(self):
        self._running = False
