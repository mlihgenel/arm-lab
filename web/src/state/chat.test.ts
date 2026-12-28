import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { card, chat, chatAgent, ChatSocket, drop, kept, live, now, tell } from "../test/chat";
import { answerMove, ask, cardsOf, decide, newChat, openChat, removeChat, resetChat, shownTurns, stopChat, useChat, watchChat } from "./chat";
import { usePanel } from "./panel";
import { usePrefs } from "./prefs";

let stop = () => {};
const get = useChat.getState;
const settle = () => vi.advanceTimersByTimeAsync(0);
beforeEach(() => { vi.useFakeTimers(); localStorage.clear(); usePrefs.setState({ chat: null }); resetChat(); });
afterEach(() => { stop(); stop = () => {}; vi.useRealTimers(); });

test("the socket comes back by itself, and then the open chat is read again", async () => {
  const agent = chatAgent({ c1: chat([kept()]) });
  stop = watchChat();
  tell(now());
  await openChat("c1");
  expect(get().now?.setup).toBe("ready");
  drop();
  expect(get().lost).toBe(true);
  await vi.advanceTimersByTimeAsync(1000);
  expect(ChatSocket.all).toHaveLength(2);
  agent.chats.c1 = chat([kept(), kept({ id: "t2", text: "Again" })]); // it ended while nothing was heard
  tell(now());
  await settle();
  expect(get().lost).toBe(false);
  expect(shownTurns(get()).map(({ id }) => id)).toEqual(["t1", "t2"]);
});

test("a tab that is closed opens no socket again", async () => {
  chatAgent();
  watchChat()();
  await vi.advanceTimersByTimeAsync(10_000);
  expect(ChatSocket.all).toHaveLength(1);
});

test("the answer never disappears between its end and the reading of the chat", async () => {
  const agent = chatAgent({ c1: chat([]) });
  stop = watchChat();
  tell(now());
  await ask("Put the cube in the tray");
  tell(now({ turn: live({ items: [{ kind: "text", text: "It is in" }] }) }));
  await settle();
  const seen = () => shownTurns(get()).map(({ items }) => items.map((item) => (item.kind === "text" ? item.text : "")).join());
  expect(seen()).toEqual(["It is in"]);
  tell(now({ ended: { chat: "c1", turn: "t1", how: "done", error: null } }));
  expect(seen()).toEqual(["It is in"]); // not read yet
  agent.chats.c1 = chat([kept()]);
  await settle();
  await openChat("c1");
  expect(seen()).toEqual(["It is in the tray."]);
});

test("a turn that goes on is shown as it is now, and not as the file has it", async () => {
  chatAgent({ c1: chat([kept({ how: "failed", items: [] })]) }); // so it is written until it ends
  stop = watchChat();
  tell(now({ turn: live({ items: [{ kind: "text", text: "Looking" }] }) }));
  await settle();
  expect(get().chat).toBe("c1"); // a page that opens meanwhile shows what goes on
  expect(shownTurns(get())).toMatchObject([{ id: "t1", how: null, items: [{ text: "Looking" }] }]);
});

test("a turn of another tab does not take away the chat that is read here", async () => {
  chatAgent({ c1: chat([kept()]), c2: chat([kept({ id: "t9" })], [], "c2") });
  stop = watchChat();
  tell(now());
  await openChat("c2");
  tell(now({ turn: live() }));
  await settle();
  expect(get().chat).toBe("c2");
  expect(shownTurns(get()).map(({ id }) => id)).toEqual(["t9"]);
  newChat();
  tell(now({ turn: live({ stopping: true }) }));
  expect(get().chat).toBeNull();
});

test("a message that was not taken stays in the box, with the reason", async () => {
  const agent = chatAgent();
  stop = watchChat();
  tell(now());
  agent.refuse["/api/chat/message"] = { error: "You set $10 a month. About $10.02 is used.", code: "month" };
  await ask("Test it at 20 places");
  expect(get()).toMatchObject({ draft: "Test it at 20 places", sending: "", refused: { code: "month", why: "You set $10 a month. About $10.02 is used." } });
  delete agent.refuse["/api/chat/message"];
  await ask("Test it at 20 places");
  expect(get()).toMatchObject({ draft: "", refused: null, chat: "c1" });
  expect(usePrefs.getState().chat).toBe("c1");
});

test("what was typed while the message was on its way is kept", async () => {
  chatAgent();
  stop = watchChat();
  tell(now());
  useChat.setState({ draft: "one" });
  const sent = ask("one");
  useChat.setState({ draft: "two" });
  await sent;
  expect(get().draft).toBe("two");
});

test("a message leaves the box when it is sent, so that the next one does not run into it", async () => {
  const agent = chatAgent();
  stop = watchChat();
  tell(now());
  useChat.setState({ draft: "one " });
  const sent = ask("one");
  expect(get()).toMatchObject({ draft: "", sending: "one" });
  useChat.setState({ draft: "two" });
  await sent;
  expect(get()).toMatchObject({ draft: "two", sending: "" });
  agent.refuse["/api/chat/message"] = { error: "Not now.", code: "busy" };
  const again = ask("two");
  useChat.setState({ draft: "three" });
  await again;
  expect(get().draft).toBe("two\nthree"); // neither is lost
});

test("without an answer the message is not sent again by itself", async () => {
  const agent = chatAgent();
  agent.lost = ["/api/chat/message"];
  stop = watchChat();
  tell(now());
  await ask("Train it");
  await vi.advanceTimersByTimeAsync(60_000);
  expect(agent.posts).toHaveLength(1);
  expect(get()).toMatchObject({ draft: "Train it", refused: { code: "net" } });
});

test("a card is pressed once, and shows what became of it", async () => {
  const agent = chatAgent({ c1: chat([kept()], [card()]) });
  stop = watchChat();
  tell(now());
  await openChat("c1");
  const first = decide("k1", "started");
  void decide("k1", "started");
  expect(get().deciding).toEqual(["k1"]);
  await first;
  expect(agent.posts).toEqual([{ path: "/api/chat/c1/cards/k1", body: { outcome: "started" } }]);
  tell(now({ decided: { chat: "c1", card: "k1", outcome: "started", job: "j1" } }));
  expect(cardsOf(get()).k1).toMatchObject({ outcome: "started", job: "j1" });
  expect(get().deciding).toEqual([]);
});

test("a card without an answer cannot be pressed again here", async () => {
  const agent = chatAgent({ c1: chat([kept()], [card()]) });
  agent.lost = ["/api/chat/c1/cards/k1"];
  stop = watchChat();
  tell(now());
  await openChat("c1");
  await decide("k1", "started");
  expect(cardsOf(get()).k1!.outcome).toBe("starting");
  expect(get().cardWhy.k1).toBeTruthy();
});

test("a card that was refused can be pressed again and says why; a changed one is read again", async () => {
  const agent = chatAgent({ c1: chat([kept()], [card()]) });
  stop = watchChat();
  tell(now());
  await openChat("c1");
  agent.refuse["/api/chat/c1/cards/k1"] = { error: "An arm is connected.", code: "refused" };
  await decide("k1", "started");
  expect(cardsOf(get()).k1!.outcome).toBeNull();
  expect(get().cardWhy.k1).toBe("An arm is connected.");
  agent.refuse["/api/chat/c1/cards/k1"] = { error: "It did not start.", code: "changed" };
  agent.chats.c1 = chat([kept()], [card({ outcome: "changed" })]);
  await decide("k1", "started");
  expect(cardsOf(get()).k1!.outcome).toBe("changed");
});

test("a chat that is gone opens an empty one; one that is deleted here too", async () => {
  const agent = chatAgent({ c1: chat([kept()]) });
  stop = watchChat();
  tell(now());
  await openChat("nope");
  expect(get().chat).toBeNull();
  await openChat("c1");
  expect(await removeChat("c1")).toBe("");
  expect(agent.posts.at(-1)!.path).toBe("/api/chat/c1/delete");
  expect(get().chat).toBeNull();
});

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
  tell(now({ decided: { chat: "c1", card: "k1", outcome: "started", job: "j1" } }));
  await settle();
  expect(cardsOf(get()).k1).toMatchObject({ outcome: "started", job: "j1" });
});

test("a card is open again when surely nothing was paid, and two decisions at once are both seen", async () => {
  const agent = chatAgent({ c1: chat([kept()], [card({ kind: "training" }), card({ id: "k2" })]) });
  stop = watchChat();
  tell(now());
  await openChat("c1");
  tell(now({ decided: { chat: "c1", card: "k1", outcome: "starting", job: null } }));
  expect(cardsOf(get()).k1!.outcome).toBe("starting");
  agent.chats.c1 = chat([kept()], [card({ kind: "training" }), card({ id: "k2", outcome: "declined" })]);
  tell(now({ decided: { chat: "c1", card: "k1", outcome: null, job: null } }));
  await settle();
  expect(cardsOf(get())).toMatchObject({ k1: { outcome: null }, k2: { outcome: "declined" } });
});

test("a card that is open again is seen as open, also when only the next decision was heard", async () => {
  const agent = chatAgent({ c1: chat([kept()], [card({ kind: "training" }), card({ id: "k2" })]) });
  stop = watchChat();
  tell(now());
  await openChat("c1");
  tell(now({ decided: { chat: "c1", card: "k1", outcome: "starting", job: null } }));
  agent.chats.c1 = chat([kept()], [card({ kind: "training" }), card({ id: "k2", outcome: "declined" })]);
  tell(now({ decided: { chat: "c1", card: "k2", outcome: "declined", job: null } })); // k1 was refused in between
  await settle();
  expect(cardsOf(get())).toMatchObject({ k1: { outcome: null }, k2: { outcome: "declined" } });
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
  tell(now({ turn: other, saved: { chat: "c1", turn: "t1" } }));
  await settle();
  expect(shownTurns(get())).toMatchObject([{ how: "done", error: null }]);
});

test("Stop and the answer to a question go to the agent", async () => {
  const agent = chatAgent();
  await stopChat();
  await answerMove(true);
  await answerMove(false);
  expect(agent.posts.map(({ path }) => path)).toEqual(["/api/chat/stop", "/api/cmd", "/api/chat/answer"]);
  expect(agent.posts[1]!.body).toMatchObject({ type: "assistant_allow", args: { on: true } });
  expect(agent.posts[2]!.body).toEqual({ answer: "not_now" });
});
