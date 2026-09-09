export class MedicalWaveformRenderer {
  constructor(canvas, options = {}) {
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d', { alpha: false }); // alpha:false for performance
    
    // Clinical Configuration
    this.sampleRate = options.sampleRate || 250; // 250 for ECG, 100 for SpO2
    this.sweepSpeedMmPerSec = 25; // Standard medical sweep speed
    this.eraseGapPx = 30; // Erase head width
    this.color = options.color || '#00FF41'; // Medical Phosphor Green / Cyan
    
    // State
    this.queue = [];
    this.cursorX = 0;
    this.lastY = null;
    this.isRunning = false;
    this.animationFrameId = null;
    this.lastFrameTime = 0;
    this.accumulatedTime = 0;
    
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
    this.width = rect.width;
    this.height = rect.height;
    
    // High-DPI scaling
    this.canvas.width = this.width * dpr;
    this.canvas.height = this.height * dpr;
    this.ctx.scale(dpr, dpr);

    // 96 DPI standard: 1 inch = 25.4 mm
    this.pxPerMm = 96 / 25.4; 
    this.pxPerSec = this.sweepSpeedMmPerSec * this.pxPerMm;
    this.pxPerSample = this.pxPerSec / this.sampleRate;
    
    this.drawMedicalGrid();
  }

  // CRITICAL: Responsive handling for sidebar toggles / window resizing
  resize() {
    this.initDimensions();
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

  ingestBatch(samples, gaps = []) {
    if (!samples || samples.length === 0) return;
    
    // UX RULE: Prevent buffer accumulation if tab was backgrounded.
    // If queue exceeds 2 seconds of data, drop the oldest to maintain real-time feel.
    const maxQueueSize = this.sampleRate * 2; 
    if (this.queue.length > maxQueueSize) {
      this.queue.splice(0, this.queue.length - maxQueueSize);
    }

    const gapBreakpoints = new Set(gaps.map(g => g.before_seq));
    for (let i = 0; i < samples.length; i++) {
      this.queue.push({
        val: samples[i],
        isGap: gapBreakpoints.has(i)
      });
    }
  }

  normalizeSample(val) {
    // Subclasses or options can override this for SpO2 vs ECG
    // Default ECG: 8-bit, baseline 128, centered vertically
    const normalized = (val - 128) / 128; 
    // Map to screen: Center is height/2. Amplitude takes up 80% of screen height.
    return this.height / 2 - (normalized * (this.height * 0.4)); 
  }

  start() {
    if (this.isRunning) return;
    this.isRunning = true;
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
    
    const delta = currentTime - this.lastFrameTime;
    this.lastFrameTime = currentTime;
    this.accumulatedTime += delta;

    const sampleIntervalMs = 1000 / this.sampleRate;

    // UX RULE: Consume samples at EXACTLY the native rate. 
    // DO NOT use a catchup factor. If we are lagging, we just draw fewer samples 
    // per frame, effectively dropping data to preserve the 25mm/s visual sweep speed.
    while (this.accumulatedTime >= sampleIntervalMs && this.queue.length > 0) {
      const point = this.queue.shift();
      this.renderSample(point);
      this.accumulatedTime -= sampleIntervalMs;
    }
    
    // If queue is empty, reset accumulated time to prevent a massive jump when data resumes
    if (this.queue.length === 0) {
      this.accumulatedTime = 0; 
    }

    this.animationFrameId = requestAnimationFrame((t) => this.renderLoop(t));
  }

  renderSample(point) {
    const y = this.normalizeSample(point.val);
    const nextX = this.cursorX + this.pxPerSample;

    // 1. Erase head (Clear the path ahead of the cursor)
    this.ctx.fillStyle = '#0a0d0e';
    this.ctx.fillRect(this.cursorX + this.eraseGapPx, 0, this.pxPerSample + 5, this.height);

    // 2. Draw trace
    if (this.lastY !== null && !point.isGap) {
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
      // Clear the entire screen when wrapping to prevent overlapping traces
      this.ctx.fillStyle = '#0a0d0e';
      this.ctx.fillRect(0, 0, this.width, this.height);
      this.drawMedicalGrid(); // Redraw grid after wipe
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
