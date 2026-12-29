import { useEffect } from "react";
import type { Card, Step } from "../state/chat";
import { loadModels, modelName, useModels } from "../state/models";
import { text } from "../text/en";
import css from "./Chat.module.css";

type Rows = [string, string][];
export const Facts = ({ rows }: { rows: Rows }) => <dl className={css.facts}>{rows.map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}</dl>;

/** What a person knows these models by, or "" when one of them is not in the list: the title of a card names it too. */
function useNames(ids: string[]): string {
  const rows = useModels((models) => models.rows);
  const wants = ids.length > 0 && !rows;
  useEffect(() => { if (wants) void loadModels(); }, [wants]);
  const names = ids.map((id) => { const row = rows?.find((one) => one.id === id); return row ? modelName(row) : ""; });
  return names.includes("") ? "" : names.join(", ");
}
const ids = (value: unknown) => [value].flat().filter((id): id is string => typeof id === "string");
/** One word, one number or a few of them; "" for all else. */
const plain = (value: unknown): string => (typeof value === "number" ? value.toLocaleString("en-US") : typeof value === "string" ? value : Array.isArray(value) ? value.map(plain).filter(Boolean).join(", ") : "");
const named = (all: Record<string, unknown>, words: Record<string, string>): Rows =>
  Object.entries(all).filter(([name]) => Object.hasOwn(words, name)).map(([name, value]) => [words[name]!, plain(value)] as [string, string]).filter(([, value]) => value);
const plan = text.experiments.chat;
const variety = (value: unknown) => text.chat.card.variety[value as string];

export function useCardFacts({ kind, body }: Pick<Card, "kind" | "body">): Rows {
  const models = useNames(ids(kind === "exam" ? body.models : kind === "training" ? body.continue_from : null));
  const scene = body.scene as { objects?: { id?: string }[] } | undefined;
  const all: Record<Card["kind"], Record<string, unknown>> = {
    episodes: { dataset: body.name, scene: body.scene, episodes: body.episodes, variation: variety(body.variation) },
    exam: { models, scene: body.scene, places: body.places },
    training: { dataset: body.dataset, continue_from: models, steps: body.steps, batch_size: body.batch_size },
    experiment: kind !== "experiment" ? {} : {
      goal: body.goal, measure: plan.goal(Number(body.wanted), Number(body.places)), scene: body.scene, gripper: plan.turned(Number(body.gripper_turn)),
      most: plan.most(Number(body.episodes), Number(body.trainings)), answers: plan.upTo(Number(body.usd)), ends: plan.days(Number(body.days)),
    },
    scene_change: { name: body.name, objects: scene?.objects?.map(({ id }) => id) },
  };
  return named(all[kind], text.chat.card.facts);
}

/** What a step was about, as far as a person can read it. */
export function useStepFacts({ tool, asked }: Pick<Step, "tool" | "asked">): Rows {
  let args: Record<string, unknown> = {};
  try { args = Object(JSON.parse(asked)) as typeof args; } catch { /* it was too long to be kept whole */ }
  const of = ["model", "models", "training", "continue_from"].find((name) => args[name]);
  const model = useNames(of ? ids(args[of]) : []);
  const { name, variation, ...rest } = args;
  return named({ ...rest, ...(of && { [of]: model }), variation: variety(variation), [tool === "episodes_generate" ? "dataset" : "scene"]: name ?? (tool === "episodes_generate" ? rest.dataset : rest.scene) }, text.chat.step.facts);
}
