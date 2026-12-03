import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { api, getToken, setToken, type Me, type User } from "@/lib/api";

export type View = "overview" | "inbox" | "entities" | "ask" | "sources" | "rules" | "audit" | "quality" | "ops" | "settings";
export const VIEWS: View[] = ["overview", "inbox", "entities", "ask", "sources", "rules", "audit", "quality", "ops", "settings"];

interface Session {
  users: User[]; me: Me | null; user: User | null; demo: boolean;
  setUser: (id: string) => void; refresh: () => void;
  view: View; go: (v: View, opts?: { conflict?: string; question?: string }) => void;
  conflict: string | null; setConflict: (id: string | null) => void;
  question: string | null; consumeQuestion: () => string | null;
  is: (...roles: string[]) => boolean;
}
const Ctx = createContext<Session | null>(null);
export const useSession = () => { const s = useContext(Ctx); if (!s) throw new Error("no session"); return s; };

const fromHash = (): View => { const h = location.hash.slice(1) as View; return VIEWS.includes(h) ? h : "overview"; };

export function SessionProvider({ children }: { children: ReactNode }) {
  const [users, setUsers] = useState<User[]>([]);
  const [me, setMe] = useState<Me | null>(null);
  const [uid, setUid] = useState(getToken());
  const [demo, setDemo] = useState(false);
  const [view, setView] = useState<View>(fromHash);
  const [conflict, setConflict] = useState<string | null>(null);
  const [question, setQuestion] = useState<string | null>(null);

  const refresh = useCallback(() => {
    api<User[]>("/v1/users").then((us) => {
      setUsers(us);
      if (!us.find((u) => u.id === getToken())) { setToken(us[0].id); setUid(us[0].id); }
    });
  }, []);
  useEffect(() => { refresh(); }, [refresh]);
  useEffect(() => { if (uid && users.length) api("/v1/platform").then((p) => setDemo(!!p.demo_mode)).catch(() => {}); }, [uid, users.length]);
  useEffect(() => { if (uid && users.length) api<Me>("/v1/me").then(setMe).catch(() => setMe(null)); }, [uid, users.length]);
  useEffect(() => { const f = () => setView(fromHash()); window.addEventListener("hashchange", f); return () => window.removeEventListener("hashchange", f); }, []);

  const value = useMemo<Session>(() => ({
    users, me, demo, user: users.find((u) => u.id === uid) ?? null,
    setUser: (id) => { setToken(id); setUid(id); setMe(null); setConflict(null); },
    refresh,
    view,
    go: (v, opts) => {
      if (opts?.conflict !== undefined) setConflict(opts.conflict);
      if (opts?.question !== undefined) setQuestion(opts.question);
      setView(v); if (location.hash.slice(1) !== v) history.pushState(null, "", `#${v}`);
    },
    conflict, setConflict,
    question, consumeQuestion: () => { const q = question; setQuestion(null); return q; },
    is: (...roles) => !!me && roles.some((r) => me.roles.includes(r)),
  }), [users, me, uid, demo, view, conflict, question, refresh]);

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

/* Theme and accent live on <html>, saved in localStorage. */
export const ACCENTS = [
  { label: "Forest", hex: "#1d7347" }, { label: "Ocean", hex: "#1f4fa8" },
  { label: "Teal", hex: "#0f766e" }, { label: "Ember", hex: "#b1491d" },
];
interface Appearance { dark: boolean; setDark: (d: boolean) => void; accent: string; setAccent: (hex: string) => void }
const AppearanceCtx = createContext<Appearance | null>(null);
export const useAppearance = () => { const a = useContext(AppearanceCtx); if (!a) throw new Error("no appearance"); return a; };

export function AppearanceProvider({ children }: { children: ReactNode }) {
  const [dark, setDarkState] = useState(() => document.documentElement.classList.contains("dark"));
  const [accent, setAccentState] = useState(() => localStorage.getItem("prov-accent") || ACCENTS[0].hex);
  const value = useMemo<Appearance>(() => ({
    dark,
    setDark: (d) => { document.documentElement.classList.toggle("dark", d); localStorage.setItem("prov-theme", d ? "dark" : "light"); setDarkState(d); },
    accent,
    setAccent: (hex) => { document.documentElement.style.setProperty("--a", hex); localStorage.setItem("prov-accent", hex); setAccentState(hex); },
  }), [dark, accent]);
  return <AppearanceCtx.Provider value={value}>{children}</AppearanceCtx.Provider>;
}
