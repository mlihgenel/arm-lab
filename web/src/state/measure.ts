import { create } from "zustand";
import type { PanelStatus } from "../api/types.gen";

/** The last ten minutes of what the agent measures, one value a second. Only this tab keeps them. */
export const SPAN_S = 600;
interface Slot { second: number; values: Record<string, number> }
let slots: (Slot | undefined)[] = [];
let generation: number | null = null;
let since: number | null = null; // the second of the first value
/** What the diagnostics show: drawn once a second, not with every message. */
interface Measure { status: PanelStatus | null; now: number; trip: number | null }
const nothing: Measure = { status: null, now: 0, trip: null };
export const useMeasure = create<Measure>(() => nothing);
export function resetMeasure() { slots = []; generation = null; since = null; useMeasure.setState(nothing); }

function keep(values: Record<string, unknown>, now: number) {
  const second = Math.floor(now / 1000), at = second % SPAN_S;
  since ??= second;
  const slot = slots[at]?.second === second ? slots[at] : (slots[at] = { second, values: {} });
  for (const [key, value] of Object.entries(values)) if (typeof value === "number" && Number.isFinite(value)) slot.values[key] = value;
}
export const hottest = (servos: Record<string, number> = {}) => Object.entries(servos).filter(([, value]) => Number.isFinite(value)).sort(([, a], [, b]) => b - a)[0] ?? null;
const looks = (status: PanelStatus | null) => status && [status.state, status.generation, status.operator, status.worker_stale, status.failure_hint, status.mode,
  ...Object.values(status.calibration).map(({ match }) => match), ...Object.values(status.cameras).map(({ ready, problem }) => `${ready}${problem}`)].join();

export function sample(status: PanelStatus, now = performance.now()) {
  if (generation !== null && generation !== status.generation) { slots = []; since = null; }
  generation = status.generation;
  if (!status.worker_stale) {
    const values: Record<string, unknown> = { hz: status.hz, ...status.metrics, ...status.host };
    for (const [arm, volts] of Object.entries(status.voltage_v)) if (status.health_samples?.[arm]?.live !== false) values[`volts.${arm}`] = volts;
    for (const [arm, servos] of Object.entries(status.temp_c)) if (status.health_samples?.[arm]?.live !== false) values[`hottest.${arm}`] = hottest(servos)?.[1];
    for (const [name, camera] of Object.entries(status.cameras)) values[`age.${name}`] = camera.age_ms;
    keep(values, now);
  }
  const shown = useMeasure.getState();
  if (!shown.status || now - shown.now >= 1000 || looks(shown.status) !== looks(status)) useMeasure.setState({ status, now });
}
export function addRoundTrip(ms: number, now = performance.now()) {
  keep({ round_trip: ms }, now);
  useMeasure.setState({ trip: ms });
}

/** How far back the charts look: whole minutes, so that a new tab does not show an empty plot. */
export const spanOf = (now: number) => Math.min(SPAN_S, Math.max(1, Math.ceil((Math.floor(now / 1000) - (since ?? Infinity)) / 60)) * 60);

/** For a chart: seconds before now, and null where nothing was measured for longer than a moment. */
export function seriesOf(key: string, now: number, span = SPAN_S): { x: number[]; values: (number | null)[] } {
  const last = Math.floor(now / 1000), x: number[] = [], values: (number | null)[] = [];
  const add = (at: number, value: number | null) => { x.push(at); values.push(value); };
  let missed = 2; // nothing is known before the first value
  for (let at = -span; at <= 0; at++) {
    const slot = slots[(((last + at) % SPAN_S) + SPAN_S) % SPAN_S];
    const value = at > -SPAN_S && slot?.second === last + at ? slot.values[key] : undefined;
    if (value !== undefined) { add(at, value); missed = 0; continue; }
    missed++;
    if (at === -span || at === 0 || missed === 2) add(at, null);
  }
  return { x, values };
}
