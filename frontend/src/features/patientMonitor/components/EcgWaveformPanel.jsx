import React, { useEffect, useRef } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Activity } from "lucide-react";
import { MedicalWaveformRenderer } from "../utils/medicalWaveformRenderer";

export default React.memo(function EcgWaveformPanel({ liveDoc, activeTab }) {
  const canvasRef = useRef(null);
  const rendererRef = useRef(null);
  const resizeObserverRef = useRef(null);

  // Derive state directly from the nested v2.0.0 payload
  const isOnline = liveDoc?.devices?.BM?.is_online ?? false;
  const isLeadOff = liveDoc?.devices?.BM?.waveforms?.ecg?.lead_off ?? false;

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
    if (activeTab === "BM") {
      rendererRef.current?.start();
    } else {
      rendererRef.current?.stop(); // Halt loop when viewing Sleep Monitor tab
    }
  }, [activeTab]);

  // 3. Data Ingestion & Lead-Off Handling
  useEffect(() => {
    if (!rendererRef.current || activeTab !== "BM") return;

    const ecgData = liveDoc?.devices?.BM?.waveforms?.ecg;
    if (!ecgData) return;

    if (ecgData.lead_off) {
      rendererRef.current.renderLeadOffFrame();
    } else {
      rendererRef.current.ingestBatch(ecgData.samples, ecgData.gaps || []);
    }
  }, [liveDoc, activeTab]);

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
      </CardContent>
    </Card>
  );
});
