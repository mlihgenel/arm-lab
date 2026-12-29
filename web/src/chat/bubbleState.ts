import type { Card, Item, LiveTurn } from "../state/chat";
import { text } from "../text/en";

export type BubbleKind = "idle" | "working" | "moving" | "waiting" | "reply";
export interface BubbleView {
  kind: BubbleKind;
  line: string;
  /** Stable announcement for screen readers: omits per-second counters. */
  statusText: string;
  ariaLabel: string;
  dot: boolean;
  busy: boolean;
  showStop: boolean;
  useArmStop: boolean;
}

const words = text.chat;

/** Removes markdown syntax so the bubble pill always renders plain text. */
export function plainText(raw: string): string {
  return raw
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/(^|\n)\s{0,3}#{1,6}\s+/g, "$1")
    .replace(/(\*\*|__|\*|_|~~)/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

export function firstSentence(raw: string): string {
  const clean = plainText(raw);
  if (!clean) return "";
  const match = /^(.+?[.!?])(?:\s|$)/.exec(clean);
  return match ? match[1]! : clean;
}

function runningStep(items: Item[] | undefined) {
  if (!items) return null;
  for (let i = items.length - 1; i >= 0; i--) {
    const item = items[i]!;
    if (item.kind === "step" && item.ok === null) return item;
  }
  return null;
}

export interface BubbleInput {
  turn: LiveTurn | null;
  sending: boolean;
  justSent: boolean;
  movingArm: string | null;
  /** True when the arm itself is active on the stage (teleop, recording, replay, policy). */
  armActive?: boolean;
  cards: Card[];
  unread: string;
  stage: boolean;
  elapsedS: number | null;
  durationS: number | null;
}

export function deriveBubbleState({ turn, sending, justSent, movingArm, armActive, cards, unread, stage, elapsedS, durationS }: BubbleInput): BubbleView {
  const chatBusy = Boolean(turn || sending);
  const canStopChat = !justSent && chatBusy;
  const armBusy = armActive ?? Boolean(movingArm);
  const openCard = cards.find(({ outcome, changed }) => outcome === null && !changed);

  if (turn?.question) {
    return { kind: "waiting", line: words.move.title, statusText: words.move.title, ariaLabel: words.window.bubbleWaits, dot: true, busy: false, showStop: false, useArmStop: false };
  }

  if (movingArm) {
    const active = runningStep(turn?.items);
    const base = active ? words.tool(active.tool, false) : text.assistant.moving(movingArm);
    const line = active && durationS !== null && elapsedS !== null ? words.window.progress(base, elapsedS, durationS) : base;
    return {
      kind: "moving",
      line: plainText(line),
      statusText: plainText(base),
      ariaLabel: words.window.bubbleBusy,
      dot: false,
      busy: true,
      showStop: !stage && (canStopChat || !chatBusy),
      useArmStop: !chatBusy,
    };
  }

  if (chatBusy) {
    const active = runningStep(turn?.items);
    const line = turn?.stopping ? words.stopping : active ? words.tool(active.tool, false) : words.thinking;
    const clean = plainText(line);
    return {
      kind: "working",
      line: clean,
      statusText: clean,
      ariaLabel: words.window.bubbleBusy,
      dot: false,
      busy: true,
      showStop: canStopChat && !(stage && armBusy),
      useArmStop: false,
    };
  }

  if (openCard) {
    const line = plainText(openCard.title) || words.waits;
    return { kind: "waiting", line, statusText: line, ariaLabel: words.window.bubbleWaits, dot: true, busy: false, showStop: false, useArmStop: false };
  }

  const reply = firstSentence(unread);
  if (reply) {
    return { kind: "reply", line: reply, statusText: reply, ariaLabel: words.window.bubbleReply, dot: true, busy: false, showStop: false, useArmStop: false };
  }

  return { kind: "idle", line: words.window.ask, statusText: words.window.ask, ariaLabel: words.window.bubbleIdle, dot: false, busy: false, showStop: false, useArmStop: false };
}
