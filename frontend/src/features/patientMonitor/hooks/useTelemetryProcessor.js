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

import { useState, useRef, useCallback, useEffect } from "react";
import {
  CHART_MAX_POINTS,
  ALERT_MAX_ENTRIES,
  CHART_FLUSH_INTERVAL_MS,
  HR_LOW, HR_HIGH,
  SPO2_CRITICAL,
  TEMP_FEVER,
} from "../utils/docHelpers";

import { unseenBatch, streamKey } from "../utils/streamOrdering";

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

export function useTelemetryProcessor(patientId) {
  // liveDoc: last real telemetry document. Never set to null after first live frame.
  const [liveDoc, setLiveDoc]               = useState(null);
  // connectionDoc: reflects the most recent packet from the server (any source).
  const [connectionDoc, setConnectionDoc]   = useState(null);
  const [hrHistory, setHrHistory]           = useState([]);
  const [rrHistory, setRrHistory]           = useState([]);
  const [ecgWaveHistory, setEcgWaveHistory] = useState([]);
  const [spo2WaveHistory, setSpo2WaveHistory] = useState([]);

  const [alertLog, setAlertLog]             = useState([]);
  const [lastUpdate, setLastUpdate]         = useState(null);

  const WAVE_MAX_POINTS = 500; // Define max waveform history length

  // Ref for alert flag transition detection
  const flagStateRef = useRef({});
  const waveSequences = useRef({});
  useEffect(() => {
    flagStateRef.current = {};
    waveSequences.current = {};
    setLiveDoc(null); setConnectionDoc(null); setHrHistory([]); setRrHistory([]);
    setEcgWaveHistory([]); setSpo2WaveHistory([]); setAlertLog([]); setLastUpdate(null);
  }, [patientId]);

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

  const processDoc = useCallback((incoming) => {
    if (!incoming || (incoming.patient_id && patientId && incoming.patient_id !== patientId)) return;
    const newDoc = { ...incoming, devices: incoming.devices ? Object.fromEntries(
      Object.entries(incoming.devices).map(([type, d]) => [type, { ...d }])) : undefined };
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



    // ── Waveform history (Supports nested v2.0.0 schema and flattened keys) ──
    const bmSource = newDoc.devices?.BM;
    const identity = streamKey(bmSource);
    const ecgSamples = unseenBatch(bmSource?.waveforms?.ecg, waveSequences.current, identity + "|ecg")?.samples;
    if (Array.isArray(ecgSamples) && ecgSamples.length > 0) {
      setEcgWaveHistory(prev => {
        const next = [...prev, ...ecgSamples];
        return next.length > WAVE_MAX_POINTS ? next.slice(-WAVE_MAX_POINTS) : next;
      });
    }
    const spo2Samples = unseenBatch(bmSource?.waveforms?.spo2, waveSequences.current, identity + "|spo2")?.samples;
    if (Array.isArray(spo2Samples) && spo2Samples.length > 0) {
      setSpo2WaveHistory(prev => {
        const next = [...prev, ...spo2Samples];
        return next.length > WAVE_MAX_POINTS ? next.slice(-WAVE_MAX_POINTS) : next;
      });
    }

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
  }, [patientId]);

  return {
    liveDoc,        // use for: charts, vitals, alerts, all telemetry widgets
    connectionDoc,  // use for: UI state branching (no-device / waiting / live)
    hrHistory,
    rrHistory,
    ecgWaveHistory,
    spo2WaveHistory,
    alertLog,
    lastUpdate,
    processDoc,
    initializeHistory,
  };
}
