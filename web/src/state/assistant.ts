import { useEffect, useState } from "react";
import { api } from "../api/http";
import { every } from "./every";
import { usePanel } from "./panel";

export type Access = "look" | "act";
export interface AppKey { id: string; name: string; access: Access; created_at: number; last_used: number | null }
interface Call { t: number; key: string; tool: string; ok: boolean; note: string }
interface Lists { keys: AppKey[]; calls: Call[] }

export const makeKey = (name: string, access: Access) =>
  api<{ id: string; key: string }>("/api/assistant/keys", { method: "POST", body: { name, access } });
export const deleteKey = (id: string) =>
  api(`/api/assistant/keys/${encodeURIComponent(id)}/delete`, { method: "POST", body: {} });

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
    const stop = every(5000, read);
    return () => { current = false; stop(); };
  }, [kind, link, version]);
  return { rows, failed, reload: () => setVersion(v => v + 1) };
}
