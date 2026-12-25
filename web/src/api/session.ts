import { api, setTabToken } from "./http";

const PROOF = "armlab.browser-proof"; // shared with the current panel: the same browser session

/** The one-time ticket in `#pair=TICKET` (`armlab open` adds `&launcher=PORT`), or null. */
export function parsePairing(hash: string): string | null {
  return hash.startsWith("#pair=") ? hash.slice(6).split("&")[0]! : null;
}

const LAUNCHER = "armlab.launcher-port"; // shared with the current panel

/** Keep where the device list of `armlab open` is, through reloads. Only a port number is taken:
 *  the address is always this computer. */
export function rememberLauncher(hash: string) {
  if (parsePairing(hash) === null) return;
  const port = Number(/&launcher=(\d{1,5})(?=&|$)/.exec(hash)?.[1] ?? 0);
  try { sessionStorage.setItem(LAUNCHER, port >= 1 && port <= 65535 ? String(port) : ""); } catch { /* the command is shown instead */ }
}
export function launcherUrl(): string | null {
  let port = "";
  try { port = sessionStorage.getItem(LAUNCHER) ?? ""; } catch { /* storage unavailable */ }
  return /^\d+$/.test(port) ? `http://127.0.0.1:${port}/` : null;
}

/** Make this page a tab of the agent. Without a ticket the browser must have been paired before. */
export async function openSession(ticket: string | null): Promise<void> {
  let proof = "";
  try { proof = sessionStorage.getItem(PROOF) ?? ""; } catch { /* storage unavailable */ }
  const made = await api<{ tab: string; proof: string }>("/api/session", {
    method: "POST", body: { ticket }, headers: { "X-Armlab-Browser": proof },
  });
  setTabToken(made.tab);
  try { sessionStorage.setItem(PROOF, made.proof); } catch { /* this page still works */ }
}

export const changeControl = (action: "take" | "release") =>
  api(`/api/session/${action}`, { method: "POST" });
