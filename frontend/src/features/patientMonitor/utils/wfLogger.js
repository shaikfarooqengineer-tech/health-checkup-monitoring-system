// ═══════════════════════════════════════════════════════════════════════════
// FILE: src/features/patientMonitor/utils/wfLogger.js
// PURPOSE: Centralized waveform subsystem logging utility.
//          Provides structured INFO, WARN, and ERROR logging with
//          component attribution, payload metadata, and ISO timestamps.
//          Used across rendering and buffering modules for diagnostics,
//          observability, and troubleshooting.
// ═══════════════════════════════════════════════════════════════════════════

const format = (level, component, message, payload) => ({
  level,
  component,
  message,
  payload,
  timestamp: new Date().toISOString(),
});

export const wfLog = {
  info(component, message, payload = null) {
    console.info("[WF-INFO]", format("info", component, message, payload));
  },
  warn(component, message, payload = null) {
    console.warn("[WF-WARN]", format("warn", component, message, payload));
  },
  error(component, message, payload = null) {
    console.error("[WF-ERR]", format("error", component, message, payload));
  },
};

export default wfLog;
