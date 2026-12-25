import { useEffect, useRef } from "react";
import { go } from "../routes";
import { text } from "../text/en";
import { adoptCalibration, resetCalibration } from "./calibrate";
import { useConfig } from "./config";
import { notify, useStatus } from "./panel";
import { enterSetup, resetSetup, useSetup } from "./setup";

/** Reads each setup of the agent once, also after the page was loaded again. */
export function useReadSetup() {
  const config = useConfig();
  const generation = useStatus((status) => status.generation, null);
  useEffect(() => {
    if (config?.mode !== "setup" || config.generation !== generation || useSetup.getState().generation === generation) return;
    resetCalibration();
    void enterSetup(config).then(adoptCalibration);
  }, [config, generation]);
}
/** When setup is over: on to the arm after a save; where the person was before otherwise. */
export function useLeaveSetup() {
  const mode = useStatus((status) => status.mode as string, null);
  const was = useRef(false);
  useEffect(() => {
    if (mode === "setup") was.current = true;
    if (mode !== "run" || !was.current) return;
    was.current = false;
    const { exit, saving, rerun } = useSetup.getState();
    const saved = exit === "save" || saving; // the agent may change before its answer comes
    resetSetup(); resetCalibration();
    if (!saved && rerun) return;
    go("operate");
    if (saved) notify({ text: text.setup.doneTitle, tone: "ok" });
  }, [mode]);
}
