import time
import logging
import threading
import uuid
import sys
from pathlib import Path

# Ensure src path is in sys.path if imported directly
src_dir = Path(__file__).resolve().parent.parent
if str(src_dir) not in sys.path:
    sys.path.insert(0, str(src_dir))

try:
    from config import get_hr_thresholds
except ImportError:
    def get_hr_thresholds(patient_age: int = 45):
        return 60, 100, 40, 120

logger = logging.getLogger("vitalsync.aggregator")

class TelemetryAggregator:
    def __init__(self, device_id: str = "DEV-BERRY-001", patient_id: str = "PAT-001", patient_age: int = 45):
        self._lock = threading.Lock()
        self.device_id = device_id
        self.patient_id = patient_id
        self._patient_age = patient_age

        self._latest_vitals = {
            'hr': None,
            'rr': None,
            'spo2': None,
            'temp': None,
            'sys': None,
            'dia': None,
            'mean': None,
            'hrv': None
        }

        # 1.1 Track Ingestion Timestamps for data_freshness (Gap 2)
        self._latest_vitals_timestamps = {
            'hr': 0.0,
            'rr': 0.0,
            'spo2': 0.0,
            'temp': 0.0,
            'sys': 0.0,
            'dia': 0.0,
            'hrv': 0.0
        }

        self._latest_signal_quality = {
            'ecg_sqi': 1.0,
            'spo2_sqi': 1.0,
            'data_freshness': {}
        }

        self._latest_clinical = {
            'hrv': {},
            'news2': {},
            'fusion': {},
            'ri_state': 'STABLE',
            'hr_status': 'NORMAL'
        }

        self._latest_triggers_alarms = {
            'alarm': None,
            'triggers': []
        }

        self._event_sequence = 0
        self._ecg_sequence = 0
        self._spo2_sequence = 0
        self._ecg_wave_buffer = []
        self._spo2_wave_buffer = []

    def ingest_ecg_params(self, hr=None, rr=None, status=None):
        with self._lock:
            now = time.time()
            if hr is not None and hr > 0:
                self._latest_vitals['hr'] = hr
                self._latest_vitals_timestamps['hr'] = now
            if rr is not None and rr > 0:
                self._latest_vitals['rr'] = rr
                self._latest_vitals_timestamps['rr'] = now

    def ingest_spo2_params(self, spo2=None, pr=None, status=None):
        with self._lock:
            now = time.time()
            if spo2 is not None and spo2 > 0:
                self._latest_vitals['spo2'] = spo2
                self._latest_vitals_timestamps['spo2'] = now
            if pr is not None and pr > 0 and self._latest_vitals['hr'] is None:
                self._latest_vitals['hr'] = pr
                self._latest_vitals_timestamps['hr'] = now

    def ingest_temp(self, temp=None):
        with self._lock:
            now = time.time()
            if temp is not None and temp > 0:
                self._latest_vitals['temp'] = temp
                self._latest_vitals_timestamps['temp'] = now

    def ingest_nibp(self, sys=None, dia=None, mean=None):
        with self._lock:
            now = time.time()
            if sys is not None and sys > 0:
                self._latest_vitals['sys'] = sys
                self._latest_vitals_timestamps['sys'] = now
            if dia is not None and dia > 0:
                self._latest_vitals['dia'] = dia
                self._latest_vitals_timestamps['dia'] = now
            if mean is not None and mean > 0:
                self._latest_vitals['mean'] = mean

    def ingest_ecg_wave(self, val: int):
        with self._lock:
            self._ecg_wave_buffer.append(val)

    def ingest_spo2_wave(self, val: int):
        with self._lock:
            self._spo2_wave_buffer.append(val)

    def ingest_clinical_analytics(self, hrv_result=None, news2_result=None, fusion_result=None, ri_state=None, hr_status=None, alarm=None, triggers=None):
        with self._lock:
            now = time.time()
            if hrv_result:
                self._latest_clinical['hrv'] = hrv_result
                if isinstance(hrv_result, dict) and 'sdnn' in hrv_result:
                    self._latest_vitals['hrv'] = hrv_result.get('sdnn')
                    self._latest_vitals_timestamps['hrv'] = now
            if news2_result:
                self._latest_clinical['news2'] = news2_result
            if fusion_result:
                self._latest_clinical['fusion'] = fusion_result
            if ri_state:
                self._latest_clinical['ri_state'] = ri_state
            if hr_status:
                self._latest_clinical['hr_status'] = hr_status
            if alarm:
                self._latest_triggers_alarms['alarm'] = alarm
            if triggers is not None:
                self._latest_triggers_alarms['triggers'] = triggers

    # 1.3 Sequence Reset Policy (Gap 4)
    def reset_sequences(self):
        """Resets all sequence counters and clears buffers on reconnect/demo toggle."""
        with self._lock:
            self._event_sequence = 0
            self._ecg_sequence = 0
            self._spo2_sequence = 0
            self._ecg_wave_buffer.clear()
            self._spo2_wave_buffer.clear()
            logger.info("[Aggregator] Sequences and buffers reset to 0.")

    # 1.2 Inject Dynamic data_freshness & Patient Thresholds (Gaps 2 & 3)
    def _build_payload(self):
        with self._lock:
            now = time.time()
            self._event_sequence += 1

            # 1. Calculate Data Freshness
            data_freshness = {}
            for vital_key, ts in self._latest_vitals_timestamps.items():
                if ts > 0:
                    age_sec = round(now - ts, 2)
                    schema_key = 'bp' if vital_key in ['sys', 'dia', 'mean'] else vital_key
                    data_freshness[f"{schema_key}_age_sec"] = age_sec
            self._latest_signal_quality['data_freshness'] = data_freshness

            # 2. Inject Patient Thresholds
            brady, tachy, crit_brady, crit_tachy = get_hr_thresholds(self._patient_age)
            patient_thresholds = {
                "hr_bradycardia": brady, "hr_tachycardia": tachy,
                "hr_critical_brady": crit_brady, "hr_critical_tachy": crit_tachy,
                "spo2_hypoxemia": 94, "sbp_hypotension": 90, "sbp_severe_htn": 180
            }

            # Waveform snapshot
            ecg_samples = list(self._ecg_wave_buffer)
            spo2_samples = list(self._spo2_wave_buffer)
            self._ecg_wave_buffer.clear()
            self._spo2_wave_buffer.clear()

            ecg_seq_start = self._ecg_sequence
            self._ecg_sequence += len(ecg_samples)
            ecg_seq_end = max(0, self._ecg_sequence - 1) if ecg_samples else ecg_seq_start

            spo2_seq_start = self._spo2_sequence
            self._spo2_sequence += len(spo2_samples)
            spo2_seq_end = max(0, self._spo2_sequence - 1) if spo2_samples else spo2_seq_start

            payload = {
                "event_id": str(uuid.uuid4()),
                "event_sequence": self._event_sequence,
                "_schema_name": "oltmed-unified-telemetry",
                "_schema_version": "2.0.0",
                "device": {
                    "device_id": self.device_id,
                    "firmware_version": "1.0.0",
                    "battery_pct": 100
                },
                "patient": {
                    "patient_id": self.patient_id,
                    "age": self._patient_age,
                    "thresholds": patient_thresholds
                },
                "timestamps": {
                    "device_timestamp": now,
                    "aggregator_timestamp": now
                },
                "signal_quality": self._latest_signal_quality,
                "vitals": dict(self._latest_vitals),
                "waveforms": {
                    "ecg": {
                        "sample_rate_hz": 250,
                        "samples": ecg_samples,
                        "sequence_start": ecg_seq_start,
                        "sequence_end": ecg_seq_end,
                        "gaps": []
                    },
                    "spo2": {
                        "sample_rate_hz": 50,
                        "samples": spo2_samples,
                        "sequence_start": spo2_seq_start,
                        "sequence_end": spo2_seq_end,
                        "gaps": []
                    }
                },
                "clinical": dict(self._latest_clinical),
                "triggers_alarms": dict(self._latest_triggers_alarms)
            }
            return payload

    def get_unified_payload(self) -> dict:
        return self._build_payload()
