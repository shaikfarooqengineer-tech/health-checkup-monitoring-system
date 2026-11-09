import React, { useEffect, useRef } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Activity } from "lucide-react";
import { MedicalWaveformRenderer } from "../utils/medicalWaveformRenderer";

export default React.memo(function Spo2PlethChart({ liveDoc, waveHistory, isOnline: isOnlineProp, activeTab }) {
  const canvasRef = useRef(null);
  const rendererRef = useRef(null);
  const resizeObserverRef = useRef(null);

  const isOnline = isOnlineProp ?? (liveDoc?.devices?.BM?.is_online ?? false);
  const spo2Data = liveDoc?.devices?.BM?.waveforms?.spo2;
  const probeOff = spo2Data?.probe_off ?? liveDoc?.devices?.BM?.probe_off;
  const isProbeOff = probeOff === true;
  const sampleRate = spo2Data?.sample_rate_hz;

  // 1. Initialization & Responsive Grid Setup
  useEffect(() => {
    if (!canvasRef.current) return;

    rendererRef.current = new MedicalWaveformRenderer(canvasRef.current, {
      sampleRate: 100,
      color: "#06b6d4", // Medical Phosphor Cyan
      baseline: 64,
      amplitude: 64,
    });

    resizeObserverRef.current = new ResizeObserver(() => {
      rendererRef.current?.resize();
    });
    resizeObserverRef.current.observe(canvasRef.current);

    rendererRef.current.start();

    return () => {
      rendererRef.current?.stop();
      resizeObserverRef.current?.disconnect();
    };
  }, []);

  // 2. Tab-Gated Rendering
  useEffect(() => {
    if (activeTab === "BM" && isOnline) {
      rendererRef.current?.start();
    } else {
      rendererRef.current?.stop();
    }
  }, [activeTab, isOnline]);

  // 3. Data Ingestion & Probe-Off Handling
  useEffect(() => {
    if (!rendererRef.current || activeTab !== "BM") return;

    const samples = spo2Data?.samples || liveDoc?.devices?.BM?.spo2_wave_batch || waveHistory;
    if (!samples || !Array.isArray(samples) || samples.length === 0) return;

    if (isProbeOff) {
      rendererRef.current.renderLeadOffFrame(); // Reuses flatline logic
    } else {
      rendererRef.current.ingestBatch(samples, spo2Data?.gaps || [], {
        sequenceStart: spo2Data?.sequence_start,
        sessionId: liveDoc?.devices?.BM?.metadata?.session_id,
        streamEpoch: liveDoc?.devices?.BM?.metadata?.stream_epoch,
        monitorId: liveDoc?.devices?.BM?.device_id,
        sampleRate: spo2Data?.sample_rate_hz,
        sourceAgeMs: spo2Data?.timing?.source_age_ms,
      });
    }
  }, [liveDoc, waveHistory, activeTab, spo2Data, isProbeOff]);

  if (activeTab !== "BM") {
    return null;
  }

  return (
    <Card className={`border border-slate-100 dark:border-slate-800 bg-slate-900 shadow-sm overflow-hidden relative transition-opacity duration-300 ${!isOnline ? "opacity-60" : ""}`}>
      <CardHeader className="pb-2 pt-4 px-4 flex flex-row items-center justify-between space-y-0">
        <CardTitle className={`text-sm font-semibold flex items-center gap-2 ${isOnline ? "text-cyan-400" : "text-slate-400"}`}>
          <Activity className={`w-4 h-4 ${isOnline ? "text-cyan-400 animate-pulse" : "text-slate-500"}`} />
          Live SpO2 Plethysmograph [BM]
        </CardTitle>
        <div className="flex items-center gap-2">
          <span className="text-[10px] font-mono text-slate-500">25 mm/s · {sampleRate || "—"} Hz</span>
          <span className={`text-[10px] border px-2 py-0.5 rounded-full uppercase font-bold tracking-wider ${isOnline ? "bg-cyan-500/10 text-cyan-400 border-cyan-500/20" : "bg-rose-500/10 text-rose-400 border-rose-500/20"}`}>
            {isOnline ? (isProbeOff ? "Probe off" : probeOff == null ? "Receiving · status unknown" : "Real-time") : "Offline"}
          </span>
        </div>
      </CardHeader>
      <CardContent className="p-0 relative">
        <canvas
          ref={canvasRef}
          className="w-full block"
          style={{ width: "100%", height: "160px" }}
        />
        {isProbeOff && (
          <div className="absolute top-2 left-1/2 -translate-x-1/2 text-xs font-mono text-yellow-400 bg-black/70 px-3 py-1 rounded border border-yellow-500/30 animate-pulse">
            ⚠ SPO2 PROBE OFF
          </div>
        )}
      </CardContent>
    </Card>
  );
});
