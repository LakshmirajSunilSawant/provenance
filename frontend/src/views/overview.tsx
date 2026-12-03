import { useMemo } from "react";
import { motion } from "motion/react";
import { ArrowRight, Check, ShieldCheck, TriangleAlert, X } from "lucide-react";
import { Card, CardTitle } from "@/components/ui/card";
import { StatCard } from "@/components/ui/stat-card";
import { Button } from "@/components/ui/button";
import { Severity, TypeBadge, TYPE_LABEL } from "@/components/ui/badge";
import { Empty, Loading, PageHead } from "@/components/ui/misc";
import { Bars, Gauge, Legend, ramp, RampKey } from "@/components/charts";
import { api, type Conflict, type Decay } from "@/lib/api";
import { useLoad } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import { E_OUT, rowV } from "@/lib/motion";
import { cn, pct } from "@/lib/utils";

interface Ent { id: string; name: string; type: string; claims: number; open_conflicts: number }
interface Data { live: Record<string, any> | null; bench: Record<string, any> | null; conflicts: Conflict[]; decay: Decay[]; scope: "mine" | "all" | "none"; ents: Ent[] }

export function OverviewView() {
  const { me, is, go } = useSession();
  const { data, loading } = useLoad<Data | null>(async () => {
    if (!me) return null;
    const [q, ents] = await Promise.all([
      is("admin", "ml", "auditor", "owner") ? api("/v1/metrics/quality") : Promise.resolve(null),
      api<Ent[]>("/v1/entities").catch(() => [] as Ent[]),
    ]);
    const base = { live: q?.live ?? null, bench: q?.benchmark ?? null, ents };
    if (is("admin", "auditor")) {
      const r = await api<{ items: Conflict[] }>("/v1/conflicts?state=open&limit=400");
      return { ...base, conflicts: r.items, decay: [], scope: "all" };
    }
    if (is("owner")) {
      const box = await api("/v1/owners/me/inbox");
      return { ...base, conflicts: box.conflicts, decay: box.decay, scope: "mine" };
    }
    return { ...base, conflicts: [], decay: [], scope: "none" };
  }, [me?.id]);

  const hour = new Date().getHours();
  const hello = `${hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening"}, ${me?.name.split(" ")[0] ?? ""}`;
  if (!me || loading || !data) return <><PageHead title="Overview" /><Loading /></>;

  if (!data.live) return <EmployeeOverview hello={hello} ents={data.ents} />;
  const live = data.live;
  const cs = data.conflicts;
  const critical = cs.filter((c) => c.severity >= 70).length;
  const states: Record<string, number> = live.conflicts_by_state ?? {};
  const openAll = states.open ?? 0;
  const allConflicts = Object.values(states).reduce((s, n) => s + n, 0);
  const suppressed = states.suppressed ?? 0;
  return (
    <>
      <PageHead title="Overview" sub={`${hello}. Here is where your sources disagree, and who decides.`}>
        {data.scope !== "none" ? <Button variant="primary" size="lg" onClick={() => go("inbox")}>Review conflicts <ArrowRight className="h-5 w-5" /></Button> : null}
      </PageHead>

      <div className="grid gap-3 sm:gap-4 xl:grid-cols-12">
        <div className="grid grid-cols-2 gap-3 sm:gap-4 xl:col-span-12 xl:grid-cols-4">
          <StatCard hero title={data.scope === "mine" ? "Waiting on you" : "Open conflicts"} value={data.scope === "none" ? openAll : cs.length}
            note={data.scope === "mine" ? `${openAll.toLocaleString("en-US")} open across the company` : "Highest severity first"}
            onOpen={data.scope === "none" ? undefined : () => go("inbox")} action="View inbox" />
          <StatCard title="Critical" value={data.scope === "none" ? null : critical} note="Severity 70 or above"
            onOpen={data.scope === "none" ? undefined : () => go("inbox")} action="View conflicts" />
          <StatCard title="Suppressed" value={(live.suppressed_share ?? 0) * 100} decimals={1} suffix="%"
            note={`${suppressed.toLocaleString("en-US")} of ${allConflicts.toLocaleString("en-US")} conflicts, all states`}
            onOpen={is("admin") ? () => go("rules") : undefined} action="View rules" />
          <StatCard title="Claims tracked" value={live.claims ?? 0} note={`${live.entities_pending_review ?? 0} entities pending review`}
            onOpen={() => go("entities")} action="View entities" />
        </div>

        <SeverityCard conflicts={cs} />
        <TypeCard byType={live.open_by_type ?? {}} />
        <HotspotsCard ents={data.ents} />

        <NeedsYou conflicts={cs} scope={data.scope} />
        <GatesCard bench={data.bench} />
        <TeamsCard conflicts={cs} decay={data.decay} />
      </div>
    </>
  );
}

const BINS = [0, 30, 40, 50, 60, 70, 80, 90];

function EmployeeOverview({ hello, ents }: { hello: string; ents: Ent[] }) {
  const { go } = useSession();
  const samples = ents.slice(0, 6).map((e) => (e.type === "service" ? `Which team owns ${e.name}?` : `What is the ${e.name}?`));
  return (
    <>
      <PageHead title="Overview" sub={`${hello}. Ask about any policy, service or price; when sources disagree you will see both sides.`} />
      <div className="grid items-start gap-3 sm:gap-4 xl:grid-cols-12">
        <Card className="xl:col-span-8" label="Try a question">
          <CardTitle>Try a question</CardTitle>
          <p className="mt-1 text-[13px] text-muted-foreground">Answers cite the passages they come from, and only ones you are allowed to read.</p>
          <div className="mt-4 flex flex-wrap gap-2.5">
            {samples.map((q) => (
              <button key={q} type="button" onClick={() => go("ask", { question: q })}
                className="focus-ring min-h-10 cursor-pointer rounded-full bg-surface px-4 py-2 text-[14px] font-medium transition-colors hover:bg-accent-soft">{q}</button>
            ))}
          </div>
        </Card>
        <HotspotsCard ents={ents} className="xl:col-span-4" />
      </div>
    </>
  );
}

function SeverityCard({ conflicts }: { conflicts: Conflict[] }) {
  const bins = useMemo(() => BINS.map((lo, i) => {
    const hi = BINS[i + 1] ?? 101;
    return {
      key: String(lo), label: i === 0 ? "<30" : i === BINS.length - 1 ? "90+" : `${lo}–${hi - 1}`,
      full: `severity ${i === 0 ? "below 30" : `${lo} to ${hi - 1}`}`,
      value: conflicts.filter((c) => c.severity >= lo && c.severity < hi).length,
    };
  }), [conflicts]);
  return (
    <Card className="flex flex-col xl:col-span-5" label="Severity mix">
      <CardTitle action={conflicts.length ? <RampKey /> : undefined}>Severity mix</CardTitle>
      <p className="mt-1 text-[13px] text-muted-foreground">
        {conflicts.length ? `${conflicts.length} open conflicts, grouped by severity score.` : "No conflicts in your view. Switch to an owner or admin."}
      </p>
      {conflicts.length ? <Bars data={bins} label="Open conflicts by severity band" /> : null}
    </Card>
  );
}

function TypeCard({ byType }: { byType: Record<string, number> }) {
  const entries = Object.entries(byType).filter(([, v]) => v).sort((a, b) => b[1] - a[1]);
  const total = entries.reduce((s, [, v]) => s + v, 0) || 1;
  const colors = [ramp(1), ramp(0.55), ramp(0.25), "var(--hatch)"];
  const top = entries.slice(0, 3), rest = entries.slice(3).reduce((s, [, v]) => s + v, 0);
  const parts = [
    ...top.map(([k, v], i) => ({ key: k, value: v, color: colors[i], label: TYPE_LABEL[k] ?? k })),
    ...(rest ? [{ key: "rest", value: rest, color: colors[3], label: "Other" }] : []),
  ];
  return (
    <Card className="flex flex-col xl:col-span-4" label="Conflict types">
      <CardTitle>Conflict types</CardTitle>
      <p className="mt-1 text-[13px] text-muted-foreground">Open conflicts across the company.</p>
      {entries.length ? (
        <>
          <Gauge parts={parts} center={total.toLocaleString("en-US")} caption="open conflicts" />
          <Legend items={parts.map((p) => ({ label: p.label, value: p.value, share: p.value / total, color: p.color }))} />
        </>
      ) : <p className="mt-6 text-muted-foreground">No open conflicts.</p>}
    </Card>
  );
}

function HotspotsCard({ ents, className = "xl:col-span-3" }: { ents: Ent[]; className?: string }) {
  const { go } = useSession();
  const top = [...ents].filter((e) => e.open_conflicts).sort((a, b) => b.open_conflicts - a.open_conflicts || b.claims - a.claims).slice(0, 5);
  return (
    <Card className={cn("flex flex-col", className)} label="Hotspots">
      <CardTitle>Hotspots</CardTitle>
      <p className="mt-1 text-[13px] text-muted-foreground">Topics with the most open conflicts.</p>
      {top.length ? (
        <ol className="mt-3 grid">
          {top.map((e, i) => (
            <motion.li key={e.id} custom={i} variants={rowV} className="min-w-0 border-b border-border last:border-0">
              <button type="button" onClick={() => go("entities")} title={e.name}
                className="focus-ring flex w-full cursor-pointer items-center gap-3 rounded-xl px-1.5 py-2.5 text-left transition-colors hover:bg-surface">
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-[14px] font-medium first-letter:uppercase">{e.name}</span>
                  <span className="block text-[12px] text-muted-foreground">{e.claims} claims</span>
                </span>
                <span className="flex-none text-right">
                  <span className="block text-[17px] font-semibold leading-none tabular-nums text-rose">{e.open_conflicts}</span>
                  <span className="text-[11px] text-muted-foreground">open</span>
                </span>
              </button>
            </motion.li>
          ))}
        </ol>
      ) : <p className="mt-4 text-muted-foreground">No topic has an open conflict.</p>}
    </Card>
  );
}

function NeedsYou({ conflicts, scope }: { conflicts: Conflict[]; scope: Data["scope"] }) {
  const { go } = useSession();
  const top = [...conflicts].sort((a, b) => b.severity - a.severity).slice(0, 5);
  return (
    <Card className="xl:col-span-6" label="Needs attention">
      <CardTitle action={conflicts.length ? <Button size="sm" onClick={() => go("inbox")}>See all <ArrowRight className="h-4 w-4" /></Button> : undefined}>
        {scope === "mine" ? "Needs your decision" : "Highest severity"}
      </CardTitle>
      {top.length ? (
        <ul className="mt-3 grid gap-1">
          {top.map((c, i) => (
            <motion.li key={c.id} custom={i} variants={rowV} className="min-w-0">
              <button type="button" onClick={() => go("inbox", { conflict: c.id })}
                className="focus-ring group flex w-full min-w-0 cursor-pointer items-center gap-3 rounded-2xl px-2 py-2.5 text-left transition-colors hover:bg-surface">
                <Severity value={c.severity} />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-[15px] font-medium">{c.entity}</span>
                  <span className="block truncate text-[12.5px] text-muted-foreground">
                    <b className="font-semibold text-foreground">{c.a.redacted ? "restricted" : c.a.value}</b> vs <b className="font-semibold text-foreground">{c.b.redacted ? "restricted" : c.b.value}</b>
                  </span>
                </span>
                <span className="hidden flex-none sm:inline-flex"><TypeBadge type={c.type} /></span>
                <ArrowRight className="h-4 w-4 flex-none text-faint transition-transform group-hover:translate-x-0.5" aria-hidden="true" />
              </button>
            </motion.li>
          ))}
        </ul>
      ) : (
        <Empty className="mt-4 bg-surface shadow-none">{scope === "none" ? "Employees have no inbox. Switch to an owner to triage conflicts." : "Inbox zero. Nothing needs a decision."}</Empty>
      )}
    </Card>
  );
}

function GatesCard({ bench }: { bench: Record<string, any> | null }) {
  const { go } = useSession();
  if (!bench) return (
    <Card className="flex flex-col xl:col-span-3" label="Release gates">
      <CardTitle>Release gates</CardTitle>
      <p className="mt-2 text-[14px] text-muted-foreground">No benchmark has run on this server yet.</p>
      <Button size="sm" className="mt-auto self-start" onClick={() => go("quality")}>Open quality <ArrowRight className="h-4 w-4" /></Button>
    </Card>
  );
  const gates = Object.entries(bench.gates as Record<string, { pass: boolean }>);
  const passed = gates.filter(([, g]) => g.pass).length;
  return (
    <Card className="flex flex-col xl:col-span-3" label="Release gates">
      <CardTitle>Release gates</CardTitle>
      <div className="mt-4 flex items-center gap-3">
        <span className={cn("grid h-12 w-12 place-items-center rounded-2xl", bench.release_ok ? "bg-accent-soft text-accent-text" : "bg-rose-bg text-rose")}>
          {bench.release_ok ? <ShieldCheck className="h-6 w-6" /> : <TriangleAlert className="h-6 w-6" />}
        </span>
        <div>
          <p className="text-[28px] font-semibold leading-none tracking-[-0.04em] tabular-nums">{passed}/{gates.length}</p>
          <p className="text-[13px] text-muted-foreground">{bench.release_ok ? "gates pass" : "release blocked"}</p>
        </div>
      </div>
      <ul className="mt-4 flex flex-wrap gap-1.5" aria-label="Gate results">
        {gates.map(([k, g]) => (
          <li key={k} title={`${k.replaceAll("_", " ")}: ${g.pass ? "pass" : "fail"}`}
            className={cn("grid h-5 w-5 place-items-center rounded-[5px]", g.pass ? "bg-accent-soft text-accent-text" : "bg-rose text-white")}>
            {g.pass ? <Check className="h-3 w-3" strokeWidth={3} /> : <X className="h-3 w-3" strokeWidth={3} />}
            <span className="sr-only">{k.replaceAll("_", " ")}: {g.pass ? "pass" : "fail"}</span>
          </li>
        ))}
      </ul>
      <p className="mt-4 text-[13px] text-muted-foreground">Precision {pct(bench.detection.overall.precision)} · recall {pct(bench.detection.overall.recall)}</p>
      <Button size="sm" className="mt-4 self-start" onClick={() => go("quality")}>Details <ArrowRight className="h-4 w-4" /></Button>
    </Card>
  );
}

function TeamsCard({ conflicts, decay }: { conflicts: Conflict[]; decay: Decay[] }) {
  const teams = useMemo(() => {
    const m = new Map<string, number>();
    for (const c of conflicts) for (const t of new Set([c.a.owner_team, c.b.owner_team])) m.set(t, (m.get(t) ?? 0) + 1);
    return [...m.entries()].sort((a, b) => b[1] - a[1]).slice(0, 5);
  }, [conflicts]);
  const max = Math.max(1, ...teams.map((t) => t[1]));
  return (
    <Card className="xl:col-span-3" label="By team">
      <CardTitle>By owning team</CardTitle>
      {teams.length ? (
        <ul className="mt-4 grid gap-3.5">
          {teams.map(([t, n], i) => (
            <motion.li key={t} custom={i} variants={rowV} className="grid min-w-0 gap-1.5">
              <div className="flex justify-between gap-3 text-[13.5px]"><span className="truncate font-medium">{t}</span><span className="font-semibold tabular-nums">{n}</span></div>
              <div className="h-2 overflow-hidden rounded-full bg-surface">
                <motion.div className="h-full origin-left rounded-full bg-accent" initial={{ scaleX: 0 }} animate={{ scaleX: n / max }} transition={{ duration: 0.9, delay: 0.4 + i * 0.06, ease: E_OUT }} />
              </div>
            </motion.li>
          ))}
        </ul>
      ) : <p className="mt-4 text-muted-foreground">No conflicts to group.</p>}
      {decay.length ? <p className="mt-4 rounded-xl bg-amber-bg px-3 py-2 text-[13px] text-amber">{decay.length} of your sources are stale and due a review.</p> : null}
    </Card>
  );
}
