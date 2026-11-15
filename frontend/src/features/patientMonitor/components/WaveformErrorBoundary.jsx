// ═══════════════════════════════════════════════════════════════════════════
// FILE: src/features/patientMonitor/components/WaveformErrorBoundary.jsx
// PURPOSE: React error boundary protecting waveform rendering components.
//          Captures renderer and visualization failures without crashing
//          the Patient Monitor UI.
//          Logs structured waveform errors through wfLogger and displays
//          a fallback recovery message when render exceptions occur.
// ═══════════════════════════════════════════════════════════════════════════

import React from "react";
import { wfLog } from "../utils/wfLogger";

export default class WaveformErrorBoundary extends React.Component {
  state = { hasError: false };

  static getDerivedStateFromError() {
    return { hasError: true };
  }

  componentDidCatch(error, info) {
    wfLog.error("WaveformErrorBoundary", "Waveform render failed", { error, info });
  }

  render() {
    if (this.state.hasError) {
      return <div className="p-4 text-sm text-amber-300 bg-slate-900">Waveform Unavailable – Check Console for [WF-ERR]</div>;
    }
    return this.props.children;
  }
}
