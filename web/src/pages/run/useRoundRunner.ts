import { useCallback, useEffect, useRef } from "react";
import { command } from "../../state/arm";
import { modelRequest, type Step, type StepKey } from "../../state/models";
import { usePanel, useStatus } from "../../state/panel";
import { endRunAll, noteTry, useRounds, type Item, type pendingRun, type Round } from "../../state/rounds";

const NO_ARM: readonly StepKey[] = ["load", "place"]; // may follow by itself: the arm does not move
const MOVES: readonly StepKey[] = ["home", "start"]; // by itself only in Run all, so only in the simulation
const UNDER_WAY: readonly StepKey[] = ["loading", "moving", "thinking", "running"];
const STUCK_MS = 5000; // Run all does not wait longer for something that does not come
const REST_MS = 1000; // the object comes to rest before the simulation is asked

async function perform(key: StepKey, round: Round, item: Item): Promise<boolean> {
  if (key === "connect") return command("connect");
  if (key === "place") return command("sim_reset", { seed: item.seed });
  const { runAll, stops } = useRounds.getState();
  const alone = runAll ? { stops } : {}; // the agent refuses a move that comes after somebody's stop
  if (key === "home") return command("policy_home", { model: item.model, ...alone });
  if (key === "start") {
    const args = { model: item.model, seconds: round.seconds, look_every_s: round.look_every_s, trial: `${round.id}/${item.n}`, ...alone };
    return command("policy_start", item.seed === null ? args : { ...args, seed: item.seed });
  }
  return modelRequest(`${encodeURIComponent(item.model)}/${key}`);
}

/** Does the steps of a round. Each step is sent once: what does not lead on is left to the person. */
export function useRoundRunner(round: Round, item: Item | null, step: Step | null, pending: ReturnType<typeof pendingRun>) {
  const going = useRounds((rounds) => rounds.going);
  const runAll = useRounds((rounds) => rounds.runAll);
  const state = useStatus((status) => status.state, "DISCONNECTED");
  const done = useRef(new Set<string>());
  const key = step && item && !pending ? step.key : null;
  const name = `${round.id}/${item?.n}/${round.tries.length}/${key}`;
  const blocked = Boolean(step?.off || step?.why);

  const act = useCallback(async () => {
    if (!key || !item) return;
    done.current.add(name);
    useRounds.setState({ going: true });
    if (!(await perform(key, round, item))) endRunAll();
  }, [key, item, name, round]);

  useEffect(() => {
    if (!going || !key || UNDER_WAY.includes(key)) return;
    const mine = !blocked && (NO_ARM.includes(key) || (runAll && round.target === "sim" && MOVES.includes(key)));
    if (mine && !done.current.has(name)) void act();
    if (!runAll) return;
    const timer = setTimeout(endRunAll, STUCK_MS);
    return () => clearTimeout(timer);
  }, [going, runAll, key, name, blocked, state, round.target, act]);

  const attempt = pending?.attempt;
  const n = pending?.n;
  useEffect(() => {
    if (!runAll || attempt === undefined || n === undefined) return;
    const timer = setTimeout(() => {
      const worked = usePanel.getState().status?.sim_success ?? null;
      if (worked === null) return endRunAll();
      void noteTry(n, attempt, { worked, auto: true }).then((kept) => { if (!kept) endRunAll(); });
    }, REST_MS);
    return () => clearTimeout(timer);
  }, [runAll, attempt, n]);
  return act;
}
