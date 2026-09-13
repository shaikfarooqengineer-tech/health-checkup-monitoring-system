// ═══════════════════════════════════════════════════════════════════════════
// FILE: src/features/patientMonitor/components/VitalsGrid.jsx
// PURPOSE: Grid of vital cards wired to active device tab settings.
//          Enforces strict data isolation between Sleep Monitor and BM tabs.
// ═══════════════════════════════════════════════════════════════════════════

import React from "react";
import { Heart, Wind, Activity, ThermometerSun, Moon, Gauge, Home } from "lucide-react";
import VitalCard from "./VitalCard";
import {
  getHrStatus,
  getBrStatus,
  getSpo2Status,
  getBpStatus,
  getTempStatus,
  getPresenceStatus,
  getPresenceValue,
} from "../utils/docHelpers";

const VitalsGrid = React.memo(function VitalsGrid({
  deviceType, // "sleep_monitor" or "BM"
  telemetry,  // Tab-scoped device telemetry data (or fallback liveDoc)
  devices = null, // liveDoc.devices mapping
  // Legacy / fallback props
  hr,
  br,
  spo2,
  bp,
  temp,
  sleeping,
  humanDetected,
  sleepQuality,
  heartbeatConfidence,
  breathConfidence,
  lux,
  distance,
}) {
  // Determine active tab rendering type
  const effectiveType = deviceType || (devices?.BM && !devices?.sleep_monitor ? "BM" : "sleep_monitor");
  const isDual = Boolean(devices?.sleep_monitor) && Boolean(devices?.BM);

  // Render helper for source badges on label
  const renderLabel = (text, source) => {
    if (!isDual) return text;
    const isBM = source === "BM";
    const badgeBg = isBM 
      ? "bg-amber-50 text-amber-700 border-amber-200 dark:bg-amber-950/20 dark:text-amber-400 dark:border-amber-900/50" 
      : "bg-indigo-50 text-indigo-700 border-indigo-200 dark:bg-indigo-950/20 dark:text-indigo-400 dark:border-indigo-900/50";
    return (
      <span className="flex items-center gap-1.5 flex-wrap">
        {text}
        <span className={`text-[10px] px-1 py-0.2 rounded border font-semibold ${badgeBg}`}>
          {source}
        </span>
      </span>
    );
  };

  // ─── Data Extraction & Fallbacks ───
  const resolvedHr = telemetry?.hr !== undefined ? telemetry.hr : hr;
  const resolvedBr = telemetry?.rr !== undefined ? telemetry.rr : (telemetry?.br !== undefined ? telemetry.br : br);
  const resolvedSpo2 = telemetry?.spo2 !== undefined ? telemetry.spo2 : spo2;
  
  const resolvedBp = (telemetry?.sys !== undefined && telemetry?.dia !== undefined) 
    ? { systolic: telemetry.sys, diastolic: telemetry.dia, raw: `${telemetry.sys}/${telemetry.dia}` }
    : (telemetry?.bp !== undefined ? telemetry.bp : bp);
  const resolvedMeanBp = telemetry?.mean_bp !== undefined ? telemetry.mean_bp : (bp?.mean_bp);
  
  const resolvedTemp = telemetry?.temp !== undefined ? telemetry.temp : temp;

  // Presence / Sleep
  const resolvedSleeping = telemetry?.sleeping !== undefined ? telemetry.sleeping : sleeping;
  const resolvedHumanDetected = telemetry?.hu !== undefined ? telemetry.hu : (telemetry?.human_detected !== undefined ? telemetry.human_detected : humanDetected);
  const resolvedSleepQuality = telemetry?.sleep_quality !== undefined ? telemetry.sleep_quality : sleepQuality;
  
  // Sleep presence metadata
  const distanceVal = telemetry?.di !== undefined ? telemetry.di : (telemetry?.distance !== undefined ? telemetry.distance : distance);
  const isNumericDistance = distanceVal != null && typeof distanceVal !== "boolean" && !isNaN(Number(distanceVal));
  const distanceText = isNumericDistance ? ` · Dist: ${Number(distanceVal).toFixed(1)}m` : "";
  
  const isNumericSleepQuality = resolvedSleepQuality != null && typeof resolvedSleepQuality !== "boolean" && !isNaN(Number(resolvedSleepQuality));
  const sleepQualityText = isNumericSleepQuality ? `Quality: ${(Number(resolvedSleepQuality) * 100).toFixed(0)}%` : "Quality: —";
  const sleepStageText = `${telemetry?.sg ? `Stage: ${telemetry.sg}` : sleepQualityText}${distanceText}`;

  // NEWS2 / Cardiac Risk (Updated for v2.0.0 nested schema)
  const resolvedNews2Score = telemetry?.news2_score !== undefined 
    ? telemetry.news2_score 
    : (telemetry?.clinical?.news2?.total_score ?? telemetry?.news2?.total_score);

  const resolvedNews2Band = telemetry?.news2_band !== undefined 
    ? telemetry.news2_band 
    : (telemetry?.clinical?.news2?.band ?? telemetry?.news2?.band);

  // CRITICAL: Guard to prevent false "Normal" badges when data is missing
  const hasNews2Data = resolvedNews2Score !== undefined && resolvedNews2Score !== null;

  const riskProb = telemetry?.cardiac_risk_probability !== undefined 
    ? telemetry.cardiac_risk_probability 
    : (telemetry?.clinical?.hrv?.confidence ?? telemetry?.cardiac_risk?.probability);

  const isNumericRiskProb = riskProb != null && typeof riskProb !== "boolean" && !isNaN(Number(riskProb));
  const rhythmText = `Rhythm: ${telemetry?.clinical?.hrv?.label || telemetry?.cardiac_risk_label || "Normal Rhythm"}${isNumericRiskProb ? ` (${(Number(riskProb) * 100).toFixed(0)}%)` : ""}`;


  // Status badge derivations
  const hrStatus   = getHrStatus(resolvedHr);
  const brStatus   = getBrStatus(resolvedBr);
  const spo2Status = getSpo2Status(resolvedSpo2);
  const bpStatus   = getBpStatus(resolvedBp);
  const tempStatus = getTempStatus(resolvedTemp);
  const presStatus = getPresenceStatus({ sleeping: resolvedSleeping, human_detected: resolvedHumanDetected });

  return (
    <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
      {/* ───────────────────────────────────────────────────────────────────────
          SLEEP MONITOR TAB
      ─────────────────────────────────────────────────────────────────────── */}
      {effectiveType === "sleep_monitor" && (
        <>
          {/* 1. Heart Rate */}
          <VitalCard
            label={renderLabel("Heart Rate", "Sleep Monitor")}
            value={resolvedHr ?? "—"}
            unit="bpm"
            subLabel={`Confidence: ${heartbeatConfidence != null && typeof heartbeatConfidence !== "boolean" && !isNaN(Number(heartbeatConfidence)) ? `${Number(heartbeatConfidence).toFixed(1)}%` : "—"}`}
            icon={Heart}
            iconColorClass="icon-heart"
            badgeText={hrStatus.text}
            badgeColor={hrStatus.color}
          />

          {/* 2. Respiration Rate */}
          <VitalCard
            label={renderLabel("Respiration", "Sleep Monitor")}
            value={resolvedBr ?? "—"}
            unit="breaths/min"
            subLabel={`Confidence: ${breathConfidence != null && typeof breathConfidence !== "boolean" && !isNaN(Number(breathConfidence)) ? `${Number(breathConfidence).toFixed(1)}%` : "—"}`}
            icon={Wind}
            iconColorClass="icon-breath"
            badgeText={brStatus.text}
            badgeColor={brStatus.color}
          />

          {/* 3. Sleep / Presence */}
          <VitalCard
            label={renderLabel("Sleep / Presence", "Sleep Monitor")}
            value={getPresenceValue({ sleeping: resolvedSleeping, human_detected: resolvedHumanDetected })}
            subLabel={sleepStageText}
            icon={Moon}
            iconColorClass="icon-sleep"
            badgeText={presStatus.text}
            badgeColor={presStatus.color}
          />

          {/* 4. Room Environment (Ambient Status) */}
          <VitalCard
            label={renderLabel("Room Environment", "Sleep Monitor")}
            value={`${telemetry?.lux ?? lux ?? "—"} lx`}
            subLabel={`Ambient Temp: ${telemetry?.temp ?? temp ?? "—"}°C`}
            icon={Home}
            iconColorClass="icon-temp"
            badgeText="Normal"
            badgeColor="bg-green-500 text-white"
          />
        </>
      )}

      {/* ───────────────────────────────────────────────────────────────────────
          BERRY WEARABLE TAB
      ─────────────────────────────────────────────────────────────────────── */}
      {effectiveType === "BM" && (
        <>
          {/* 1. Heart Rate */}
          <VitalCard
            label={renderLabel("Heart Rate", "BM")}
            value={resolvedHr ?? "—"}
            unit="bpm"
            subLabel="Sourced from Berry Monitor"
            icon={Heart}
            iconColorClass="icon-heart"
            badgeText={hrStatus.text}
            badgeColor={hrStatus.color}
          />

          {/* 2. Respiration Rate (If present) */}
          {resolvedBr !== null && resolvedBr !== undefined && (
            <VitalCard
              label={renderLabel("Respiration", "BM")}
              value={resolvedBr}
              unit="breaths/min"
              subLabel="Sourced from Berry Monitor"
              icon={Wind}
              iconColorClass="icon-breath"
              badgeText={brStatus.text}
              badgeColor={brStatus.color}
            />
          )}

          {/* 3. SpO2 */}
          <VitalCard
            label={renderLabel("SpO2", "BM")}
            value={resolvedSpo2 ?? "—"}
            unit="%"
            icon={Activity}
            iconColorClass="icon-spo2"
            badgeText={spo2Status.text}
            badgeColor={spo2Status.color}
          />

          {/* 4. Blood Pressure */}
          <VitalCard
            label={renderLabel("Blood Pressure", "BM")}
            value={resolvedBp?.raw ?? "—/—"}
            unit="mmHg"
            subLabel={`MAP: ${resolvedMeanBp ?? "—"} mmHg`}
            icon={Gauge}
            iconColorClass="icon-bp"
            badgeText={bpStatus.text}
            badgeColor={bpStatus.color}
          />

          {/* 5. Temperature */}
          <VitalCard
            label={renderLabel("Temperature", "BM")}
            value={resolvedTemp ?? "—"}
            unit="°C"
            icon={ThermometerSun}
            iconColorClass="icon-temp"
            badgeText={tempStatus.text}
            badgeColor={tempStatus.color}
          />

          {/* 6. NEWS2 Score Card */}
          <VitalCard
            label={renderLabel("NEWS2 Score", "BM")}
            value={hasNews2Data ? resolvedNews2Score : "—"}
            unit=""
            subLabel={hasNews2Data ? rhythmText : "Awaiting clinical data..."}
            icon={Gauge}
            iconColorClass="icon-sleep"
            badgeText={
              !hasNews2Data ? "Awaiting Data" :
              resolvedNews2Band ? `${resolvedNews2Band} Risk` : "Normal"
            }
            badgeColor={
              !hasNews2Data 
                ? "bg-slate-100 text-slate-600 border-slate-200 dark:bg-slate-800 dark:text-slate-400 dark:border-slate-700"
                : resolvedNews2Band === "High"
                  ? "bg-rose-50 text-rose-700 border-rose-200 dark:bg-rose-950/20 dark:text-rose-400 dark:border-rose-900/50"
                  : resolvedNews2Band === "Medium" || resolvedNews2Band === "Med"
                    ? "bg-amber-50 text-amber-700 border-amber-200 dark:bg-amber-950/20 dark:text-amber-400 dark:border-amber-900/50"
                    : "bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-950/20 dark:text-emerald-400 dark:border-emerald-900/50"
            }
          />
        </>
      )}
    </div>
  );
});

VitalsGrid.displayName = "VitalsGrid";
export default VitalsGrid;
