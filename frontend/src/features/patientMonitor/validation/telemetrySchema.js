// ═══════════════════════════════════════════════════════════════════════════
// FILE: src/features/patientMonitor/validation/telemetrySchema.js
// PURPOSE: Zod runtime validation for raw MongoDB telemetry documents.
//          Every incoming packet (WS or HTTP) is validated before state update.
// ═══════════════════════════════════════════════════════════════════════════

import { z } from "zod";

/**
 * TelemetrySchema — matches the raw MongoDB telemetry document exactly.
 * Every field is nullable/optional because any given packet may omit fields.
 * Schema relaxed on event_id, device_type, and device_id to safely support
 * offline fallback/empty packets without discarding validation runs.
 */
// ─── NEW: v2.0.0 Nested Sub-Schemas ───────────────────────────────────────
const WaveformTimingSchema = z.object({
  window_start_ms: z.number().nullable().optional(),
  window_end_ms: z.number().nullable().optional(),
  window_duration_ms: z.number().nullable().optional(),
  sample_duration_ms: z.number().nullable().optional(),
  source_age_ms: z.number().nullable().optional(),
  stale: z.boolean().nullable().optional(),
  rate_basis: z.string().nullable().optional(),
  rate_observation_seconds: z.number().nullable().optional(),
  observed_delivery_rate_hz: z.number().nullable().optional(),
  rate_mismatch: z.boolean().nullable().optional(),
}).passthrough().optional();

const WaveformChannelSchema = z.object({
  sample_rate_hz: z.number().nullable().optional(),
  samples: z.array(z.union([z.number(), z.string()])).nullable().optional(), // Handles ADC ints or stringified numbers
  sample_count: z.number().nullable().optional(),
  sequence_start: z.number().nullable().optional(),
  sequence_end: z.number().nullable().optional(),
  gaps: z.array(z.any()).optional(),
  batch_timestamp_ms: z.number().nullable().optional(),
  freeze_threshold_ms: z.number().nullable().optional(),
  gain: z.number().nullable().optional(),
  units: z.string().nullable().optional(),
  signal_mode: z.enum(["raw_adc", "processed"]).nullable().optional(),
  polarity: z.number().nullable().optional(),
  vertical_scale: z.number().nullable().optional(),
  adc_resolution_bits: z.number().nullable().optional(),
  lead_off: z.boolean().nullable().optional(),
  probe_off: z.boolean().nullable().optional(),
  signal_quality: z.object({
    data_freshness: z.object({
      age_ms: z.number().nullable().optional(),
      source_age_ms: z.number().nullable().optional(),
      stale: z.boolean().nullable().optional(),
    }).passthrough().optional(),
  }).passthrough().optional(),
  timing: WaveformTimingSchema,
}).passthrough();

const VitalsMetricsSchema = z.object({
  hr: z.number().nullable().optional(),
  rr: z.number().nullable().optional(),
  spo2: z.number().nullable().optional(),
  pulse_rate: z.number().nullable().optional(),
  temp: z.number().nullable().optional(),
  sys: z.number().nullable().optional(),
  dia: z.number().nullable().optional(),
  mean_bp: z.number().nullable().optional(),
  cuff_pressure: z.number().nullable().optional(),
}).passthrough();

const ClinicalNews2Schema = z.object({
  valid: z.boolean().optional(),
  total_score: z.number().nullable().optional(),
  band: z.string().nullable().optional(),
  breakdown: z.any().optional(),
}).passthrough();

const ClinicalFusionSchema = z.object({
  final_condition: z.string().nullable().optional(),
  final_risk_level: z.string().nullable().optional(),
  final_explanation: z.string().nullable().optional(),
}).passthrough();

const ClinicalDataSchema = z.object({
  news2: ClinicalNews2Schema.optional(),
  hrv: z.any().optional(), // Expand if strict typing is needed
  fusion: ClinicalFusionSchema.optional(),
  recovery_index: z.any().optional(),
  hr_status: z.any().optional(),
}).passthrough();

// ─── UPDATED: BerryDeviceSchema (CLEAN BREAK ENFORCED) ────────────────────
const BerryDeviceSchema = z.object({
  device_id: z.string().optional(),
  device_type: z.literal("BM").optional(),
  is_online: z.boolean().optional(),
  source: z.string().optional(),
  epoch: z.union([z.number(), z.string()]).nullable().optional(),
  iso_timestamp: z.string().nullable().optional(),
  device: z.any().optional(),
  patient: z.any().optional(),
  timestamps: z.any().optional(),
  signal_quality: z.any().optional(),
  vitals: z.any().optional(),
  waveforms: z.object({
    ecg: WaveformChannelSchema.optional(),
    spo2: WaveformChannelSchema.optional(),
  }).passthrough().optional(),
  clinical: z.any().optional(),
  triggers_alarms: z.any().optional(),
  metadata: z.any().optional(),
  hr: z.number().nullable().optional(),
  rr: z.number().nullable().optional(),
  spo2: z.number().nullable().optional(),
  sys: z.number().nullable().optional(),
  dia: z.number().nullable().optional(),
  temp: z.number().nullable().optional(),
}).passthrough();
const SleepMonitorDeviceSchema = z.object({
  device_id: z.string().optional(),
  device_type: z.string().optional(),
  is_online: z.boolean().optional(),
  hr: z.number().nullable().optional(),
  br: z.number().nullable().optional(),
  sg: z.string().nullable().optional(),
  qq: z.number().nullable().optional(),
  fl: z.boolean().optional(),
  fs: z.string().nullable().optional(),
}).passthrough();

export const TelemetrySchema = z.object({
  _id:                  z.any().optional(),
  event_id:             z.string().optional(), // 🌟 Made optional to support offline envelopes
  device_type:          z.string().nullable().optional(), // 🌟 Made optional to support offline envelopes
  device_id:            z.string().optional(), // 🌟 Made optional to support offline envelopes
  source:               z.enum(["live", "empty", "stale", "database"]).optional(),
  no_device:            z.boolean().optional(),
  firmware:             z.union([z.string(), z.number()]).nullable().optional(),
  client_id:            z.string().nullable().optional(),
  status:               z.string().nullable().optional(),
  uptime_ms:            z.number().nullable().optional(),
  ts:                   z.union([z.number(), z.object({ $numberLong: z.string() })]).nullable().optional(),
  epoch:                z.union([z.number(), z.string()]).nullable().optional(),
  timestamp:            z.string().nullable().optional(),
  iso_timestamp:        z.string().nullable().optional(),
  human_detected:       z.boolean().nullable().optional(),
  distance:             z.number().nullable().optional(),
  lux:                  z.number().nullable().optional(),
  hr:                   z.number().nullable().optional(),
  rr:                   z.number().nullable().optional(),
  br:                   z.number().nullable().optional(),
  spo2:                 z.number().nullable().optional(),
  sys:                  z.number().nullable().optional(),
  dia:                  z.number().nullable().optional(),
  bp: z.object({
    systolic:           z.number().nullable().optional(),
    diastolic:          z.number().nullable().optional(),
    raw:                z.string().nullable().optional(),
  }).nullable().optional(),
  temp:                 z.number().nullable().optional(),
  heartbeat_confidence: z.number().nullable().optional(),
  breath_confidence:    z.number().nullable().optional(),
  sleep_quality:        z.number().nullable().optional(),
  confidence:           z.number().nullable().optional(),
  sleeping:             z.boolean().nullable().optional(),
  high_load:            z.boolean().nullable().optional(),
  alert_level:          z.string().nullable().optional(),
  schema:               z.string().optional(),
  site_id:              z.string().optional(),
  room_id:              z.string().optional(),
  hh:                   z.boolean().optional(),
  bl:                   z.boolean().optional(),
  bs:                   z.number().optional(),
  aw:                   z.boolean().optional(),
  aa:                   z.boolean().optional(),
  al:                   z.string().nullable().optional(),

  // ─── Alert Payload Fields ───
  fl:                   z.boolean().nullable().optional(),
  fs:                   z.string().nullable().optional(),
  bx:                   z.boolean().nullable().optional(),
  im:                   z.boolean().nullable().optional(),
  po:                   z.boolean().nullable().optional(),
  dt:                   z.boolean().nullable().optional(),
  rl:                   z.boolean().nullable().optional(),
  mp:                   z.boolean().nullable().optional(),

  // ─── Sleep Payload Fields ───
  sa:                   z.boolean().nullable().optional(),
  sg:                   z.string().nullable().optional(),
  qq:                   z.number().nullable().optional(),
  di:                   z.union([z.boolean(), z.number()]).nullable().optional(),
  sr:                   z.boolean().nullable().optional(),

  devices: z.object({
    sleep_monitor: SleepMonitorDeviceSchema.optional(),
    BM: BerryDeviceSchema.optional(),
  }).optional(),
}).passthrough(); // Passthrough remains as final structural safety net

/**
 * parsePacket — validate a raw JSON payload against TelemetrySchema.
 * @param {unknown} raw — the raw parsed JSON from WS or HTTP
 * @returns {{ success: boolean, data?: object, error?: object }}
 */
export function parsePacket(raw) {
  const result = TelemetrySchema.safeParse(raw);
  if (result.success) {
    return { success: true, data: result.data };
  } else {
    console.error("🚨 Zod Validation Failed:", result.error.format());
    console.warn("📦 Dropped Payload:", raw);
    return { success: false, error: result.error };
  }
}
