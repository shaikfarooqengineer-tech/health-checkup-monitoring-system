export class MedicalWaveformRenderer {
  constructor(canvas, options = {}) {
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d', { alpha: false }); // alpha:false for performance
    
    // Clinical Configuration
    this.sampleRate = options.sampleRate || 250; // 250 for ECG, 100 for SpO2
    this.sweepSpeedMmPerSec = 25; // Standard medical sweep speed
    this.eraseGapPx = 30; // Erase head width
    this.color = options.color || '#00FF41'; // Medical Phosphor Green / Cyan
    this.baseline = options.baseline ?? 128;
    this.amplitude = options.amplitude ?? 128;
    this.center = options.center ?? 0.5;
    
    // State
    this.queue = [];
    this.cursorX = 0;
    this.lastY = null;
    this.isRunning = false;
    this.animationFrameId = null;
    this.lastFrameTime = 0;
    this.accumulatedTime = 0;
    this.streamSessionId = null;
    this.lastSequenceEnd = null;
    this.trimmedSamples = 0;
    this.maxFrameDelta = 0;
    
    // Derived metrics (calculated on init/resize)
    this.width = 0;
    this.height = 0;
    this.pxPerMm = 0;
    this.pxPerSec = 0;
    this.pxPerSample = 0;

    this.initDimensions();
  }

  initDimensions() {
    const dpr = window.devicePixelRatio || 1;
    const rect = this.canvas.getBoundingClientRect();
    // Hidden panels and transient browser resizes can briefly report zero size.
    if (!Number.isFinite(rect.width) || !Number.isFinite(rect.height) || rect.width <= 0 || rect.height <= 0) {
      return false;
    }
    this.width = rect.width;
    this.height = rect.height;
    
    // High-DPI scaling
    this.canvas.width = Math.max(1, Math.round(this.width * dpr));
    this.canvas.height = Math.max(1, Math.round(this.height * dpr));
    this.devicePixelRatio = dpr;
    this.ctx.scale(dpr, dpr);

    // 96 DPI standard: 1 inch = 25.4 mm
    this.pxPerMm = 96 / 25.4; 
    this.pxPerSec = this.sweepSpeedMmPerSec * this.pxPerMm;
    this.pxPerSample = this.pxPerSec / this.sampleRate;
    
    this.drawMedicalGrid();
    this.gridImage = this.ctx.getImageData(0, 0, this.canvas.width, this.canvas.height);
    return true;
  }

  // CRITICAL: Responsive handling for sidebar toggles / window resizing
  resize() {
    if (!this.initDimensions()) return;
    // Reset cursor to prevent drawing artifacts after resize
    this.cursorX = 0; 
    this.lastY = null;
  }

  drawMedicalGrid() {
    // Dark clinical background
    this.ctx.fillStyle = '#0a0d0e';
    this.ctx.fillRect(0, 0, this.width, this.height);

    this.ctx.lineWidth = 0.5;
    const pxPerMm = this.pxPerMm;

    // Draw Vertical Lines
    for (let x = 0; x < this.width; x += pxPerMm) {
      const isMajor = Math.round(x / pxPerMm) % 5 === 0;
      this.ctx.strokeStyle = isMajor ? '#1b2d28' : '#0e1a17';
      this.ctx.beginPath();
      this.ctx.moveTo(x, 0);
      this.ctx.lineTo(x, this.height);
      this.ctx.stroke();
    }

    // Draw Horizontal Lines
    for (let y = 0; y < this.height; y += pxPerMm) {
      const isMajor = Math.round(y / pxPerMm) % 5 === 0;
      this.ctx.strokeStyle = isMajor ? '#1b2d28' : '#0e1a17';
      this.ctx.beginPath();
      this.ctx.moveTo(0, y);
      this.ctx.lineTo(this.width, y);
      this.ctx.stroke();
    }
  }

  ingestBatch(samples, gaps = [], metadata = {}) {
    if (!samples || samples.length === 0) return;
    const { sequenceStart, sessionId, sampleRate, streamEpoch = 0, monitorId = '', sourceAgeMs } = metadata;
    const identity = `${monitorId}|${sessionId ?? 'legacy'}|${streamEpoch}`;
    const base = `${monitorId}|${sessionId ?? 'legacy'}`;
    if (this.streamBase === base && this.streamEpoch > streamEpoch) return;
    if (identity !== this.streamSessionId) {
      this.queue = [];
      this.lastY = null;
      this.lastSequenceEnd = null;
      this.accumulatedTime = 0;
      this.streamSessionId = identity;
      this.streamBase = base;
      this.streamEpoch = streamEpoch;
    }
    if (Number.isFinite(sourceAgeMs) && sourceAgeMs > 2000) return;
    if (Number.isFinite(sampleRate) && sampleRate > 0 && sampleRate !== this.sampleRate) {
      this.sampleRate = sampleRate;
      this.pxPerSample = this.pxPerSec / sampleRate;
      this.queue = [];
      this.lastY = null;
      this.accumulatedTime = 0;
    }
    const sequenced = Number.isSafeInteger(sequenceStart) && sequenceStart >= 0;
    const skip = sequenced && this.lastSequenceEnd !== null
      ? Math.max(0, this.lastSequenceEnd + 1 - sequenceStart) : 0;
    // Analytics updates, HTTP snapshots and reconnects can repeat the latest batch.
    if (skip >= samples.length) return;
    const discontinuity = sequenced && this.lastSequenceEnd !== null &&
      sequenceStart + skip > this.lastSequenceEnd + 1;
    const gapBreakpoints = new Set(gaps.map(g => g.before_seq));
    for (let i = skip; i < samples.length; i++) {
      this.queue.push({
        val: Number(samples[i]),
        isGap: (i === skip && discontinuity) || gapBreakpoints.has(sequenced ? sequenceStart + i : i)
      });
    }
    if (sequenced) this.lastSequenceEnd = sequenceStart + samples.length - 1;
    // Trim after appending so a large batch cannot leave a long playback backlog.
    const maxQueueSize = this.sampleRate * 2;
    if (this.queue.length > maxQueueSize) {
      this.trimmedSamples += this.queue.length - maxQueueSize;
      this.queue.splice(0, this.queue.length - maxQueueSize);
      this.queue[0].isGap = true;
      this.lastY = null;
    }
  }

  normalizeSample(val) {
    // Subclasses or options can override this for SpO2 vs ECG
    // Default ECG: 8-bit, baseline 128, centered vertically
    const normalized = (val - this.baseline) / this.amplitude;
    // Map to screen: Center is height/2. Amplitude takes up 80% of screen height.
    return this.height * this.center - (normalized * (this.height * 0.4));
  }

  start() {
    if (this.isRunning) return;
    this.isRunning = true;
    this.accumulatedTime = 0;
    this.lastFrameTime = performance.now();
    this.renderLoop(this.lastFrameTime);
  }

  stop() {
    this.isRunning = false;
    if (this.animationFrameId) {
      cancelAnimationFrame(this.animationFrameId);
      this.animationFrameId = null;
    }
  }

  renderLoop(currentTime) {
    if (!this.isRunning) return;
    
    // Follow elapsed wall-clock time even when the browser throttles animation frames.
    // The two-second queue bound prevents replaying an old backlog on resume.
    const elapsed = Math.max(0, currentTime - this.lastFrameTime);
    this.maxFrameDelta = Math.max(this.maxFrameDelta, elapsed);
    const delta = Math.min(2000, elapsed);
    this.lastFrameTime = currentTime;
    this.accumulatedTime += delta;

    const sampleIntervalMs = 1000 / this.sampleRate;

    // Consume the native number of samples for the time that actually elapsed.
    while (this.accumulatedTime >= sampleIntervalMs && this.queue.length > 0) {
      const point = this.queue.shift();
      this.renderSample(point);
      this.accumulatedTime -= sampleIntervalMs;
    }
    
    // If queue is empty, reset accumulated time to prevent a massive jump when data resumes
    if (this.queue.length === 0) {
      this.accumulatedTime = 0; 
    }
    this.canvas.setAttribute?.('data-queued-samples', String(this.queue.length));
    this.canvas.setAttribute?.('data-trimmed-samples', String(this.trimmedSamples));
    this.canvas.setAttribute?.('data-max-frame-ms', String(Math.round(this.maxFrameDelta)));

    this.animationFrameId = requestAnimationFrame((t) => this.renderLoop(t));
  }

  renderSample(point) {
    if (!this.gridImage || this.width <= 0 || this.height <= 0) return;
    const valid = Number.isFinite(point.val);
    const y = valid ? this.normalizeSample(point.val) : null;
    const nextX = this.cursorX + this.pxPerSample;

    // Restore just the sweep head, keeping the grid and previous sweep visible.
    const eraseWidth = Math.min(this.width, this.eraseGapPx + this.pxPerSample + 1);
    const restore = (start, width) => {
      if (width <= 0) return;
      const left = Math.floor(start * this.devicePixelRatio);
      const right = Math.ceil((start + width) * this.devicePixelRatio);
      this.ctx.putImageData(this.gridImage, 0, 0, left, 0, right - left, this.canvas.height);
    };
    // Leave the current stroke's antialiased pixels intact at fractional X positions.
    const eraseStart = (this.cursorX + 3) % this.width;
    const firstWidth = Math.min(eraseWidth, this.width - eraseStart);
    restore(eraseStart, firstWidth);
    restore(0, eraseWidth - firstWidth);

    // 2. Draw trace
    if (valid && this.lastY !== null && !point.isGap) {
      this.ctx.strokeStyle = this.color;
      this.ctx.lineWidth = 2;
      this.ctx.beginPath();
      this.ctx.moveTo(this.cursorX, this.lastY);
      this.ctx.lineTo(nextX, y);
      this.ctx.stroke();
    }

    // 3. Advance cursor & wrap around screen
    this.cursorX = nextX;
    if (this.cursorX >= this.width) {
      this.cursorX = 0;
      this.lastY = null;
      return;
    }
    
    this.lastY = y;
  }

  renderLeadOffFrame() {
    // Clear queue to stop processing stale data
    this.queue = []; 
    
    // Draw dashed flatline at the vertical midpoint
    const midY = this.height / 2;
    this.ctx.strokeStyle = '#555555'; // Dim gray
    this.ctx.lineWidth = 2;
    this.ctx.setLineDash([5, 5]);
    
    this.ctx.beginPath();
    this.ctx.moveTo(this.cursorX, midY);
    this.ctx.lineTo(this.cursorX + this.pxPerSample, midY);
    this.ctx.stroke();
    
    this.ctx.setLineDash([]); // Reset dash
    this.cursorX += this.pxPerSample;
    if (this.cursorX >= this.width) this.cursorX = 0;
    this.lastY = midY;
  }
}
