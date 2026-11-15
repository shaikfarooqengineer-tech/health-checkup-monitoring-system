import { WaveformRingBuffer } from "../utils/WaveformRingBuffer";
import { normalizeAdcValue } from "../utils/medicalWaveformRenderer";
import { MedicalWaveformRenderer } from "../utils/medicalWaveformRenderer";

describe("WaveformRingBuffer", () => {
  test("preserves samples and NaN gap sentinels", () => {
    const buffer = new WaveformRingBuffer(8);
    buffer.pushBatch([1, 2]);
    buffer.injectGap(2);
    const output = new Float32Array(4);
    expect(buffer.consumeInto(output)).toBe(4);
    expect(Array.from(output.slice(0, 2))).toEqual([1, 2]);
    expect(Number.isNaN(output[2])).toBe(true);
    expect(Number.isNaN(output[3])).toBe(true);
  });

  test("reuses a target and records overflow", () => {
    const buffer = new WaveformRingBuffer(2);
    buffer.pushBatch([1, 2, 3]);
    const output = new Float32Array(2);
    expect(buffer.consumeInto(output)).toBe(2);
    expect(Array.from(output)).toEqual([2, 3]);
    expect(buffer.overflowCount).toBe(1);
  });
});

describe("hardware-aware ADC normalization", () => {
  test("centers the exact ADC midpoint and applies gain", () => {
    expect(normalizeAdcValue(2047.5, { adcResolutionBits: 12, gain: 2, polarity: 1 })).toBe(0);
    expect(normalizeAdcValue(4095, { adcResolutionBits: 12, gain: 2, polarity: 1 })).toBe(4095);
    expect(normalizeAdcValue(0, { adcResolutionBits: 12, gain: 2, polarity: -1 })).toBe(4095);
  });

  test("rejects catastrophic samples", () => {
    expect(Number.isNaN(normalizeAdcValue(null, { adcResolutionBits: 12 }))).toBe(true);
    expect(Number.isNaN(normalizeAdcValue("bad", { adcResolutionBits: 12 }))).toBe(true);
  });
});

describe("MedicalWaveformRenderer physics", () => {
  function canvas() {
    const ctx = { fillRect: jest.fn(), beginPath: jest.fn(), moveTo: jest.fn(), lineTo: jest.fn(), stroke: jest.fn(), setTransform: jest.fn() };
    return { getBoundingClientRect: () => ({ width: 100, height: 80 }), getContext: () => ctx, ctx };
  }

  test("moves and draws baseline when no samples are available", () => {
    const target = canvas();
    const renderer = new MedicalWaveformRenderer(target, { channelType: "spo2", sampleRateHz: 100, adcResolutionBits: 12, gain: 1 });
    renderer.drawFrame(16);
    expect(renderer.cursorX).toBeGreaterThan(0);
    expect(target.ctx.lineTo).toHaveBeenCalled();
  });

  test("freezes cursor without clearing the existing trace", () => {
    const target = canvas();
    const renderer = new MedicalWaveformRenderer(target, { channelType: "ecg", sampleRateHz: 250, adcResolutionBits: 12, gain: 1 });
    target.ctx.fillRect.mockClear();
    renderer.cursorX = 40;
    renderer.updateSignalState({ ageMs: 999, leadOff: false });
    renderer.drawFrame(16);
    expect(renderer.cursorX).toBe(40);
    expect(target.ctx.fillRect).not.toHaveBeenCalledWith(0, 0, renderer.width, renderer.height);
  });

  test("batches contiguous samples into a path instead of stroking per sample", () => {
    const target = canvas();
    const renderer = new MedicalWaveformRenderer(target, { channelType: "spo2", sampleRateHz: 100, adcResolutionBits: 8, gain: 1 });
    target.ctx.stroke.mockClear();
    renderer.ingestBatch(new Array(10).fill(128));
    renderer.drawFrame(100);
    expect(target.ctx.lineTo.mock.calls.length).toBeGreaterThan(1);
    expect(target.ctx.stroke.mock.calls.length).toBeLessThan(10);
  });
});
