import { readFileSync } from "node:fs";
import { Group, Object3D, Vector3 } from "three";
import { expect, test } from "vitest";
import type { RobotJoint } from "../../api/types.gen";
import { Arm, type ArmModel } from "./arm";
import { GREETING, MOTIONS, Player, type MotionName } from "./motions";

const names = Object.keys(MOTIONS) as MotionName[];
const STEP = 1000 / 30;
/** Every pose that is drawn, from the press to a second after the end. */
function run(player: Player, from: number, seconds: number) {
  const poses: number[][] = [];
  for (let now = from; now < from + seconds * 1000; now += STEP) { player.step(now); poses.push([...player.pose]); }
  return poses;
}
const lasts = (name: MotionName) => MOTIONS[name].reduce((sum, [seconds]) => sum + seconds, 0);

const model = (JSON.parse(readFileSync("../armlab/web/static/assets/so101/so101.json", "utf8")) as { arms: { follower: ArmModel } }).arms.follower;
const order = ["shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll", "gripper"];
const joints = order.map((name) => ({ name, unit: name === "gripper" ? "percent" : "deg", group: name === "gripper" ? "gripper" : "arm" })) as RobotJoint[];
const limits = order.map((name) => { const one = model.joints.find((joint) => joint.name === name)!; return name === "gripper" ? [0, 100] : [one.lower!, one.upper!].map((value) => (value * 180) / Math.PI); });

test.each([...names, "idle" as const])("%s: within the joints' limits, above the floor, in the picture and without a jump", (name) => {
  const player = new Player();
  player.idle = true;
  player.step(0);
  if (name !== "idle") player.play(name);
  const world = new Group();
  const parts = new Object3D();
  for (const link of new Set(model.joints.flatMap(({ parent, child }) => [parent, child]))) { const part = new Object3D(); part.name = link; parts.add(part); }
  const arm = new Arm(model, parts, {} as never, false);
  world.add(arm.root);
  let before = [...player.pose];
  for (const pose of run(player, 0, name === "idle" ? 60 : lasts(name) + 1)) {
    pose.forEach((value, i) => {
      expect(value).toBeGreaterThanOrEqual(limits[i]![0]!);
      expect(value).toBeLessThanOrEqual(limits[i]![1]!);
      expect(Math.abs(value - before[i]!) * 30, `${order[i]} in degrees a second`).toBeLessThan(name === "idle" ? 20 : 260);
    });
    arm.pose(joints, Object.fromEntries(order.map((joint, i) => [joint, pose[i]!])));
    expect(arm.tip(joints)!.z).toBeGreaterThan(0.015);
    let top = arm.tip(joints)!.z;
    arm.root.traverse((part) => { top = Math.max(top, part.getWorldPosition(new Vector3()).z); });
    expect(top).toBeLessThan(0.29); // higher is behind the top bar
    before = pose;
  }
});

test("a motion ends where the slow movement begins, and then that goes on", () => {
  const player = new Player();
  player.idle = true;
  player.step(0);
  player.play("wave");
  expect(player.playing).toBe("wave");
  run(player, 0, lasts("wave") + 0.05);
  expect(player.playing).toBeNull();
  player.pose.forEach((value, i) => expect(Math.abs(value - GREETING[i]!)).toBeLessThan(3));
  const there = [...player.pose];
  run(player, 60_000, 2);
  expect(player.pose).not.toEqual(there);
});

test("without the slow movement the arm stands still, and only a motion moves it", () => {
  const player = new Player();
  player.step(0);
  expect(player.step(500)).toBe(false);
  expect([...player.pose]).toEqual([...GREETING]);
  player.play("bow");
  expect(player.step(600)).toBe(true);
  run(player, 600, lasts("bow") + 0.2);
  expect(player.step(60_000)).toBe(false);
  expect([...player.pose]).toEqual([...GREETING]);
});

test("a motion that begins during another starts from where the arm is", () => {
  const player = new Player();
  player.step(0);
  player.play("wave");
  run(player, 0, 1);
  const there = [...player.pose];
  player.play("dance");
  player.step(1000 + STEP);
  player.pose.forEach((value, i) => expect(Math.abs(value - there[i]!)).toBeLessThan(8));
});

test("after a while in a hidden tab the arm goes on from where it was", () => {
  const player = new Player();
  player.idle = true;
  run(player, 0, 3);
  const there = [...player.pose];
  player.step(600_000);
  player.pose.forEach((value, i) => expect(Math.abs(value - there[i]!)).toBeLessThan(4));
});
