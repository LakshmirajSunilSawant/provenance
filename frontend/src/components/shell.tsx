import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { AnimatePresence, motion, useAnimate, useReducedMotion } from "motion/react";
import {
  Activity, ChartNoAxesColumn, Check, Ellipsis, Flag, Gauge, Inbox, LayoutDashboard, Lock, MessageCircleQuestion, Moon,
  ScrollText, Search, Settings, SlidersHorizontal, Sun, Waypoints, X, type LucideIcon,
} from "lucide-react";
import { Avatar } from "@/components/ui/avatar";
import { useAppearance, useSession, type View } from "@/lib/session";
import { E_INOUT, E_OUT } from "@/lib/motion";
import { cn } from "@/lib/utils";

interface NavItem { id: View; label: string; icon: LucideIcon; roles?: string[]; as?: string }
export const NAV_GROUPS: { id: string; label: string; items: NavItem[] }[] = [
  { id: "work", label: "Work", items: [
    { id: "overview", label: "Overview", icon: LayoutDashboard },
    { id: "inbox", label: "Inbox", icon: Inbox, roles: ["owner", "admin", "auditor"], as: "an owner" },
    { id: "entities", label: "Entities", icon: Waypoints },
    { id: "ask", label: "Ask", icon: MessageCircleQuestion },
  ] },
  { id: "gov", label: "Governance", items: [
    { id: "sources", label: "Source health", icon: Activity },
    { id: "rules", label: "Rules", icon: SlidersHorizontal, roles: ["admin"], as: "Morgan Admin" },
    { id: "audit", label: "Audit", icon: ScrollText, roles: ["admin", "auditor"], as: "Riley Auditor" },
  ] },
  { id: "mon", label: "Monitoring", items: [
    { id: "quality", label: "Quality", icon: ChartNoAxesColumn, roles: ["admin", "ml", "auditor", "owner"], as: "Morgan Admin" },
    { id: "ops", label: "Operations", icon: Gauge, roles: ["admin", "ml", "auditor"], as: "Morgan Admin" },
  ] },
  { id: "gen", label: "General", items: [{ id: "settings", label: "Settings", icon: Settings }] },
];
export const NAV = NAV_GROUPS.flatMap((g) => g.items);

export function Logo({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 32 32" className={className} fill="none" stroke="currentColor" strokeWidth={3} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <rect x="3.5" y="3.5" width="25" height="25" rx="8.5" />
      <circle cx="12" cy="11.5" r="2.4" /><circle cx="12" cy="21.5" r="2.4" /><circle cx="21" cy="14" r="2.4" />
      <path d="M12 14v5" /><path d="M21 16.4c0 3-2.5 4.4-6.6 4.9" />
    </svg>
  );
}

function useAllowed() {
  const { me } = useSession();
  return (n: NavItem) => !n.roles || (!!me && n.roles.some((r) => me.roles.includes(r)));
}

export function Sidebar() {
  const { view, go, user, users, is } = useSession();
  const allowed = useAllowed();
  const reduce = useReducedMotion();
  const [scope, run] = useAnimate<HTMLSpanElement>();
  const refs = useRef<Partial<Record<View, HTMLButtonElement | null>>>({});
  const lastY = useRef<number | null>(null);

  useLayoutEffect(() => {
    const el = refs.current[view], rail = scope.current;
    if (!el || !rail) return;
    const y = el.offsetTop + (el.offsetHeight - 40) / 2;
    if (lastY.current === null || reduce) {
      run(rail, { y, opacity: 1 }, { duration: 0 });
      if (lastY.current === null && !reduce) run(rail, { scaleY: [0, 1] }, { duration: 0.6, delay: 0.4, ease: E_OUT });
    } else run(rail, { y }, { duration: 0.5, ease: E_INOUT });
    lastY.current = y;
  }, [view, reduce, run, scope, users.length]);

  const mine = user?.open_conflicts ?? 0;
  const total = users.reduce((s, u) => s + (u.roles.includes("owner") ? u.open_conflicts : 0), 0);
  return (
    <motion.aside aria-label="Primary" initial={{ opacity: 0, x: -24 }} animate={{ opacity: 1, x: 0 }} transition={{ duration: 0.7, ease: E_OUT }}
      className="hidden h-full w-[236px] flex-none flex-col overflow-hidden rounded-[26px] bg-surface pb-4 pt-[22px] lg:flex xl:w-[256px]">
      <div className="flex items-center gap-3 px-[26px]">
        <Logo className="h-10 w-10 text-accent" />
        <span className="truncate text-[22px] font-semibold tracking-[-0.03em]">Provenance</span>
      </div>
      <div className="scroll-thin relative mt-5 min-h-0 flex-1 overflow-y-auto overflow-x-hidden overscroll-contain pb-3">
        <span ref={scope} aria-hidden="true" className="pointer-events-none absolute left-0 top-0 z-[1] h-10 w-[5px] origin-center rounded-r-md bg-accent opacity-0" />
        {NAV_GROUPS.map((g, gi) => (
          <nav key={g.id} aria-labelledby={`nav-${g.id}`} className={gi ? "mt-3.5" : ""}>
            <p id={`nav-${g.id}`} className="px-7 pb-2 text-xs font-medium uppercase tracking-[0.06em] text-faint">{g.label}</p>
            <ul>
              {g.items.map((n) => {
                const on = n.id === view, Icon = n.icon, ok = allowed(n);
                return (
                  <li key={n.id}>
                    <button ref={(el) => { refs.current[n.id] = el; }} type="button" aria-current={on ? "page" : undefined} onClick={() => go(n.id)}
                      title={ok ? undefined : `Switch to ${n.as} to use this`}
                      className={cn("relative flex w-full cursor-pointer items-center gap-3.5 px-7 py-2 text-left text-[15px] transition-colors duration-200 focus-visible:outline-none focus-visible:shadow-[inset_0_0_0_2px_var(--accent-600)]",
                        on ? "font-semibold text-foreground" : "text-muted-foreground hover:text-foreground")}>
                      <Icon className={cn("h-[21px] w-[21px] flex-none transition-colors", on && "text-accent")} strokeWidth={1.7} />
                      {n.label}
                      {n.id === "inbox" && mine ? (
                        <motion.span key={mine} initial={{ scale: 0.6 }} animate={{ scale: 1 }} className="ml-auto rounded-md bg-accent-950 px-[7px] py-0.5 text-[10.5px] font-semibold text-[#f0f7f2] dark:bg-accent">{mine}</motion.span>
                      ) : null}
                      {!ok ? (<><Lock aria-hidden="true" className="ml-auto h-3.5 w-3.5 flex-none text-faint opacity-70" strokeWidth={2} /><span className="sr-only">, needs another role</span></>) : null}
                    </button>
                  </li>
                );
              })}
            </ul>
          </nav>
        ))}
      </div>
      {is("owner", "admin", "auditor") ? <div className="swirl mx-4 mt-2 flex-none rounded-[20px] p-4">
        <span className="grid h-[26px] w-[26px] place-items-center rounded-full bg-[#eef6f1] text-[#071a10]"><Flag className="h-[14px] w-[14px]" strokeWidth={2} /></span>
        <p className="mt-2.5 text-[17px] font-medium leading-[1.2] tracking-[-0.02em] [text-wrap:balance]">
          {mine ? `${mine} conflict${mine === 1 ? "" : "s"} need you` : "All clear for you"}
        </p>
        <p className="mt-1 text-xs text-[color-mix(in_srgb,#fff_80%,var(--a))]">{total.toLocaleString("en-US")} open across all owners</p>
        <div className="mt-3 h-1.5 overflow-hidden rounded-full bg-[rgb(238_246_241/0.18)]">
          <motion.div className="h-full origin-left rounded-full bg-[#eef6f1]" initial={{ scaleX: 0 }} animate={{ scaleX: total ? Math.min(1, mine / total) : 0 }} transition={{ duration: 1, ease: E_OUT, delay: 0.6 }} />
        </div>
        <button type="button" onClick={() => go("inbox")} className="mt-4 block w-full cursor-pointer rounded-full bg-accent-800 p-2 text-center text-[13.5px] font-semibold transition-colors hover:bg-accent focus-visible:outline-none focus-visible:shadow-[0_0_0_2px_#eef6f1]">
          Open inbox
        </button>
      </div> : null}
    </motion.aside>
  );
}

/** Account switcher: development auth lets you act as any user. Behind a sign-in proxy it only shows who you are. */
function AccountMenu() {
  const { users, user, setUser, devAuth } = useSession();
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const btn = useRef<HTMLButtonElement | null>(null), box = useRef<HTMLDivElement | null>(null);
  const id = useId();
  useEffect(() => {
    if (!open) return;
    box.current?.querySelector("input")?.focus();
    const away = (e: PointerEvent) => { if (!box.current?.contains(e.target as Node) && !btn.current?.contains(e.target as Node)) setOpen(false); };
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") { setOpen(false); btn.current?.focus(); } };
    document.addEventListener("pointerdown", away); document.addEventListener("keydown", key);
    return () => { document.removeEventListener("pointerdown", away); document.removeEventListener("keydown", key); };
  }, [open]);
  const shown = useMemo(() => {
    const t = q.trim().toLowerCase();
    const rank = (r: string[]) => (r.includes("admin") ? 0 : r.includes("auditor") ? 1 : r.includes("employee") ? 2 : 3);
    return users.filter((u) => !t || `${u.name} ${u.team} ${u.roles.join(" ")}`.toLowerCase().includes(t)).sort((a, b) => rank(a.roles) - rank(b.roles) || b.open_conflicts - a.open_conflicts);
  }, [users, q]);
  if (!user) return null;
  if (!devAuth) {
    return (
      <div className="flex items-center gap-3 rounded-full py-0.5 pl-0.5 pr-1 sm:pr-3" aria-label={`Signed in as ${user.name}`}>
        <Avatar name={user.name} id={user.id} size={44} />
        <span className="hidden min-w-0 xl:grid">
          <span className="max-w-[170px] truncate text-[15px] font-medium leading-tight">{user.name}</span>
          <span className="max-w-[170px] truncate text-[13px] text-muted-foreground">{user.team || "Signed in"} · {user.roles.join(", ")}</span>
        </span>
      </div>
    );
  }
  return (
    <div className="relative">
      <button ref={btn} type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open} aria-controls={id} aria-label={`Acting as ${user.name}. Switch user`}
        className="focus-ring flex cursor-pointer items-center gap-3 rounded-full py-0.5 pl-0.5 pr-1 text-left sm:pr-3">
        <Avatar name={user.name} id={user.id} size={44} />
        <span className="hidden min-w-0 xl:grid">
          <span className="max-w-[170px] truncate text-[15px] font-medium leading-tight">{user.name}</span>
          <span className="max-w-[170px] truncate text-[13px] text-muted-foreground">{user.team} · {user.roles.join(", ")}</span>
        </span>
      </button>
      <AnimatePresence>
        {open ? (
          <motion.div ref={box} id={id} role="dialog" aria-label="Switch user" initial={{ opacity: 0, scale: 0.94, y: -8 }} animate={{ opacity: 1, scale: 1, y: 0 }}
            exit={{ opacity: 0, scale: 0.97, y: -4, transition: { duration: 0.15 } }} transition={{ type: "spring", bounce: 0, duration: 0.45 }}
            className="fixed inset-x-3 top-[76px] z-50 origin-top-right rounded-[20px] bg-card p-3 shadow-pop sm:absolute sm:inset-x-auto sm:right-0 sm:top-[calc(100%+10px)] sm:w-[360px]">
            <p className="px-1.5 pb-2 text-[13px] text-muted-foreground">Act as anyone. Development sign-in only.</p>
            <div className="relative">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-faint" aria-hidden="true" />
              <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search people, teams, roles" aria-label="Search users"
                className="h-10 w-full rounded-full bg-surface pl-9 pr-3 text-sm outline-none focus-visible:shadow-[0_0_0_2px_var(--accent-600)]" />
            </div>
            <ul className="scroll-thin mt-2 grid max-h-[360px] gap-0.5 overflow-y-auto">
              {shown.map((u) => (
                <li key={u.id}>
                  <button type="button" onClick={() => { setUser(u.id); setOpen(false); }}
                    className={cn("focus-ring flex w-full cursor-pointer items-center gap-3 rounded-[14px] p-2 text-left transition-colors hover:bg-surface", u.id === user.id && "bg-accent-soft")}>
                    <Avatar name={u.name} id={u.id} size={34} />
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-[14px] font-semibold">{u.name}</span>
                      <span className="block truncate text-xs text-muted-foreground">{u.team} · {u.roles.join(", ")}</span>
                    </span>
                    {u.open_conflicts ? <span className="rounded-md bg-rose-bg px-1.5 text-[11px] font-semibold text-rose">{u.open_conflicts}</span> : null}
                    {u.id === user.id ? <Check className="h-4 w-4 text-accent-text" aria-hidden="true" /> : null}
                  </button>
                </li>
              ))}
            </ul>
          </motion.div>
        ) : null}
      </AnimatePresence>
    </div>
  );
}

export function TopBar() {
  const { go, view } = useSession();
  const { dark, setDark } = useAppearance();
  const [q, setQ] = useState("");
  return (
    <motion.header initial={{ opacity: 0, y: -14 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.6, ease: E_OUT, delay: 0.08 }}
      className="relative z-30 flex items-center gap-2 rounded-[22px] bg-surface p-2.5 sm:gap-3 sm:rounded-[26px] sm:px-4 sm:py-3">
      <span className="grid h-11 w-11 flex-none place-items-center lg:hidden"><Logo className="h-9 w-9 text-accent" /><span className="sr-only">Provenance</span></span>
      <form role="search" className={cn("relative min-w-0 flex-1 sm:max-w-[420px]", view === "ask" && "invisible")} aria-hidden={view === "ask" || undefined}
        onSubmit={(e) => { e.preventDefault(); if (q.trim()) { go("ask", { question: q.trim() }); setQ(""); } }}>
        <label htmlFor="global-ask" className="sr-only">Ask a question about your company knowledge</label>
        <Search className="pointer-events-none absolute left-4 top-1/2 h-5 w-5 -translate-y-1/2" aria-hidden="true" />
        <input id="global-ask" value={q} onChange={(e) => setQ(e.target.value)} autoComplete="off"
          placeholder="Ask anything, e.g. laptop refresh cycle"
          className="h-11 w-full rounded-full bg-card pl-11 pr-4 text-[15px] outline-none placeholder:text-faint focus-visible:shadow-[0_0_0_3px_var(--surface),0_0_0_5px_var(--accent-600)] sm:h-12 sm:pl-12" />
      </form>
      <div className="ml-auto flex items-center gap-1.5 sm:gap-3">
        <motion.button type="button" whileHover={{ y: -2 }} onClick={() => setDark(!dark)} aria-label={dark ? "Switch to light theme" : "Switch to dark theme"}
          className="focus-ring relative grid h-11 w-11 cursor-pointer place-items-center overflow-hidden rounded-full bg-card sm:h-12 sm:w-12">
          <AnimatePresence mode="wait" initial={false}>
            <motion.span key={dark ? "d" : "l"} initial={{ y: 8, opacity: 0 }} animate={{ y: 0, opacity: 1 }} exit={{ y: -8, opacity: 0 }} transition={{ duration: 0.3, ease: E_OUT }}>
              {dark ? <Sun className="h-5 w-5" strokeWidth={1.8} /> : <Moon className="h-5 w-5" strokeWidth={1.8} />}
            </motion.span>
          </AnimatePresence>
        </motion.button>
        <AccountMenu />
      </div>
    </motion.header>
  );
}

const PHONE: View[] = ["overview", "inbox", "ask"];
export function TabBar() {
  const { view, go, user } = useSession();
  const [open, setOpen] = useState(false);
  const main = NAV.filter((n) => PHONE.includes(n.id));
  const more = NAV_GROUPS.map((g) => ({ ...g, items: g.items.filter((n) => !PHONE.includes(n.id)) })).filter((g) => g.items.length);
  const cell = (on: boolean) => cn("relative flex h-14 w-full cursor-pointer flex-col items-center justify-center gap-1 rounded-full text-[11.5px] font-semibold leading-none transition-colors", on ? "text-[#f2f8f4]" : "text-muted-foreground");
  const pill = <motion.span layoutId="tab-pill" className="btn-primary absolute inset-0 rounded-full" transition={{ type: "spring", bounce: 0, duration: 0.45 }} />;
  return (
    <div className="lg:hidden">
      <AnimatePresence>
        {open ? (
          <>
            <motion.button key="scrim" type="button" tabIndex={-1} aria-label="Close" onClick={() => setOpen(false)} initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}
              className="fixed inset-0 z-[39] bg-[rgb(13_24_17/0.32)] backdrop-blur-[2px]" />
            <motion.div key="sheet" role="dialog" aria-label="More pages" initial={{ opacity: 0, y: 16 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: 10 }}
              className="fixed inset-x-4 bottom-[92px] z-[41] mx-auto max-w-[380px] rounded-[22px] bg-card p-2.5 shadow-pop">
              <div className="flex items-center justify-between px-2.5 pb-1 pt-1">
                <p className="font-semibold">More</p>
                <button type="button" onClick={() => setOpen(false)} aria-label="Close" className="grid h-9 w-9 place-items-center rounded-full text-muted-foreground hover:bg-surface"><X className="h-[18px] w-[18px]" /></button>
              </div>
              {more.map((g) => (
                <div key={g.id}>
                  <p className="px-3 pb-1 pt-2 text-[11px] font-medium uppercase tracking-[0.06em] text-faint">{g.label}</p>
                  {g.items.map((n) => { const Icon = n.icon; return (
                    <button key={n.id} type="button" onClick={() => { go(n.id); setOpen(false); }}
                      className={cn("flex h-12 w-full items-center gap-3 rounded-[14px] px-3 text-left text-[15px]", n.id === view ? "bg-accent-soft font-semibold" : "text-muted-foreground hover:bg-surface")}>
                      <Icon className="h-5 w-5" strokeWidth={1.8} />{n.label}
                    </button>); })}
                </div>
              ))}
            </motion.div>
          </>
        ) : null}
      </AnimatePresence>
      <nav aria-label="Primary" className="fixed inset-x-0 bottom-3 z-40 flex justify-center px-4">
        <ul className="grid w-full max-w-[380px] grid-cols-4 gap-1 rounded-full bg-card p-1.5 shadow-[0_0_0_1px_var(--border),0_18px_40px_-14px_rgb(19_26_21/0.35)]">
          {main.map((n) => { const on = n.id === view, Icon = n.icon; return (
            <li key={n.id}><button type="button" aria-current={on ? "page" : undefined} onClick={() => go(n.id)} className={cell(on)}>
              {on ? pill : null}<Icon className="relative h-5 w-5" strokeWidth={1.8} />
              <span className="relative">{n.label}{n.id === "inbox" && user?.open_conflicts ? ` ${user.open_conflicts}` : ""}</span>
            </button></li>); })}
          <li><button type="button" aria-expanded={open} onClick={() => setOpen((o) => !o)} className={cell(!PHONE.includes(view))}>
            {!PHONE.includes(view) ? pill : null}<Ellipsis className="relative h-5 w-5" strokeWidth={1.8} /><span className="relative">More</span>
          </button></li>
        </ul>
      </nav>
    </div>
  );
}

/** Shown on pages that need a role the current user lacks. */
export function RoleGate({ roles, as, children }: { roles: string[]; as: string; children: ReactNode }) {
  const { is, users, setUser, me, devAuth } = useSession();
  if (!me) return null;
  if (is(...roles)) return <>{children}</>;
  const target = users.find((u) => u.name === as) ?? users.find((u) => roles.some((r) => u.roles.includes(r)));
  return (
    <motion.div variants={{ hidden: { opacity: 0, y: 20 }, show: { opacity: 1, y: 0 } }} className="swirl mx-auto mt-6 max-w-xl rounded-[24px] p-8 text-center">
      <Lock className="mx-auto h-8 w-8" aria-hidden="true" />
      <h2 className="mt-4 text-[24px] font-semibold tracking-[-0.03em]">This page needs another role</h2>
      <p className="mt-2 text-[color-mix(in_srgb,#fff_75%,var(--a))]">You are signed in as {me.name} ({me.roles.join(", ")}). It is open to: {roles.join(", ")}.</p>
      {target && devAuth ? (
        <button type="button" onClick={() => setUser(target.id)} className="mt-6 cursor-pointer rounded-full bg-[#eef6f1] px-6 py-3 font-semibold text-[#071a10] hover:bg-white">
          Switch to {target.name}
        </button>
      ) : null}
    </motion.div>
  );
}
