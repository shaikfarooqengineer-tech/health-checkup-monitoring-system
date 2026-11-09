// Per-device order is independent of the frame's root (which may mirror Sleep).
export function streamKey(device) {
  const m = device?.metadata || {};
  return [device?.device_id || device?.device?.monitor_id || "unknown",
    m.session_id || "legacy", m.stream_epoch ?? 0].join("|");
}

function stamp(device) {
  const value = device?.timestamps?.epoch ?? device?.epoch;
  const n = Number(value);
  return Number.isFinite(n) ? (n > 1e11 ? n / 1000 : n) : 0;
}

export function sourceIsFresh(device, now = Date.now()) {
  if (device?.source !== "live" || device.source_available === false ||
      device.acquisition_fresh === false) return false;
  const source = Number(device.last_source_sample_at || stamp(device));
  const age = now / 1000 - source;
  return source > 0 && age >= -5 && age < 10;
}

export function acceptFrame(previous = {}, frame, now = Date.now()) {
  const next = { ...previous };
  const input = frame.devices || { flat: frame };
  const devices = {};
  let advancing = false;
  for (const [type, device] of Object.entries(input)) {
    if (!device) continue;
    if (device.source === "empty") {
      devices[type] = device;
      continue;
    }
    const epoch = stamp(device);
    if (!epoch || epoch > now / 1000 + 5) continue;
    const identity = streamKey(device);
    const session = device.metadata?.session_id || "legacy";
    const generation = Number(device.metadata?.stream_epoch ?? 0);
    const started = Number(device.metadata?.session_started_at_ms || epoch * 1000);
    const seq = Number(device.event_sequence ?? device.stream_sequence);
    const old = previous[type];
    if (old && old.identity !== identity &&
        ((old.session === session && generation < old.generation) ||
         (old.session !== session && started <= old.started))) continue;
    if (old?.identity === identity) {
      if (Number.isSafeInteger(seq) && Number.isSafeInteger(old.sequence)) {
        if (seq <= old.sequence && device.event_id === old.eventId) continue;
        if (seq < old.sequence) continue;
        // An analytics-only revision may share the vitals sequence.
        if (seq === old.sequence && device.analytics_event_id === old.analyticsId) continue;
      } else if (epoch <= old.epoch && device.analytics_event_id === old.analyticsId) continue;
    }
    next[type] = { identity, session, generation, started, epoch,
      sequence: Number.isSafeInteger(seq) ? seq : null,
      eventId: device.event_id, analyticsId: device.analytics_event_id };
    devices[type] = device;
    advancing = true;
  }
  // Keep previous good devices when just one device advanced; never expose the
  // other device's regressing data from the incoming aggregate.
  if (!advancing) return { advancing: false, nextEpochs: next, frame: null };
  if (!frame.devices) return { advancing: true, nextEpochs: next, frame };
  const rootType = devices.sleep_monitor ? "sleep_monitor" : Object.keys(devices)[0];
  return { advancing: true, nextEpochs: next,
    frame: { ...frame, ...devices[rootType], devices,
      epoch: devices[rootType]?.epoch, iso_timestamp: devices[rootType]?.iso_timestamp } };
}

export function unseenBatch(batch, state, identity) {
  if (!Array.isArray(batch?.samples) || !batch.samples.length) return null;
  const start = batch.sequence_start;
  if (!Number.isSafeInteger(start)) return null; // unsequenced snapshots are not incremental samples
  const old = state[identity];
  const skip = Math.max(0, (old ?? start - 1) + 1 - start);
  if (skip >= batch.samples.length) return null;
  state[identity] = start + batch.samples.length - 1;
  return { ...batch, samples: batch.samples.slice(skip),
    sample_count: batch.samples.length - skip, sequence_start: start + skip };
}
