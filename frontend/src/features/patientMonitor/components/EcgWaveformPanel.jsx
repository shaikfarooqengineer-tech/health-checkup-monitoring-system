// ═══════════════════════════════════════════════════════════════════════════
// FILE: src/features/patientMonitor/components/EcgWaveformPanel.jsx
// PURPOSE: ECG waveform presentation component for the Bedside Monitor.
//          Initializes and manages MedicalWaveformRenderer for ECG data.
//          Provides responsive canvas rendering, tab-gated execution,
//          lead-off detection, signal-loss indication, and renderer
//          error handling.
//          Renders real-time ECG visualization only when the BM tab
//          is active to reduce CPU/GPU utilization.
// ═══════════════════════════════════════════════════════════════════════════

import React, { useEffect, useRef, useState } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Activity } from "lucide-react";
import { MedicalWaveformRenderer } from "../utils/medicalWaveformRenderer";
import WaveformErrorBoundary from "./WaveformErrorBoundary";

function propsEqual(previous, next) {
  const a = previous.config || {}; const b = next.config || {};
  const metadataKeys = ["sampleRateHz", "adcResolutionBits", "gain", "freezeThresholdMs", "verticalScale", "polarity", "units", "mode"];
  const staleChanged = (a.ageMs > a.freezeThresholdMs) !== (b.ageMs > b.freezeThresholdMs);
  return previous.buffer === next.buffer && previous.activeTab === next.activeTab && previous.isOnline === next.isOnline && previous.isLeadOff === next.isLeadOff && !staleChanged && metadataKeys.every((key) => a[key] === b[key]) && a.integrityStatus === b.integrityStatus;
}

function EcgWaveformPanel({ buffer, config = {}, isOnline = false, activeTab, isLeadOff = false }) {
  const canvasRef = useRef(null);
  const rendererRef = useRef(null);
  const resizeObserverRef = useRef(null);

  const [rendererError, setRendererError] = useState(false);

  // 1. Initialization & Responsive Grid Setup
  useEffect(() => {
    if (!canvasRef.current) return;

    rendererRef.current = new MedicalWaveformRenderer(canvasRef.current, {
      channelType: "ecg",
      sourceBuffer: buffer,
      sampleRateHz: config.sampleRateHz,
      adcResolutionBits: config.adcResolutionBits,
      gain: config.gain,
      freezeThresholdMs: config.freezeThresholdMs,
      verticalScale: config.verticalScale,
      polarity: config.polarity,
      onError: () => setRendererError(true),
      color: "#00FF41", // Medical Phosphor Green
    });

    // UX RULE: Responsive Grid Recalculation on window/sidebar resize
    resizeObserverRef.current = new ResizeObserver(() => {
      rendererRef.current?.resize();
    });
    resizeObserverRef.current.observe(canvasRef.current);

    return () => {
      rendererRef.current?.destroy();
      resizeObserverRef.current?.disconnect();
    };
  }, [buffer]);

  useEffect(() => {
    const renderer = rendererRef.current;
    if (!renderer) return;
    try {
      renderer.configure(config);
    } catch (error) {
      setRendererError(true);
    }
  }, [config.sampleRateHz, config.adcResolutionBits, config.gain, config.freezeThresholdMs, config.verticalScale, config.polarity, config.units, config.mode]);

  useEffect(() => {
    rendererRef.current?.updateSignalState({ leadOff: isLeadOff, ageMs: config.ageMs, integrityStatus: config.integrityStatus });
  }, [isLeadOff, config.ageMs, config.integrityStatus]);

  // 2. UX RULE: Tab-Gated Rendering (Pause/Resume to save CPU/GPU)
  useEffect(() => {
    if (activeTab === "BM") {
      rendererRef.current?.start();
    } else {
      rendererRef.current?.stop();
    }
  }, [activeTab]);

  // Strict Tab Gating: Zero DOM rendering if not on BM tab
  if (activeTab !== "BM") {
    return null;
  }

  return (
    <WaveformErrorBoundary>
    <Card className={`border border-slate-100 dark:border-slate-800 bg-slate-900 shadow-sm overflow-hidden relative transition-opacity duration-300 ${!isOnline ? "opacity-60" : ""}`}>
      <CardHeader className="pb-2 pt-4 px-4 flex flex-row items-center justify-between space-y-0">
        <CardTitle className={`text-sm font-semibold flex items-center gap-2 ${isOnline ? "text-emerald-400" : "text-slate-400"}`}>
          <Activity className={`w-4 h-4 ${isOnline ? "text-emerald-400 animate-pulse" : "text-slate-500"}`} />
          Live ECG Waveform [BM]
        </CardTitle>
        <div className="flex items-center gap-2">
          <span className="text-[10px] font-mono text-slate-500">25 mm/s · 250 Hz</span>
          <span className={`text-[10px] border px-2 py-0.5 rounded-full uppercase font-bold tracking-wider ${isOnline ? "bg-emerald-500/10 text-emerald-400 border-emerald-500/20" : "bg-rose-500/10 text-rose-400 border-rose-500/20"}`}>
            {isOnline ? "Real-time" : "Offline"}
          </span>
        </div>
      </CardHeader>
      <CardContent className="p-0 relative">
        <canvas
          ref={canvasRef}
          className="w-full block"
          style={{ width: "100%", height: "160px" }}
        />
        {isLeadOff && (
          <div className="absolute top-2 left-1/2 -translate-x-1/2 text-xs font-mono text-yellow-400 bg-black/70 px-3 py-1 rounded border border-yellow-500/30 animate-pulse">
            ⚠ ECG LEAD OFF
          </div>
        )}
        {rendererError && <div className="absolute inset-0 flex items-center justify-center bg-slate-950/90 text-sm text-amber-300">Waveform Unavailable</div>}
        {!rendererError && config.integrityStatus !== "VALID_TIMED_SIGNAL" && config.integrityStatus !== "VALID_BURST_SIGNAL" && <div className="absolute top-2 right-2 text-xs font-mono text-rose-300 bg-black/70 px-3 py-1 rounded border border-rose-500/30">ECG SIGNAL UNAVAILABLE</div>}
      </CardContent>
    </Card>
    </WaveformErrorBoundary>
  );
}

export default React.memo(EcgWaveformPanel, propsEqual);
