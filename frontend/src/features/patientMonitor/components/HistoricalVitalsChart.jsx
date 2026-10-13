import { useState, useEffect } from "react";
import { AreaChart, Area, Line, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer, ReferenceArea } from "recharts";
import { authFetch } from "@/utils/authFetch";

const resolveBackendUrl = () => {
  let httpUrl = "";
  try {
    if (typeof import.meta !== "undefined" && import.meta.env) {
      httpUrl = import.meta.env.VITE_BACKEND_URL || import.meta.env.REACT_APP_BACKEND_URL || "";
    }
  } catch (e) {}
  try {
    if (!httpUrl && typeof process !== "undefined" && process.env) {
      httpUrl = process.env.REACT_APP_BACKEND_URL || process.env.VITE_BACKEND_URL || "";
    }
  } catch (e) {}

  if (!httpUrl && typeof window !== "undefined") {
    const { protocol, hostname } = window.location;
    if (hostname === "localhost" || hostname === "127.0.0.1") {
      httpUrl = "http://localhost:8002";
    } else {
      httpUrl = `${protocol}//${hostname}${window.location.port ? ":" + window.location.port : ""}`;
    }
  }
  return httpUrl || "http://localhost:8002";
};

const BACKEND_URL = resolveBackendUrl();

// ─── Medical-Grade Custom Tooltip ───────────────────────────────────────────
const MedicalTooltip = ({ active, payload, unit, metricName, color }) => {
  if (!active || !payload || !payload.length) return null;
  const data = payload[0].payload;
  
  // Extract exact clinical timestamp
  const dateObj = data.iso_timestamp ? new Date(data.iso_timestamp) : new Date(data.epoch * 1000);
  const dateStr = dateObj.toLocaleDateString("en-GB", { day: "2-digit", month: "short", year: "numeric" });
  const timeStr = dateObj.toLocaleTimeString("en-US", { hour12: true, hour: "2-digit", minute: "2-digit", second: "2-digit" });
  const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone;

  // Get the specific metric value (prefer avg, fallback to raw)
  const value = data[`${metricName}_avg`] ?? data[metricName];
  if (value == null) return null;

  return (
    <div className="bg-slate-900 border border-slate-700 rounded-lg shadow-2xl p-3 text-xs font-mono min-w-[220px]">
      <div className="flex items-center gap-2 mb-2 border-b border-slate-700 pb-2">
        <div className="w-2 h-2 rounded-full" style={{ backgroundColor: color }}></div>
        <span className="text-slate-200 font-bold uppercase tracking-wide">{metricName}</span>
      </div>
      <div className="text-2xl font-bold text-white mb-2">
        {typeof value === 'number' ? value.toFixed(1) : value} <span className="text-sm text-slate-400 font-normal">{unit}</span>
      </div>
      <div className="space-y-1 text-slate-400">
        <div className="flex justify-between"><span>Recorded At:</span></div>
        <div className="flex justify-between text-slate-300"><span>Date:</span> <span className="font-semibold">{dateStr}</span></div>
        <div className="flex justify-between text-slate-300"><span>Time:</span> <span className="font-semibold">{timeStr}</span></div>
        <div className="flex justify-between text-slate-300"><span>Timezone:</span> <span className="font-semibold">{timezone}</span></div>
        <div className="flex justify-between text-slate-500 text-[10px] pt-1 border-t border-slate-800 mt-1">
          <span>Epoch:</span> <span>{data.epoch}</span>
        </div>
      </div>
    </div>
  );
};

// ─── Time Range Filter ──────────────────────────────────────────────────────
const TIME_WINDOWS = ["5m", "15m", "30m", "1h", "4h", "8h", "12h", "24h"];

// ─── Main Chart Component ───────────────────────────────────────────────────
export default function HistoricalVitalsChart({ patientId, metric, title, unit, color, domain, normalRange }) {
  const [window, setWindow] = useState("15m"); // PRD Default: 15 Minutes
  const [data, setData] = useState([]);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    const fetchHistory = async () => {
      setLoading(true);
      try {
        const res = await authFetch(`${BACKEND_URL}/api/patients/${patientId}/vitals-history?window=${window}&device_type=BM`);
        if (res.ok) {
          const json = await res.json();
          setData(json.trends || []);
        }
      } catch (err) {
        console.error("Failed to fetch vitals history:", err);
      } finally {
        setLoading(false);
      }
    };
    if (patientId) {
      fetchHistory();
    }
  }, [patientId, window, metric]);

  const hasAggregation = data.length > 0 && data[0][`${metric}_min`] !== undefined && data[0][`${metric}_min`] !== data[0][`${metric}_avg`];

  return (
    <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 shadow-lg">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 mb-4">
        <h3 className="text-white font-bold text-lg flex items-center gap-2">
          <span className="w-3 h-3 rounded-full" style={{ backgroundColor: color }}></span>
          {title} <span className="text-slate-500 text-sm font-normal">({unit})</span>
        </h3>
        <div className="flex gap-1 bg-slate-800 p-1 rounded-lg overflow-x-auto">
          {TIME_WINDOWS.map(w => (
            <button
              key={w}
              onClick={() => setWindow(w)}
              className={`px-2.5 py-1 text-[10px] font-bold rounded transition-all whitespace-nowrap ${
                window === w ? 'bg-blue-600 text-white shadow-md' : 'text-slate-400 hover:text-white hover:bg-slate-700'
              }`}
            >
              {w.toUpperCase()}
            </button>
          ))}
        </div>
      </div>

      <div className="h-[250px] w-full">
        {loading ? (
          <div className="flex items-center justify-center h-full text-slate-500">Loading historical data...</div>
        ) : (
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart data={data} margin={{ top: 10, right: 10, left: -10, bottom: 0 }}>
              <defs>
                <linearGradient id={`color-${metric}`} x1="0" y1="0" x2="0" y2="1">
                  <stop offset="5%" stopColor={color} stopOpacity={0.3}/>
                  <stop offset="95%" stopColor={color} stopOpacity={0}/>
                </linearGradient>
              </defs>
              <CartesianGrid strokeDasharray="3 3" stroke="#334155" vertical={false} />
              <XAxis 
                dataKey="iso_timestamp" 
                tickFormatter={(t) => t ? new Date(t).toLocaleTimeString([], {hour: '2-digit', minute:'2-digit'}) : ''}
                stroke="#64748b" 
                fontSize={10} 
                tickLine={false}
              />
              <YAxis domain={domain || ['auto', 'auto']} stroke="#64748b" fontSize={10} tickLine={false} axisLine={false} />
              
              {/* Medical-Grade Tooltip */}
              <Tooltip content={<MedicalTooltip metricName={metric} unit={unit} color={color} />} cursor={{ stroke: '#475569', strokeDasharray: '3 3' }} />

              {/* Normal Range Background (Clinical Thresholds) */}
              {normalRange && (
                <ReferenceArea y1={normalRange[0]} y2={normalRange[1]} fill="#10B981" fillOpacity={0.05} strokeOpacity={0} />
              )}

              {/* Min/Max Variance Band (Only for downsampled/aggregated data) */}
              {hasAggregation && (
                <>
                  <Area type="monotone" dataKey={`${metric}_max`} stackId="1" stroke="none" fill={color} fillOpacity={0.15} />
                  <Area type="monotone" dataKey={`${metric}_min`} stackId="2" stroke="none" fill="#0F172A" fillOpacity={1} />
                </>
              )}

              {/* Primary Trend Line (Average or Raw) */}
              <Line 
                type="monotone" 
                dataKey={`${metric}_avg`} 
                stroke={color} 
                strokeWidth={2} 
                dot={false} 
                activeDot={{ r: 5, stroke: "#fff", strokeWidth: 2 }} 
                isAnimationActive={false} // Crucial for performance on large datasets
              />
            </AreaChart>
          </ResponsiveContainer>
        )}
      </div>
    </div>
  );
}
