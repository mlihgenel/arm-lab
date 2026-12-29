import { useRoute, type Page } from "../routes";
import type { AboutPayload } from "../state/chat";
import { modelName, useModels } from "../state/models";
import { useStatus } from "../state/panel";
import { useRecording } from "../state/recording";
import { useRounds } from "../state/rounds";
import { sceneTitle } from "../state/scenes";
import { useTraining } from "../state/training";

export interface ScreenAbout {
  page: Page;
  id?: string;
  episode?: number;
  /** Friendly label for the `About:` chip; empty when no specific item is open. */
  label: string;
  /** Changes whenever the open page or item changes (used to reset `×` dismissal). */
  key: string;
}

export function toAboutPayload(screen: ScreenAbout): AboutPayload {
  return {
    page: screen.page,
    ...(screen.id ? { id: screen.id } : null),
    ...(screen.episode ? { episode: screen.episode } : null),
  };
}

export function useTurnAboutLabel(about: AboutPayload | null | undefined): string {
  const datasets = useRecording((rec) => rec.datasets);
  const runs = useTraining((tr) => tr.runs);
  const models = useModels((m) => m.rows);
  if (!about?.id) return "";
  let name = about.id;
  if (about.page === "datasets") {
    const row = datasets.find((d) => d.dataset_id === about.id || d.name === about.id);
    if (row) name = row.name;
  } else if (about.page === "training") {
    const run = runs.find((r) => r.id === about.id);
    if (run) name = `${run.dataset} · ${run.steps.toLocaleString("en-US")} steps`;
  } else if (about.page === "scenes" || about.page === "operate") {
    name = sceneTitle(about.id);
  } else if (about.page === "run") {
    const model = models?.find((m) => m.id === about.id);
    if (model) name = modelName(model);
  }
  return about.episode ? `${name} · Episode ${about.episode}` : name;
}

/** Derives `{page, id?, episode?}` purely from the route and loaded ids; never sends screen text. */
export function useScreenAbout(): ScreenAbout {
  const { page, parts } = useRoute();
  const simScene = useStatus((status) => (status.sim ? status.sim_scene : null), null);
  const datasets = useRecording((rec) => rec.datasets);
  const runs = useTraining((tr) => tr.runs);
  const models = useModels((m) => m.rows);
  const openRound = useRounds((r) => r.open.round);

  if (page === "datasets") {
    const raw = parts[0];
    if (raw && raw !== "add" && raw !== "merge") {
      const id = raw.startsWith("id:") ? raw.slice(3) : raw;
      const row = datasets.find((d) => d.dataset_id === id || d.name === id);
      const name = row?.name ?? id;
      const epRaw = parts[1] === "episodes" && parts[2] ? Number(parts[2]) : NaN;
      const episode = Number.isInteger(epRaw) && epRaw >= 1 ? epRaw : undefined;
      const resolvedId = row?.dataset_id ?? id;
      return {
        page,
        id: resolvedId,
        episode,
        label: episode ? `${name} · Episode ${episode}` : name,
        key: `datasets:${resolvedId}:${episode ?? ""}`,
      };
    }
  }

  if (page === "training" && (parts[0] === "run" || parts[0] === "model") && parts[1]) {
    const id = parts[1];
    const run = runs.find((r) => r.id === id);
    const label = run ? `${run.dataset} · ${run.steps.toLocaleString("en-US")} steps` : id;
    return { page, id, label, key: `training:${id}` };
  }

  if (page === "scenes") {
    const name = parts[0] === "edit" ? parts[1] : parts[0];
    if (name) return { page, id: name, label: sceneTitle(name), key: `scenes:${name}` };
  }

  if (page === "run") {
    if (parts[0] === "round" && parts[1]) {
      const id = parts[1];
      return { page, id, label: openRound?.id === id ? openRound.title : id, key: `run:round:${id}` };
    }
    if (parts[0]) {
      const id = parts[0];
      const model = models?.find((m) => m.id === id);
      return { page, id, label: model ? modelName(model) : id, key: `run:${id}` };
    }
  }

  if (page === "operate" && simScene) {
    return { page, id: simScene, label: sceneTitle(simScene), key: `operate:${simScene}` };
  }

  if (page === "activity" && parts[0] && parts[0] !== "history" && parts[0] !== "assistant") {
    const id = parts[0];
    return { page, id, label: id, key: `activity:${id}` };
  }

  return { page, label: "", key: `${page}:` };
}
