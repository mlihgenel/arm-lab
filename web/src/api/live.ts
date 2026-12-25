import { tabToken } from "./http";
import type { CameraWant, LiveWant } from "./types.gen";

/** `objects`: only of a simulated arm, what can move on its table. */
export interface Joints { generation?: number; follower: Record<string, number>; leader: Record<string, number>; objects?: Record<string, number[]> }
export interface Picture { jpeg: Blob; at: number }

const JPEG = 1;
const JOINTS = 2;
const JOINT_RATE = 30;
const RECONNECT_S = [1, 2, 5];
const FRESH_MS = 1000; // a picture this old is not shown to a new listener

interface Watcher extends CameraWant { camera: string; tell: (picture: Picture) => void }

function decode(data: unknown): { kind: number; header: Record<string, unknown>; payload: Uint8Array<ArrayBuffer> } | null {
  if (!(data instanceof ArrayBuffer) || data.byteLength < 4) return null;
  const view = new DataView(data);
  const length = view.getUint16(2, true);
  if (view.getUint8(0) !== 1 || data.byteLength < 4 + length) return null;
  try {
    const header = JSON.parse(new TextDecoder().decode(new Uint8Array(data, 4, length)));
    return { kind: view.getUint8(1), header, payload: new Uint8Array(data, 4 + length) };
  } catch { return null; }
}

/** `/ws/live`: pictures and joint values. What is asked for follows from who listens, so nothing
 * is encoded or sent that nobody sees. Not a heartbeat: control of the arm depends on `/ws`. */
export class LiveChannel {
  private readonly watchers = new Set<Watcher>();
  private readonly listeners = new Set<(joints: Joints) => void>();
  private readonly pictures = new Map<string, Picture>();
  private lastJoints: Joints | null = null;
  private gone: number | null = null; // the generation of the arm before this one
  private moving = false;
  private readonly waiting = new Set<() => void>();
  private socket: WebSocket | null = null;
  private asked = "";
  private planned = false;
  private retry = 0;
  private timer: ReturnType<typeof setTimeout> | undefined;

  constructor() { document.addEventListener("visibilitychange", () => this.plan()); }

  camera(camera: string, want: CameraWant, tell: Watcher["tell"]): () => void {
    const watcher = { camera, ...want, tell };
    this.watchers.add(watcher);
    this.plan();
    const last = this.pictures.get(camera);
    if (last && performance.now() - last.at < FRESH_MS) tell(last);
    return () => { this.watchers.delete(watcher); this.plan(); };
  }

  joints(tell: (joints: Joints) => void): () => void {
    this.listeners.add(tell);
    this.plan();
    if (this.lastJoints) tell(this.lastJoints);
    return () => { this.listeners.delete(tell); this.plan(); };
  }

  /** The arm of this generation is gone: where it was says nothing about the next one. The status tells
   * that over another connection, so its values may still come, and those of the next one be here. */
  forget(generation: number) {
    this.gone = generation;
    if (this.lastJoints?.generation !== generation) return;
    this.lastJoints = null;
    for (const tell of this.listeners) tell({ follower: {}, leader: {} });
  }

  /** Whether the joint values are those of now: some came over the connection that is open. */
  readonly isMoving = () => this.moving;
  readonly onMoving = (changed: () => void) => {
    this.waiting.add(changed);
    return () => { this.waiting.delete(changed); };
  };
  private setMoving(moving: boolean) {
    if (this.moving === moving) return;
    this.moving = moving;
    for (const changed of this.waiting) changed();
  }

  private want(): LiveWant {
    if (document.hidden) return {};
    const cameras: Record<string, CameraWant> = {};
    for (const { camera, width, fps } of this.watchers) {
      const before = cameras[camera];
      cameras[camera] = { width: Math.max(width, before?.width ?? 0), fps: Math.max(fps, before?.fps ?? 0) };
    }
    return { cameras, joints: this.listeners.size ? JOINT_RATE : 0 };
  }

  /** Once after all the changes of a page: views that change places do not close the socket. */
  private plan() {
    if (this.planned) return;
    this.planned = true;
    setTimeout(() => { this.planned = false; this.apply(); }, 0);
  }

  private apply() {
    if (!this.watchers.size && !this.listeners.size) {
      clearTimeout(this.timer);
      this.timer = undefined;
      const last = this.socket;
      this.socket = null;
      this.setMoving(false);
      last?.close();
      return;
    }
    if (!this.socket) {
      if (this.timer === undefined) this.open();
      return;
    }
    const want = JSON.stringify(this.want());
    if (this.socket.readyState !== WebSocket.OPEN || want === this.asked) return;
    this.asked = want;
    this.socket.send(want);
  }

  private open() {
    const scheme = location.protocol === "https:" ? "wss" : "ws";
    const mine = new WebSocket(`${scheme}://${location.host}/ws/live`, ["armlab.v1", tabToken()]);
    mine.binaryType = "arraybuffer";
    this.socket = mine;
    this.asked = "";
    mine.onopen = () => { if (this.socket === mine) this.apply(); };
    mine.onmessage = ({ data }) => { if (this.socket === mine) this.receive(data); };
    mine.onclose = () => {
      if (this.socket !== mine) return;
      this.socket = null;
      this.setMoving(false);
      this.timer = setTimeout(() => { this.timer = undefined; this.apply(); },
        RECONNECT_S[Math.min(this.retry++, RECONNECT_S.length - 1)]! * 1000);
    };
  }

  private receive(data: unknown) {
    const message = decode(data);
    if (!message) return;
    this.retry = 0;
    if (message.kind === JOINTS) {
      const joints = message.header as unknown as Joints;
      if (joints.generation === this.gone) return;
      this.lastJoints = joints;
      for (const tell of this.listeners) tell(this.lastJoints);
      this.setMoving(true);
    } else if (message.kind === JPEG) {
      const camera = String(message.header.camera);
      const picture = { jpeg: new Blob([message.payload], { type: "image/jpeg" }), at: performance.now() };
      this.pictures.set(camera, picture);
      for (const watcher of this.watchers) if (watcher.camera === camera) watcher.tell(picture);
    }
  }
}

export const live = new LiveChannel();
