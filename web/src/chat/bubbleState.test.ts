import { expect, test } from "vitest";
import { card, live, step } from "../test/chat";
import { deriveBubbleState, firstSentence, plainText } from "./bubbleState";

test("plainText strips markdown and collapses whitespace", () => {
  expect(plainText("## Done!\n**Cube** is in [the tray](#/operate) with `0.4s`.\nSecond line.")).toBe("Done! Cube is in the tray with 0.4s. Second line.");
});

test("firstSentence keeps the first sentence as plain text", () => {
  expect(firstSentence("The cube is in the tray. It took 16 seconds. Want another try?")).toBe("The cube is in the tray.");
  expect(firstSentence("**All ready** now")).toBe("All ready now");
});

test("five bubble states: idle, working, moving arm, waiting, new reply", () => {
  const idle = deriveBubbleState({ turn: null, sending: false, justSent: false, movingArm: null, cards: [], unread: "", stage: false, elapsedS: null, durationS: null });
  expect(idle).toMatchObject({ kind: "idle", line: "Ask the assistant", dot: false, busy: false, showStop: false });

  const working = deriveBubbleState({ turn: live({ items: [step({ tool: "sim_scene_now", ok: null, s: null })] }), sending: false, justSent: false, movingArm: null, cards: [], unread: "", stage: false, elapsedS: null, durationS: null });
  expect(working).toMatchObject({ kind: "working", line: "Looking at the table", dot: false, busy: true, showStop: true });

  // On stage pages when only chat is working (arm not moving), bubble offers chat Stop; never when arm is active
  const workingOnStageIdle = deriveBubbleState({ turn: live({ items: [step({ tool: "sim_scene_now", ok: null, s: null })] }), sending: false, justSent: false, movingArm: null, armActive: false, cards: [], unread: "", stage: true, elapsedS: null, durationS: null });
  expect(workingOnStageIdle).toMatchObject({ kind: "working", showStop: true, useArmStop: false });

  const workingOnStageArmActive = deriveBubbleState({ turn: live({ items: [step({ tool: "sim_scene_now", ok: null, s: null })] }), sending: false, justSent: false, movingArm: null, armActive: true, cards: [], unread: "", stage: true, elapsedS: null, durationS: null });
  expect(workingOnStageArmActive).toMatchObject({ kind: "working", showStop: false });

  const movingOnOther = deriveBubbleState({ turn: live({ items: [step({ tool: "sim_run_model", ok: null, s: null })] }), sending: false, justSent: false, movingArm: "Assistant", cards: [], unread: "", stage: false, elapsedS: 9, durationS: 20 });
  expect(movingOnOther).toMatchObject({ kind: "moving", line: "Running a model, 9 of 20 s", statusText: "Running a model", dot: false, busy: true, showStop: true });

  const movingOnStage = deriveBubbleState({ turn: live({ items: [step({ tool: "sim_run_model", ok: null, s: null })] }), sending: false, justSent: false, movingArm: "Assistant", cards: [], unread: "", stage: true, elapsedS: 9, durationS: 20 });
  expect(movingOnStage).toMatchObject({ kind: "moving", showStop: false });

  const waitingMove = deriveBubbleState({ turn: live({ question: { kind: "move", tool: "sim_run_model" } }), sending: false, justSent: false, movingArm: null, cards: [], unread: "", stage: false, elapsedS: null, durationS: null });
  expect(waitingMove).toMatchObject({ kind: "waiting", line: "Let it move the simulated arm?", dot: true, busy: false, showStop: false });

  const waitingCard = deriveBubbleState({ turn: null, sending: false, justSent: false, movingArm: null, cards: [card({ title: "Keep this table?" })], unread: "", stage: false, elapsedS: null, durationS: null });
  expect(waitingCard).toMatchObject({ kind: "waiting", line: "Keep this table?", dot: true, busy: false, showStop: false });

  const reply = deriveBubbleState({ turn: null, sending: false, justSent: false, movingArm: null, cards: [], unread: "**Cube is in the tray.** Took 16 s.", stage: false, elapsedS: null, durationS: null });
  expect(reply).toMatchObject({ kind: "reply", line: "Cube is in the tray.", dot: true, busy: false, showStop: false });
});
