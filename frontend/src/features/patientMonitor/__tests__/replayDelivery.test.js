import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { useConnectionManager } from "../hooks/useConnectionManager";
import { useTelemetryProcessor } from "../hooks/useTelemetryProcessor";

jest.mock("@/context/AuthContext", () => ({ useAuth: () => ({ token: null }) }));
jest.mock("sonner", () => ({ toast: { info: jest.fn(), error: jest.fn(), success: jest.fn() } }));
global.IS_REACT_ACT_ENVIRONMENT = true;

test("synchronous replay delivers every accepted range exactly once despite React batching", async () => {
  const root = createRoot(document.createElement("div"));
  let api;
  function Harness() {
    const processor = useTelemetryProcessor("patient-a");
    const connection = useConnectionManager("patient-a", processor.processDoc);
    api = { ...processor, ...connection };
    return null;
  }
  await act(async () => root.render(<Harness />));
  const packet = n => ({ patient_id: "patient-a", source: "live", epoch: Date.now()/1000,
    devices: { BM: { device_id: "monitor-a", source: "live", epoch: Date.now()/1000,
      event_id: "event-" + n, event_sequence: n, acquisition_fresh: true,
      metadata: { session_id: "session-a", stream_epoch: 1 },
      waveforms: { ecg: { samples: [n, n+1], sequence_start: n*2 } } } } });
  const one = packet(1), two = packet(2);
  await act(async () => {
    api.receiveSnapshot(one);
    api.receiveSnapshot(two);
    api.receiveSnapshot(two);
  });
  expect(api.ecgWaveHistory).toEqual([1, 2, 2, 3]);
  expect(api.liveDoc.devices.BM.event_sequence).toBe(2);
  await act(async () => root.unmount());
});
