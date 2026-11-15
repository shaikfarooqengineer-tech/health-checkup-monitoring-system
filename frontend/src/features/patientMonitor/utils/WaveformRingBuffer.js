// ═══════════════════════════════════════════════════════════════════════════
// FILE: src/features/patientMonitor/utils/WaveformRingBuffer.js
// PURPOSE: Fixed-capacity circular buffer for waveform sample transport.
//          Stores and manages high-frequency telemetry samples without
//          unbounded memory growth.
//          Supports batch writes, gap injection, incremental consumption,
//          overflow tracking, and efficient sample transfer to rendering
//          pipelines.
// ═══════════════════════════════════════════════════════════════════════════

export class WaveformRingBuffer {
  constructor(capacity = 10000) {
    this.capacity = Math.max(1, capacity);
    this.data = new Float32Array(this.capacity);
    this.writeIndex = 0;
    this.size = 0;
    this.readCount = 0;
    this.totalWritten = 0;
    this.overflowCount = 0;
  }

  push(sample) {
    this.data[this.writeIndex] = sample == null || Number.isNaN(Number(sample)) ? NaN : Number(sample);
    this.writeIndex = (this.writeIndex + 1) % this.capacity;
    if (this.size === this.capacity) {
      this.overflowCount += 1;
      this.readCount = Math.max(this.readCount, this.totalWritten - this.capacity + 1);
    }
    this.size = Math.min(this.size + 1, this.capacity);
    this.totalWritten += 1;
  }

  pushBatch(samples) {
    if (!samples) return;
    for (let i = 0; i < samples.length; i += 1) this.push(samples[i]);
  }

  injectGap(count) {
    for (let i = 0; i < Math.max(0, count); i += 1) this.push(NaN);
  }

  consumeInto(target) {
    const available = Math.min(this.totalWritten - this.readCount, this.size);
    if (!target || available <= 0) return 0;
    const count = Math.min(available, target.length);
    const start = (this.writeIndex - available + this.capacity) % this.capacity;
    const offset = available - count;
    for (let i = 0; i < count; i += 1) target[i] = this.data[(start + offset + i) % this.capacity];
    this.readCount = this.totalWritten - (available - count);
    return count;
  }

  clear() {
    this.writeIndex = 0;
    this.size = 0;
    this.readCount = this.totalWritten;
  }
}

export default WaveformRingBuffer;
