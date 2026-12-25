import { act, fireEvent, render } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import { resetPanel, status } from "../test/panel";
import { usePanel } from "./panel";
import { RecordingSounds, setSound } from "./sounds";

let heard: number[];
class FakeAudio {
  state = "running"; currentTime = 0; destination = {};
  createOscillator() {
    const frequency = { value: 0 };
    const tone = { frequency, connect: (to: unknown) => to, start: () => { heard.push(frequency.value); }, stop: () => {} };
    return tone;
  }
  createGain() { return { gain: { setValueAtTime() {}, exponentialRampToValueAtTime() {} }, connect: (to: unknown) => to }; }
}
const at = (phase: string, elapsed = 0, duration = 20) => ({ state: phase === "recording" ? "RECORDING" as const : phase === "saving" ? "SAVING" as const : "RESETTING" as const,
  job: { dataset: "a", phase, phase_token: phase, elapsed_s: elapsed, duration_s: duration, timer_running: phase === "recording" || phase === "countdown" } });
const become = (over: object) => act(async () => usePanel.setState({ status: status(over) }));
async function open(over: object) {
  resetPanel(over);
  render(<RecordingSounds />);
  await act(async () => { fireEvent.pointerDown(window); });
  heard = [];
}
beforeEach(() => { vi.stubGlobal("AudioContext", FakeAudio); heard = []; setSound(true); });

test("the countdown, the start, the last seconds and the end are heard", async () => {
  await open(at("ready"));
  await become(at("countdown", 0, 3));
  expect(heard).toEqual([660]);
  await become(at("recording"));
  expect(heard).toEqual([660, 1320]);
  await become(at("recording", 17.5));
  expect(heard).toEqual([660, 1320, 990]);
  await become(at("saving"));
  expect(heard).toEqual([660, 1320, 990, 880, 587]);
});
test("a page opened during an episode plays no start sound", async () => {
  await open(at("recording", 5));
  await become(at("recording", 6));
  expect(heard).toEqual([]);
});
test("sounds that are off stay off", async () => {
  setSound(false);
  await open(at("ready"));
  await become(at("recording"));
  expect(heard).toEqual([]);
  expect(localStorage.getItem("armlab.audio")).toBe("off");
});
