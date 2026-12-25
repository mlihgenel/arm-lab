import { useEffect } from "react";
import { create } from "zustand";
import { api } from "../api/http";
import { usePanel, useStatus } from "./panel";
import type { Role } from "./setupRules";

interface Limits { warn: number; stop: number }
/** The parts of `GET /api/config` that the panel uses. */
export interface Config {
  mode: string;
  name?: string; // of the device
  host?: string; // the computer of the agent
  robot?: { id?: string | null; port?: string }; // empty during the setup
  teleop?: { id?: string | null; port?: string };
  generation: number;
  sim_switch_available?: boolean;
  sim_switch?: string | null; // why switching is not possible
  recording_unavailable?: string | null; // why nothing can be recorded here
  preview_unavailable?: string | null; // why no camera can be shown here
  cameras?: Record<string, { width: number; height: number; fps?: number; path?: string | number }>;
  loop?: { record_hz: number; teleop_hz?: number };
  temperature_c?: Limits;
  voltage_v?: Record<string, Limits>;
  needs_setup?: boolean; // no arms are set up on this computer: a simulated one runs
  uncalibrated?: Role[]; // arms without a calibration file: Connect would refuse them
  setup_cancel?: boolean; // setup can be left again: something ran before it
  setup_id?: string | null; // another one for each setup, also after a restart
  setup_profile?: { name: string; robot?: { id: string | null }; teleop?: { id: string | null }; calibration_dir?: string | null; cameras?: Config["cameras"] } | null;
}
/** Its name and its computer: tells a demo here from a robot behind a tunnel. */
export const deviceOf = (config: Config | null) => (config?.name ? [config.name, config.host].filter(Boolean).join(" @ ") : "");
const useStore = create<{ config: Config | null }>(() => ({ config: null }));
/** The arms of the device that cannot be connected yet. */
export const uncalibratedNow = () => useStore.getState().config?.uncalibrated ?? [];
export const resetConfig = () => useStore.setState({ config: null });

/** What `useConfig` read last (the page always does): asks nothing itself. */
export const useNoPreview = () => useStore(({ config }) => config?.preview_unavailable ?? null);

const RETRY_MS = 3000;
/** The device's configuration, read again when the agent starts another worker. */
export function useConfig(): Config | null {
  const generation = useStatus((status) => status.generation, null);
  const open = usePanel((panel) => panel.link === "open");
  const config = useStore((store) => store.config);
  const current = config?.generation === generation;
  useEffect(() => {
    if (!open || current || generation === null) return;
    let wanted = true;
    let timer: ReturnType<typeof setTimeout>;
    const load = () => api<Config>("/api/config").then(
      (found) => {
        if (!wanted) return;
        useStore.setState({ config: found });
        if (found.generation !== generation) timer = setTimeout(load, RETRY_MS); // still changing
      },
      () => { if (wanted) timer = setTimeout(load, RETRY_MS); });
    void load();
    return () => { wanted = false; clearTimeout(timer); };
  }, [open, current, generation]);
  return config;
}
/** A simulated arm that no leader arm drives: it stays where it is. */
export function useNoLeader(): boolean {
  const pretend = useConfig()?.teleop?.port?.startsWith("mock://") ?? false;
  return useStatus((status) => status.sim, false) && pretend;
}
