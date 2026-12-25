import { beforeEach, expect, test } from "vitest";
import { front, resetPanel, status } from "../test/panel";
import { addRoundTrip, resetMeasure, sample, SPAN_S, seriesOf, spanOf, useMeasure } from "./measure";

const at = (seconds: number) => 1_000_000 + seconds * 1000;
beforeEach(() => { resetPanel(); resetMeasure(); });
const drawn = (key: string, seconds: number) => {
  const { x, values } = seriesOf(key, at(seconds));
  return x.map((one, i) => [one, values[i]]).filter(([one, value]) => value !== null || (one !== -SPAN_S && one !== 0));
};

test("one value a second is kept, and the last one of that second", () => {
  sample(status({ hz: 60 }), at(0)); sample(status({ hz: 50 }), at(0.4)); sample(status({ hz: 58 }), at(1));
  expect(drawn("hz", 1)).toEqual([[-1, 50], [0, 58]]);
});
test("the plot is always ten minutes wide", () => {
  sample(status({ hz: 60 }), at(0));
  const { x } = seriesOf("hz", at(5));
  expect([x[0], x.at(-1)]).toEqual([-SPAN_S, 0]);
});
test("one missed second is no gap, a longer silence is", () => {
  for (const second of [0, 1, 3, 9]) sample(status({ hz: 60 }), at(second));
  const { x, values } = seriesOf("hz", at(9));
  const from = x.indexOf(-9);
  expect(values.slice(from, from + 5)).toEqual([60, 60, 60, null, 60]);
});
test("what is older than ten minutes is gone", () => {
  sample(status({ hz: 11 }), at(0)); sample(status({ hz: 60 }), at(SPAN_S + 5));
  expect(drawn("hz", SPAN_S + 5)).toEqual([[0, 60]]);
});
test("another device starts a new history", () => {
  sample(status({ hz: 11 }), at(0)); sample(status({ hz: 60, generation: 2 }), at(1));
  expect(drawn("hz", 1)).toEqual([[0, 60]]);
});
test("old readings of an arm are not drawn as new ones", () => {
  const health = (live: boolean) => ({ follower: { age_ms: 5, suspect_joints: [], live } });
  const arm = { temp_c: { follower: { pan: 31, jaw: 44 } }, voltage_v: { follower: 12.1 } };
  sample(status({ ...arm, health_samples: health(true) }), at(0)); sample(status({ ...arm, health_samples: health(false) }), at(1));
  expect(drawn("volts.follower", 1)).toEqual([[-1, 12.1]]);
  expect(drawn("hottest.follower", 1)).toEqual([[-1, 44]]);
});
test("nothing is measured while the worker does not answer", () => {
  sample(status({ hz: 60, worker_stale: true }), at(0));
  expect(drawn("hz", 0)).toEqual([]);
});
test("cameras, the computer and the way to the agent are kept too", () => {
  sample(status({ cameras: front, host: { cpu_agent_pct: 30, cpu_total_pct: null }, metrics: { tick_p99_ms: 3 } }), at(0));
  addRoundTrip(12, at(0));
  expect([drawn("age.front", 0), drawn("cpu_agent_pct", 0), drawn("tick_p99_ms", 0), drawn("round_trip", 0)].map(([one]) => one![1])).toEqual([10, 30, 3, 12]);
  expect(drawn("cpu_total_pct", 0)).toEqual([]);
});
test("the page draws once a second, and at once when the state changes", () => {
  sample(status({ hz: 60 }), at(0)); sample(status({ hz: 50 }), at(0.2));
  expect(useMeasure.getState().status?.hz).toBe(60);
  sample(status({ hz: 50, state: "ERROR" }), at(0.3));
  expect(useMeasure.getState().status?.state).toBe("ERROR");
  sample(status({ hz: 40, state: "ERROR" }), at(1.4));
  expect(useMeasure.getState()).toMatchObject({ now: at(1.4), status: { hz: 40 } });
});
test("the charts are as wide as what is known, in whole minutes", () => {
  expect(spanOf(at(0))).toBe(60);
  sample(status({ hz: 60 }), at(0));
  expect([spanOf(at(5)), spanOf(at(60)), spanOf(at(61)), spanOf(at(5000))]).toEqual([60, 60, 120, SPAN_S]);
  const { x, values } = seriesOf("hz", at(5), 60);
  expect([x[0], x.at(-1), values.filter((value) => value !== null)]).toEqual([-60, 0, [60]]);
  sample(status({ hz: 60, generation: 2 }), at(200));
  expect(spanOf(at(201))).toBe(60);
});
