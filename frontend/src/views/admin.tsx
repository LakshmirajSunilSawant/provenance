import { useState } from "react";
import { motion } from "motion/react";
import { Bell, Download, Plus } from "lucide-react";
import { Card, CardTitle } from "@/components/ui/card";
import { Badge, TypeBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/input";
import { StatCard } from "@/components/ui/stat-card";
import { Alert, Empty, KV, Loading, PageHead, Table } from "@/components/ui/misc";
import { useToast } from "@/components/ui/toast";
import { RoleGate } from "@/components/shell";
import { api, post } from "@/lib/api";
import { useLoad } from "@/lib/hooks";
import { E_OUT } from "@/lib/motion";
import { humanize, pct } from "@/lib/utils";

/* ---------------------------------------------------------------- Rules */
export function RulesView() {
  return <RoleGate roles={["admin"]} as="Morgan Admin"><Rules /></RoleGate>;
}

function Rules() {
  const toast = useToast();
  const { data, loading, reload } = useLoad(async () => {
    const [rules, q, fb] = await Promise.all([api<any[]>("/v1/suppression-rules"), api("/v1/metrics/quality"), api<any[]>("/v1/feedback")]);
    return { rules, live: q.live, fb };
  }, []);
  const [f, setF] = useState({ pattern: "", days: 90, reason: "", approved_by: "" });
  if (loading && !data) return <><PageHead title="Rules" /><Loading /></>;
  if (!data) return null;
  const create = async (e: React.FormEvent) => {
    e.preventDefault();
    try { const r = await post("/v1/suppression-rules", f); toast(`Rule created; suppressed ${r.suppressed}`); setF({ ...f, pattern: "", reason: "" }); reload(); } catch (err) { toast((err as Error).message); }
  };
  const remove = async (id: string) => {
    try { const r = await api(`/v1/suppression-rules/${encodeURIComponent(id)}`, { method: "DELETE" }); toast(`Removed; ${r.reopened} reopened`); reload(); } catch (err) { toast((err as Error).message); }
  };
  const label = async (id: string, ok: boolean) => {
    try { await post(`/v1/feedback/${encodeURIComponent(id)}?accept=${ok}`); reload(); } catch (err) { toast((err as Error).message); }
  };
  const digests = async () => {
    try { const d = await post<unknown[]>("/v1/digests/run"); toast(`${d.length} digests sent (max one per user per day)`); } catch (err) { toast((err as Error).message); }
  };
  const st = data.live.conflicts_by_state ?? {};
  return (
    <>
      <PageHead title="Rules" sub="Suppressed conflicts still count in metrics. Every rule has an owner and an expiry; removing a rule reopens what it hid. High-sensitivity conflicts need an approver.">
        <Button size="lg" onClick={digests}><Bell className="h-5 w-5" /> Run digests now</Button>
      </PageHead>
      <div className="grid grid-cols-2 gap-3 sm:gap-4 xl:grid-cols-4">
        <StatCard hero title="Open" value={st.open ?? 0} note="conflicts waiting on owners" />
        <StatCard title="Suppressed" value={st.suppressed ?? 0} note="hidden by rules or thresholds" />
        <StatCard title="Suppressed share" value={(data.live.suppressed_share ?? 0) * 100} decimals={1} suffix="%" note="alert fires above 30%" />
        <StatCard title="Pending review" value={data.live.entities_pending_review ?? 0} note="entities awaiting a merge check" />
      </div>
      <div className="mt-4 grid items-start gap-4 xl:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
        <Card label="New rule">
          <CardTitle>New rule</CardTitle>
          <form onSubmit={create} className="mt-4 grid gap-3">
            <Field label="Pattern" hint="Regular expression on claim text or section heading"><Input required value={f.pattern} onChange={(e) => setF({ ...f, pattern: e.target.value })} placeholder="e.g. Document control|money-back" className="font-mono" /></Field>
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label="Expires in (days)"><Input type="number" min={1} max={365} value={f.days} onChange={(e) => setF({ ...f, days: +e.target.value })} /></Field>
              <Field label="Approved by" hint="Needed for high sensitivity"><Input value={f.approved_by} onChange={(e) => setF({ ...f, approved_by: e.target.value })} /></Field>
            </div>
            <Field label="Reason"><Input required value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} placeholder="Why hide these?" /></Field>
            <Button type="submit" variant="primary" className="justify-self-start"><Plus className="h-4 w-4" /> Create rule</Button>
          </form>
        </Card>
        <Card label="Rules">
          <CardTitle>Active rules</CardTitle>
          {data.rules.length ? (
            <Table className="mt-2" head={["Pattern", "Owner", "Expires", "Hiding", ""]}>
              {data.rules.map((r) => (
                <tr key={r.id}>
                  <td className="font-mono text-[12.5px]">{r.pattern}</td><td>{r.created_by}</td><td className="whitespace-nowrap text-[12.5px]">{String(r.expires_at).slice(0, 10)}</td>
                  <td className="text-right">{r.suppressing}</td>
                  <td>{r.active ? <Button size="sm" variant="quiet" onClick={() => remove(r.id)}>Remove</Button> : <Badge>removed</Badge>}</td>
                </tr>
              ))}
            </Table>
          ) : <Empty className="mt-3 py-8 bg-surface shadow-none">No rules yet.</Empty>}
        </Card>
        <Card className="xl:col-span-2" label="Feedback queue">
          <CardTitle>Feedback queue</CardTitle>
          <p className="mt-1 text-[13px] text-muted-foreground">“Not a conflict” decisions become labelled examples for the next benchmark once an owner accepts them.</p>
          {data.fb.length ? (
            <Table className="mt-2" head={["Spans", "Reason", "Status", ""]}>
              {data.fb.map((x) => (
                <tr key={x.id}>
                  <td className="max-w-[460px] text-[12.5px]">{x.spans.map((s: string, i: number) => <p key={i} className="truncate">{s}</p>)}</td>
                  <td>{x.reason}</td>
                  <td><Badge tone={x.status === "accepted" ? "accent" : x.status === "rejected" ? "rose" : "neutral"}>{humanize(x.status)}</Badge>{x.double_label ? <Badge className="ml-1">double-labelled</Badge> : null}</td>
                  <td className="whitespace-nowrap">{["proposed", "awaiting_second_label"].includes(x.status) ? <><Button size="sm" variant="soft" onClick={() => label(x.id, true)}>Accept</Button> <Button size="sm" variant="quiet" onClick={() => label(x.id, false)}>Reject</Button></> : null}</td>
                </tr>
              ))}
            </Table>
          ) : <Empty className="mt-3 py-8 bg-surface shadow-none">Empty. Mark a conflict “Not a conflict” in the Inbox to add one.</Empty>}
        </Card>
      </div>
    </>
  );
}

/* ---------------------------------------------------------------- Audit */
export function AuditView() {
  return <RoleGate roles={["admin", "auditor"]} as="Riley Auditor"><Audit /></RoleGate>;
}

function Audit() {
  const toast = useToast();
  const [f, setF] = useState({ source: "", since: "", until: "" });
  const [applied, setApplied] = useState(f);
  const qs = (x = applied) => `source_id=${encodeURIComponent(x.source)}&since=${x.since}&until=${x.until ? `${x.until}T23:59:59` : ""}`;
  const { data: rows, loading } = useLoad<any[]>(() => api(`/v1/exports/decisions?format=json&${qs()}`), [applied]);
  const dl = async (fmt: "csv" | "json") => {
    try {
      const t = await api(`/v1/exports/decisions?format=${fmt}&${qs()}`);
      const blob = new Blob([typeof t === "string" ? t : JSON.stringify(t, null, 1)], { type: fmt === "csv" ? "text/csv" : "application/json" });
      const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = `provenance-decisions.${fmt}`; a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    } catch (e) { toast((e as Error).message); }
  };
  return (
    <>
      <PageHead title="Audit" sub="Append-only decision history with source versions before and after. Restricted text stays restricted in exports.">
        <Button size="lg" onClick={() => dl("csv")}><Download className="h-5 w-5" /> CSV</Button>
        <Button size="lg" onClick={() => dl("json")}><Download className="h-5 w-5" /> JSON</Button>
      </PageHead>
      <motion.form variants={{ hidden: { opacity: 0, y: 12 }, show: { opacity: 1, y: 0, transition: { ease: E_OUT, duration: 0.5 } } }}
        onSubmit={(e) => { e.preventDefault(); setApplied(f); }} className="mb-4 grid items-end gap-3 rounded-[20px] bg-card p-4 shadow-soft sm:grid-cols-[1fr_auto_auto_auto]">
        <Field label="Source id"><Input value={f.source} onChange={(e) => setF({ ...f, source: e.target.value })} placeholder="optional" /></Field>
        <Field label="Since"><Input type="date" value={f.since} onChange={(e) => setF({ ...f, since: e.target.value })} /></Field>
        <Field label="Until"><Input type="date" value={f.until} onChange={(e) => setF({ ...f, until: e.target.value })} /></Field>
        <Button type="submit" variant="primary">Filter</Button>
      </motion.form>
      {loading && !rows ? <Loading /> : rows?.length ? (
        <Card label="Decisions">
          <CardTitle>{rows.length} decision{rows.length === 1 ? "" : "s"}</CardTitle>
          <Table className="mt-2" head={["When", "Entity", "Type", "Action", "Owner", "Reason", "Versions"]}>
            {rows.map((r, i) => (
              <tr key={i}>
                <td className="whitespace-nowrap text-[12.5px]">{String(r.timestamp).slice(0, 16).replace("T", " ")}</td>
                <td className="font-medium">{r.entity}</td><td><TypeBadge type={r.conflict_type} /></td><td className="whitespace-nowrap">{humanize(r.action)}</td>
                <td>{r.owner}</td><td className="min-w-[220px]">{r.reason}</td>
                <td className="font-mono text-[11.5px] text-muted-foreground">{r.versions_before} → {r.versions_after}</td>
              </tr>
            ))}
          </Table>
        </Card>
      ) : <Empty>No decisions yet. Switch to an owner and decide a conflict in the Inbox.</Empty>}
    </>
  );
}

/* ---------------------------------------------------------------- Operations */
export function OpsView() {
  return <RoleGate roles={["admin", "ml", "auditor"]} as="Morgan Admin"><Ops /></RoleGate>;
}

function Ops() {
  const toast = useToast();
  const { data, loading, reload } = useLoad(async () => {
    const [o, w, ing] = await Promise.all([api("/v1/ops"), api("/v1/reports/weekly"), api("/v1/ingestion").catch(() => null)]);
    return { o, w, ing };
  }, []);
  const [tune, setTune] = useState<string | null>(null);
  if (loading && !data) return <><PageHead title="Operations" /><Loading /></>;
  if (!data) return null;
  const { o, w, ing } = data, fr = o.freshness ?? {}, on = w.online_30d;
  const mkCase = async (id: string) => {
    try { await post(`/v1/failures/${encodeURIComponent(id)}/case`); toast("Benchmark case created"); reload(); } catch (e) { toast((e as Error).message); }
  };
  const propose = async () => {
    try { const r = await post("/v1/admin/severity-weights/tune"); setTune(`NDCG ${r.current_ndcg} → ${r.best_ndcg} with ${JSON.stringify(r.best)} (${r.labels} ratings). Not applied.`); } catch (e) { setTune((e as Error).message); }
  };
  const list = (m: Record<string, number>) => Object.entries(m).map(([k, v]) => `${humanize(k)} ${v}`).join(" · ");
  return (
    <>
      <PageHead title="Operations" sub="Signals and alerts, the 30-day pilot report and the failure loop." />
      <div className="mb-4 grid gap-2">
        {o.alerts.length ? o.alerts.map((a: any) => <Alert key={a.alert} tone="amber"><b className="capitalize">{humanize(a.alert)}</b> · {a.message}</Alert>)
          : <motion.div variants={{ hidden: { opacity: 0 }, show: { opacity: 1 } }}><Alert tone="accent">No alerts firing.</Alert></motion.div>}
      </div>
      <div className="grid grid-cols-2 gap-3 sm:gap-4 xl:grid-cols-3">
        <StatCard hero title="Median hours to decision" value={o.median_hours_to_decision} decimals={1} note="flag to owner decision" />
        <StatCard title="Unrouted conflicts" value={o.unrouted_conflicts} note={`oldest ${o.unrouted_oldest_hours} h`} />
        <StatCard title="Extraction failure" value={(o.extraction_failure_rate_overall ?? 0) * 100} decimals={1} suffix="%" note="claims without a verifiable span" />
        <StatCard title="Suppressed share" value={(o.suppressed_share ?? 0) * 100} decimals={1} suffix="%" note="of all conflicts" />
        <StatCard title="Judge disagreement" value={o.judge_disagreement_rate} decimals={3} note="when sides are swapped" />
        <StatCard title="Ingest freshness p95" value={fr.p95_seconds ?? null} suffix=" s" note="target 1800 s" />
      </div>
      <div className="mt-4 grid gap-4 xl:grid-cols-2">
        <Card label="Pilot metrics">
          <CardTitle>Pilot metrics · 30 days</CardTitle>
          <div className="mt-3"><KV rows={[
            ["Resolved in 30 days", `${pct(on.resolved_within_30_days_share)} of ${on.flagged} flagged`],
            ["Correction rate", `${pct(on.correction_rate)} of decisions were “not a conflict”`],
            ["Answers", `${on.answers} answered, ${on.answers_rated} rated, ${pct(on.thumbs_up_rate)} helpful`],
            ["Decisions", list(on.decision_outcomes) || "none yet"],
          ]} /></div>
        </Card>
        <Card label="Labelling">
          <CardTitle>Labelling</CardTitle>
          <div className="mt-3"><KV rows={[
            ["Double-labelled", `${w.labelling.double_labelled} (${w.labelling.completed_pairs} complete)`],
            ["Agreement", `${w.labelling.raw_agreement ?? "—"} raw · κ ${w.labelling.cohens_kappa ?? "—"}`],
            ["Status", list(w.labelling.status) || "no feedback yet"],
          ]} /></div>
          <div className="mt-4 rounded-2xl bg-surface p-4">
            <p className="font-medium">Severity weights</p>
            <p className="text-[13px] text-muted-foreground">Tuned against owners' impact ratings (needs 5 or more).</p>
            <div className="mt-3 flex flex-wrap items-center gap-3"><Button size="sm" onClick={propose}>Propose weights</Button>{tune ? <span className="text-[13px]" role="status">{tune}</span> : null}</div>
          </div>
        </Card>
        <Card className="xl:col-span-2" label="Failure loop">
          <CardTitle>Failure loop</CardTitle>
          <p className="mt-1 text-[13px] text-muted-foreground">{w.failures.reported} reported in 7 days · by cause: {list(w.failures.by_root_cause) || "none"} · {w.failures.benchmark_cases} turned into benchmark cases</p>
          {w.failures.open.length ? (
            <Table className="mt-2" head={["Id", "Cause", "Description", ""]}>
              {w.failures.open.map((x: any) => (
                <tr key={x.id}><td className="font-mono text-xs">{x.id}</td><td><Badge tone="amber">{x.root_cause}</Badge></td><td>{x.description}</td><td><Button size="sm" onClick={() => mkCase(x.id)}>Make benchmark case</Button></td></tr>
              ))}
            </Table>
          ) : <Empty className="mt-3 py-8 bg-surface shadow-none">No open failures.</Empty>}
        </Card>
        {ing ? (
          <Card className="xl:col-span-2" label="Ingestion">
            <CardTitle>Ingestion</CardTitle>
            <p className="mt-1 text-[13.5px] text-muted-foreground">{ing.freshness.documents} documents through the worker · {pct(ing.freshness.within_target_share)} within the 30 minute target · queue {ing.freshness.queued}</p>
          </Card>
        ) : null}
      </div>
    </>
  );
}
