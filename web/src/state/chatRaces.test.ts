/** What crosses on its way: another chat that is opened, another tab, two news at once. */
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { card, chat, chatAgent, ChatSocket, kept, live, now, tell } from "../test/chat";
import { ask, cardsOf, decide, newChat, openChat, resetChat, shownTurns, useChat, watchChat } from "./chat";
import { usePanel } from "./panel";
import { usePrefs } from "./prefs";

let stop = () => {};
const get = useChat.getState;
const settle = () => vi.advanceTimersByTimeAsync(0);
beforeEach(() => { vi.useFakeTimers(); localStorage.clear(); usePrefs.setState({ chat: null }); resetChat(); });
afterEach(() => { stop(); stop = () => {}; vi.useRealTimers(); });

const sentAs = (agent: ReturnType<typeof chatAgent>) => (agent.posts.at(-1)!.body as { sent: string }).sent;
/** The next answer to `path` comes when this is called. */
function held(path: string) {
  const answer = globalThis.fetch;
  let go = () => {};
  const wait = new Promise<void>((resolve) => { go = resolve; });
  let first = true;
  vi.stubGlobal("fetch", async (asked: string, init?: RequestInit) => {
    const made = answer(asked, init); // as it was when it was asked
    if (asked === path && first) { first = false; await wait; }
    return made;
  });
  return async () => { go(); await settle(); };
}

test("a message that is accepted after another chat was opened does not take that one away", async () => {
  const agent = chatAgent({ c1: chat([kept()]), c2: chat([kept({ id: "t9" })], [], "c2") });
  stop = watchChat();
  tell(now());
  await openChat("c1");
  const accepted = held("/api/chat/message");
  void ask("Again");
  await openChat("c2");
  await accepted();
  expect(get()).toMatchObject({ chat: "c2", sending: "" });
  expect(shownTurns(get()).map(({ id }) => id)).toEqual(["t9"]);
  expect(agent.posts[0]!.body).toMatchObject({ text: "Again", chat: "c1" });
});

test("a message that was refused goes back to its own chat, and never into the box of another", async () => {
  const agent = chatAgent({ c1: chat([kept()]), c2: chat([kept({ id: "t9" })], [], "c2") });
  stop = watchChat();
  tell(now());
  await openChat("c1");
  agent.refuse["/api/chat/message"] = { error: "Not now.", code: "busy" };
  const refused = held("/api/chat/message");
  useChat.setState({ draft: "Train it" });
  void ask("Train it");
  await openChat("c2");
  await refused();
  expect(get()).toMatchObject({ chat: "c2", draft: "", refused: null });
  expect(usePanel.getState().notices.map(({ text }) => text).join()).toContain("Not now.");
  await openChat("c1");
  expect(get().draft).toBe("Train it");
  await openChat("c2");
  expect(get().draft).toBe("");
  useChat.setState({ draft: "Only for c2" });
  await openChat("c1");
  expect(get().draft).toBe("Train it"); // what was typed stays with its chat
  await openChat("c2");
  expect(get().draft).toBe("Only for c2");
});

test("a new chat does not follow what another tab asks while its own message is on the way", async () => {
  const agent = chatAgent({ c1: chat([]), c5: chat([]) });
  stop = watchChat();
  newChat();
  tell(now());
  const accepted = held("/api/chat/message");
  void ask("Mine");
  tell(now({ turn: live({ chat: "c5", id: "t5", text: "Mine", sent: "theirs" }) })); // by chance the same words
  expect(get().chat).toBeNull();
  tell(now({ turn: live({ text: "Mine", sent: sentAs(agent) }) }));
  expect(get().chat).toBe("c1");
  await accepted();
  expect(get()).toMatchObject({ chat: "c1", live: { id: "t1" } });
});

test("a turn that ended between two states is shown", async () => {
  const agent = chatAgent({ c1: chat([]) });
  stop = watchChat();
  tell(now());
  const accepted = held("/api/chat/message");
  void ask("Stop it");
  agent.chats.c1 = chat([kept()]);
  const ended = { chat: "c1", turn: "t1", how: "done" as const, error: null };
  tell(now({ ended })); // before the answer to the message
  await accepted();
  expect(shownTurns(get()).map(({ id }) => id)).toEqual(["t1"]);
  agent.chats.c1 = chat([kept(), kept({ id: "t2" })]);
  tell(now({ ended: { ...ended, turn: "t2" } })); // and after it
  await settle();
  expect(shownTurns(get()).map(({ id }) => id)).toEqual(["t1", "t2"]);
  agent.chats.c1 = chat([kept(), kept({ id: "t2" }), kept({ id: "t3" }), kept({ id: "t4", how: "failed", items: [], over: false })]);
  tell(now({ turn: live({ id: "t4" }) })); // and when the next one goes on already
  await settle();
  expect(shownTurns(get()).map(({ id, how }) => [id, how])).toEqual([["t1", "done"], ["t2", "done"], ["t3", "done"], ["t4", null]]);
});

test("the turn before is read again when the next one of another tab comes at once", async () => {
  const agent = chatAgent({ c1: chat([]) });
  stop = watchChat();
  tell(now({ turn: live() }));
  await settle();
  agent.chats.c1 = chat([kept(), kept({ id: "t2", how: "failed", items: [], over: false })]);
  tell(now({ turn: live({ id: "t2" }) }));
  await settle();
  expect(shownTurns(get()).map(({ id, how }) => [id, how])).toEqual([["t1", "done"], ["t2", null]]);
});

test("back on the page the chat is read again, also when nothing was lost", async () => {
  const agent = chatAgent({ c1: chat([kept()]) });
  const leave = watchChat();
  tell(now());
  await openChat("c1");
  const old = ChatSocket.all.at(-1)!;
  leave();
  old.onmessage!({ data: JSON.stringify(now({ model: "old" })) });
  expect(get().now!.model).not.toBe("old");
  agent.chats.c1 = chat([kept(), kept({ id: "t2" })]);
  stop = watchChat();
  tell(now());
  await settle();
  expect(shownTurns(get()).map(({ id }) => id)).toEqual(["t1", "t2"]);
});

test("an answer that is not saved yet stays, until it is", async () => {
  const agent = chatAgent({ c1: chat([]) });
  stop = watchChat();
  tell(now({ turn: live({ items: [{ kind: "text", text: "It is in" }] }) }));
  await settle();
  agent.chats.c1 = chat([kept({ how: "failed", items: [], over: false })]);
  const ended = { chat: "c1", turn: "t1", how: "failed" as const, error: "unsaved" };
  tell(now({ ended }));
  await settle();
  expect(shownTurns(get())).toMatchObject([{ error: "unsaved", items: [{ text: "It is in" }] }]);
  agent.chats.c1 = chat([kept()]);
  tell(now({ ended: { ...ended, how: "done", error: null } }));
  await settle();
  expect(shownTurns(get())).toMatchObject([{ how: "done", error: null, items: [{ text: "It is in the tray." }] }]);
});

test("what was pressed is not open again because an older reading comes late", async () => {
  const agent = chatAgent({ c1: chat([kept()], [card()]), c2: chat([], [], "c2") });
  stop = watchChat();
  tell(now());
  await openChat("c1");
  const late = held("/api/chat/c1");
  void openChat("c1");
  await decide("k1", "started");
  await late();
  expect(cardsOf(get()).k1!.outcome).toBe("started");

  resetChat();
  agent.chats.c1 = chat([kept()], [card()]);
  tell(now());
  await openChat("c1");
  agent.lost = ["/api/chat/c1/cards/k1"];
  const lost = held("/api/chat/c1/cards/k1");
  void decide("k1", "started");
  await openChat("c2");
  await lost();
  agent.chats.c1 = chat([kept()], [card({ outcome: "starting" })]);
  await openChat("c1");
  expect(cardsOf(get()).k1!.outcome).toBe("starting"); // nobody knows
  agent.chats.c1 = chat([kept()], [card({ outcome: "started", job: "j1" })]);
  tell(now({ changes: { c1: 1 } }));
  await settle();
  expect(cardsOf(get()).k1).toMatchObject({ outcome: "started", job: "j1" });
});

test("a card is open again when surely nothing was paid, also when the same is told twice", async () => {
  const agent = chatAgent({ c1: chat([kept()], [card({ kind: "training" }), card({ id: "k2" })]) });
  stop = watchChat();
  tell(now());
  await openChat("c1");
  for (const i of [1, 3]) {
    agent.chats.c1 = chat([kept()], [card({ kind: "training", outcome: "starting" }), card({ id: "k2" })]);
    tell(now({ changes: { c1: i } }));
    await settle();
    expect(cardsOf(get()).k1!.outcome).toBe("starting");
    agent.chats.c1 = chat([kept()], [card({ kind: "training" }), card({ id: "k2", outcome: "declined" })]);
    tell(now({ changes: { c1: i + 1 } }));
    await settle();
    expect(cardsOf(get())).toMatchObject({ k1: { outcome: null }, k2: { outcome: "declined" } });
  }
});

test("a turn that was saved late is read, also while another chat goes on", async () => {
  const agent = chatAgent({ c1: chat([]) });
  stop = watchChat();
  tell(now({ turn: live({ items: [{ kind: "text", text: "It is in" }] }) }));
  await settle();
  agent.chats.c1 = chat([kept({ how: "failed", items: [], over: false })]);
  tell(now({ ended: { chat: "c1", turn: "t1", how: "failed", error: "unsaved" } }));
  await settle();
  const other = live({ chat: "c2", id: "t8" });
  tell(now({ turn: other }));
  await settle();
  expect(shownTurns(get())).toMatchObject([{ error: "unsaved" }]);
  agent.chats.c1 = chat([kept()]);
  tell(now({ turn: other, changes: { c1: 1, c2: 1 } })); // two at once
  await settle();
  expect(shownTurns(get())).toMatchObject([{ how: "done", error: null }]);
});

test("the first message of a page that just opened does not follow what another tab asks", async () => {
  const agent = chatAgent({ c1: chat([]), c5: chat([]) });
  stop = watchChat();
  tell(now());
  const accepted = held("/api/chat/message");
  void ask("Mine");
  useChat.setState({ draft: "and this" });
  tell(now({ turn: live({ chat: "c5", id: "t5", text: "Theirs", sent: "theirs" }) }));
  expect(get()).toMatchObject({ chat: null, draft: "and this" });
  tell(now({ turn: live({ text: "Mine", sent: sentAs(agent) }) }));
  expect(get()).toMatchObject({ chat: "c1", draft: "and this" });
  await accepted();
});

test("what is being typed in a page that just opened is not carried into the chat of another tab", () => {
  chatAgent({ c5: chat([]) });
  stop = watchChat();
  tell(now());
  useChat.setState({ draft: "half a sen" });
  tell(now({ turn: live({ chat: "c5", id: "t5", sent: "theirs" }) }));
  expect(get()).toMatchObject({ chat: null, draft: "half a sen" });
});

test("a refused message is in the box also when its chat was left and opened again meanwhile", async () => {
  const agent = chatAgent({ c1: chat([kept()]), c2: chat([], [], "c2") });
  stop = watchChat();
  tell(now());
  await openChat("c1");
  agent.refuse["/api/chat/message"] = { error: "Not now.", code: "busy" };
  const refused = held("/api/chat/message");
  useChat.setState({ draft: "Train it" });
  void ask("Train it");
  await openChat("c2");
  await openChat("c1");
  await refused();
  expect(get()).toMatchObject({ draft: "Train it", refused: { why: "Not now." } });
  await openChat("c2");
  await openChat("c1");
  expect(get().draft).toBe("Train it");
});
