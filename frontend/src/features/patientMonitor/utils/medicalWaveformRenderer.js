// ═══════════════════════════════════════════════════════════════════════════
// FILE: src/features/patientMonitor/utils/medicalWaveformRenderer.js
// PURPOSE: High-performance medical waveform rendering engine for ECG/SPO2.
//          Consumes samples from WaveformRingBuffer and renders real-time
//          scrolling waveforms on HTML canvas using medical-grid semantics.
//          Handles signal normalization, lead/probe-off states, stale data
//          detection, freeze protection, sweep animation, and rendering
//          lifecycle management.
// ═══════════════════════════════════════════════════════════════════════════


import { wfLog } from "./wfLogger";

const BG = "#0a0d0e";
const DEFAULTS = {
  ecg: { sampleRateHz: 250, adcResolutionBits: 12, gain: 1, freezeThresholdMs: 150, verticalScale: 0.8, polarity: 1 },
  spo2: { sampleRateHz: 100, adcResolutionBits: 12, gain: 1, freezeThresholdMs: 150, verticalScale: 0.6, polarity: 1 },
};

export function normalizeAdcValue(rawValue, { adcResolutionBits, gain = 1, polarity = 1 }) {
  if (rawValue == null || rawValue === "" || !Number.isFinite(Number(rawValue))) return NaN;
  const midpoint = ((2 ** adcResolutionBits) - 1) / 2;
  return (Number(rawValue) - midpoint) * gain * (polarity >= 0 ? 1 : -1);
}

export class MedicalWaveformRenderer {
  constructor(canvas, options = {}) {
    if (!canvas) throw new Error("Canvas element is required");
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d", { alpha: false });
    if (!this.ctx) throw new Error("Canvas 2D context unavailable");
    this.channelType = options.channelType || "ecg";
    this.color = options.color || "#00FF41";
    this.onError = options.onError;
    this.sourceBuffer = options.sourceBuffer || null;
    this.sourceScratch = new Float32Array(1024);
    this.sweepSpeedMmPerSec = options.sweepSpeedMmPerSec || 25;
    this.eraseGapPx = options.eraseGapPx || 30;
    if (this.state !== "FROZEN_STALE" && this.state !== "ERROR") this.state = "RUNNING";
    this.queue = new Float32Array(2048);
    this.queueSize = 0;
    this.queueRead = 0;
    this.queueWrite = 0;
    this.cursorX = 0;
    this.lastY = null;
    this.currentRaw = NaN;
    this.lastFrameTime = 0;
    this.sampleAccumulator = 0;
    this.animationFrameId = null;
    this.isRunning = false;
    this.staleLogged = false;
    this.metadata = {};
    this.configure(options);
    this.resize();
  }

  configure(options = {}) {
    const fallback = DEFAULTS[this.channelType] || DEFAULTS.ecg;
    const numeric = (value, fallbackValue) => Number.isFinite(Number(value)) ? Number(value) : fallbackValue;
    const bits = numeric(options.adcResolutionBits, fallback.adcResolutionBits);
    const gain = numeric(options.gain, fallback.gain);
    const rate = numeric(options.sampleRateHz ?? options.sampleRate, fallback.sampleRateHz);
    const freeze = numeric(options.freezeThresholdMs, fallback.freezeThresholdMs);
    if (bits <= 0 || bits > 24 || gain === 0 || rate <= 0 || freeze < 0) {
      throw new Error(`Invalid waveform metadata for ${this.channelType}`);
    }
    this.metadata = {
      sampleRateHz: rate,
      adcResolutionBits: bits,
      gain,
      freezeThresholdMs: freeze,
      verticalScale: numeric(options.verticalScale, fallback.verticalScale),
      polarity: numeric(options.polarity, fallback.polarity) >= 0 ? 1 : -1,
      units: options.units || "adc_counts",
    };
    this.maxAdc = (2 ** bits) - 1;
    this.midpoint = this.maxAdc / 2;
    this.sampleIntervalMs = 1000 / rate;
    const required = Math.max(256, Math.ceil(rate * 3));
    if (required !== this.queue.length) {
      this.queue = new Float32Array(required);
      this.queueSize = 0; this.queueRead = 0; this.queueWrite = 0;
    }
    this.state = "RUNNING";
  }

  updateSignalState({ leadOff = false, probeOff = false, ageMs = 0, integrityStatus = null } = {}) {
    const wasFrozen = this.state === "FROZEN_STALE";
    const wasUnavailable = this.state === "SIGNAL_UNAVAILABLE";
    const off = this.channelType === "ecg" ? leadOff : probeOff;
    if (off) {
      this.state = this.channelType === "ecg" ? "LEAD_OFF" : "PROBE_OFF";
      return;
    }
    if (["NO_SIGNAL", "INVALID_SIGNAL", "TIMING_MISMATCH", "SEQUENCE_GAP"].includes(integrityStatus)) {
      this.state = "SIGNAL_UNAVAILABLE";
      if (this.isRunning) this.stop();
      return;
    }
    if (Number.isFinite(ageMs) && ageMs > this.metadata.freezeThresholdMs) {
      if (this.state !== "FROZEN_STALE") wfLog.warn("MedicalWaveformRenderer", "Signal became stale", { channel: this.channelType, ageMs, freezeThresholdMs: this.metadata.freezeThresholdMs });
      this.state = "FROZEN_STALE";
      if (this.isRunning) {
        if (this.animationFrameId != null) cancelAnimationFrame(this.animationFrameId);
        this.animationFrameId = null;
        this.isRunning = false;
      }
      return;
    }
    if (this.state !== "RUNNING") {
      this.lastY = null;
      this.staleLogged = false;
    }
    this.state = "RUNNING";
    if (wasFrozen || wasUnavailable) this.start();
  }

  attachBuffer(buffer) { this.sourceBuffer = buffer; }

  resize() {
    const dpr = window.devicePixelRatio || 1;
    const rect = this.canvas.getBoundingClientRect();
    this.width = Math.max(1, rect.width);
    this.height = Math.max(1, rect.height);
    this.canvas.width = Math.round(this.width * dpr);
    this.canvas.height = Math.round(this.height * dpr);
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    this.pxPerMm = 96 / 25.4;
    this.pxPerSecond = this.sweepSpeedMmPerSec * this.pxPerMm;
    this.pxPerFrameScale = this.pxPerSecond;
    this.cursorX = Math.min(this.cursorX, this.width);
    this.lastY = null;
    this.drawMedicalGrid();
  }

  drawMedicalGrid() {
    this.ctx.fillStyle = BG;
    this.ctx.fillRect(0, 0, this.width, this.height);
    this.ctx.lineWidth = 0.5;
    for (let x = 0; x < this.width; x += this.pxPerMm) {
      this.ctx.strokeStyle = Math.round(x / this.pxPerMm) % 5 === 0 ? "#1b2d28" : "#0e1a17";
      this.ctx.beginPath(); this.ctx.moveTo(x, 0); this.ctx.lineTo(x, this.height); this.ctx.stroke();
    }
    for (let y = 0; y < this.height; y += this.pxPerMm) {
      this.ctx.strokeStyle = Math.round(y / this.pxPerMm) % 5 === 0 ? "#1b2d28" : "#0e1a17";
      this.ctx.beginPath(); this.ctx.moveTo(0, y); this.ctx.lineTo(this.width, y); this.ctx.stroke();
    }
  }

  eraseBeam(x, width) {
    const erase = (start, size) => {
      if (size <= 0) return;
      this.ctx.fillStyle = BG;
      this.ctx.fillRect(start, 0, size, this.height);
      const first = Math.ceil(start / this.pxPerMm) * this.pxPerMm;
      for (let gx = first; gx < start + size; gx += this.pxPerMm) {
        this.ctx.strokeStyle = Math.round(gx / this.pxPerMm) % 5 === 0 ? "#1b2d28" : "#0e1a17";
        this.ctx.lineWidth = 0.5;
        this.ctx.beginPath(); this.ctx.moveTo(gx, 0); this.ctx.lineTo(gx, this.height); this.ctx.stroke();
      }
    };
    if (x + width <= this.width) erase(x, width);
    else { erase(x, this.width - x); erase(0, (x + width) - this.width); }
  }

  enqueue(value) {
    if (this.queueSize === this.queue.length) {
      this.queueRead = (this.queueRead + 1) % this.queue.length;
      this.queueSize -= 1;
      wfLog.warn("MedicalWaveformRenderer", "Renderer queue overflow; oldest sample dropped", { channel: this.channelType });
    }
    this.queue[this.queueWrite] = value == null || !Number.isFinite(Number(value)) ? NaN : Number(value);
    this.queueWrite = (this.queueWrite + 1) % this.queue.length;
    this.queueSize += 1;
  }

  ingestBatch(samples) {
    if (!samples) return;
    for (let i = 0; i < samples.length; i += 1) this.enqueue(samples[i]);
  }

  drainSourceBuffer() {
    if (!this.sourceBuffer) return;
    const available = Math.min(this.sourceBuffer.size, this.queue.length - this.queueSize, this.sourceScratch.length);
    if (available <= 0) return;
    const count = this.sourceBuffer.consumeInto(this.sourceScratch);
    for (let i = 0; i < count; i += 1) this.enqueue(this.sourceScratch[i]);
  }

  dequeue() {
    if (!this.queueSize) return NaN;
    const value = this.queue[this.queueRead];
    this.queueRead = (this.queueRead + 1) % this.queue.length;
    this.queueSize -= 1;
    return value;
  }

  normalizeSample(rawValue) {
    if (!Number.isFinite(rawValue)) return NaN;
    const centered = normalizeAdcValue(rawValue, this.metadata);
    const normalized = centered / this.midpoint;
    return this.height / 2 - normalized * (this.height * this.metadata.verticalScale / 2);
  }

  drawSegment(fromX, toX, y, breakPath = false) {
    const baseline = this.height / 2;
    this.ctx.strokeStyle = this.color;
    this.ctx.lineWidth = 2;
    this.ctx.beginPath();
    this.ctx.moveTo(fromX, breakPath ? baseline : (this.lastY ?? baseline));
    this.ctx.lineTo(toX, y);
    this.ctx.stroke();
  }

  drawFrame(deltaMs) {
    if (this.state === "FROZEN_STALE") return;
    const previousX = this.cursorX;
    const deltaX = (this.pxPerSecond * deltaMs) / 1000;
    const nextX = previousX + deltaX;
    this.eraseBeam(previousX + this.eraseGapPx, Math.max(deltaX + 5, this.eraseGapPx));
    if (this.state === "LEAD_OFF" || this.state === "PROBE_OFF") {
      this.drawSegment(previousX, nextX > this.width ? this.width : nextX, this.height / 2, true);
      this.lastY = this.height / 2;
    } else {
      this.sampleAccumulator += deltaMs;
      let value = this.currentRaw;
      while (this.sampleAccumulator >= this.sampleIntervalMs) {
        this.sampleAccumulator -= this.sampleIntervalMs;
        value = this.dequeue();
        this.currentRaw = value;
      }
      const y = this.normalizeSample(value);
      const isGap = Number.isNaN(y);
      this.drawSegment(previousX, nextX > this.width ? this.width : nextX, isGap ? this.height / 2 : y, isGap);
      this.lastY = isGap ? this.height / 2 : y;
    }
    if (nextX >= this.width) this.cursorX = nextX - this.width;
    else this.cursorX = nextX;
  }

  start() {
    if (this.isRunning) return;
    this.isRunning = true;
    this.lastFrameTime = performance.now();
    this.animationFrameId = requestAnimationFrame((time) => this._loop(time));
  }

  stop() {
    this.isRunning = false;
    if (this.animationFrameId != null) cancelAnimationFrame(this.animationFrameId);
    this.animationFrameId = null;
  }

  destroy() {
    this.stop();
    this.visibilityPaused = true;
    this.resumePending = false;
    if (this.handleVisibility) {
      document.removeEventListener("visibilitychange", this.handleVisibility);
      this.handleVisibility = null;
    }
    this.sourceBuffer = null;
  }

  _loop(currentTime) {
    if (!this.isRunning) return;
    try {
      this.drainSourceBuffer();
      const deltaMs = Math.min(100, Math.max(0, currentTime - this.lastFrameTime));
      this.lastFrameTime = currentTime;
      this.drawFrame(deltaMs);
      this.animationFrameId = requestAnimationFrame((time) => this._loop(time));
    } catch (error) {
      this.stop();
      this.state = "ERROR";
      wfLog.error("MedicalWaveformRenderer", "Render loop stopped after an error", { channel: this.channelType, error });
      this.onError?.(error);
    }
  }

  renderLeadOffFrame() {
    this.state = this.channelType === "ecg" ? "LEAD_OFF" : "PROBE_OFF";
  }
}

