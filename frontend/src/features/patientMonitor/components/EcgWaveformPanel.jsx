import React, { useEffect, useRef } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Activity } from "lucide-react";
import { MedicalWaveformRenderer } from "../utils/medicalWaveformRenderer";

export default React.memo(function EcgWaveformPanel({ liveDoc, waveHistory, isOnline: isOnlineProp, activeTab }) {
  const canvasRef = useRef(null);
  const rendererRef = useRef(null);
  const resizeObserverRef = useRef(null);

  // Derive state with props and nested v2.0.0 payload fallbacks
  const isOnline = isOnlineProp ?? (liveDoc?.devices?.BM?.is_online ?? false);
  const ecgData = liveDoc?.devices?.BM?.waveforms?.ecg;
  const leadOff = ecgData?.lead_off ?? liveDoc?.devices?.BM?.lead_off;
  const isLeadOff = leadOff === true;
  const sampleRate = ecgData?.sample_rate_hz;

  // 1. Initialization & Responsive Grid Setup
  useEffect(() => {
    if (!canvasRef.current) return;

    rendererRef.current = new MedicalWaveformRenderer(canvasRef.current, {
      sampleRate: 250,
      color: "#00FF41", // Medical Phosphor Green
    });

    // UX RULE: Responsive Grid Recalculation on window/sidebar resize
    resizeObserverRef.current = new ResizeObserver(() => {
      rendererRef.current?.resize();
    });
    resizeObserverRef.current.observe(canvasRef.current);

    // Start the internal Canvas animation loop
    rendererRef.current.start();

    return () => {
      rendererRef.current?.stop();
      resizeObserverRef.current?.disconnect();
    };
  }, []);

  // 2. UX RULE: Tab-Gated Rendering (Pause/Resume to save CPU/GPU)
  useEffect(() => {
    if (activeTab === "BM" && isOnline) {
      rendererRef.current?.start();
    } else {
      rendererRef.current?.stop(); // Halt loop when viewing Sleep Monitor tab
    }
  }, [activeTab, isOnline]);

  // 3. Data Ingestion & Lead-Off Handling
  useEffect(() => {
    if (!rendererRef.current || activeTab !== "BM") return;

    const samples = ecgData?.samples || liveDoc?.devices?.BM?.ecg_wave_batch || waveHistory;
    if (!samples || !Array.isArray(samples) || samples.length === 0) return;

    if (isLeadOff) {
      rendererRef.current.renderLeadOffFrame();
    } else {
      rendererRef.current.ingestBatch(samples, ecgData?.gaps || [], {
        sequenceStart: ecgData?.sequence_start,
        sessionId: liveDoc?.devices?.BM?.metadata?.session_id,
        streamEpoch: liveDoc?.devices?.BM?.metadata?.stream_epoch,
        monitorId: liveDoc?.devices?.BM?.device_id,
        sampleRate: ecgData?.sample_rate_hz,
        sourceAgeMs: ecgData?.timing?.source_age_ms,
      });
    }
  }, [liveDoc, waveHistory, activeTab, ecgData, isLeadOff]);

  // Strict Tab Gating: Zero DOM rendering if not on BM tab
  if (activeTab !== "BM") {
    return null;
  }

  return (
    <Card className={`border border-slate-100 dark:border-slate-800 bg-slate-900 shadow-sm overflow-hidden relative transition-opacity duration-300 ${!isOnline ? "opacity-60" : ""}`}>
      <CardHeader className="pb-2 pt-4 px-4 flex flex-row items-center justify-between space-y-0">
        <CardTitle className={`text-sm font-semibold flex items-center gap-2 ${isOnline ? "text-emerald-400" : "text-slate-400"}`}>
          <Activity className={`w-4 h-4 ${isOnline ? "text-emerald-400 animate-pulse" : "text-slate-500"}`} />
          Live ECG Waveform [BM]
        </CardTitle>
        <div className="flex items-center gap-2">
          <span className="text-[10px] font-mono text-slate-500">25 mm/s · {sampleRate || "—"} Hz</span>
          <span className={`text-[10px] border px-2 py-0.5 rounded-full uppercase font-bold tracking-wider ${isOnline ? "bg-emerald-500/10 text-emerald-400 border-emerald-500/20" : "bg-rose-500/10 text-rose-400 border-rose-500/20"}`}>
            {isOnline ? (isLeadOff ? "Lead off" : leadOff == null ? "Receiving · status unknown" : "Real-time") : "Offline"}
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
      </CardContent>
    </Card>
  );
});
