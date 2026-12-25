import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { Timeline } from "./timeline";

/** A video as far as the timeline knows it. `run` lets time pass in it. */
class Video extends EventTarget {
  currentTime = 0;
  playbackRate = 1;
  paused = true;
  ended = false;
  seeking = false;
  readyState = 4;
  error: MediaError | null = null;
  constructor(readonly duration: number) { super(); }
  play = vi.fn(async () => { this.paused = false; });
  pause = vi.fn(() => { this.paused = true; });
  run(ms: number) {
    if (this.paused) return;
    this.currentTime = Math.min(this.duration, this.currentTime + (ms / 1000) * this.playbackRate);
    this.ended = this.currentTime === this.duration;
    if (this.ended) this.paused = true;
  }
}
const as = (video: Video) => video as unknown as HTMLVideoElement;
let next: ((now: number) => void) | null;
let now: number;
/** One picture of the screen, `ms` later. */
function pass(ms: number, ...videos: Video[]) {
  now += ms;
  videos.forEach((video) => video.run(ms));
  const draw = next;
  next = null;
  draw?.(now);
}
beforeEach(() => {
  next = null; now = 1000;
  vi.stubGlobal("requestAnimationFrame", (draw: (now: number) => void) => { next = draw; return 1; });
  vi.stubGlobal("cancelAnimationFrame", () => { next = null; });
  vi.spyOn(performance, "now").mockImplementation(() => now);
});
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });

test("without a video it runs by itself and stops at the last frame", () => {
  const line = new Timeline(31, 30);
  line.play();
  for (let i = 0; i < 5; i++) pass(100);
  expect(line.now).toEqual({ frame: 15, playing: true, rate: 1 });
  for (let i = 0; i < 9; i++) pass(100);
  expect(line.now).toEqual({ frame: 30, playing: false, rate: 1 });
  expect(next).toBeNull(); // nothing keeps running
  line.play();
  expect(line.now).toMatchObject({ frame: 0, playing: true });
});

test("a picture that began before the press does not turn the time back", () => {
  const line = new Timeline(300, 30);
  line.play();
  pass(-400); // the browser names the time at which it began to draw
  expect(line.now.frame).toBe(0);
  pass(100);
  expect(line.now.frame).toBe(3);
});

test("the video says which frame it is", () => {
  const line = new Timeline(300, 30);
  const video = new Video(10);
  line.follow(as(video));
  line.play();
  pass(16, video);
  video.currentTime = 4.001; // it was slower or faster than the clock
  pass(16);
  expect(line.now.frame).toBe(120);
});

test("a frame that is chosen is the one that the video shows", () => {
  const line = new Timeline(300, 30);
  const video = new Video(10);
  line.follow(as(video));
  for (const frame of [0, 1, 29, 30, 77, 299]) {
    line.seek(frame);
    expect(line.now.frame).toBe(frame);
    expect(Math.floor(video.currentTime * 30)).toBe(frame);
    expect(video.currentTime * 30 - frame).toBeCloseTo(0.5); // not on the border of two
  }
  line.seek(-5);
  expect(line.now.frame).toBe(0);
  line.seek(1e9);
  expect(line.now.frame).toBe(299);
});

test("a video that comes late joins at the moment that is shown", () => {
  const line = new Timeline(300, 30);
  line.play();
  for (let i = 0; i < 20; i++) pass(100);
  const video = new Video(10);
  line.follow(as(video));
  expect(video.currentTime).toBeCloseTo(2, 1);
  expect(video.paused).toBe(false);
});

test("a paused timeline does not start a video that comes late", () => {
  const line = new Timeline(300, 30);
  line.seek(50);
  const video = new Video(10);
  line.follow(as(video));
  expect(video.play).not.toHaveBeenCalled();
  expect(Math.floor(video.currentTime * 30)).toBe(50);
});

test("a second camera that falls behind catches up to within one frame", () => {
  const line = new Timeline(1800, 30);
  const [front, wrist] = [new Video(60), new Video(60)];
  line.follow(as(front));
  line.follow(as(wrist));
  line.play();
  wrist.currentTime = front.currentTime - 0.1;
  for (let i = 0; i < 150; i++) pass(16, front, wrist);
  expect(Math.abs(front.currentTime - wrist.currentTime)).toBeLessThan(1 / 30);
  expect(wrist.currentTime).toBeGreaterThan(2);
  wrist.currentTime = 0; // far behind: it jumps
  pass(16, front, wrist);
  expect(Math.abs(front.currentTime - wrist.currentTime)).toBeLessThan(1 / 30);
});

test("a camera a little behind is together again within half a second", () => {
  const line = new Timeline(1800, 30);
  const [front, wrist] = [new Video(60), new Video(60)];
  line.follow(as(front));
  line.follow(as(wrist));
  line.play();
  pass(1000, front, wrist);
  for (const late of [0.05, 0.1, 0.2, -0.1, -0.2]) {
    wrist.currentTime = front.currentTime - late;
    for (let i = 0; i < 31; i++) pass(16, front, wrist);
    expect(Math.abs(front.currentTime - wrist.currentTime)).toBeLessThan(1 / 30);
  }
});

test("when the first camera goes, the time goes on from the same moment", () => {
  const line = new Timeline(300, 30);
  const [front, wrist] = [new Video(10), new Video(10)];
  const leave = line.follow(as(front));
  line.follow(as(wrist));
  line.play();
  front.currentTime = 5.01;
  wrist.currentTime = 4.95;
  pass(0);
  expect(line.now.frame).toBe(150);
  leave();
  expect(front.paused).toBe(true);
  pass(16, wrist);
  expect(line.now.frame).toBeGreaterThanOrEqual(150);
});

test("when the first camera ends or fails, the one behind it does not take the time back", () => {
  for (const stops of [(video: Video) => { video.ended = true; }, (video: Video) => { video.error = {} as MediaError; }]) {
    const line = new Timeline(300, 30);
    const [front, wrist] = [new Video(10), new Video(10)];
    line.follow(as(front));
    line.follow(as(wrist));
    line.play();
    front.currentTime = 5.01;
    wrist.currentTime = 4.9;
    pass(0);
    stops(front);
    pass(0);
    expect(line.now.frame).toBeGreaterThanOrEqual(150);
    line.close();
  }
});

test("over a minute the frame never leaves the video", () => {
  const line = new Timeline(1800, 30);
  const video = new Video(60);
  line.follow(as(video));
  line.play();
  let worst = 0;
  for (let i = 0; i < 3700; i++) {
    pass(16.7, video);
    worst = Math.max(worst, Math.abs(video.currentTime * 30 - line.now.frame));
  }
  expect(worst).toBeLessThanOrEqual(1);
  expect(line.now).toEqual({ frame: 1799, playing: false, rate: 1 });
});

test("a video that cannot play does not stop the rest", async () => {
  const line = new Timeline(300, 30);
  const video = new Video(10);
  video.play = vi.fn(async () => { throw new DOMException("no", "NotAllowedError"); });
  line.follow(as(video));
  line.play();
  await Promise.resolve();
  for (let i = 0; i < 10; i++) pass(100, video);
  expect(line.now.frame).toBe(30);
});

test("the speed is that of the videos too, and a pause stops them", () => {
  const line = new Timeline(300, 30);
  const video = new Video(10);
  line.follow(as(video));
  line.setRate(0.5);
  line.play();
  for (let i = 0; i < 10; i++) pass(100, video);
  expect(video.playbackRate).toBe(0.5);
  expect(line.now.frame).toBe(15);
  line.toggle();
  expect(video.paused).toBe(true);
  expect(line.now.playing).toBe(false);
});

test("a tab that was hidden does not jump ahead", () => {
  const line = new Timeline(3000, 30);
  line.play();
  pass(16);
  pass(60_000);
  expect(line.now.frame).toBeLessThan(10);
});

test("listeners hear of a new frame, not of every picture of the screen", () => {
  const line = new Timeline(300, 30);
  const heard = vi.fn();
  const stop = line.subscribe(heard);
  line.play();
  heard.mockClear();
  for (let i = 0; i < 8; i++) pass(8); // 64 ms: two frames
  expect(heard.mock.calls.length).toBeLessThanOrEqual(2);
  stop();
  heard.mockClear();
  line.seek(200);
  expect(heard).not.toHaveBeenCalled();
});

test("after it is closed nothing runs and the videos stand still", () => {
  const line = new Timeline(300, 30);
  const video = new Video(10);
  line.follow(as(video));
  line.play();
  line.close();
  expect(video.paused).toBe(true);
  expect(next).toBeNull();
});
