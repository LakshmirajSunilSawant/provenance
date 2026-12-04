/* eslint-disable @typescript-eslint/no-explicit-any */
// Thin client for the Provenance /v1 API. Development auth: the bearer token is the user id.

export interface User { id: string; name: string; team: string; roles: string[]; open_conflicts: number }
export interface Me { id: string; name: string; team: string; roles: string[]; digest: string; groups: string[]; owned_sources: number }
export interface Side {
  redacted: boolean; claim_id: string; source_id?: string; source_title: string; source_type: string; owner_team: string;
  owners: string[]; value: string; scope: Record<string, string[]>; effective_date: string; span: string; section: string;
  version_id: string; label?: string;
}
export type ConflictType = "value" | "temporal" | "reference" | "scope_overlap" | "code_vs_doc";
export interface Conflict {
  id: string; type: ConflictType; state: string; severity: number; severity_explanation: string[];
  entity: string; entity_id: string; created_at: string; defer_until: string; a: Side; b: Side;
  owners?: string[]; reasons?: string[]; method?: string; judge_version?: string; confidence?: number;
  decisions?: { created_at: string; actor_id: string; action: string; reason: string }[];
}
export interface Decay { title: string; reasons: string[] }

/* Development sign-in: the "token" is a user id and anyone can pick any user. Behind a sign-in
   proxy (PROVENANCE_AUTH=proxy) the proxy identifies the person and no token is sent. */
let token = localStorage.getItem("prov-user") || "";
let devAuth = true;
export const setToken = (t: string) => { token = t; localStorage.setItem("prov-user", t); };
export const getToken = () => token;
export const setDevAuth = (on: boolean) => { devAuth = on; };
export const authHeaders = (): Record<string, string> => (devAuth && token ? { Authorization: `Bearer ${token}` } : {});

export async function api<T = any>(path: string, opts: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = authHeaders();
  if (opts.body && !(opts.body instanceof FormData)) headers["Content-Type"] = "application/json";
  const r = await fetch(path, { ...opts, headers: { ...headers, ...(opts.headers as Record<string, string>) } });
  if (!r.ok) {
    let m: unknown = r.statusText;
    try { m = (await r.json()).detail ?? m; } catch { /* not json */ }
    throw new Error(typeof m === "string" ? m : JSON.stringify(m));
  }
  const ct = r.headers.get("content-type") || "";
  return (ct.includes("json") ? r.json() : r.text()) as Promise<T>;
}
export const post = <T = any>(path: string, body?: unknown) =>
  api<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });
export const put = <T = any>(path: string, body: unknown) => api<T>(path, { method: "PUT", body: JSON.stringify(body) });

export interface StreamEvent { type: "stage" | "sentence" | "done"; stage?: string; text?: string; [k: string]: any }

/** Server-sent events from /v1/ask/stream. */
export async function streamAsk(question: string, onEvent: (e: StreamEvent) => void) {
  const r = await fetch("/v1/ask/stream", {
    method: "POST", headers: { ...authHeaders(), "Content-Type": "application/json" },
    body: JSON.stringify({ question }),
  });
  if (!r.ok || !r.body) throw new Error(r.statusText);
  const reader = r.body.getReader(), dec = new TextDecoder();
  let buf = "", done: StreamEvent | null = null;
  for (;;) {
    const { value, done: end } = await reader.read();
    if (end) break;
    buf += dec.decode(value, { stream: true });
    let i;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const line = buf.slice(0, i).split("\n").find((l) => l.startsWith("data: "));
      buf = buf.slice(i + 2);
      if (!line) continue;
      const ev = JSON.parse(line.slice(6)) as StreamEvent;
      onEvent(ev);
      if (ev.type === "done") done = ev;
    }
  }
  if (!done) throw new Error("stream ended early");
  return done;
}
