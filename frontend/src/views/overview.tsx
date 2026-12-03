import { useMemo, useState } from "react";
import { motion } from "motion/react";
import { ArrowRight, MessageCircleQuestion, ShieldCheck, TriangleAlert } from "lucide-react";
import { Card, CardTitle } from "@/components/ui/card";
import { StatCard } from "@/components/ui/stat-card";
import { Button } from "@/components/ui/button";
import { Severity, TypeBadge, TYPE_LABEL } from "@/components/ui/badge";
import { Empty, Loading, PageHead } from "@/components/ui/misc";
import { Bars, Gauge, Legend } from "@/components/charts";
import { api, type Conflict, type Decay } from "@/lib/api";
import { useLoad } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import { rowV } from "@/lib/motion";
import { pct } from "@/lib/utils";

interface Data { live: Record<string, any>; bench: Record<string, any> | null; conflicts: Conflict[]; decay: Decay[]; scope: "mine" | "all" | "none" }

export function OverviewView() {
  const { me, is, go } = useSession();
  const { data, loading } = useLoad<Data | null>(async () => {
    if (!me) return null;
    const q = await api("/v1/metrics/quality");
    if (is("admin", "auditor")) {
      const r = await api<{ items: Conflict[] }>("/v1/conflicts?state=open&limit=400");
      return { live: q.live, bench: q.benchmark, conflicts: r.items, decay: [], scope: "all" };
    }
    if (is("owner")) {
      const box = await api("/v1/owners/me/inbox");
      return { live: q.live, bench: q.benchmark, conflicts: box.conflicts, decay: box.decay, scope: "mine" };
    }
    return { live: q.live, bench: q.benchmark, conflicts: [], decay: [], scope: "none" };
  }, [me?.id]);

  const hour = new Date().getHours();
  const hello = `${hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening"}, ${me?.name.split(" ")[0] ?? ""}`;
  if (!me || loading || !data) return <><PageHead title="Overview" /><Loading /></>;

  const cs = data.conflicts;
  const critical = cs.filter((c) => c.severity >= 70).length;
  const openAll = data.live.conflicts_by_state?.open ?? 0;
  return (
    <>
      <PageHead title="Overview" sub={`${hello}. Where your company's written knowledge disagrees with itself, and who needs to decide.`}>
        <Button variant="primary" size="lg" onClick={() => go("inbox")}>Review conflicts <ArrowRight className="h-5 w-5" /></Button>
        <Button size="lg" onClick={() => go("ask")}><MessageCircleQuestion className="h-5 w-5" /> Ask</Button>
      </PageHead>

      <div className="grid gap-3 sm:gap-4 xl:grid-cols-12">
        <div className="grid grid-cols-2 gap-3 sm:gap-4 xl:col-span-12 xl:grid-cols-4">
          <StatCard hero title={data.scope === "mine" ? "Waiting on you" : "Open conflicts"} value={data.scope === "none" ? openAll : cs.length}
            note={data.scope === "mine" ? `${openAll} open across the company` : "Highest severity first in the inbox"} onOpen={() => go("inbox")} />
          <StatCard title="Critical" value={data.scope === "none" ? null : critical} note="Severity 70 or above" onOpen={() => go("inbox")} />
          <StatCard title="Suppressed share" value={(data.live.suppressed_share ?? 0) * 100} decimals={1} suffix="%" note={`${data.live.conflicts_by_state?.suppressed ?? 0} hidden by rules, still counted`} onOpen={() => go("rules")} />
          <StatCard title="Claims tracked" value={data.live.claims ?? 0} note={`${data.live.entities_pending_review ?? 0} entities pending review`} onOpen={() => go("entities")} />
        </div>

        <SeverityCard conflicts={cs} fallback={data.live.open_by_type} />
        <TypeCard byType={data.live.open_by_type ?? {}} />
        <AskCard />

        <NeedsYou conflicts={cs} scope={data.scope} />
        <GatesCard bench={data.bench} />
        <TeamsCard conflicts={cs} decay={data.decay} />
      </div>
    </>
  );
}

function SeverityCard({ conflicts, fallback }: { conflicts: Conflict[]; fallback?: Record<string, number> }) {
  const bins = useMemo(() => {
    const edges = [0, 30, 40, 50, 60, 70, 80, 90];
    return edges.map((lo, i) => {
      const hi = edges[i + 1] ?? 101;
      const n = conflicts.filter((c) => c.severity >= lo && c.severity < hi).length;
      return { key: String(lo), label: i === 0 ? "<30" : `${lo}s`, full: `severity ${i === 0 ? "below 30" : `${lo}-${hi - 1}`}`, value: n,
        tone: (lo >= 70 ? "strong" : lo >= 50 ? "mid" : lo >= 40 ? "light" : "hatch") as "strong" | "mid" | "light" | "hatch" };
    });
  }, [conflicts]);
  return (
    <Card className="flex flex-col xl:col-span-5" label="Severity mix">
      <CardTitle>Severity mix</CardTitle>
      <p className="mt-1 text-[13px] text-muted-foreground">{conflicts.length ? `${conflicts.length} open conflicts by severity. Hover a bar.` : `No conflicts in your view${fallback ? "; switch to an owner or admin" : ""}.`}</p>
      {conflicts.length ? <Bars data={bins} label="Conflicts by severity band" /> : <div className="hatch mt-6 h-[180px] rounded-2xl opacity-40" />}
    </Card>
  );
}

function TypeCard({ byType }: { byType: Record<string, number> }) {
  const entries = Object.entries(byType).sort((a, b) => b[1] - a[1]);
  const top = entries.slice(0, 2), rest = entries.slice(2).reduce((s, [, v]) => s + v, 0);
  const total = entries.reduce((s, [, v]) => s + v, 0);
  const parts = [
    ...(top[0] ? [{ key: top[0][0], value: top[0][1], stroke: "var(--a)", label: TYPE_LABEL[top[0][0]] }] : []),
    ...(top[1] ? [{ key: top[1][0], value: top[1][1], stroke: "var(--accent-strong)", label: TYPE_LABEL[top[1][0]] }] : []),
    ...(rest ? [{ key: "rest", value: rest, stroke: "hatch", label: "Other types" }] : []),
  ];
  return (
    <Card className="flex flex-col xl:col-span-4" label="Conflict types">
      <CardTitle>Conflict types</CardTitle>
      <Gauge parts={parts} center={total ? `${Math.round(((top[0]?.[1] ?? 0) / total) * 100)}%` : "0"} caption={top[0] ? `${TYPE_LABEL[top[0][0]]} conflicts` : "open conflicts"} />
      <Legend items={parts.map((p) => ({ label: `${p.label} ${p.value}`, swatch: p.stroke }))} />
    </Card>
  );
}

function AskCard() {
  const { go } = useSession();
  const [q, setQ] = useState("");
  const samples = ["What is the laptop refresh cycle?", "Which team owns payments-api?", "What is the travel meal allowance?"];
  return (
    <motion.section variants={{ hidden: { opacity: 0, y: 30 }, show: { opacity: 1, y: 0, transition: { duration: 0.75 } } }}
      className="swirl flex min-h-[260px] flex-col rounded-[20px] p-5 shadow-soft xl:col-span-3" aria-label="Ask">
      <h2 className="text-[18px] font-medium tracking-[-0.02em]">Ask Provenance</h2>
      <p className="mt-1 text-[13px] text-[color-mix(in_srgb,#fff_70%,var(--a))]">Grounded answers. When sources disagree you see both sides, never a blend.</p>
      <form className="mt-auto pt-4" onSubmit={(e) => { e.preventDefault(); if (q.trim()) go("ask", { question: q.trim() }); }}>
        <label htmlFor="ov-ask" className="sr-only">Question</label>
        <input id="ov-ask" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Type a question"
          className="h-11 w-full rounded-full bg-[rgb(255_255_255/0.12)] px-4 text-[14.5px] text-white outline-none placeholder:text-[rgb(255_255_255/0.55)] focus-visible:bg-[rgb(255_255_255/0.18)]" />
      </form>
      <div className="mt-3 flex flex-wrap gap-1.5">
        {samples.map((s) => (
          <button key={s} type="button" onClick={() => go("ask", { question: s })} className="cursor-pointer rounded-full bg-[rgb(255_255_255/0.1)] px-3 py-1.5 text-xs font-medium hover:bg-[rgb(255_255_255/0.2)]">{s}</button>
        ))}
      </div>
    </motion.section>
  );
}

function NeedsYou({ conflicts, scope }: { conflicts: Conflict[]; scope: Data["scope"] }) {
  const { go } = useSession();
  const top = [...conflicts].sort((a, b) => b.severity - a.severity).slice(0, 6);
  return (
    <Card className="xl:col-span-6" label="Needs attention">
      <CardTitle action={conflicts.length ? <Button size="sm" onClick={() => go("inbox")}>See all <ArrowRight className="h-4 w-4" /></Button> : undefined}>
        {scope === "mine" ? "Needs your decision" : "Highest severity"}
      </CardTitle>
      {top.length ? (
        <ul className="mt-4 grid gap-2">
          {top.map((c, i) => (
            <motion.li key={c.id} custom={i} variants={rowV} className="min-w-0">
              <button type="button" onClick={() => go("inbox", { conflict: c.id })}
                className="focus-ring group flex w-full cursor-pointer items-center gap-3.5 rounded-2xl p-2.5 text-left transition-colors hover:bg-surface">
                <Severity value={c.severity} />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-[15px] font-medium">{c.entity}</span>
                  <span className="block truncate text-[12.5px] text-faint">
                    <b className="font-semibold text-foreground">{c.a.redacted ? "restricted" : c.a.value}</b> vs <b className="font-semibold text-foreground">{c.b.redacted ? "restricted" : c.b.value}</b> · {c.severity_explanation[0]}
                  </span>
                </span>
                <TypeBadge type={c.type} />
                <ArrowRight className="h-4 w-4 flex-none text-faint transition-transform group-hover:translate-x-0.5" aria-hidden="true" />
              </button>
            </motion.li>
          ))}
        </ul>
      ) : (
        <Empty className="mt-4 shadow-none">{scope === "none" ? "Employees have no inbox. Switch to an owner to triage conflicts." : "Inbox zero. Nothing needs a decision."}</Empty>
      )}
    </Card>
  );
}

function GatesCard({ bench }: { bench: Record<string, any> | null }) {
  const { go } = useSession();
  if (!bench) return (
    <Card className="flex flex-col xl:col-span-3" label="Release gates">
      <CardTitle>Release gates</CardTitle>
      <p className="mt-4 text-muted-foreground">No benchmark has run on this server yet.</p>
      <Button className="mt-auto" onClick={() => go("quality")}>Open quality</Button>
    </Card>
  );
  const gates = Object.entries(bench.gates as Record<string, { pass: boolean }>);
  const passed = gates.filter(([, g]) => g.pass).length;
  return (
    <Card className="flex flex-col xl:col-span-3" label="Release gates">
      <CardTitle>Release gates</CardTitle>
      <div className="mt-4 flex items-center gap-3">
        <span className={`grid h-12 w-12 place-items-center rounded-2xl ${bench.release_ok ? "bg-accent-soft text-accent-text" : "bg-rose-bg text-rose"}`}>
          {bench.release_ok ? <ShieldCheck className="h-6 w-6" /> : <TriangleAlert className="h-6 w-6" />}
        </span>
        <div>
          <p className="text-[28px] font-semibold leading-none tracking-[-0.04em]">{passed}/{gates.length}</p>
          <p className="text-[13px] text-muted-foreground">{bench.release_ok ? "gates pass" : "release blocked"}</p>
        </div>
      </div>
      <ul className="mt-4 grid grid-cols-[repeat(auto-fill,minmax(14px,1fr))] gap-1.5" aria-label="Gate results">
        {gates.map(([k, g]) => <li key={k} title={`${k.replaceAll("_", " ")}: ${g.pass ? "pass" : "fail"}`} className={`aspect-square rounded-[4px] ${g.pass ? "bg-accent" : "bg-rose"}`} />)}
      </ul>
      <p className="mt-4 text-[13px] text-muted-foreground">Precision {pct(bench.detection.overall.precision)} · recall {pct(bench.detection.overall.recall)}</p>
      <Button size="sm" className="mt-auto self-start" onClick={() => go("quality")}>Details <ArrowRight className="h-4 w-4" /></Button>
    </Card>
  );
}

function TeamsCard({ conflicts, decay }: { conflicts: Conflict[]; decay: Decay[] }) {
  const teams = useMemo(() => {
    const m = new Map<string, number>();
    for (const c of conflicts) for (const t of new Set([c.a.owner_team, c.b.owner_team])) m.set(t, (m.get(t) ?? 0) + 1);
    return [...m.entries()].sort((a, b) => b[1] - a[1]).slice(0, 6);
  }, [conflicts]);
  const max = Math.max(1, ...teams.map((t) => t[1]));
  return (
    <Card className="xl:col-span-3" label="By team">
      <CardTitle>By owning team</CardTitle>
      {teams.length ? (
        <ul className="mt-4 grid gap-3">
          {teams.map(([t, n], i) => (
            <motion.li key={t} custom={i} variants={rowV} className="grid gap-1.5">
              <div className="flex justify-between text-[13.5px]"><span className="truncate font-medium">{t}</span><span className="text-muted-foreground">{n}</span></div>
              <div className="h-2 overflow-hidden rounded-full bg-surface">
                <motion.div className="h-full origin-left rounded-full bg-accent-600" initial={{ scaleX: 0 }} animate={{ scaleX: n / max }} transition={{ duration: 0.9, delay: 0.4 + i * 0.06, ease: [0.22, 1, 0.36, 1] }} />
              </div>
            </motion.li>
          ))}
        </ul>
      ) : <p className="mt-4 text-muted-foreground">No conflicts to group.</p>}
      {decay.length ? <p className="mt-4 rounded-xl bg-amber-bg px-3 py-2 text-[13px] text-amber">{decay.length} of your sources are stale and due a review.</p> : null}
    </Card>
  );
}
