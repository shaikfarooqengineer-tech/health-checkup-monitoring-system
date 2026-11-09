import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { acceptFrame, unseenBatch, streamKey, sourceIsFresh } from "../utils/streamOrdering";
import { MedicalWaveformRenderer } from "../utils/medicalWaveformRenderer";
import { useTelemetryProcessor } from "../hooks/useTelemetryProcessor";

global.IS_REACT_ACT_ENVIRONMENT = true;

function device(sequence = 1, overrides = {}) {
  return { device_id: "monitor-a", source: "live", epoch: Date.now() / 1000,
    event_id: "event-" + sequence, event_sequence: sequence,
    metadata: { session_id: "session", stream_epoch: 10, session_started_at_ms: Date.now() - 10000 },
    waveforms: { ecg: { samples: [128, 129], sequence_start: (sequence - 1) * 2, sample_rate_hz: 250 },
      spo2: { samples: [64], sequence_start: sequence - 1, sample_rate_hz: 100 } },
    ...overrides };
}

function renderer() {
  return Object.assign(Object.create(MedicalWaveformRenderer.prototype),
    { queue: [], sampleRate: 250, pxPerSec: 95, lastSequenceEnd: null,
      streamSessionId: null, trimmedSamples: 0 });
}

test("duplicates do not advance, but two sequenced events in one second do", () => {
  const first = device();
  const a = acceptFrame({}, { devices: { BM: first } });
  expect(a.advancing).toBe(true);
  expect(acceptFrame(a.nextEpochs, { devices: { BM: first } }).advancing).toBe(false);
  expect(acceptFrame(a.nextEpochs, { devices: { BM: device(2) } }).advancing).toBe(true);
});

test("one advancing device cannot smuggle another device's regressing values", () => {
  const a = acceptFrame({}, { devices: { BM: device(2), sleep_monitor: device(2, { device_id: "sleep-a" }) } });
  const b = acceptFrame(a.nextEpochs, { devices: { BM: device(1),
    sleep_monitor: device(3, { device_id: "sleep-a" }) } });
  expect(b.advancing).toBe(true);
  expect(b.frame.devices.BM).toBeUndefined();
  expect(b.frame.devices.sleep_monitor.event_sequence).toBe(3);
});

test("future clocks and previous epochs are rejected", () => {
  const a = acceptFrame({}, { devices: { BM: device() } });
  expect(acceptFrame(a.nextEpochs, { devices: { BM: device(2, { epoch: Date.now()/1000+30 }) } }).advancing).toBe(false);
  const old = device(200, { metadata: { session_id: "session", stream_epoch: 9 } });
  expect(acceptFrame(a.nextEpochs, { devices: { BM: old } }).advancing).toBe(false);
});

test("renderer deduplicates ranges and understands absolute gap positions", () => {
  const r = renderer();
  const meta = { sequenceStart: 1000, sessionId: "session", streamEpoch: 10, monitorId: "monitor-a" };
  r.ingestBatch([128, 129, 130], [{ before_seq: 1001 }], meta);
  r.ingestBatch([128, 129, 130], [], meta);
  expect(r.queue.length).toBe(3);
  expect(r.queue[1].isGap).toBe(true);
  r.ingestBatch([131], [], { ...meta, sequenceStart: 1005 });
  expect(r.queue[3].isGap).toBe(true);
});

test("renderer is bounded after append and rejects retired epochs and stale batches", () => {
  const r = renderer();
  const meta = { sequenceStart: 0, sessionId: "session", streamEpoch: 10, monitorId: "monitor-a" };
  r.ingestBatch(Array(750).fill(128), [], meta);
  expect(r.queue.length).toBe(500);
  expect(r.trimmedSamples).toBe(250);
  expect(r.queue[0].isGap).toBe(true);
  r.ingestBatch([1], [], { ...meta, streamEpoch: 9, sequenceStart: 0 });
  expect(r.queue.length).toBe(500);
  r.ingestBatch([2], [], { ...meta, sequenceStart: 750, sourceAgeMs: 60000 });
  expect(r.queue.length).toBe(500);
});

test("overlapping history adds only unseen sequenced samples", () => {
  const state = {};
  expect(unseenBatch({ samples: [1, 2, 3], sequence_start: 10 }, state, "stream").samples).toEqual([1, 2, 3]);
  expect(unseenBatch({ samples: [3, 4], sequence_start: 12 }, state, "stream").samples).toEqual([4]);
  expect(unseenBatch({ samples: [3, 4], sequence_start: 12 }, state, "stream")).toBeNull();
});

test("processor survives duplicate delivery without mutating the source document", async () => {
  const host = document.createElement("div");
  const root = createRoot(host);
  let api;
  function Harness({ patient }) { api = useTelemetryProcessor(patient); return null; }
  await act(async () => root.render(<Harness patient="patient-a" />));
  const raw = { patient_id: "patient-a", source: "live", epoch: Date.now()/1000,
    devices: { BM: device() } };
  await act(async () => { api.processDoc(raw); api.processDoc(raw); });
  expect(api.ecgWaveHistory).toEqual([128, 129]);
  expect(api.spo2WaveHistory).toEqual([64]);
  expect(raw.devices.BM.br).toBeUndefined();
  await act(async () => root.render(<Harness patient="patient-b" />));
  expect(api.ecgWaveHistory).toEqual([]);
  expect(api.liveDoc).toBeNull();
  await act(async () => api.processDoc(raw));
  expect(api.liveDoc).toBeNull();
  await act(async () => root.unmount());
});

test("stream identities isolate monitors, sessions and acquisition epochs", () => {
  expect(streamKey(device())).not.toBe(streamKey(device(1, { device_id: "monitor-b" })));
  expect(streamKey(device())).not.toBe(streamKey(device(1, { metadata: { session_id: "other", stream_epoch: 10 } })));
});

test("a device's source age expires independently of another device's traffic", () => {
  const now = Date.now();
  const old = device(1, { last_source_sample_at: now / 1000 - 15 });
  expect(sourceIsFresh(old, now)).toBe(false);
  expect(sourceIsFresh(device(), now)).toBe(true);
  expect(sourceIsFresh(device(2, { acquisition_fresh: false }), now)).toBe(false);
});
