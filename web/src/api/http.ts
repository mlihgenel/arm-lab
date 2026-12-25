import { text } from "../text/en";

const TIMEOUT_MS = 3000;
let tab = ""; // Command and socket credential, kept only in this page's memory.

export const tabToken = () => tab;
export const setTabToken = (token: string) => { tab = token; };

/** A request that failed. `status` 0: no answer. `code`: what the agent named the problem. */
export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly code: string | null = null,
    readonly review: boolean = false,
  ) {
    super(message);
  }
}

interface Options {
  method?: "GET" | "POST";
  body?: unknown;
  headers?: Record<string, string>;
  timeout?: number;
}

export async function api<T>(path: string, options: Options = {}): Promise<T> {
  const { method = "GET", body, headers, timeout = TIMEOUT_MS } = options;
  let response: Response;
  try {
    response = await fetch(path, {
      method,
      headers: { "Content-Type": "application/json", "X-Armlab-Tab": tab, ...headers },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: AbortSignal.timeout(timeout),
    });
  } catch {
    throw new ApiError(text.errors.net, 0, "net");
  }
  let answer: Record<string, unknown> | null = null;
  try { answer = await response.json(); } catch { /* a proxy page or an empty answer */ }
  if (response.ok && answer !== null && answer.type !== "error") return answer as T;
  const reason = [answer?.message, answer?.error, answer?.detail]
    .find((part): part is string => typeof part === "string" && part !== "");
  throw new ApiError(
    reason ?? `HTTP ${response.status}`, response.status,
    typeof answer?.code === "string" ? answer.code : null,
    answer?.review === true,
  );
}
