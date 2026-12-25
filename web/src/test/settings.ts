// What the agent says of its settings, for tests.
import type { Key, SettingsData, Values } from "../state/settings";

export const values: Values = {
  "datasets.write_root": "/data/sets", "datasets.read_roots": ["/data/old"], "loop.record_hz": 30, "record.streaming_encode": false,
  "preview.fps": 15, "preview.width": 640, "preview.quality": 70, "preview.during_recording": "low",
};
/** `locked`: why nothing can be saved; `reconnect`: why only what needs no new connection can. */
export function settings(over: { values?: Partial<Values>; device?: Partial<SettingsData["device"]>; locked?: string; reconnect?: string } & Partial<Omit<SettingsData, "device">> = {}): SettingsData {
  const { values: more, device, locked, reconnect, ...rest } = over;
  const all = { ...values, ...more };
  const fields = Object.fromEntries((Object.keys(all) as Key[]).map((key) => {
    const needs = key === "record.streaming_encode" ? "reconnect" : "live";
    return [key, { needs, locked: locked ?? (needs === "reconnect" ? reconnect ?? null : null) }];
  })) as SettingsData["device"]["fields"];
  return {
    device: { editable: !locked, reason: locked ?? null, path: "/config/devices/desk.yaml", revision: "r1", changed_on_disk: false, teleop_hz: 60, vcodec: "h264", values: all, fields, ...device },
    storage: { root: "/data/sets", free_bytes: 5e9, trash: [] }, training: { revision: "t1", max_job_usd: "10.00", error: null }, targets: [],
    safety: { estop_mode: "hold", temperature_c: { warn: 65, stop: 70 }, voltage_v: { follower: { warn: 11, stop: 10.5 }, leader: { warn: 4.6, stop: 4.3 } } }, ...rest,
  };
}
