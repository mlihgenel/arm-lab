import { useEffect } from "react";
import { create } from "zustand";
import { api } from "../api/http";
import { every } from "./every";
import { usePanel, useStatus } from "./panel";

/** The Hugging Face login of the agent's computer. The token goes from Hugging Face to that computer. */
export interface Account { state: string; user: string | null; orgs: string[]; token_source: string | null; computer: string | null; checked_at: string | null; reason: string | null }
export interface Login { state: string; user_code: string | null; url: string | null; expires_in: number | null; user: string | null; error: string | null; sign_in_problem: string | null; sign_out_problem: string | null }
interface Hub {
  account: Account | null; failed: boolean; checking: boolean;
  login: Login | null; sending: "in" | "out" | "cancel" | null; error: string;
  user: string; // who signed in while this page was open
}
const nothing: Hub = { account: null, failed: false, checking: false, login: null, sending: null, error: "", user: "" };
export const useHub = create<Hub>(() => nothing);
const { setState: set, getState: get } = useHub;
export const resetHub = () => { accounts++; logins++; set(nothing, true); };
export const signingIn = (login: Login | null) => ["starting", "waiting", "saving"].includes(login?.state ?? "");

const [READ_MS, POLL_MS] = [20_000, 2000];
let accounts = 0, logins = 0;
export async function loadAccount(refresh = false) {
  const mine = ++accounts;
  set({ checking: true });
  try {
    const account = await api<Account>(`/api/hub${refresh ? "?refresh=1" : ""}`, { timeout: READ_MS });
    if (mine === accounts) set({ account, failed: false, checking: false });
  } catch { if (mine === accounts) set({ account: null, failed: true, checking: false }); }
}
export async function loadLogin() {
  const mine = ++logins, before = signingIn(get().login);
  try {
    const login = await api<Login>("/api/hub/login", { timeout: READ_MS });
    if (mine !== logins) return;
    const news = login.state === "done" && before; // an old success is no news
    set({ login, ...(news ? { user: login.user ?? "" } : login.state === "done" ? {} : { user: "" }) });
    if (news) await loadAccount();
  } catch { /* asked again; the code stays readable */ }
}
export function useReadHub() {
  const link = usePanel((panel) => panel.link);
  const waits = useHub(({ login }) => signingIn(login));
  const operator = useStatus((status) => status.operator, false);
  useEffect(() => { if (link === "open") void loadAccount(); }, [link]);
  useEffect(() => { if (link === "open") void loadLogin(); }, [link, operator]); // the code is only for who has control
  useEffect(() => (link === "open" && waits ? every(POLL_MS, loadLogin) : undefined), [link, waits]);
}
/** One change at a time. */
async function ask(sending: NonNullable<Hub["sending"]>, path: string) {
  if (get().sending) return;
  logins++; // an answer that is still on its way is older than this
  set({ sending, error: "", user: "" });
  try { await api(path, { method: "POST", body: {}, timeout: READ_MS }); } catch (error) { set({ error: (error as Error).message }); }
  await loadLogin();
  if (sending === "out") await loadAccount();
  set({ sending: null });
}
export const signIn = () => ask("in", "/api/hub/login");
export const cancelSignIn = () => ask("cancel", "/api/hub/login/cancel");
export const signOut = () => ask("out", "/api/hub/logout");
