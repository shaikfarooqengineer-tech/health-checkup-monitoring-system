import { wfLog } from "./wfLogger";

export const WAVEFORM_STATUS = Object.freeze({
  VALID_TIMED_SIGNAL: "VALID_TIMED_SIGNAL",
  VALID_BURST_SIGNAL: "VALID_BURST_SIGNAL",
  TIMING_MISMATCH: "TIMING_MISMATCH",
  SEQUENCE_GAP: "SEQUENCE_GAP",
  INVALID_SIGNAL: "INVALID_SIGNAL",
  NO_SIGNAL: "NO_SIGNAL",
});

export function validateWaveformPacket(channel = {}, channelType = "ecg") {
  const samples = Array.isArray(channel.samples) ? channel.samples : [];
  const integrity = channel.waveform_integrity || channel.waveformIntegrity || {};
  const timing = channel.timing || {};
  const count = Number(channel.sample_count ?? samples.length);
  const declaredRate = Number(channel.sample_rate_hz);
  const start = Number.isFinite(channel.sequence_start) ? Number(channel.sequence_start) : null;
  const end = Number.isFinite(channel.sequence_end) ? Number(channel.sequence_end) : null;
  const gaps = Array.isArray(channel.gaps) ? channel.gaps : [];
  const mismatch = Boolean(timing.rate_mismatch || integrity.rate_mismatch);
  const state = String(integrity.state || "").toUpperCase();

  if (!samples.length || count === 0 || ["WAITING", "UNAVAILABLE"].includes(state)) {
    return { status: WAVEFORM_STATUS.NO_SIGNAL, samples, declaredRate, start, end, gaps, reason: integrity.reason || "NO_SAMPLES" };
  }
  if (count !== samples.length || samples.some((sample) => !Number.isFinite(Number(sample)))) {
    return { status: WAVEFORM_STATUS.INVALID_SIGNAL, samples, declaredRate, start, end, gaps, reason: "SAMPLE_CONTRACT_INVALID" };
  }
  if (gaps.length || (start != null && end != null && end - start + 1 !== samples.length)) {
    return { status: WAVEFORM_STATUS.SEQUENCE_GAP, samples, declaredRate, start, end, gaps, reason: "SEQUENCE_GAP" };
  }
  if (mismatch) {
    wfLog.warn("WaveformTiming", `${channelType.toUpperCase()} timing mismatch`, { declaredRate, timing, integrity });
    return { status: WAVEFORM_STATUS.TIMING_MISMATCH, samples, declaredRate, start, end, gaps, reason: "RATE_MISMATCH" };
  }
  return {
    status: Number.isFinite(declaredRate) && declaredRate > 0 ? WAVEFORM_STATUS.VALID_TIMED_SIGNAL : WAVEFORM_STATUS.VALID_BURST_SIGNAL,
    samples, declaredRate, start, end, gaps, reason: null,
  };
}
