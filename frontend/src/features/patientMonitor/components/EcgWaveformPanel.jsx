import React, { useEffect, useRef } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Activity } from "lucide-react";

export default React.memo(function EcgWaveformPanel({ waveHistory = [], isOnline = false, activeTab = "BM" }) {
  const canvasRef = useRef(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    // Handle high-DPI screens
    const rect = canvas.getBoundingClientRect();
    canvas.width = rect.width * window.devicePixelRatio;
    canvas.height = rect.height * window.devicePixelRatio;
    ctx.scale(window.devicePixelRatio, window.devicePixelRatio);

    const width = rect.width;
    const height = rect.height;

    // Clear canvas with dark slate background (safe color)
    ctx.fillStyle = "#0f172a";
    ctx.fillRect(0, 0, width, height);

    if (activeTab !== "BM" || waveHistory.length === 0) {
      return;
    }

    // Draw medical grid lines
    ctx.strokeStyle = "#1e293b";
    ctx.lineWidth = 0.5;
    const gridSize = 20;
    for (let x = 0; x < width; x += gridSize) {
      ctx.beginPath();
      ctx.moveTo(x, 0);
      ctx.lineTo(x, height);
      ctx.stroke();
    }
    for (let y = 0; y < height; y += gridSize) {
      ctx.beginPath();
      ctx.moveTo(0, y);
      ctx.lineTo(width, y);
      ctx.stroke();
    }

    // Draw ECG wave (neon green)
    ctx.strokeStyle = "#10b981";
    ctx.lineWidth = 2;
    ctx.lineJoin = "round";
    ctx.lineCap = "round";

    // Dynamic normalization
    let min = Math.min(...waveHistory);
    let max = Math.max(...waveHistory);
    if (max === min) {
      min -= 1;
      max += 1;
    }
    const range = max - min;
    const padding = height * 0.15;
    const drawHeight = height - padding * 2;

    const pointsToDraw = waveHistory;
    const totalPoints = pointsToDraw.length;

    ctx.beginPath();
    for (let i = 0; i < totalPoints; i++) {
      const x = (i / (totalPoints - 1 || 1)) * width;
      const yVal = pointsToDraw[i];
      const y = padding + drawHeight - ((yVal - min) / range) * drawHeight;

      if (i === 0) {
        ctx.moveTo(x, y);
      } else {
        ctx.lineTo(x, y);
      }
    }
    ctx.stroke();
  }, [waveHistory, isOnline]);

  if (activeTab !== "BM" || waveHistory.length === 0) {
    return null;
  }

  return (
    <Card className={`border border-slate-100 dark:border-slate-800 bg-slate-900 shadow-sm overflow-hidden relative transition-opacity duration-300 ${!isOnline ? "opacity-60" : ""}`}>
      <CardHeader className="pb-2 pt-4 px-4 flex flex-row items-center justify-between space-y-0">
        <CardTitle className={`text-sm font-semibold flex items-center gap-2 ${isOnline ? "text-emerald-400" : "text-slate-400"}`}>
          <Activity className={`w-4 h-4 ${isOnline ? "text-emerald-400 animate-pulse" : "text-slate-500"}`} />
          Live ECG Waveform [BM]
        </CardTitle>
        <span className={`text-[10px] border px-2 py-0.5 rounded-full uppercase font-bold tracking-wider ${
          isOnline 
            ? "bg-emerald-500/10 text-emerald-400 border-emerald-500/20" 
            : "bg-rose-500/10 text-rose-400 border-rose-500/20"
        }`}>
          {isOnline ? "Real-time" : "Offline"}
        </span>
      </CardHeader>
      <CardContent className="p-0">
        <canvas
          ref={canvasRef}
          className="w-full h-40 display-block"
          style={{ width: "100%", height: "160px" }}
        />
      </CardContent>
    </Card>
  );
});
