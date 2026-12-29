import { useEffect } from "react";
import { create } from "zustand";
import { api, ApiError, tabToken } from "../api/http";
import { applyPanelOpen, resetPanelOpen } from "../chat/panelOpen";
import { text } from "../text/en";
import { command } from "./arm";
import { notify, usePanel } from "./panel";
import { setPrefs, usePrefs } from "./prefs";

export interface AboutPayload { page: string; id?: string; episode?: number }

export type How = "done" | "cancelled" | "limit" | "refused" | "key" | "provider" | "history" | "failed";
/** Of a card. "starting": it was pressed, and what became of it is not known. */
export type Outcome = "started" | "declined" | "changed" | "starting";
/** `ok` null: it goes on. `asked` and `came`: what the tool got and gave, shortened. */
export interface Step { kind: "step"; tool: string; asked: string; ok: boolean | null; came: string; why: string; link: string | null; t: number; s: number | null; card?: string }
export type Item = { kind: "text"; text: string } | Step;
export interface Card {
  id: string; kind: "training" | "episodes" | "exam" | "scene_change" | "experiment"; title: string; body: Record<string, unknown>; warnings?: string[]; tool: string; arguments: unknown;
  outcome: Outcome | null; job: string | null; turn: string; changed?: boolean; // what it is about is another one now
}
export interface KeptTurn { id: string; text: string; t: number; how: How; error: string | null; items: Item[]; over: boolean; about?: AboutPayload | null } // `over`: its end is on the disk
export interface LiveTurn { chat: string; id: string; text: string; t: number; stopping: boolean; items: Item[]; cards: Record<string, Card>; question: { kind: "move"; tool: string } | null; sent: string | null; experiment?: string | null; about?: AboutPayload | null }
/** What `/ws/chat` tells: always the whole state. */
export interface ChatNow {
  setup: "ready" | "not_installed" | "no_key"; model: string; models: string[]; pictures: boolean;
  month: { used: number; limit: number; prices_as_of: string }; turn: LiveTurn | null;
  ended: { chat: string; turn: string; how: How; error: string | null } | null;
  changes: Record<string, number>; // by chat: it grows when what was read of it is no longer so
}
export interface KeptChat { id: string; title: string; model: string; turns: KeptTurn[]; cards: Record<string, Card> }
/** `how` null: it goes on. */
export type ShownTurn = Omit<KeptTurn, "how" | "over"> & { how: How | null; stopping?: boolean };

interface Chat {
  now: ChatNow | null; lost: boolean;
  chat: string | null; // the open one; null: a new one
  picked: number; // counts what was opened: an answer that comes later belongs to the one before
  kept: KeptChat | null; // as the agent has it on its disk
  live: (LiveTurn & { how: How | null; error: string | null }) | null; // the last one of the open chat, until `kept` has its end
  refused: { code: string; why: string } | null; // the last message was not taken
  draft: string;
  sending: string; sendingFrom: number; // the message that is on its way, and `picked` where it was sent
  sentAs: string; justSent: boolean; // its name, and the time of a double click
  drafts: Record<string, string>; // what was typed in the other chats; "": in a new one
  deciding: string[]; cardWhy: Record<string, string>;
  pressed: Record<string, Pick<Card, "outcome" | "job"> & { at: number }>; // by chat and card, until a later reading is here
  aboutDismissed: string; // screen context key dismissed with X for the next message
}
const nothing: Chat = { now: null, lost: false, chat: null, picked: 0, kept: null, live: null, refused: null, draft: "", sending: "", sendingFrom: 0, sentAs: "", justSent: false, drafts: {}, deciding: [], cardWhy: {}, pressed: {}, aboutDismissed: "" };
export const useChat = create<Chat>(() => nothing);
const { setState: set, getState: get } = useChat;

const URL = "/api/chat";
const [SEND_MS, READ_MS, BEGIN_MS] = [30_000, 15_000, 60_000]; // the process of the assistant begins; a scene is checked
const RECONNECT_S = [1, 2, 5];
let mayFollow = true; // a page that just opened shows the turn that goes on
let reading = 0;
const mySent = new Set<string>(); // sent ids made by this tab only
const myTurns = new Set<string>(); // turn ids made by this tab only
export const isMyTurn = (turnId: string, sent?: string | null) => myTurns.has(turnId) || Boolean(sent && mySent.has(sent));
export function resetChat() { mayFollow = true; reading++; mySent.clear(); myTurns.clear(); resetPanelOpen(); set(nothing, true); }

const open = (outcome: Outcome | null) => outcome === null || outcome === "starting";
const told = (entry?: Chat["pressed"][string]) => entry && { outcome: entry.outcome, job: entry.job };
const nameOf = (chat: string, card: string) => `${chat}/${card}`;
export function cardsOf({ kept, live, chat, pressed }: Chat): Record<string, Card> {
  const all = Object.values({ ...live?.cards, ...kept?.cards });
  return Object.fromEntries(all.map((card) => [card.id, { ...card, ...(open(card.outcome) ? told(pressed[nameOf(chat!, card.id)]) : null) }]));
}
/** What the training on a card or of a suggestion starts from, as the address of the form names it. */
export function trainingSource({ dataset, dataset_id, continue_from }: { dataset: string | null; dataset_id: string | null; continue_from: string | null }): [string, string] {
  return continue_from === null ? ["dataset", dataset_id ?? ""] : [dataset === null ? "resume" : "finetune", continue_from];
}
/** Whether the message on its way was sent where the person is now. */
export const sendsHere = ({ sending, sendingFrom, picked }: Chat) => Boolean(sending) && sendingFrom === picked;
export function shownTurns({ kept, live }: Pick<Chat, "kept" | "live">): ShownTurn[] {
  const turns: ShownTurn[] = kept?.turns ?? [];
  if (!live) return turns;
  const last = { id: live.id, text: live.text, t: live.t, items: live.items, how: live.how, error: live.error, stopping: live.stopping, about: live.about };
  return [...turns.filter(({ id }) => id !== live.id), last]; // in the file it has no end yet
}

const WOKEN = /^\[arm-lab: something happened in experiment (\w+): (.*)\.\] Read it with experiment_read/;
/** Whether the agent wrote this message to go on with an experiment: which one, and what happened. */
export function experimentOf(message: string): { id: string; told: string } | null {
  const found = WOKEN.exec(message);
  return found && { id: found[1]!, told: found[2]! };
}
/** Whether the open chat belongs to this experiment and nothing in it waits for the person. */
function leadsTo(experiment: string, state: Chat): boolean {
  const cards = Object.values(cardsOf(state));
  if (state.sending || state.draft.trim() || cards.some(({ outcome, changed }) => outcome === null && !changed)) return false;
  return cards.some(({ kind, outcome }) => kind === "experiment" && outcome === "started") || shownTurns(state).some((turn) => experimentOf(turn.text)?.id === experiment);
}

const joined = (first: string, then: string) => [first, then].filter(Boolean).join("\n");
/** `made`: it is the new chat of before, which has a name now. */
function show(chat: string | null, made = false) {
  const { picked, draft, chat: from } = get(), drafts = { ...get().drafts, [from ?? ""]: draft };
  set({ chat, picked: picked + 1, kept: null, live: null, refused: null, cardWhy: {}, ...(made ? null : { drafts, draft: drafts[chat ?? ""] ?? "" }) });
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
  const activeTurn = get().now?.turn;
  if (activeTurn?.chat === id && get().live?.id !== activeTurn.id) {
    set({ live: { ...activeTurn, how: null, error: null } });
  }
  mayFollow = false;
  const mine = ++reading;
  try {
    const kept = await api<KeptChat>(`${URL}/${encodeURIComponent(id)}`, { timeout: READ_MS });
    if (mine !== reading) return;
    const { live } = get(), over = live?.how ? kept.turns.some((turn) => turn.id === live.id && turn.over) : false;
    // What was asked for after a press says more than the press.
    const pressed = Object.fromEntries(Object.entries(get().pressed).filter(([name, { at }]) => at >= mine || !name.startsWith(nameOf(id, ""))));
    set({ kept, pressed, live: over ? null : live });
    const latest = kept.turns.at(-1);
    if (latest && isMyTurn(latest.id)) applyPanelOpen(latest.id, latest.items);
  } catch (error) {
    if (mine !== reading) return;
    if ((error as ApiError).status === 404) show(null);
    else notify({ text: text.chat.notRead((error as Error).message), source: "chat" });
  }
}

const became = (chat: string, card: string, outcome: Outcome, job: string | null) => set({ pressed: { ...get().pressed, [nameOf(chat, card)]: { outcome, job, at: reading } } });
const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

/** `first`: of this connection. What happened before it was not heard. */
function receive(now: ChatNow, first: boolean) {
  const before = get(), { turn, ended } = now;
  set({ now, lost: false });
  const mine = turn !== null && sendsHere(before) && turn.sent === before.sentAs;
  if (turn && isMyTurn(turn.id, turn.sent)) {
    myTurns.add(turn.id);
    applyPanelOpen(turn.id, turn.items);
  }
  // A page that opens shows what goes on, unless the person has begun something else in it.
  if (turn && before.chat === null && (mine || (mayFollow && !before.sending && !before.draft.trim()))) {
    mayFollow = false;
    show(turn.chat, true);
    if (mine) set({ sendingFrom: get().picked });
  }
  // Each step of an experiment has a chat of its own.
  if (turn?.experiment && before.chat !== null && before.chat !== turn.chat && leadsTo(turn.experiment, before)) show(turn.chat);
  // Something can begin and end between two states, so each change is read from the disk.
  const { chat, live } = get();
  if (chat === null) return;
  let again = first || now.changes[chat] !== before.now?.changes[chat] || (ended?.chat === chat && !same(ended, before.now?.ended));
  if (turn?.chat === chat) {
    again ||= live?.id !== turn.id;
    set({ live: { ...turn, how: null, error: null } });
  } else if (live) {
    const known = ended?.turn === live.id ? ended : null;
    again ||= !live.how;
    if (known || !live.how) set({ live: { ...live, how: known?.how ?? "failed", error: known?.error ?? null, question: null } });
  }
  if (again) void openChat(chat);
}

/** Connects `/ws/chat`, again by itself. Gives back what ends it. */
export function watchChat(): () => void {
  const { chat } = usePrefs.getState();
  if (get().chat === null && chat && mayFollow) set({ chat });
  let socket: WebSocket | null = null, stopped = false, retry = 0;
  let timer: ReturnType<typeof setTimeout> | undefined;
  function connect() {
    let first = true;
    const mine = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/chat`, ["armlab.v1", tabToken()]);
    socket = mine;
    mine.onmessage = ({ data }) => {
      let now: ChatNow;
      try { now = JSON.parse(data as string); } catch { return; }
      if (stopped || socket !== mine) return;
      retry = 0;
      receive(now, first);
      first = false;
    };
    mine.onclose = () => {
      if (stopped || socket !== mine) return;
      set({ lost: true });
      timer = setTimeout(connect, RECONNECT_S[Math.min(retry++, RECONNECT_S.length - 1)]! * 1000);
    };
  }
  connect();
  return () => { stopped = true; clearTimeout(timer); socket?.close(); };
}
let watchers = 0;
let stopWatching: (() => void) | null = null;
export function useWatchChat(active = true) {
  const link = usePanel((panel) => panel.link);
  useEffect(() => {
    if (!active || link !== "open") return;
    if (watchers++ === 0) stopWatching = watchChat();
    return () => {
      if (--watchers === 0) { stopWatching?.(); stopWatching = null; }
    };
  }, [active, link]);
}

const whyNot = (error: unknown) => {
  const { code, status, message } = error as ApiError;
  return { code: status === 0 ? "net" : code ?? "", why: status === 0 ? text.chat.noAnswer : message };
};

const TWICE_MS = 500;
let clicks: ReturnType<typeof setTimeout> | undefined;
/** Sends a message. If it is not taken, it goes back into the box of its chat. It is never sent again by itself. */
export async function ask(message: string, about?: AboutPayload | null): Promise<void> {
  if (get().sending) return;
  const { chat: from, picked } = get(), sentAs = crypto.randomUUID?.() ?? String(Math.random()), typed = get().draft.trim() === message; // not one of the examples
  mySent.add(sentAs);
  clearTimeout(clicks);
  clicks = setTimeout(() => set({ justSent: false }), TWICE_MS);
  set({ sending: message, sendingFrom: picked, sentAs, justSent: true, refused: null, aboutDismissed: "", ...(typed && { draft: "" }) });
  try {
    const body = { text: message, chat: from, sent: sentAs, ...(about ? { about } : null) };
    const { chat, turn, stopped } = await api<{ chat: string | null; turn?: string; stopped: boolean }>(`${URL}/message`, { method: "POST", body, timeout: SEND_MS });
    if (turn) myTurns.add(turn);
    if (!stopped && chat && sendsHere(get()) && get().chat !== chat) {
      show(chat, true);
      const { now } = get();
      if (now?.turn?.chat === chat) set({ live: { ...now.turn, how: null, error: null } });
      else if (now?.ended?.chat === chat) await openChat(chat); // it is over already
    }
  } catch (error) {
    const { draft, drafts } = get(), refused = whyNot(error); // `draft`: what was typed meanwhile
    if (sendsHere(get()) || get().chat === from) set({ draft: typed ? joined(message, draft) : draft || message, refused });
    else {
      set({ drafts: { ...drafts, [from ?? ""]: joined(message, drafts[from ?? ""] ?? "") } });
      notify({ text: text.chat.notSent(refused.why), source: "chat", sticky: true });
    }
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

/** What a person presses on a card. A training begins in its form, where the price is approved. */
export async function decide(id: string, outcome: "started" | "declined"): Promise<void> {
  const { chat } = get();
  if (!chat || get().deciding.includes(id)) return;
  set({ deciding: [...get().deciding, id], cardWhy: { ...get().cardWhy, [id]: "" } });
  try {
    const { card } = await api<{ card?: Card }>(`${URL}/${encodeURIComponent(chat)}/cards/${encodeURIComponent(id)}`, { method: "POST", body: { outcome }, timeout: BEGIN_MS });
    became(chat, id, outcome, card?.job ?? null);
  } catch (error) {
    const { code, why } = whyNot(error);
    if (code === "net" || code === "unsure") became(chat, id, "starting", null);
    if (get().chat === chat) {
      set({ cardWhy: { ...get().cardWhy, [id]: code === "net" ? text.chat.card.unknown : why } });
      if (["net", "unsure", "changed", "decided"].includes(code)) await openChat(chat); // the agent knows best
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
/** Gives back why not, "" when it is saved. */
export async function changeChat(values: Partial<{ model: string; monthly_usd: number; pictures: boolean }>): Promise<string> {
  try { set({ now: await api<ChatNow>(`${URL}/settings`, { method: "POST", body: values }) }); return ""; } catch (error) { return (error as Error).message; }
}
