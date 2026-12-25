import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { LiveChannel, type Picture } from "./live";

class Socket {
  static all: Socket[] = [];
  static OPEN = 1;
  readyState = 0;
  binaryType = "";
  sent: string[] = [];
  onopen?: () => void;
  onmessage?: (event: { data: unknown }) => void;
  onclose?: () => void;
  constructor(readonly url: string) { Socket.all.push(this); }
  send(data: string) { this.sent.push(data); }
  close() { this.readyState = 3; this.onclose?.(); }
  open() { this.readyState = 1; this.onopen?.(); }
  get want() { return JSON.parse(this.sent.at(-1)!); }
}
function message(kind: number, header: object, payload = "") {
  const head = new TextEncoder().encode(JSON.stringify(header));
  const body = new TextEncoder().encode(payload);
  const data = new Uint8Array(4 + head.length + body.length);
  data.set([1, kind, head.length & 255, head.length >> 8]);
  data.set(head, 4);
  data.set(body, 4 + head.length);
  return { data: data.buffer };
}
let live: LiveChannel;
beforeEach(() => {
  vi.useFakeTimers();
  Socket.all = [];
  vi.stubGlobal("WebSocket", Socket);
  live = new LiveChannel();
});
afterEach(() => { vi.useRealTimers(); });
const settle = () => vi.advanceTimersByTimeAsync(0);

test("only what somebody shows is asked for", async () => {
  const off = live.camera("front", { width: 320, fps: 15 }, () => {});
  live.joints(() => {});
  await settle();
  const socket = Socket.all[0]!;
  expect(socket.url).toMatch(/\/ws\/live$/);
  socket.open();
  expect(socket.want).toEqual({ cameras: { front: { width: 320, fps: 15 } }, joints: 30 });
  const big = live.camera("front", { width: 960, fps: 30 }, () => {});
  await settle();
  expect(socket.want.cameras).toEqual({ front: { width: 960, fps: 30 } });
  off(); big();
  await settle();
  expect(socket.want).toEqual({ cameras: {}, joints: 30 });
});

test("the socket closes when nobody watches, and swapping views keeps it", async () => {
  const off = live.camera("front", { width: 320, fps: 15 }, () => {});
  await settle();
  Socket.all[0]!.open();
  off();
  const again = live.camera("front", { width: 960, fps: 30 }, () => {});
  await settle();
  expect(Socket.all).toHaveLength(1);
  expect(Socket.all[0]!.readyState).toBe(1);
  again();
  await settle();
  expect(Socket.all[0]!.readyState).toBe(3);
  await vi.advanceTimersByTimeAsync(20_000);
  expect(Socket.all).toHaveLength(1);
});

test("pictures reach their own camera, odd names too", async () => {
  const name = 'front "x"/ü';
  const seen: Picture[] = [];
  const other = vi.fn();
  live.camera(name, { width: 320, fps: 15 }, (picture) => seen.push(picture));
  live.camera("wrist", { width: 320, fps: 15 }, other);
  await settle();
  const socket = Socket.all[0]!;
  socket.open();
  expect(Object.keys(socket.want.cameras)).toEqual([name, "wrist"]);
  socket.onmessage!(message(1, { camera: name, seq: 3, age_ms: 20 }, "jpeg"));
  expect(seen).toHaveLength(1);
  expect(seen[0]!.jpeg.size).toBe(4);
  expect(other).not.toHaveBeenCalled();
});

test("a new listener gets the last joints at once: the agent sends only changes", async () => {
  live.joints(() => {});
  await settle();
  Socket.all[0]!.open();
  Socket.all[0]!.onmessage!(message(2, { seq: 1, t: 1, follower: { a: 1 }, leader: {} }));
  const late = vi.fn();
  live.joints(late);
  expect(late).toHaveBeenCalledWith(expect.objectContaining({ follower: { a: 1 } }));
});

test("an unreadable or unknown message is ignored", async () => {
  const heard = vi.fn();
  live.joints(heard);
  await settle();
  Socket.all[0]!.open();
  Socket.all[0]!.onmessage!({ data: new ArrayBuffer(2) });
  Socket.all[0]!.onmessage!({ data: "text" });
  Socket.all[0]!.onmessage!(message(9, {}));
  expect(heard).not.toHaveBeenCalled();
});

test("it connects again after a loss and asks for the same", async () => {
  live.joints(() => {});
  await settle();
  Socket.all[0]!.open();
  Socket.all[0]!.close();
  await vi.advanceTimersByTimeAsync(1000);
  expect(Socket.all).toHaveLength(2);
  Socket.all[1]!.open();
  expect(Socket.all[1]!.want.joints).toBe(30);
});

test("a hidden tab asks for nothing", async () => {
  live.joints(() => {});
  await settle();
  const socket = Socket.all[0]!;
  socket.open();
  const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(true);
  document.dispatchEvent(new Event("visibilitychange"));
  await settle();
  expect(socket.want).toEqual({});
  hidden.mockReturnValue(false);
  document.dispatchEvent(new Event("visibilitychange"));
  await settle();
  expect(socket.want.joints).toBe(30);
});

test("it is known whether the joint values are those of now", async () => {
  const changed = vi.fn();
  const off = live.onMoving(changed);
  live.joints(() => {});
  await settle();
  Socket.all[0]!.open();
  expect(live.isMoving()).toBe(false); // open, but nothing came yet
  Socket.all[0]!.onmessage!(message(2, { follower: { gripper: 1 }, leader: {} }));
  Socket.all[0]!.onmessage!(message(2, { follower: { gripper: 2 }, leader: {} }));
  expect(live.isMoving()).toBe(true);
  expect(changed).toHaveBeenCalledTimes(1);
  Socket.all[0]!.close();
  expect(live.isMoving()).toBe(false);
  expect(changed).toHaveBeenCalledTimes(2);
  off();
});

test("the values are those of nobody after the last one stopped watching", async () => {
  const off = live.joints(() => {});
  await settle();
  Socket.all[0]!.open();
  Socket.all[0]!.onmessage!(message(2, { follower: {}, leader: {} }));
  off();
  await settle();
  expect(live.isMoving()).toBe(false);
});

test("where another arm was is forgotten, by who listens now and by who comes later", async () => {
  const heard = vi.fn(), late = vi.fn();
  const pose = (generation: number, a: number) => Socket.all[0]!.onmessage!(message(2, { generation, seq: 1, t: 1, follower: { a }, leader: {} }));
  live.joints(heard);
  await settle();
  Socket.all[0]!.open();
  pose(1, 41);
  live.forget(1);
  expect(heard).toHaveBeenLastCalledWith({ follower: {}, leader: {} });
  pose(1, 41); // was still on its way when the status told of the other arm
  expect(heard).toHaveBeenCalledTimes(2);
  live.joints(late);
  expect(late).not.toHaveBeenCalled();
  pose(2, 7);
  expect(late).toHaveBeenLastCalledWith(expect.objectContaining({ follower: { a: 7 } }));
  live.forget(1); // the pose of the new arm came before the status that tells of it
  expect(late).toHaveBeenCalledTimes(1);
});
