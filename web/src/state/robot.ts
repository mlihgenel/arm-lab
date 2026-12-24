import { useEffect, useState } from "react";
import { api } from "../api/http";
import type { RobotDescription } from "../api/types.gen";

let asked: Promise<RobotDescription> | null = null;
/** What the robot is. Asked for once; again after a failure. */
export function loadRobot(): Promise<RobotDescription> {
  asked ??= api<RobotDescription>("/api/robot").catch((error) => { asked = null; throw error; });
  return asked;
}

const RETRY_MS = 3000;
export function useRobot(): RobotDescription | null {
  const [robot, setRobot] = useState<RobotDescription | null>(null);
  useEffect(() => {
    let wanted = true;
    let timer: ReturnType<typeof setTimeout>;
    const load = () => loadRobot().then((found) => { if (wanted) setRobot(found); },
      () => { if (wanted) timer = setTimeout(load, RETRY_MS); });
    void load();
    return () => { wanted = false; clearTimeout(timer); };
  }, []);
  return robot;
}
