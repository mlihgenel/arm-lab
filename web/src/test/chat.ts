// A chat of the agent for tests: its state over `/ws/chat`, its answers, and what it was told.
import { vi } from "vitest";
import type { Card, ChatNow, KeptChat, KeptTurn, LiveTurn, Step } from "../state/chat";
import { ack, json } from "./panel";

export const now = (over: Partial<ChatNow> = {}): ChatNow => ({
  setup: "ready", model: "claude-opus-5-6", models: ["claude-opus-5-6", "claude-sonnet-5-6"], pictures: false,
  month: { used: 0.16, limit: 10, prices_as_of: "2026-12-10" }, turn: null, ended: null, decided: null, saved: null, ...over,
});
export const live = (over: Partial<LiveTurn> = {}): LiveTurn => ({ chat: "c1", id: "t1", text: "Put the cube in the tray", t: 1, stopping: false, items: [], cards: {}, question: null, sent: null, ...over });
export const kept = (over: Partial<KeptTurn> = {}): KeptTurn => ({ id: "t1", text: "Put the cube in the tray", t: 1, how: "done", error: null, over: true, items: [{ kind: "text", text: "It is in the tray." }], ...over });
export const step = (over: Partial<Step> = {}): Step => ({ kind: "step", tool: "sim_run_model", asked: "{}", ok: true, came: "{}", link: null, t: 1, s: 16.2, ...over });
export const card = (over: Partial<Card> = {}): Card => ({
  id: "k1", kind: "episodes", title: 'Make 40 episodes of "red-cube"', tool: "episodes_generate", arguments: {},
  body: { name: "far-cubes", scene: "red-cube", episodes: 40, variation: "normal" }, outcome: null, job: null, turn: "t1", changed: false, ...over,
});

export class ChatSocket {
  static readonly OPEN = 1;
  static all: ChatSocket[] = [];
  readyState = 1;
  onmessage?: (event: { data: unknown }) => void;
  onclose?: () => void;
  constructor(readonly url: string, readonly protocols: string[] = []) { ChatSocket.all.push(this); }
  send() {}
  close() { this.readyState = 3; this.onclose?.(); }
}
const socket = () => ChatSocket.all.filter(({ url }) => url.endsWith("/ws/chat")).at(-1)!;
export const tell = (state: ChatNow) => socket().onmessage!({ data: JSON.stringify(state) });
export const drop = () => socket().close();

/** `refuse`: the answer to the next request there. `lost`: no answer comes from there. */
export function chatAgent(chats: Record<string, KeptChat> = {}) {
  const agent = { chats, posts: [] as { path: string; body: unknown }[], read: [] as string[], refuse: {} as Record<string, object>, lost: [] as string[], also: (() => undefined) as (path: string) => unknown };
  ChatSocket.all = [];
  vi.stubGlobal("WebSocket", ChatSocket);
  vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) => {
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    if (init?.method === "POST") agent.posts.push({ path, body }); else agent.read.push(path);
    if (agent.lost.includes(path)) throw new TypeError("Failed to fetch");
    if (agent.refuse[path]) return json({ ok: false, ...agent.refuse[path] }, 409);
    if (path === "/api/cmd" || path === "/api/estop") return ack(path.slice(5));
    if (path === "/api/chat/message") return json({ ok: true, stopped: false, chat: body.chat ?? "c1", turn: "t1" });
    if (path === "/api/chat/list") return json({ chats: Object.values(agent.chats).map(({ id, title }) => ({ id, title, at: 1 })) });
    if (/^\/api\/chat\/\w+$/.test(path) && init?.method !== "POST") {
      const found = agent.chats[path.split("/").at(-1)!];
      return found ? json({ ok: true, ...found }) : json({ ok: false, error: "This chat is no longer there." }, 404);
    }
    return json(agent.also(path) ?? { ok: true });
  }));
  return agent;
}
export const chat = (turns: KeptTurn[], cards: Card[] = [], id = "c1"): KeptChat => ({ id, title: turns[0]?.text ?? "", model: "claude-opus-5-6", turns, cards: Object.fromEntries(cards.map((one) => [one.id, one])) });
