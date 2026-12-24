import type { RobotJoint } from "../../api/types.gen";

/** Joint value of the agent -> angle of the joint in the URDF, in radians.
 *
 * LeRobot's body joints are degrees from the middle of the calibrated range, and the "new
 * calibration" URDF of the SO-ARM100 has each joint's zero there, so they convert directly. A
 * percentage (the gripper, 0 closed .. 100 open) spans the limits of the joint. */
export function toRadians(unit: RobotJoint["unit"], value: number | undefined, limits: { lower: number; upper: number }) {
  if (value === undefined || !Number.isFinite(value)) return null;
  if (unit !== "percent") return (value * Math.PI) / 180;
  return limits.lower + (Math.min(100, Math.max(0, value)) / 100) * (limits.upper - limits.lower);
}
