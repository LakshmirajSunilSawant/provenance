import { useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { LoaderCircle, Upload, X } from "lucide-react";
import { Card, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Field, Input, Select } from "@/components/ui/input";
import { StatCard } from "@/components/ui/stat-card";
import { Empty, Loading, PageHead, Table } from "@/components/ui/misc";
import { useToast } from "@/components/ui/toast";
import { api, getToken, put } from "@/lib/api";
import { useLoad } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import { E_OUT } from "@/lib/motion";

export function SourcesView() {
  const { me, demo } = useSession();
  const toast = useToast();
  const { data: rows, loading } = useLoad<any[]>(() => api("/v1/sources"), [me?.id]);
  const [upload, setUpload] = useState(false);
  const [impact, setImpact] = useState<Record<string, any> | null>(null);
  const [filter, setFilter] = useState("");
  if (loading && !rows) return <><PageHead title="Source health" /><Loading /></>;
  if (!rows) return null;
  const stale = rows.filter((r) => r.stale);
  const shown = rows.filter((r) => !filter || `${r.title} ${r.owner_team} ${r.type}`.toLowerCase().includes(filter.toLowerCase())).slice(0, 300);
  const setThreshold = async (id: string, v: number) => {
    try { const r = await put(`/v1/sources/${encodeURIComponent(id)}/threshold`, { threshold: v }); toast(`Threshold set; ${r.suppressed ?? 0} suppressed, ${r.reopened ?? 0} reopened`); } catch (e) { toast((e as Error).message); }
  };
  const showImpact = async (id: string) => {
    try { setImpact(await api(`/v1/impact?source_id=${encodeURIComponent(id)}`)); setTimeout(() => document.getElementById("impact")?.scrollIntoView({ behavior: "smooth" }), 50); } catch (e) { toast((e as Error).message); }
  };
  return (
    <>
      <PageHead title="Source health" sub="Sources you own or administer. Decay is a signal, not a conflict: overdue reviews and related sources that changed since.">
        {!demo ? <Button variant="primary" size="lg" onClick={() => setUpload((u) => !u)}><Upload className="h-5 w-5" /> Upload document</Button> : null}
      </PageHead>
      <AnimatePresence>{upload ? <UploadCard onClose={() => setUpload(false)} /> : null}</AnimatePresence>
      <div className="grid grid-cols-2 gap-3 sm:gap-4 xl:grid-cols-4">
        <StatCard hero title="Sources" value={rows.length} note="you own or administer" />
        <StatCard title="With open conflicts" value={rows.filter((r) => r.open_conflicts).length} note="at least one side is here" />
        <StatCard title="Stale" value={stale.length} note="in the decay queue" />
        <StatCard title="Rejected claims" value={rows.reduce((s, r) => s + r.rejected_claims, 0)} note="no verifiable span" />
      </div>
      <Card className="mt-4" label="Sources">
        <CardTitle action={<input value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Filter" aria-label="Filter sources" className="h-9 w-44 rounded-full bg-surface px-4 text-sm outline-none focus-visible:shadow-[0_0_0_2px_var(--accent-600)]" />}>All sources</CardTitle>
        {shown.length ? (
          <Table className="mt-3" head={["Source", "Owner", "Type", "Sensitivity", "Open", "Threshold", "Decay", ""]}>
            {shown.map((r) => (
              <tr key={r.id}>
                <td className="min-w-[200px] font-medium">{r.title}{r.language && r.language !== "en" ? <Badge className="ml-1.5">{r.language}</Badge> : null}</td>
                <td className="min-w-[130px]">{r.owner_team}</td>
                <td className="whitespace-nowrap">{r.type}</td>
                <td className="whitespace-nowrap">{r.sensitivity}</td>
                <td className="text-center">{r.open_conflicts ? <Badge tone="rose">{r.open_conflicts}</Badge> : <span className="text-faint">0</span>}</td>
                <td>
                  <label className="sr-only" htmlFor={`th-${r.id}`}>Severity threshold for {r.title}, 0 to 100</label>
                  <input id={`th-${r.id}`} type="number" inputMode="numeric" min={0} max={100} step={5} defaultValue={r.severity_threshold || 0} disabled={demo}
                    title="Hide conflicts below this severity (0 to 100)"
                    onChange={(e) => setThreshold(r.id, +e.target.value)}
                    className="h-8 w-[58px] rounded-lg bg-surface px-2 text-center tabular-nums outline-none [appearance:textfield] focus-visible:shadow-[0_0_0_2px_var(--accent-600)] disabled:opacity-60 [&::-webkit-inner-spin-button]:appearance-none" />
                </td>
                <td className="min-w-[240px] max-w-[360px] text-[12.5px]">
                  {r.stale ? (
                    <span className="flex items-start gap-2"><Badge tone="amber" className="flex-none">stale</Badge><span className="line-clamp-2 text-muted-foreground" title={r.decay_reasons.join(" · ")}>{r.decay_reasons.join(" · ")}</span></span>
                  ) : <Badge tone="accent">fresh</Badge>}
                </td>
                <td className="text-right"><Button size="sm" onClick={() => showImpact(r.id)}>Impact</Button></td>
              </tr>
            ))}
          </Table>
        ) : <Empty className="mt-3 bg-surface shadow-none">No sources.</Empty>}
      </Card>
      {impact ? (
        <motion.div id="impact" initial={{ opacity: 0, y: 14 }} animate={{ opacity: 1, y: 0 }} transition={{ ease: E_OUT, duration: 0.5 }}>
          <Card className="mt-4" label="Change impact">
            <CardTitle action={<Button size="sm" variant="quiet" onClick={() => setImpact(null)} aria-label="Close"><X className="h-4 w-4" /></Button>}>If this source changes</CardTitle>
            <p className="mt-1 text-[13.5px] text-muted-foreground">{impact.downstream_documents.length} dependent documents · {impact.answers_last_days} answers in the last {impact.days} days touched its entities</p>
            <Table className="mt-3" head={["Document", "Owner", "Shared entities", "Open"]}>
              {impact.downstream_documents.slice(0, 40).map((d: any) => (
                <tr key={d.title}><td>{d.title}{d.mentions_title ? <Badge className="ml-1.5">links to it</Badge> : null}</td><td>{d.owner_team}</td><td className="text-[12.5px]">{d.shared_entities.join(", ")}</td><td>{d.open_conflicts || ""}</td></tr>
              ))}
            </Table>
          </Card>
        </motion.div>
      ) : null}
    </>
  );
}

function UploadCard({ onClose }: { onClose: () => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [f, setF] = useState({ owner_team: "", owner_ids: "", access_groups: "all-staff", type: "policy", effective_date: "" });
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState<string | null>(null);
  const send = async (e: React.FormEvent) => {
    e.preventDefault(); if (!file) return;
    const fd = new FormData(); fd.append("file", file);
    Object.entries(f).forEach(([k, v]) => { if (v) fd.append(k, v); });
    setBusy(true); setRes(null);
    const r = await fetch("/v1/uploads", { method: "POST", headers: { Authorization: `Bearer ${getToken()}` }, body: fd });
    const j = await r.json(); setBusy(false);
    setRes(r.ok ? `${j.title} (${j.format}): ${j.report.claims} claims, ${j.report.conflicts_created} new conflicts, language ${j.report.language}, ${j.freshness_seconds}s from upload to comparison.` : j.detail || r.statusText);
  };
  return (
    <motion.div initial={{ opacity: 0, height: 0 }} animate={{ opacity: 1, height: "auto" }} exit={{ opacity: 0, height: 0 }} className="mb-4 overflow-hidden">
      <form onSubmit={send} className="rounded-[20px] bg-card p-5 shadow-soft">
        <CardTitle action={<Button size="sm" variant="quiet" onClick={onClose} aria-label="Close"><X className="h-4 w-4" /></Button>}>Upload a document</CardTitle>
        <label className="mt-4 grid cursor-pointer place-items-center rounded-2xl border-2 border-dashed border-border bg-surface px-6 py-8 text-center hover:border-accent-600">
          <Upload className="h-6 w-6 text-accent-text" aria-hidden="true" />
          <span className="mt-2 font-medium">{file ? file.name : "Choose a file"}</span>
          <span className="text-xs text-faint">md, txt, html, MediaWiki xml, docx, pdf, json incident report</span>
          <input type="file" className="sr-only" onChange={(e) => setFile(e.target.files?.[0] ?? null)} required />
        </label>
        <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
          <Field label="Owner team"><Input value={f.owner_team} onChange={(e) => setF({ ...f, owner_team: e.target.value })} placeholder="(your team)" /></Field>
          <Field label="Owner ids"><Input value={f.owner_ids} onChange={(e) => setF({ ...f, owner_ids: e.target.value })} placeholder="default: you" /></Field>
          <Field label="Access groups"><Input value={f.access_groups} onChange={(e) => setF({ ...f, access_groups: e.target.value })} /></Field>
          <Field label="Type"><Select value={f.type} onChange={(e) => setF({ ...f, type: e.target.value })}>{["policy", "runbook", "wiki", "pricing", "incident", "meeting"].map((t) => <option key={t}>{t}</option>)}</Select></Field>
          <Field label="Effective"><Input type="date" value={f.effective_date} onChange={(e) => setF({ ...f, effective_date: e.target.value })} /></Field>
        </div>
        <div className="mt-4 flex flex-wrap items-center gap-3">
          <Button type="submit" variant="primary" disabled={!file || busy}>{busy ? <LoaderCircle className="h-4 w-4 animate-spin" /> : null} Ingest</Button>
          {res ? <span className="text-[13.5px] text-muted-foreground" role="status">{res}</span> : null}
        </div>
      </form>
    </motion.div>
  );
}
