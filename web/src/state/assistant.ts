import { useEffect, useState } from "react";
import { api } from "../api/http";
import { every } from "./every";
import { usePanel } from "./panel";

export type Access = "look" | "act";
export interface AppKey { id: string; name: string; access: Access; pictures: boolean; created_at: number; last_used: number | null }
interface Call { t: number; key: string; tool: string; ok: boolean; note: string }
/** What an AI app suggests. `problem`: why it cannot be used, or not now. `episodes`: counted from 1. */
export interface Proposal {
  id: string; kind: "training" | "episode_review"; by: string; created_at: number; reason: string; dataset: string | null; dataset_id: string | null;
  steps: number | null; batch_size: number | null; continue_from: string | null; episodes: number[] | null; problem: string | null;
}
interface Lists { keys: AppKey[]; calls: Call[]; proposals: Proposal[] }
const AGAIN_MS = { keys: 5000, calls: 5000, proposals: 15_000 }; // for the last one the agent looks at the datasets

export const makeKey = (name: string, access: Access, pictures: boolean) =>
  api<{ id: string; key: string }>("/api/assistant/keys", { method: "POST", body: { name, access, pictures } });
export const deleteKey = (id: string) =>
  api(`/api/assistant/keys/${encodeURIComponent(id)}/delete`, { method: "POST", body: {} });

export const dismissProposal = (id: string) =>
  api(`/api/assistant/proposals/${encodeURIComponent(id)}/dismiss`, { method: "POST", body: {} });
/** The form of a suggested training. */
export function proposalLink({ id, dataset, dataset_id, continue_from }: Proposal) {
  const [kind, from] = continue_from === null ? ["dataset", dataset_id] : [dataset === null ? "resume" : "finetune", continue_from];
  return `#/training/new/${kind}/${encodeURIComponent(from ?? "")}/${encodeURIComponent(id)}`;
}

/** Only the public lists are refreshed. A write invalidates any earlier read in flight. */
export function useAssistantList<T extends keyof Lists>(kind: T) {
  const link = usePanel(panel => panel.link);
  const [rows, setRows] = useState<Lists[T] | null>(null);
  const [failed, setFailed] = useState(false);
  const [version, setVersion] = useState(0);
  useEffect(() => {
    if (link !== "open") return;
    let current = true;
    async function read() {
      try {
        const data = await api<Pick<Lists, T>>(`/api/assistant/${kind}`);
        if (current) { setRows(data[kind]); setFailed(false); }
      } catch { if (current) setFailed(true); }
    }
    void read();
    const stop = every(AGAIN_MS[kind], read);
    return () => { current = false; stop(); };
  }, [kind, link, version]);
  return { rows, failed, reload: () => setVersion(v => v + 1) };
}
