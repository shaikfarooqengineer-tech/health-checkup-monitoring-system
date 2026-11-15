import { wfLog } from "./wfLogger";

export function waveformMetadata(channel = {}, channelType = "ecg") {
  const defaults = channelType === "spo2"
    ? { sampleRateHz: 100, adcResolutionBits: 12, gain: 1, verticalScale: 0.6, freezeThresholdMs: 150 }
    : { sampleRateHz: 250, adcResolutionBits: 12, gain: 1, verticalScale: 0.8, freezeThresholdMs: 150 };
  const mode = channel.signal_mode || channel.signalMode || channel.mode || (channel.units && channel.units !== "adc_counts" ? "processed" : "raw_adc");
  const value = (candidate, fallback) => Number.isFinite(Number(candidate)) ? Number(candidate) : fallback;
  const result = {
    channelType,
    mode,
    sampleRateHz: value(channel.sample_rate_hz ?? channel.sampleRateHz, defaults.sampleRateHz),
    adcResolutionBits: value(channel.adc_resolution_bits ?? channel.adcResolutionBits, defaults.adcResolutionBits),
    gain: value(channel.gain, defaults.gain),
    verticalScale: value(channel.vertical_scale ?? channel.verticalScale, defaults.verticalScale),
    freezeThresholdMs: value(channel.freeze_threshold_ms ?? channel.freezeThresholdMs, defaults.freezeThresholdMs),
    polarity: value(channel.polarity, 1) >= 0 ? 1 : -1,
    units: channel.units || "adc_counts",
  };
  const missing = ["sample_rate_hz", "adc_resolution_bits", "gain", "freeze_threshold_ms"].filter((key) => channel[key] == null && channel[{ sample_rate_hz: "sampleRateHz", adc_resolution_bits: "adcResolutionBits", gain: "gain", freeze_threshold_ms: "freezeThresholdMs" }[key]] == null);
  if (missing.length) wfLog.warn("WaveformMetadata", "Using explicit waveform metadata fallback", { channelType, missing, defaults });
  const invalid = result.adcResolutionBits <= 0 || result.adcResolutionBits > 24 || result.sampleRateHz <= 0 || result.gain === 0;
  if (invalid) throw new Error(`Invalid ${channelType} waveform metadata`);
  return result;
}

export function normalizeRawAdc(rawValue, metadata) {
  if (rawValue == null || rawValue === "" || !Number.isFinite(Number(rawValue))) return NaN;
  const midpoint = ((2 ** metadata.adcResolutionBits) - 1) / 2;
  return (Number(rawValue) - midpoint) * metadata.gain * metadata.polarity;
}

export function inspectWaveformBatch(samples, metadata) {
  const values = Array.from(samples || []).map(Number).filter(Number.isFinite);
  if (!values.length) return { count: 0, min: null, max: null, mean: null, uniqueCount: 0, repeatedAdjacent: 0 };
  let repeatedAdjacent = 0;
  for (let i = 1; i < values.length; i += 1) if (values[i] === values[i - 1]) repeatedAdjacent += 1;
  const min = Math.min(...values); const max = Math.max(...values);
  return {
    count: values.length,
    min,
    max,
    mean: values.reduce((sum, value) => sum + value, 0) / values.length,
    uniqueCount: new Set(values).size,
    repeatedAdjacent,
    sampleRateHz: metadata.sampleRateHz,
    units: metadata.units,
    mode: metadata.mode,
  };
}

