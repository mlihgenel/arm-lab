import { useEffect } from "react";
import { create } from "zustand";
import { api, ApiError, tabToken } from "../api/http";
import { text } from "../text/en";
import { command } from "./arm";
import { notify, usePanel } from "./panel";
import { setPrefs, usePrefs } from "./prefs";

export type How = "done" | "cancelled" | "limit" | "refused" | "key" | "provider" | "history" | "failed";
/** Of a card. "starting": it was pressed, and what became of it is not known. */
export type Outcome = "started" | "declined" | "changed" | "starting";
/** `ok` null: it goes on. `asked` and `came`: what the tool got and gave, shortened. */
export interface Step { kind: "step"; tool: string; asked: string; ok: boolean | null; came: string; link: string | null; t: number; s: number | null; card?: string }
export type Item = { kind: "text"; text: string } | Step;
export interface Card {
  id: string; kind: "training" | "episodes" | "exam" | "scene_change"; title: string; body: Record<string, unknown>; tool: string; arguments: unknown;
  outcome: Outcome | null; job: string | null; turn: string; changed?: boolean; // what it is about is another one now
}
export interface KeptTurn { id: string; text: string; t: number; how: How; error: string | null; items: Item[] }
export interface LiveTurn { chat: string; id: string; text: string; t: number; stopping: boolean; items: Item[]; cards: Record<string, Card>; question: { kind: "move"; tool: string } | null }
/** What `/ws/chat` tells: always the whole state. */
export interface ChatNow {
  setup: "ready" | "not_installed" | "no_key"; model: string; models: string[]; pictures: boolean;
  month: { used: number; limit: number; prices_as_of: string }; turn: LiveTurn | null;
  ended: { chat: string; turn: string; how: How; error: string | null } | null;
  decided: { chat: string; card: string; outcome: Outcome; job: string | null } | null;
}
export interface KeptChat { id: string; title: string; model: string; turns: KeptTurn[]; cards: Record<string, Card> }
/** `how` null: it goes on. */
export type ShownTurn = Omit<KeptTurn, "how"> & { how: How | null; stopping?: boolean };

interface Chat {
  now: ChatNow | null; lost: boolean;
  chat: string | null; // the open one; null: a new one
  kept: KeptChat | null; // as the agent has it on its disk
  live: (LiveTurn & { how: How | null; error: string | null }) | null; // the last one of the open chat, until `kept` has its end
  refused: { code: string; why: string } | null; // the last message was not taken
  draft: string;
  sending: string; // the message that is on its way
  deciding: string[]; cardWhy: Record<string, string>;
}
const nothing: Chat = { now: null, lost: false, chat: null, kept: null, live: null, refused: null, draft: "", sending: "", deciding: [], cardWhy: {} };
export const useChat = create<Chat>(() => nothing);
const { setState: set, getState: get } = useChat;

const URL = "/api/chat";
const [SEND_MS, READ_MS, BEGIN_MS] = [30_000, 15_000, 60_000]; // the process of the assistant begins; a scene is checked
const RECONNECT_S = [1, 2, 5];
let mayFollow = true; // a page that just opened shows the turn that goes on
let reading = 0;
export function resetChat() { mayFollow = true; reading++; set(nothing, true); }

export const cardsOf = ({ kept, live }: Chat): Record<string, Card> => ({ ...live?.cards, ...kept?.cards });
export function shownTurns({ kept, live }: Pick<Chat, "kept" | "live">): ShownTurn[] {
  const turns: ShownTurn[] = kept?.turns ?? [];
  if (!live) return turns;
  const last = { id: live.id, text: live.text, t: live.t, items: live.items, how: live.how, error: live.error, stopping: live.stopping };
  return [...turns.filter(({ id }) => id !== live.id), last]; // in the file it has no end yet
}

function show(chat: string | null) {
  set({ chat, kept: null, live: null, refused: null, cardWhy: {} });
  setPrefs({ chat });
}
let writes = false; // the next box of the chat takes the keyboard
/** A new chat with this in the box: nothing is sent. */
export function askAbout(message: string) { newChat(); set({ draft: message }); writes = true; }
export const takesKeyboard = () => { const now = writes; writes = false; return now; };
export function newChat() { mayFollow = false; reading++; show(null); }

/** Reads it from the agent. What is shown stays until the answer is here. */
export async function openChat(id: string): Promise<void> {
  if (get().chat !== id) show(id);
  mayFollow = false;
  const mine = ++reading;
  try {
    const kept = await api<KeptChat>(`${URL}/${encodeURIComponent(id)}`, { timeout: READ_MS });
    if (mine !== reading) return;
    const { live } = get(), over = live?.how ? kept.turns.some(({ id: turn }) => turn === live.id) : false;
    set({ kept, live: over ? null : live });
  } catch (error) {
    if (mine !== reading) return;
    if ((error as ApiError).status === 404) show(null);
    else notify({ text: text.chat.notRead((error as Error).message), source: "chat" });
  }
}

const withCard = (cards: Record<string, Card>, id: string, change: Partial<Card>) => (cards[id] ? { ...cards, [id]: { ...cards[id], ...change } } : cards);
function changeCard(id: string, change: Partial<Card>) {
  const { kept, live } = get();
  set({ kept: kept && { ...kept, cards: withCard(kept.cards, id, change) }, live: live && { ...live, cards: withCard(live.cards, id, change) } });
}

function receive(now: ChatNow) {
  const before = get(), { turn, ended, decided } = now;
  const again = before.lost || !before.now; // what happened meanwhile was not heard
  set({ now, lost: false });
  if (turn && before.chat === null && (mayFollow || before.sending)) { mayFollow = false; show(turn.chat); }
  const { chat, live } = get();
  if (chat === null) return;
  if (turn?.chat === chat) {
    set({ live: { ...turn, how: null, error: null } });
    if (live && live.id !== turn.id && live.how) void openChat(chat); // the one before is on the disk
  } else if (live && !live.how) {
    const known = ended?.turn === live.id ? ended : null;
    set({ live: { ...live, how: known?.how ?? "failed", error: known?.error ?? null, question: null } });
    void openChat(chat);
  }
  if (decided?.chat === chat) changeCard(decided.card, { outcome: decided.outcome, job: decided.job });
  if (again) void openChat(chat);
}

/** Connects `/ws/chat`, again by itself. Gives back what ends it. */
export function watchChat(): () => void {
  const { chat } = usePrefs.getState();
  if (get().chat === null && chat && mayFollow) set({ chat });
  let socket: WebSocket | null = null, stopped = false, retry = 0;
  let timer: ReturnType<typeof setTimeout> | undefined;
  function open() {
    const mine = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/chat`, ["armlab.v1", tabToken()]);
    socket = mine;
    mine.onmessage = ({ data }) => {
      let now: ChatNow;
      try { now = JSON.parse(data as string); } catch { return; }
      if (socket !== mine) return;
      retry = 0;
      receive(now);
    };
    mine.onclose = () => {
      if (stopped || socket !== mine) return;
      set({ lost: true });
      timer = setTimeout(open, RECONNECT_S[Math.min(retry++, RECONNECT_S.length - 1)]! * 1000);
    };
  }
  open();
  return () => { stopped = true; clearTimeout(timer); socket?.close(); };
}
export function useWatchChat() {
  const link = usePanel((panel) => panel.link);
  useEffect(() => (link === "open" ? watchChat() : undefined), [link]);
}

const whyNot = (error: unknown) => {
  const { code, status, message } = error as ApiError;
  return { code: status === 0 ? "net" : code ?? "", why: status === 0 ? text.chat.noAnswer : message };
};

/** Sends a message. If it is not taken, it stays in the box. It is never sent again by itself. */
export async function ask(message: string): Promise<void> {
  if (get().sending) return;
  const typed = get().draft.trim() === message; // not one of the examples
  set({ sending: message, refused: null, ...(typed && { draft: "" }) });
  try {
    const { chat, stopped } = await api<{ chat: string | null; stopped: boolean }>(`${URL}/message`, { method: "POST", body: { text: message, chat: get().chat }, timeout: SEND_MS });
    if (!stopped && chat && get().chat !== chat) show(chat);
  } catch (error) {
    const { draft } = get(); // what was typed meanwhile
    set({ draft: !draft ? message : typed ? `${message}\n${draft}` : draft, refused: whyNot(error) });
  }
  set({ sending: "" });
}
export async function stopChat(): Promise<void> {
  try { await api(`${URL}/stop`, { method: "POST", body: {} }); } catch (error) { notify({ text: text.chat.notStopped((error as Error).message), source: "chat" }); }
}
/** Whether the arm may move: yes is the permission that also stands under Controls. */
export async function answerMove(yes: boolean): Promise<void> {
  if (yes) { await command("assistant_allow", { on: true }); return; }
  try { await api(`${URL}/answer`, { method: "POST", body: { answer: "not_now" } }); } catch (error) { notify({ text: (error as Error).message, source: "chat" }); }
}

/** What a person presses on a card. `job`: the training that was approved for it. */
export async function decide(id: string, outcome: "started" | "declined", job: string | null = null, chat = get().chat): Promise<void> {
  if (!chat || get().deciding.includes(id)) return;
  set({ deciding: [...get().deciding, id], cardWhy: { ...get().cardWhy, [id]: "" } });
  try {
    const { card } = await api<{ card?: Card }>(`${URL}/${encodeURIComponent(chat)}/cards/${encodeURIComponent(id)}`, { method: "POST", body: { outcome, job }, timeout: BEGIN_MS });
    if (get().chat === chat) changeCard(id, { outcome, job: card?.job ?? job });
  } catch (error) {
    const { code, why } = whyNot(error);
    if (get().chat === chat) {
      set({ cardWhy: { ...get().cardWhy, [id]: code === "net" ? text.chat.card.unknown : why } });
      if (code === "net" || code === "unsure") changeCard(id, { outcome: "starting" });
      else if (code === "changed" || code === "decided") await openChat(chat);
    }
  }
  set({ deciding: get().deciding.filter((one) => one !== id) });
}

export interface ChatRow { id: string; title: string; at: number }
export const listChats = async () => (await api<{ chats: ChatRow[] }>(`${URL}/list`, { timeout: READ_MS })).chats;
/** Gives back why not, "" when it is deleted. */
export async function removeChat(id: string): Promise<string> {
  try { await api(`${URL}/${encodeURIComponent(id)}/delete`, { method: "POST", body: {} }); } catch (error) { return (error as Error).message; }
  if (get().chat === id) newChat();
  return "";
}
/** For the pages that open no socket. */
export async function readChat(): Promise<void> {
  try { set({ now: await api<ChatNow>(URL) }); } catch { /* the page shows what it knew */ }
}
export const readCard = async (chat: string, card: string) => (await api<KeptChat>(`${URL}/${encodeURIComponent(chat)}`, { timeout: READ_MS })).cards[card] ?? null;
/** The training that was paid for a card. */
export async function tellStarted(chat: string, card: string, job: string): Promise<void> {
  try { await api(`${URL}/${encodeURIComponent(chat)}/cards/${encodeURIComponent(card)}`, { method: "POST", body: { outcome: "started", job }, timeout: READ_MS }); } catch {
    notify({ text: text.chat.card.notNoted, source: "chat" });
  }
}
/** Gives back why not, "" when it is saved. */
export async function changeChat(values: Partial<{ model: string; monthly_usd: number; pictures: boolean }>): Promise<string> {
  try { set({ now: await api<ChatNow>(`${URL}/settings`, { method: "POST", body: values }) }); return ""; } catch (error) { return (error as Error).message; }
}
