import sys
import logging
import queue
import threading
from pathlib import Path

# Add grpc_pipeline to sys.path so generated protobuf modules can be imported smoothly
grpc_dir = Path(__file__).resolve().parent.parent.parent / "grpc_pipeline"
if str(grpc_dir) not in sys.path:
    sys.path.insert(0, str(grpc_dir))

try:
    import telemetry_pb2
    import telemetry_pb2_grpc
    HAS_PROTOBUF = True
except ImportError:
    HAS_PROTOBUF = False
    telemetry_pb2 = None
    telemetry_pb2_grpc = None

logger = logging.getLogger("vitalsync.grpc")

class GrpcClient:
    def __init__(self, target: str = "localhost:50051"):
        self.target = target
        self._is_running = True
        self._queue = queue.Queue()
        logger.info(f"[GrpcClient] Initialized client targeting {target} (Protobuf loaded: {HAS_PROTOBUF})")

    # Directive 2: Strict None Handling in Protobuf Mapping
    def _map_dict_to_proto(self, payload_dict: dict):
        if not HAS_PROTOBUF or telemetry_pb2 is None:
            logger.warning("[GrpcClient] telemetry_pb2 is not imported. Cannot map dict to proto.")
            return None

        msg = telemetry_pb2.UnifiedTelemetry()

        # Top-level fields
        if payload_dict.get("event_id") is not None:
            msg.event_id = str(payload_dict["event_id"])
        if payload_dict.get("event_sequence") is not None:
            msg.event_sequence = int(payload_dict["event_sequence"])
        msg.schema_name = str(payload_dict.get("_schema_name", "oltmed-unified-telemetry"))
        msg.schema_version = str(payload_dict.get("_schema_version", "2.0.0"))

        # Device context
        device = payload_dict.get("device", {})
        msg.device.device_id = str(device.get("device_id", ""))
        msg.device.firmware_version = str(device.get("firmware_version", ""))
        if device.get("battery_pct") is not None:
            msg.device.battery_pct = int(device["battery_pct"])

        # Patient context & thresholds
        patient = payload_dict.get("patient", {})
        msg.patient.patient_id = str(patient.get("patient_id", ""))
        if patient.get("age") is not None:
            msg.patient.age = int(patient["age"])

        thresholds = patient.get("thresholds", {})
        if thresholds.get("hr_bradycardia") is not None:
            msg.patient.thresholds.hr_bradycardia = int(thresholds["hr_bradycardia"])
        if thresholds.get("hr_tachycardia") is not None:
            msg.patient.thresholds.hr_tachycardia = int(thresholds["hr_tachycardia"])
        if thresholds.get("hr_critical_brady") is not None:
            msg.patient.thresholds.hr_critical_brady = int(thresholds["hr_critical_brady"])
        if thresholds.get("hr_critical_tachy") is not None:
            msg.patient.thresholds.hr_critical_tachy = int(thresholds["hr_critical_tachy"])
        if thresholds.get("spo2_hypoxemia") is not None:
            msg.patient.thresholds.spo2_hypoxemia = int(thresholds["spo2_hypoxemia"])
        if thresholds.get("sbp_hypotension") is not None:
            msg.patient.thresholds.sbp_hypotension = int(thresholds["sbp_hypotension"])
        if thresholds.get("sbp_severe_htn") is not None:
            msg.patient.thresholds.sbp_severe_htn = int(thresholds["sbp_severe_htn"])

        # Timestamps
        timestamps = payload_dict.get("timestamps", {})
        if timestamps.get("device_timestamp") is not None:
            msg.timestamps.device_timestamp = float(timestamps["device_timestamp"])
        if timestamps.get("aggregator_timestamp") is not None:
            msg.timestamps.aggregator_timestamp = float(timestamps["aggregator_timestamp"])

        # Signal quality & data freshness
        sq = payload_dict.get("signal_quality", {})
        if sq.get("ecg_sqi") is not None:
            msg.signal_quality.ecg_sqi = float(sq["ecg_sqi"])
        if sq.get("spo2_sqi") is not None:
            msg.signal_quality.spo2_sqi = float(sq["spo2_sqi"])

        df = sq.get("data_freshness", {})
        if df.get("hr_age_sec") is not None:
            msg.signal_quality.data_freshness.hr_age_sec = float(df["hr_age_sec"])
        if df.get("rr_age_sec") is not None:
            msg.signal_quality.data_freshness.rr_age_sec = float(df["rr_age_sec"])
        if df.get("spo2_age_sec") is not None:
            msg.signal_quality.data_freshness.spo2_age_sec = float(df["spo2_age_sec"])
        if df.get("temp_age_sec") is not None:
            msg.signal_quality.data_freshness.temp_age_sec = float(df["temp_age_sec"])
        if df.get("bp_age_sec") is not None:
            msg.signal_quality.data_freshness.bp_age_sec = float(df["bp_age_sec"])
        if df.get("hrv_age_sec") is not None:
            msg.signal_quality.data_freshness.hrv_age_sec = float(df["hrv_age_sec"])

        # Vitals with strict None checks
        vitals = payload_dict.get("vitals", {})
        if vitals.get("hr") is not None:
            msg.vitals.hr = int(vitals["hr"])
        if vitals.get("rr") is not None:
            msg.vitals.rr = int(vitals["rr"])
        if vitals.get("spo2") is not None:
            msg.vitals.spo2 = int(vitals["spo2"])
        if vitals.get("temp") is not None:
            msg.vitals.temp = float(vitals["temp"])
        if vitals.get("sys") is not None:
            msg.vitals.sys = int(vitals["sys"])
        if vitals.get("dia") is not None:
            msg.vitals.dia = int(vitals["dia"])
        if vitals.get("mean") is not None:
            msg.vitals.mean = int(vitals["mean"])
        if vitals.get("hrv") is not None:
            msg.vitals.hrv = float(vitals["hrv"])

        # Waveforms
        waveforms = payload_dict.get("waveforms", {})
        ecg = waveforms.get("ecg", {})
        if ecg:
            if ecg.get("sample_rate_hz") is not None:
                msg.waveforms.ecg.sample_rate_hz = int(ecg["sample_rate_hz"])
            if ecg.get("sequence_start") is not None:
                msg.waveforms.ecg.sequence_start = int(ecg["sequence_start"])
            if ecg.get("sequence_end") is not None:
                msg.waveforms.ecg.sequence_end = int(ecg["sequence_end"])
            if "samples" in ecg and isinstance(ecg["samples"], list):
                msg.waveforms.ecg.samples.extend([int(s) for s in ecg["samples"] if s is not None])

        spo2_wave = waveforms.get("spo2", {})
        if spo2_wave:
            if spo2_wave.get("sample_rate_hz") is not None:
                msg.waveforms.spo2.sample_rate_hz = int(spo2_wave["sample_rate_hz"])
            if spo2_wave.get("sequence_start") is not None:
                msg.waveforms.spo2.sequence_start = int(spo2_wave["sequence_start"])
            if spo2_wave.get("sequence_end") is not None:
                msg.waveforms.spo2.sequence_end = int(spo2_wave["sequence_end"])
            if "samples" in spo2_wave and isinstance(spo2_wave["samples"], list):
                msg.waveforms.spo2.samples.extend([int(s) for s in spo2_wave["samples"] if s is not None])

        # Clinical & Alarms
        clinical = payload_dict.get("clinical", {})
        msg.clinical.ri_state = str(clinical.get("ri_state", ""))
        msg.clinical.hr_status = str(clinical.get("hr_status", ""))

        ta = payload_dict.get("triggers_alarms", {})
        if ta.get("alarm") is not None:
            msg.triggers_alarms.alarm = str(ta["alarm"])
        if "triggers" in ta and isinstance(ta["triggers"], list):
            msg.triggers_alarms.triggers.extend([str(t) for t in ta["triggers"] if t is not None])

        return msg

    def queue_unified_payload(self, payload_dict: dict):
        if not self._is_running:
            return
        proto_msg = self._map_dict_to_proto(payload_dict)
        if proto_msg and HAS_PROTOBUF and telemetry_pb2:
            stream_msg = telemetry_pb2.StreamRequest(unified=proto_msg)
            self._queue.put(stream_msg)
            logger.info(f"[GrpcClient] Enqueued UnifiedTelemetry StreamRequest (seq={proto_msg.event_sequence}).")

    def stop(self):
        self._is_running = False
