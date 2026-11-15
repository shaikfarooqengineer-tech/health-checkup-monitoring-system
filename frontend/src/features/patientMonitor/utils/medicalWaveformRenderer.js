import { wfLog } from "./wfLogger";
import { normalizeRawAdc, waveformMetadata } from "./waveformSignalProcessor";

const BG = "#0a0d0e";
export const normalizeAdcValue = normalizeRawAdc;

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
    // Erase only the newly traversed strip plus a small anti-aliasing margin.
    // A large fixed erase rectangle deletes valid waveform content ahead of the
    // beam and presents as intermittent gaps on sparse/packetized streams.
    this.eraseGapPx = options.eraseGapPx || 8;
    this.state = "RUNNING";
    this.queue = new Float32Array(2048);
    this.queueSize = 0;
    this.queueRead = 0;
    this.queueWrite = 0;
    this.cursorX = 0;
    this.lastY = null;
    this.lastFrameTime = 0;
    this.sampleAccumulator = 0;
    this.animationFrameId = null;
    this.isRunning = false;
    this.staleLogged = false;
    this.visibilityPaused = false;
    this.resumePending = false;
    this.metadata = {};
    this.configure(options);
    this.resize();
    this.handleVisibility = () => {
      if (document.hidden) this.pauseForVisibility();
      else this.resumeAfterVisibility();
    };
    document.addEventListener("visibilitychange", this.handleVisibility);
  }

  configure(options = {}) {
    const previousState = this.state;
    this.metadata = waveformMetadata({ ...options, channelType: this.channelType }, this.channelType);
    const { adcResolutionBits: bits, gain, sampleRateHz: rate, freezeThresholdMs: freeze } = this.metadata;
    this.maxAdc = (2 ** bits) - 1;
    this.midpoint = this.maxAdc / 2;
    this.sampleIntervalMs = 1000 / rate;
    const required = Math.max(256, Math.ceil(rate * 3));
    if (required !== this.queue.length) {
      this.queue = new Float32Array(required);
      this.queueSize = 0; this.queueRead = 0; this.queueWrite = 0;
    }
    this.state = previousState === "FROZEN_STALE" ? "FROZEN_STALE" : "RUNNING";
  }

  updateSignalState({ leadOff = false, probeOff = false, ageMs = 0 } = {}) {
    const wasFrozen = this.state === "FROZEN_STALE";
    const off = this.channelType === "ecg" ? leadOff : probeOff;
    if (off) {
      this.state = this.channelType === "ecg" ? "LEAD_OFF" : "PROBE_OFF";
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
    if (wasFrozen) this.start();
  }

  attachBuffer(buffer) { this.sourceBuffer = buffer; }

  resize() {
    const dpr = window.devicePixelRatio || 1;
    const rect = this.canvas.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return false;
    const hasPreviousLayout = Number.isFinite(this.width) && Number.isFinite(this.height);
    const oldWidth = hasPreviousLayout ? this.width : rect.width;
    const oldHeight = hasPreviousLayout ? this.height : rect.height;
    const ratio = oldWidth > 0 ? this.cursorX / oldWidth : 0;
    if (hasPreviousLayout && Math.abs(oldWidth - rect.width) < 0.5 && Math.abs(oldHeight - rect.height) < 0.5 && this.canvas.width) return true;
    this.width = rect.width;
    this.height = rect.height;
    this.canvas.width = Math.round(this.width * dpr);
    this.canvas.height = Math.round(this.height * dpr);
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    this.pxPerMm = 96 / 25.4;
    this.pxPerSecond = this.sweepSpeedMmPerSec * this.pxPerMm;
    this.cursorX = Math.min(this.width, Math.max(0, ratio * this.width));
    this.lastY = null;
    this.drawMedicalGrid();
    return true;
  }

  pauseForVisibility() {
    this.visibilityPaused = true;
    this.resumePending = false;
    if (this.animationFrameId != null) cancelAnimationFrame(this.animationFrameId);
    this.animationFrameId = null;
    this.isRunning = false;
    this.sampleAccumulator = 0;
  }

  resyncQueueAfterVisibility() {
    this.queueSize = 0;
    this.queueRead = 0;
    this.queueWrite = 0;
    if (!this.sourceBuffer) return;
    const count = this.sourceBuffer.consumeInto(this.sourceScratch);
    const keep = Math.min(count, Math.max(32, Math.ceil(this.metadata.sampleRateHz * 0.25)));
    for (let i = count - keep; i < count; i += 1) this.enqueue(this.sourceScratch[i]);
  }

  resumeAfterVisibility() {
    if (!this.visibilityPaused || this.resumePending || this.state === "FROZEN_STALE") return;
    this.resumePending = true;
    requestAnimationFrame(() => requestAnimationFrame(() => {
      this.resumePending = false;
      if (document.hidden) return;
      if (!this.resize()) return;
      this.resyncQueueAfterVisibility();
      this.lastFrameTime = performance.now();
      this.sampleAccumulator = 0;
      this.visibilityPaused = false;
      this.start();
    }));
  }

  destroy() {
    this.stop();
    document.removeEventListener("visibilitychange", this.handleVisibility);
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
    if (rawValue == null || rawValue === "" || !Number.isFinite(Number(rawValue))) return NaN;
    const processed = this.metadata.mode === "raw_adc"
      ? normalizeRawAdc(rawValue, this.metadata)
      : Number(rawValue) * this.metadata.polarity;
    if (!Number.isFinite(processed)) return NaN;
    const denominator = this.metadata.mode === "raw_adc"
      ? this.midpoint * Math.max(1, Math.abs(this.metadata.gain))
      : 1;
    const normalized = Math.max(-1, Math.min(1, processed / denominator));
    return this.height / 2 - normalized * (this.height * this.metadata.verticalScale / 2);
  }

  drawFrame(deltaMs) {
    if (this.state === "FROZEN_STALE") return;
    const previousX = this.cursorX;
    const deltaX = (this.pxPerSecond * deltaMs) / 1000;
    const eraseWidth = Math.max(deltaX + 4, this.eraseGapPx);
    this.eraseBeam(previousX + deltaX, eraseWidth);
    const baseline = this.height / 2;
    const wrap = (x) => x >= this.width ? x - this.width : x;

    this.ctx.strokeStyle = this.color;
    this.ctx.lineWidth = 2;
    this.ctx.lineJoin = "round";
    this.ctx.lineCap = "round";

    if (this.state === "LEAD_OFF" || this.state === "PROBE_OFF") {
      const end = previousX + deltaX;
      this.ctx.beginPath();
      this.ctx.moveTo(previousX, baseline);
      if (end >= this.width) {
        this.ctx.lineTo(this.width, baseline);
        this.ctx.stroke();
        this.ctx.beginPath();
        this.ctx.moveTo(0, baseline);
        this.ctx.lineTo(end - this.width, baseline);
      } else {
        this.ctx.lineTo(end, baseline);
      }
      this.ctx.stroke();
      this.lastY = baseline;
      this.cursorX = wrap(end);
      return;
    }

    this.sampleAccumulator += deltaMs;
    const samplesDue = Math.floor(this.sampleAccumulator / this.sampleIntervalMs);
    this.sampleAccumulator -= samplesDue * this.sampleIntervalMs;
    if (samplesDue === 0) {
      const end = previousX + deltaX;
      // Advance the sweep without painting an artificial center baseline.
      // The canvas remains clean until a real waveform sample is available.
      this.cursorX = wrap(end);
      return;
    }

    const pixelsPerSample = this.pxPerSecond / this.metadata.sampleRateHz;
    let x = previousX;
    let pathOpen = false;
    let pathMode = "none";
    this.ctx.beginPath();
    for (let i = 0; i < samplesDue; i += 1) {
      // An empty queue is a transport underrun, not a clinical path break.
      // Keep the path on the baseline until samples resume. Only an explicit
      // NaN supplied by the source represents an invalid sample interval.
      const underrun = this.queueSize === 0;
      const value = underrun ? null : this.dequeue();
      const y = underrun ? NaN : this.normalizeSample(value);
      const nextX = x + pixelsPerSample;
      if (nextX >= this.width) {
        if (pathOpen) this.ctx.stroke();
        this.ctx.beginPath();
        pathOpen = false;
        pathMode = "none";
        x = 0;
      }
      // A queue underrun is a transport timing condition, not an invalid
      // source sample. Keep it on the same connected baseline path.
      const isGap = !underrun && Number.isNaN(y);
      if (underrun) {
        // Do not draw a synthetic baseline. End the current path so the next
        // real sample starts cleanly without a horizontal center line.
        if (pathOpen) this.ctx.stroke();
        this.ctx.beginPath();
        pathOpen = false;
        pathMode = "none";
        this.lastY = null;
        x += pixelsPerSample;
        continue;
      }
      if (isGap) {
        if (pathOpen) this.ctx.stroke();
        this.ctx.beginPath();
        pathOpen = false;
        pathMode = "none";
        this.lastY = null;
      } else {
        if (pathMode !== "signal") {
          if (!pathOpen) {
            this.ctx.beginPath(); this.ctx.moveTo(x, this.lastY ?? y); pathOpen = true;
          }
          this.ctx.lineTo(x, y);
          pathMode = "signal";
        } else {
          this.ctx.lineTo(Math.min(x + pixelsPerSample, this.width), y);
        }
        this.lastY = y;
      }
      x += pixelsPerSample;
    }
    if (pathOpen) this.ctx.stroke();
    this.cursorX = wrap(x);
  }

  start() {
    if (this.isRunning || this.visibilityPaused || document.hidden) return;
    this.isRunning = true;
    this.lastFrameTime = performance.now();
    this.animationFrameId = requestAnimationFrame((time) => this._loop(time));
  }

  stop() {
    this.isRunning = false;
    if (this.animationFrameId != null) cancelAnimationFrame(this.animationFrameId);
    this.animationFrameId = null;
  }

  _loop(currentTime) {
    if (!this.isRunning || this.visibilityPaused || document.hidden) return;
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

