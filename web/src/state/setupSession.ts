import { useEffect, useRef } from "react";
import { go } from "../routes";
import { text } from "../text/en";
import { adoptCalibration, calibrateOnly, resetCalibration } from "./calibrate";
import { useConfig } from "./config";
import { every } from "./every";
import { notify, usePanel, useStatus } from "./panel";
import { enterSetup, readUnread, resetSetup, useSetup } from "./setup";
import type { Role } from "./setupRules";

const ADOPT_MS = 2000;
/** Reads each setup of the agent once, also after the page was loaded again. `only`: the arm it is for. */
export function useReadSetup(only?: Role) {
  const config = useConfig();
  const generation = useStatus((status) => status.generation, null);
  useEffect(() => {
    if (config?.mode !== "setup" || config.generation !== generation || useSetup.getState().generation === generation) return;
    resetCalibration();
    void enterSetup(config).then(() => { if (only && useSetup.getState().generation === generation) void calibrateOnly(only); });
  }, [config, generation, only]);
  // An arm that is limp is shown at once, whoever calibrates it, and also when it begins later.
  const here = useSetup((setup) => setup.generation !== null);
  const [open, operator] = [usePanel(({ link }) => link === "open"), useStatus((status) => status.operator, false)];
  useEffect(() => {
    if (!here || !open) return;
    const look = () => Promise.all([adoptCalibration(), readUnread()]);
    void look();
    return every(ADOPT_MS, look);
  }, [here, open, operator]);
}
/** When setup is over: Home says what is next. Who leaves another page alone stays on it. */
export function useLeaveSetup() {
  const mode = useStatus((status) => status.mode as string, null);
  const was = useRef(false);
  useEffect(() => {
    if (mode === "setup") was.current = true;
    if (mode !== "run" || !was.current) return;
    was.current = false;
    const { exit, saving } = useSetup.getState();
    const saved = exit === "save" || saving; // the agent may change before its answer comes
    resetSetup(); resetCalibration();
    if (saved || /^#\/setup\b/.test(location.hash)) go("home");
    if (saved) notify({ text: text.setup.doneTitle, tone: "ok" });
  }, [mode]);
}
