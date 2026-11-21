// ═══════════════════════════════════════════════════════════════════════════
// FILE: src/features/patientMonitor/hooks/useTelemetryProcessor.js
// PURPOSE: Consumes validated telemetry docs from useConnectionManager.
//          Two-state design:
//            liveDoc       — updated ONLY when source === "live"
//                            Drives charts, vitals, alerts.
//                            Survives device going offline (never cleared).
//            connectionDoc — updated on EVERY packet (live or empty).
//                            Drives UI state branching (no-device / waiting / live).
// ═══════════════════════════════════════════════════════════════════════════

import { useState, useRef, useCallback } from "react";
import { WaveformRingBuffer } from "../utils/WaveformRingBuffer";
import { wfLog } from "../utils/wfLogger";
import { inspectWaveformBatch, waveformMetadata } from "../utils/waveformSignalProcessor";
import { validateWaveformPacket, WAVEFORM_STATUS } from "../utils/waveformTimingValidator";
import {
  CHART_MAX_POINTS,
  ALERT_MAX_ENTRIES,
  CHART_FLUSH_INTERVAL_MS,
  HR_LOW, HR_HIGH,
  SPO2_CRITICAL,
  TEMP_FEVER,
} from "../utils/docHelpers";

// ─── Alert Derivation Config ────────────────────────────────────────────────

const FLAG_ALERT_MAP = [
  { field: "hh",        severity: "HIGH",   message: "High heart rate detected" },
  { field: "aa",        severity: "HIGH",   message: "Apnea / abnormal activity alert" },
  { field: "aw",        severity: "MEDIUM", message: "Patient awake — unexpected wakeup" },
  { field: "bl",        severity: "MEDIUM", message: "Device low battery" },
  { field: "high_load", severity: "LOW",    message: "Device CPU high load — readings may be delayed" },
  // ─── NEW: Automated Alarm Dispatches via New Shortcodes
  { field: "fl", severity: "HIGH", message: "Critical Alert: Patient fall detected!" },
  { field: "bx", severity: "HIGH", message: "Safety Alert: Patient has exited the bed" },
  { field: "im", severity: "MEDIUM", message: "Immobility Warning: Patient requires repositioning" },
  { field: "dt", severity: "HIGH", message: "Clinical Warning: Physiological deterioration trend detected" },
  { field: "mp", severity: "MEDIUM", message: "Security Notice: Multiple persons detected in zone" },
  { field: "di", severity: "LOW", message: "Sleep Disturbance: Intermittent sleep interruption registered" }

];

// ─── Hook ───────────────────────────────────────────────────────────────────

export function useTelemetryProcessor() {
  // liveDoc: last real telemetry document. Never set to null after first live frame.
  const [liveDoc, setLiveDoc]               = useState(null);
  // connectionDoc: reflects the most recent packet from the server (any source).
  const [connectionDoc, setConnectionDoc]   = useState(null);
  const [hrHistory, setHrHistory]           = useState([]);
  const [rrHistory, setRrHistory]           = useState([]);
  const ecgBufferRef = useRef(null);
  const spo2BufferRef = useRef(null);
  if (!ecgBufferRef.current) ecgBufferRef.current = new WaveformRingBuffer(10000);
  if (!spo2BufferRef.current) spo2BufferRef.current = new WaveformRingBuffer(10000);
  const ecgBuffer = ecgBufferRef.current;
  const spo2Buffer = spo2BufferRef.current;
  const sequenceRef = useRef({ ecg: null, spo2: null });
  const waveformFlagsRef = useRef({ isLeadOff: false, isProbeOff: false });
  const waveformConfigRef = useRef({ ecg: {}, spo2: {} });
  const waveformDiagnosticsRef = useRef({ ecg: false, spo2: false });

  const [alertLog, setAlertLog]             = useState([]);
  const [lastUpdate, setLastUpdate]         = useState(null);

  // Ref for alert flag transition detection
  const flagStateRef = useRef({});

  // ─── Bulk Initializer for Historical Data ─────────────────────────────

  const initializeHistory = useCallback((historyList) => {
    if (!Array.isArray(historyList)) return;

    const hrPoints = historyList
      .filter(item => item.hr !== null && item.hr !== undefined)
      .map(item => {
        const timeLabel = item.iso_timestamp
          ? new Date(item.iso_timestamp).toLocaleTimeString()
          : item.epoch
            ? new Date(item.epoch * 1000).toLocaleTimeString()
            : new Date().toLocaleTimeString();
        return {
          timestamp: item.iso_timestamp,
          epoch: item.epoch,
          value: item.hr,
          confidence: item.heartbeat_confidence,
          time: timeLabel // Backwards compatible with legacy chart components
        };
      });

    const rrPoints = historyList
      .filter(item => item.br !== null && item.br !== undefined)
      .map(item => {
        const timeLabel = item.iso_timestamp
          ? new Date(item.iso_timestamp).toLocaleTimeString()
          : item.epoch
            ? new Date(item.epoch * 1000).toLocaleTimeString()
            : new Date().toLocaleTimeString();
        return {
          timestamp: item.iso_timestamp,
          epoch: item.epoch,
          value: item.br,
          confidence: item.breath_confidence,
          time: timeLabel // Backwards compatible with legacy chart components
        };
      });

    setHrHistory(hrPoints);
    setRrHistory(rrPoints);

    if (historyList.length > 0) {
      const lastRecord = historyList[historyList.length - 1];
      const telemetryTime = lastRecord.iso_timestamp
        ? new Date(lastRecord.iso_timestamp)
        : lastRecord.epoch
          ? new Date(lastRecord.epoch * 1000)
          : new Date();
      setLastUpdate(telemetryTime);
    }
  }, []);

  // ─── Process Live Stream Documents ─────────────────────────────────────

  const processDoc = useCallback((newDoc) => {
    // Always update connectionDoc — drives UI state decisions
    setConnectionDoc(newDoc);

    // Resolve accurate packet timestamp from packet metadata (not browser time)
    const telemetryTime = newDoc.iso_timestamp
      ? new Date(newDoc.iso_timestamp)
      : newDoc.epoch
        ? new Date(newDoc.epoch * 1000)
        : new Date();

    setLastUpdate(telemetryTime);

    if (newDoc.source !== "live" && newDoc.source !== "database") {
      return; // Safely discard truly empty frames
    }

    setLiveDoc(newDoc);

    // Formulate a backwards-compatible time label for active charts
    const timeLabel = telemetryTime.toLocaleTimeString();

    // ── IN-PLACE SCHEMA SHOCK ABSORBER (v2.0.0 Normalization) ──
    // Flattens nested BM payload so downstream UI components never break.
    if (newDoc.devices?.BM) {
      const bm = newDoc.devices.BM;
      const vitals = bm.vitals || {};
      const clinical = bm.clinical || {};
      const waveforms = bm.waveforms || {};
      const device = bm.device || {};
      const timestamps = bm.timestamps || {};

      // 1. Flatten Vitals
      bm.hr = vitals.hr ?? bm.hr;
      bm.rr = vitals.rr ?? bm.rr;
      bm.br = bm.rr; // Alias for legacy charts
      bm.spo2 = vitals.spo2 ?? bm.spo2;
      bm.temp = vitals.temp ?? bm.temp;
      bm.sys = vitals.sys ?? bm.sys;
      bm.dia = vitals.dia ?? bm.dia;
      bm.mean_bp = vitals.mean_bp ?? bm.mean_bp;

      // 2. Flatten Clinical (Handles 2-min AI delay)
      bm.news2_score = clinical.news2?.total_score ?? bm.news2_score;
      bm.news2_band = clinical.news2?.band ?? bm.news2_band;
      bm.cardiac_risk_label = clinical.hrv?.label || clinical.fusion?.final_condition || bm.cardiac_risk_label;
      bm.cardiac_risk_probability = clinical.hrv?.confidence ?? bm.cardiac_risk_probability;
      bm.has_analytics = Boolean(clinical.news2 || clinical.hrv || clinical.fusion || bm.news2_score != null || bm.cardiac_risk_label != null);

      // 3. Flatten Waveforms
      bm.ecg_wave_batch = waveforms.ecg?.samples || bm.ecg_wave_batch;
      bm.spo2_wave_batch = waveforms.spo2?.samples || bm.spo2_wave_batch;

      // 4. Flatten Device Metadata & Timestamps
      bm.battery_pct = device.battery_pct ?? bm.battery_pct;
      bm.firmware = device.firmware ?? bm.firmware;
      bm.hardware = device.hardware ?? bm.hardware;
      bm.iso_timestamp = timestamps.iso_timestamp ?? bm.iso_timestamp;
      bm.epoch = timestamps.epoch ?? bm.epoch;
    }

    // ── Chart history accumulation (Now uses flattened keys) ──
    const hr = newDoc.hr ?? newDoc.devices?.BM?.hr;
    const rr = newDoc.br ?? newDoc.rr ?? newDoc.devices?.BM?.rr;

    if (hr != null) {
      setHrHistory(prev => {
        const isDuplicate = prev.some(item => 
          (item.epoch && item.epoch === newDoc.epoch) || 
          (item.timestamp && item.timestamp === newDoc.iso_timestamp)
        );
        if (isDuplicate) return prev;

        const updated = [...prev, {
          timestamp: newDoc.iso_timestamp,
          epoch: newDoc.epoch,
          value: hr, // <-- Use extracted variable
          confidence: newDoc.heartbeat_confidence,
          time: timeLabel
        }];
        return updated.slice(-CHART_MAX_POINTS);
      });
    }

    if (rr != null) {
      setRrHistory(prev => {
        const isDuplicate = prev.some(item => 
          (item.epoch && item.epoch === newDoc.epoch) || 
          (item.timestamp && item.timestamp === newDoc.iso_timestamp)
        );
        if (isDuplicate) return prev;

        const updated = [...prev, {
          timestamp: newDoc.iso_timestamp,
          epoch: newDoc.epoch,
          value: rr, // <-- Use extracted variable
          confidence: newDoc.breath_confidence,
          time: timeLabel
        }];
        return updated.slice(-CHART_MAX_POINTS);
      });
    }



    // ── Waveform ingestion: mutable buffers keep samples out of React state ──
    const waveforms = newDoc.devices?.BM?.waveforms || {};
    const ingest = (name, buffer, channel, fallbackKey) => {
      const signalQuality = newDoc.devices?.BM?.signal_quality || {};
      const metricName = name === "spo2" ? "spo2" : "hr";
      const freshness = channel?.signal_quality?.data_freshness
        || signalQuality.data_freshness?.[metricName]
        || {};
      const ageMs = Number(freshness.age_ms ?? freshness.source_age_ms ?? channel?.timing?.source_age_ms ?? 0);
      const validation = validateWaveformPacket({
        ...(channel || {}),
        waveform_integrity: channel?.waveform_integrity || signalQuality.waveform_integrity?.[name],
      }, name);
      const config = { ...waveformMetadata(channel || {}, name), ageMs, integrityStatus: validation.status, integrityReason: validation.reason };
      const missingMetadata = ["sample_rate_hz", "adc_resolution_bits", "gain", "freeze_threshold_ms"].filter((key) => channel?.[key] == null);
      if (missingMetadata.length) wfLog.warn("TelemetryProcessor", `${name.toUpperCase()} waveform metadata fallback`, { missingMetadata, defaults: config });
      waveformConfigRef.current[name] = config;
      const samples = validation.samples;
      const start = Number.isFinite(channel?.sequence_start) ? channel.sequence_start : null;
      const end = Number.isFinite(channel?.sequence_end) ? channel.sequence_end : null;
      const expected = sequenceRef.current[name];
      const sampleSequence = start != null && end != null && Array.isArray(samples) && (end - start + 1 === samples.length);
      // Do not materialize packet loss as a large NaN run. The live device
      // sequence identifies waveform ordering, but packet cadence and the
      // declared sample rate are not guaranteed to match. Turning the whole
      // sequence delta into NaNs creates artificial holes in the canvas.
      // The renderer handles an actually empty queue as a connected baseline;
      // explicit NaNs remain reserved for channel-provided invalid samples.
      if (sampleSequence && start != null && expected != null && start > expected) {
        wfLog.warn("TelemetryProcessor", `${name.toUpperCase()} packet gap; preserving curve continuity`, {
          expectedNextSequence: expected,
          sequenceStart: start,
          missingSamples: start - expected,
        });
      }
      if (validation.status === WAVEFORM_STATUS.VALID_TIMED_SIGNAL || validation.status === WAVEFORM_STATUS.VALID_BURST_SIGNAL) {
        if (sampleSequence && expected != null && start < expected) {
          wfLog.warn("TelemetryProcessor", `${name.toUpperCase()} duplicate or out-of-order packet ignored`, { expected, sequenceStart: start, sequenceEnd: end });
        } else if (samples.length) {
          buffer.pushBatch(samples);
        }
      } else if (samples.length) {
        wfLog.warn("TelemetryProcessor", `${name.toUpperCase()} waveform withheld`, { status: validation.status, reason: validation.reason });
      }
      if (Array.isArray(samples) && samples.length && !waveformDiagnosticsRef.current[name]) {
        wfLog.info("TelemetryProcessor", `${name.toUpperCase()} waveform batch diagnostics`, inspectWaveformBatch(samples, config));
        waveformDiagnosticsRef.current[name] = true;
      }
      sequenceRef.current[name] = sampleSequence ? end + 1 : expected;
    };
    ingest("ecg", ecgBuffer, waveforms.ecg, "ecg_wave_batch");
    ingest("spo2", spo2Buffer, waveforms.spo2, "spo2_wave_batch");
    waveformFlagsRef.current = {
      isLeadOff: Boolean(waveforms.ecg?.lead_off ?? newDoc.devices?.BM?.lead_off),
      isProbeOff: Boolean(waveforms.spo2?.probe_off ?? newDoc.devices?.BM?.probe_off),
      ecgAgeMs: waveformConfigRef.current.ecg.ageMs ?? 0,
      spo2AgeMs: waveformConfigRef.current.spo2.ageMs ?? 0,
      ecgIntegrityStatus: waveformConfigRef.current.ecg.integrityStatus,
      spo2IntegrityStatus: waveformConfigRef.current.spo2.integrityStatus,
    };

    // ── Alert derivation from flag transitions ───────────────────────────

    const newAlerts = [];
    const prevFlags = flagStateRef.current;
    const isoTime = newDoc.iso_timestamp || new Date().toISOString();

    // Boolean flag alerts — only on false→true transition
    for (const { field, severity, message } of FLAG_ALERT_MAP) {
      const current = newDoc[field] === true;
      const previous = prevFlags[field] === true;
      if (current && !previous) {
        newAlerts.push({
          id: `${newDoc.event_id}_${field}`,
          message,
          severity,
          time: isoTime,
        });
      }
      prevFlags[field] = current;
    }

    // ── Alert derivation (Respects 2-minute AI delay) ──
    const bmDevice = newDoc.devices?.BM;
    const news2Score = bmDevice?.news2_score;
    const news2Band = bmDevice?.news2_band;
    const cardiacRiskLabel = bmDevice?.cardiac_risk_label;
    const hasAnalytics = bmDevice?.has_analytics ?? (bmDevice && (news2Score != null || cardiacRiskLabel != null));

    // ONLY trigger clinical alerts if the analytics payload has actually arrived
    if (hasAnalytics && news2Score != null) {
      if (prevFlags._news2_score !== news2Score) {
        if (news2Score > 0) {
          newAlerts.push({
            id: `${newDoc.event_id || "alert"}_news2_${news2Score}`,
            message: `Clinical Alert: NEWS2 Score is ${news2Score} (${news2Band || "Unknown"})`,
            severity: news2Score >= 5 ? "HIGH" : (news2Score >= 3 ? "MEDIUM" : "LOW"),
            time: isoTime,
          });
        }
      }
      prevFlags._news2_score = news2Score;
    }

    if (hasAnalytics && cardiacRiskLabel != null) {
      if (prevFlags._cardiac_risk_label !== cardiacRiskLabel) {
        if (cardiacRiskLabel !== "Normal Rhythm") {
          newAlerts.push({
            id: `${newDoc.event_id || "alert"}_cardiac_${cardiacRiskLabel}`,
            message: `Cardiac Risk Alert: ${cardiacRiskLabel}`,
            severity: "HIGH",
            time: isoTime,
          });
        }
      }
      prevFlags._cardiac_risk_label = cardiacRiskLabel;
    }

    // al field alerts
    if (newDoc.al === "HIGH" && prevFlags._al !== "HIGH") {
      newAlerts.push({
        id: `${newDoc.event_id}_al_high`,
        message: "Alert level: CRITICAL — immediate attention required",
        severity: "HIGH",
        time: isoTime,
      });
    }
    if (newDoc.al === "MEDIUM" && prevFlags._al !== "MEDIUM") {
      newAlerts.push({
        id: `${newDoc.event_id}_al_medium`,
        message: "Alert level: MODERATE — monitor closely",
        severity: "MEDIUM",
        time: isoTime,
      });
    }
    prevFlags._al = newDoc.al;

    // Vital-derived alerts (with transition logic)
    if (newDoc.spo2 != null && newDoc.spo2 < SPO2_CRITICAL && !prevFlags._spo2_critical) {
      newAlerts.push({
        id: `${newDoc.event_id}_spo2_low`,
        message: `SpO2 critically low: ${newDoc.spo2}%`,
        severity: "HIGH",
        time: isoTime,
      });
    }
    prevFlags._spo2_critical = newDoc.spo2 != null && newDoc.spo2 < SPO2_CRITICAL;

    if (newDoc.temp != null && newDoc.temp > TEMP_FEVER && !prevFlags._temp_high) {
      newAlerts.push({
        id: `${newDoc.event_id}_temp_high`,
        message: `Elevated temperature: ${newDoc.temp}°C`,
        severity: "MEDIUM",
        time: isoTime,
      });
    }
    prevFlags._temp_high = newDoc.temp != null && newDoc.temp > TEMP_FEVER;

    if (newDoc.hr != null && (newDoc.hr < HR_LOW || newDoc.hr > HR_HIGH) && !prevFlags._hr_oor) {
      newAlerts.push({
        id: `${newDoc.event_id}_hr_oor`,
        message: `Heart rate out of range: ${newDoc.hr} bpm`,
        severity: "MEDIUM",
        time: isoTime,
      });
    }
    prevFlags._hr_oor = newDoc.hr != null && (newDoc.hr < HR_LOW || newDoc.hr > HR_HIGH);

    flagStateRef.current = prevFlags;

    // Append new alerts if any
    if (newAlerts.length > 0) {
      setAlertLog((prev) => [...newAlerts, ...prev].slice(0, ALERT_MAX_ENTRIES));
    }
  }, []);

  return {
    liveDoc,        // use for: charts, vitals, alerts, all telemetry widgets
    connectionDoc,  // use for: UI state branching (no-device / waiting / live)
    hrHistory,
    rrHistory,
    ecgBuffer,
    spo2Buffer,
    isLeadOff: waveformFlagsRef.current.isLeadOff,
    isProbeOff: waveformFlagsRef.current.isProbeOff,
    ecgConfig: waveformConfigRef.current.ecg,
    spo2Config: waveformConfigRef.current.spo2,
    waveformFlags: waveformFlagsRef.current,
    alertLog,
    lastUpdate,
    processDoc,
    initializeHistory,
  };
}
