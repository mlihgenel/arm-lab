import { useEffect, useRef } from "react";
import { create } from "zustand";
import { usePhaseClock } from "./clock";
import { useStatus } from "./panel";
import { recordingNow } from "./recording";

const KEY = "armlab.audio"; // shared with the panel at /
const read = () => { try { return localStorage.getItem(KEY) !== "off"; } catch { return true; } };
export const useSound = create<{ on: boolean }>(() => ({ on: read() }));

let audio: AudioContext | null = null;
/** Browsers allow sound only after a press on the page. */
function wake() {
  try {
    audio ??= new AudioContext();
    if (audio.state === "suspended") void audio.resume();
  } catch { /* no sound here */ }
}
function beep(pitch: number, seconds: number, delay = 0, volume = 0.2) {
  if (!useSound.getState().on || audio?.state !== "running") return;
  const from = audio.currentTime + delay;
  const tone = audio.createOscillator();
  const gain = audio.createGain();
  tone.frequency.value = pitch;
  gain.gain.setValueAtTime(0.0001, from);
  gain.gain.exponentialRampToValueAtTime(volume, from + 0.01);
  gain.gain.exponentialRampToValueAtTime(0.0001, from + seconds);
  tone.connect(gain).connect(audio.destination);
  tone.start(from);
  tone.stop(from + seconds + 0.02);
}
export function setSound(on: boolean) {
  useSound.setState({ on });
  try { localStorage.setItem(KEY, on ? "on" : "off"); } catch { /* unavailable */ }
  wake();
  beep(880, 0.08);
}

/** Countdown, start, the last three seconds and the end of an episode can be heard. */
export function RecordingSounds() {
  const phase = useStatus((status) => (recordingNow(status) ? status.job.phase : null), null);
  const length = useStatus((status) => status.job.duration_s ?? null, null);
  const running = useStatus((status) => Boolean(status.job.timer_running), false);
  const elapsed = usePhaseClock();
  const left = running && length !== null ? Math.ceil(length - elapsed - 1e-6) : null;
  const before = useRef(phase);
  useEffect(() => {
    window.addEventListener("pointerdown", wake);
    window.addEventListener("keydown", wake);
    return () => { window.removeEventListener("pointerdown", wake); window.removeEventListener("keydown", wake); };
  }, []);
  useEffect(() => {
    if (before.current === "recording" && ["review", "saving", "finalizing"].includes(phase ?? "")) { beep(880, 0.15); beep(587, 0.2, 0.17); }
    if (before.current && before.current !== "recording" && phase === "recording") beep(1320, 0.25);
    before.current = phase;
  }, [phase]);
  useEffect(() => {
    if (left === null || left < 1) return;
    if (phase === "countdown") beep(660, 0.12);
    if (phase === "recording" && left <= 3) beep(990, 0.05, 0, 0.12);
  }, [phase, left]);
  return null;
}
