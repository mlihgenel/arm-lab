// LeRobot joint values -> URDF joint angles in radians.
//
// LeRobot's SO-101 body joints are degrees from the middle of the calibrated range, and the
// SO-ARM100 "new calibration" URDF puts each joint's zero in the middle of its range, so they
// convert directly. The gripper is 0 (closed) .. 100 (open) and spans the URDF joint's limits.

export function toRadians(name, value, joint) {
  if (!Number.isFinite(value)) return null;
  if (name === "gripper") {
    const open = Math.min(100, Math.max(0, value)) / 100;
    return joint.lower + open * (joint.upper - joint.lower);
  }
  return (value * Math.PI) / 180;
}
