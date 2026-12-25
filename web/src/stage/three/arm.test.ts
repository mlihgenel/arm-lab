import { BoxGeometry, Group, Mesh, MeshBasicMaterial, Quaternion, Vector3 } from "three";
import { expect, test } from "vitest";
import type { RobotJoint } from "../../api/types.gen";
import { Arm, type ArmModel } from "./arm";

const joint = (name: string, parent: string, child: string) => ({
  name, parent, child, type: "revolute", xyz: [0, 0, 0.1] as [number, number, number], rpy: [0, 0, 0] as [number, number, number],
  axis: [0, 0, 1] as [number, number, number], lower: -3, upper: 3,
});
const model: ArmModel = { model: "", root: "base", joints: [joint("pan", "base", "hand"), joint("jaw", "hand", "finger")] };
const joints = [{ name: "pan", title: "", group: "arm", unit: "deg" }, { name: "jaw", title: "", group: "gripper", unit: "percent" }] as RobotJoint[];

test("a turned gripper turns with the joint that carries it, and keeps the turn when it moves", () => {
  const arm = new Arm(model, new Group(), {} as never, false);
  const pointing = () => new Vector3(1, 0, 0).applyQuaternion(arm.root.children[0]!.children[0]!.getWorldQuaternion(new Quaternion())).toArray().map((v) => Math.round(v) + 0);
  expect(arm.turnGripper(joints, 0)).toBe(false);
  expect(arm.turnGripper(joints, 90)).toBe(true);
  expect(pointing()).toEqual([0, 1, 0]);
  expect(arm.turnGripper(joints, 90)).toBe(false);
  arm.pose(joints, { pan: 90, jaw: 0 });
  expect(pointing()).toEqual([-1, 0, 0]);
  arm.turnGripper(joints, 0);
  expect(pointing()).toEqual([0, 1, 0]);
});

test("the joint in a person's hand is marked: what it turns, not what hangs on it", () => {
  const parts = new Group();
  for (const name of ["base", "hand", "finger"]) {
    const link = new Group(); link.name = name;
    const mesh = new Mesh(new BoxGeometry(), new MeshBasicMaterial()); mesh.name = `${name}-mesh`;
    link.add(mesh); parts.add(link);
  }
  const [print, motor, marked] = [new MeshBasicMaterial(), new MeshBasicMaterial(), new MeshBasicMaterial()];
  const arm = new Arm(model, parts, { print, motor }, true);
  const lit = () => ["base", "hand", "finger"].filter((name) => (arm.root.getObjectByName(`${name}-mesh`) as Mesh).material === marked);
  expect(arm.mark("pan", marked)).toBe(true);
  expect(lit()).toEqual(["hand"]);
  expect(arm.mark("pan", marked)).toBe(false);
  arm.mark("jaw", marked);
  expect(lit()).toEqual(["finger"]);
  arm.mark(null, marked);
  expect(lit()).toEqual([]);
  expect((arm.root.getObjectByName("hand-mesh") as Mesh).material).toBe(print);
});
