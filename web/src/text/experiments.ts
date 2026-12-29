const many = (n: number, one: string, more: string) => `${n.toLocaleString("en-US")} ${n === 1 ? one : more}`;
const usd = (value: number) => `$${value.toFixed(2)}`;
/** What the agent tells the assistant when it wakes it (HAPPENED in armlab/assistant/room.py), for a person. */
const happened: [RegExp, string][] = [
  [/a person started it/g, "you started it"], [/a person lets it go on/g, "you let it go on"],
  [/you neither began a step nor ended it/g, "it was asked to go on"], [/its last test is over\..*$/g, "the last test is over"],
  [/step (\d+) done/g, "step $1 is done"], [/step (\d+) failed/g, "step $1 did not work"], [/step (\d+) declined/g, "you said not now to step $1"],
];

export const experimentsText = {
  empty: "No experiments yet", emptyText: "Tell the assistant what the simulated arm should learn. It suggests a plan, and nothing begins before you start it.",
  askFor: "Plan an experiment: the arm should learn to ", ask: (goal: string) => `What should I do after the experiment “${goal}”?`,
  loading: "Loading…", gone: "There is no such experiment on this computer.", failed: (why: string) => `The experiment could not be read: ${why}`,
  others: "Other experiments", unreadable: "The record of an experiment is damaged. No new experiment can begin before it is put aside. Its file stays on this computer.", putAside: "Put it aside",
  states: { planned: "Not started", working: "At work", waiting_job: "Working on a step", waiting_person: "Waiting for you", paused: "Paused" },
  ends: { reached: "Goal reached", not_reached: "Goal not reached", stopped: "You ended it" },
  goal: (wanted: number, places: number) => `Goal: it works at ${wanted} of ${places} places.`,
  where: (scene: string, turn: number) => `Scene ${scene}, gripper ${turn ? `turned ${turn}°` : "not turned"}. In simulation only.`,
  suggested: (by: string) => `Suggested by ${by}.`, started: (at: string) => `You started it: ${at}.`, until: (from: string, to: string) => `From ${from} to ${to}.`,
  start: "Start the experiment", pause: "Pause", goOn: "Go on", end: "End it", keep: "Keep it", open: "Open it", openIt: "Open the experiment",
  endAsk: "End this experiment?", endNote: "It cannot go on again. What it made stays: datasets, trainings and test results. A job that runs goes on to its end.",
  paused: {
    stopped: ["You paused it", "A job that runs goes on to its end."],
    estop: ["You pressed E-STOP", "A job that runs goes on to its end. Let the experiment go on when all is well."],
    errors: ["Three steps in a row did not work", "Nothing runs and nothing is paid. Look at the steps, then let it go on or end it."],
    limit: ["A limit is reached", "What its answers may cost, its time, or the limit of this month. A training that runs goes on."],
    scene: ["The scene or the gripper is another one now", "Its results could not be compared. Change it back, then let it go on."],
    provider: ["Anthropic did not answer", "Its last chat says why. Let it go on when that is solved."],
    idle: ["The assistant did not go on by itself", "It neither began a step nor ended the experiment. Let it go on, or end it."],
  } as Record<string, [string, string]>,
  steps: "Steps", noSteps: "No step has begun yet.",
  step: {
    title: {
      episodes: (n: number | null) => (n === null ? "Make episodes" : `Make ${many(n, "episode", "episodes")}`), merge: () => "Join the datasets", training: () => "Train a model",
      exam: (places: number) => `Test at ${places} places`, final_exam: () => "Last test at 50 new places",
    },
    since: (at: string) => `since ${at}`, why: (why: string) => `Why: ${why}`,
    kept: (n: number, tries: number | null) => `${many(n, "episode was", "episodes were")} kept${tries === null ? "" : `, from ${many(tries, "try", "tries")}`}.`,
    joined: (name: string) => `They are now ${name}.`, trained: (steps: number, cost: string | null) => `${many(steps, "step", "steps")}${cost === null ? "" : ` for $${cost}`}. You approved the price.`,
    worked: (n: number) => `It worked ${many(n, "time", "times")}.`, wanted: (n: number, of: number | null) => `The goal is ${n}${of === null ? "" : ` of ${of}`}.`,
    score: (name: string, worked: number, total: number) => `${name}: ${worked} of ${total}.`,
    running: "It goes on.", unsure: "You approved it. Whether it began is not known yet.", failed: "It did not work.", declined: "You said not now.", asked: "Nothing starts before you approve the price.", size: (steps: number) => `${many(steps, "step", "steps")}.`,
    cardGone: "Its card can no longer be read. Ask the assistant for it again.",
    states: { asked: "Waiting for you", running: "Goes on", done: "Done", failed: "Did not work", declined: "Not now" },
  },
  modelOf: (n: number) => `Model of step ${n}`, aModel: "A model",
  tests: "Tests so far", of: (n: number, total: number) => `${n} of ${total}`, line: (wanted: number, places: number) => `The line marks the goal: ${wanted} of ${places}.`,
  areas: "Where the best model works", areasEnd: "Where it works", arm: "The arm stands on this side",
  limits: "Limits you set", episodes: "Episodes", trainings: "Trainings", answers: "Answers of the assistant", answersOf: (paid: number, limit: number) => `${usd(paid)} of ${usd(limit)}`, endsBy: "Ends by itself",
  inDays: (n: number) => `in ${many(n, "day", "days")}`, inTime: (time: string) => `in ${time}`, soon: "now", afterDays: (n: number) => `after ${many(n, "day", "days")}`,
  price: "Trainings have a price of their own", soFar: (cost: number, all: boolean) => `: ${all ? "" : "at least "}${usd(cost)} so far`,
  notes: "Notes of the assistant", opinion: (at: string) => `Its opinion, ${at}.`, inSteps: "The results are in the steps.",
  result: "Result", newPlaces: (wanted: number) => `places it had never been tested at. The goal was ${wanted}.`, noLast: "No model was tested at the 50 last places.",
  test: "Test", testAt: (n: number, places: number) => `Step ${n}, ${places} places`, untested: "–",
  unknown: "What is not known", realArm: "How it works on the real arm. All tests were in simulation.",
  rate: (places: number, low: number, high: number) => `The exact rate: with ${places} places it is probably between ${Math.round(100 * low)} and ${Math.round(100 * high)} percent.`,
  took: "What it took", tookTrainings: (n: number, cost: number | null, all: boolean) => (cost === null ? `${n}` : `${n}, ${all ? "for" : "at least"} ${usd(cost)}`), usd,
  decisions: "Your decisions", run: "Run this model",
  chat: {
    woken: (told: string) => `Experiment: ${happened.reduce((words, [from, to]) => words.replace(from, to), told)}`, title: "News of an experiment",
    turned: (turn: number) => (turn ? `turned ${turn}°` : "not turned"), goal: (wanted: number, places: number) => `works at ${wanted} of ${places} places`,
    most: (episodes: number, trainings: number) => `${many(episodes, "episode", "episodes")}, ${many(trainings, "training", "trainings")}`, upTo: (value: number) => `up to ${usd(value)}`, days: (n: number) => many(n, "day", "days"),
  },
  news: {
    waiting_person: (goal: string) => `The experiment “${goal}” waits for you. It is under Training, Experiments.`,
    paused: (goal: string, why: string) => `The experiment “${goal}” paused: ${why}.`,
    reached: (goal: string) => `The experiment “${goal}” reached its goal.`, not_reached: (goal: string) => `The experiment “${goal}” is over. It did not reach its goal.`,
  },
};
