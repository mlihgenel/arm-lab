import { useEffect, useState } from "react";
import { live } from "../api/live";
import { usePanel } from "./panel";
import { useRobot } from "./robot";

const FAR = 20; // degrees
const AFTER_MS = 2000; // an arm that follows is there long before

/** The simulated arm is caught on something: it stays far from where its leader is. The gripper does
 *  not count, for it stays open around what it holds. */
export function useStuck(): boolean {
  const follows = usePanel(({ link, status }) => link === "open" && Boolean(status?.sim && status.state === "TELEOP" && status.job.phase === "follow"));
  const robot = useRobot();
  const [stuck, setStuck] = useState(false);
  useEffect(() => {
    if (!follows || !robot) return;
    const joints = robot.joints.filter(({ group }) => group === "arm").map(({ name }) => name);
    let timer: ReturnType<typeof setTimeout> | undefined; // values come only when they change
    const near = () => { clearTimeout(timer); timer = undefined; setStuck(false); };
    const stop = live.joints(({ follower, leader }) => {
      if (!joints.some((name) => Math.abs(follower[name]! - leader[name]!) >= FAR)) near();
      else timer ??= setTimeout(() => setStuck(true), AFTER_MS);
    });
    return () => { stop(); near(); };
  }, [follows, robot]);
  return stuck;
}
