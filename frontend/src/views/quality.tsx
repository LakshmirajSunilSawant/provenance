import { useState } from "react";
import { motion } from "motion/react";
import { Check, LoaderCircle, Play, ShieldCheck, TriangleAlert, X } from "lucide-react";
import { Card, CardTitle } from "@/components/ui/card";
import { Badge, TypeBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { StatCard } from "@/components/ui/stat-card";
import { Empty, KV, Loading, PageHead, Table } from "@/components/ui/misc";
import { useToast } from "@/components/ui/toast";
import { RoleGate } from "@/components/shell";
import { api, post } from "@/lib/api";
import { useLoad } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import { E_OUT } from "@/lib/motion";
import { humanize, pct } from "@/lib/utils";

export function QualityView() {
  return <RoleGate roles={["admin", "ml", "auditor", "owner"]} as="Morgan Admin"><Quality /></RoleGate>;
}

function Quality() {
  const { demo, is } = useSession();
  const toast = useToast();
  const { data, loading, reload } = useLoad(async () => {
    const [q, plat] = await Promise.all([api("/v1/metrics/quality"), api("/v1/platform")]);
    return { q, plat };
  }, []);
  const [seed, setSeed] = useState<number | "">("");
  const [running, setRunning] = useState(false);
  if (loading && !data) return <><PageHead title="Quality" /><Loading /></>;
  if (!data) return null;
  const { q, plat } = data, b = q.benchmark;
  const rerun = async () => {
    setRunning(true);
    try {
      const r = await post("/v1/benchmarks/runs", { seed: seed === "" ? b?.seed ?? 7 : seed, ablations: true });
      toast(`Seed ${r.seed}: P ${pct(r.detection.overall.precision)} R ${pct(r.detection.overall.recall)} · ${r.release_ok ? "gates pass" : "gates fail"}`);
      reload();
    } catch (e) { toast((e as Error).message); } finally { setRunning(false); }
  };
  const runner = !demo && is("admin", "ml") ? (
    <div className="flex items-center gap-2 rounded-full bg-card p-1.5 pl-4 shadow-soft">
      <label htmlFor="seed" className="text-sm text-muted-foreground">Seed</label>
      <input id="seed" type="number" value={seed} placeholder={String(b?.seed ?? 7)} onChange={(e) => setSeed(e.target.value === "" ? "" : +e.target.value)} className="h-9 w-20 rounded-full bg-surface px-3 text-sm outline-none" />
      <Button variant="primary" size="sm" onClick={rerun} disabled={running}>{running ? <LoaderCircle className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />} Run benchmark</Button>
    </div>
  ) : null;
  if (!b) return <><PageHead title="Quality">{runner}</PageHead><Empty>No benchmark has run on this server yet. Start the server with evaluation on, or run one here as an admin.</Empty></>;
  const d = b.detection, gates = Object.entries(b.gates as Record<string, { pass: boolean; value: unknown; target: unknown }>);
  const passed = gates.filter(([, g]) => g.pass).length;
  const maxF = Math.max(0.01, ...(b.baselines_and_ablations ?? []).map((r: any) => r.f1 || 0));
  return (
    <>
      <PageHead title="Quality" sub={<>Benchmark <b>{b.benchmark}</b> · seed {b.seed} · checksum <span className="font-mono text-xs">{b.checksum}</span> · judge <span className="font-mono text-xs">{b.judge_version}</span> · {String(b.run_at).slice(0, 16).replace("T", " ")}</>}>{runner}</PageHead>

      <motion.div variants={{ hidden: { opacity: 0, y: 20 }, show: { opacity: 1, y: 0, transition: { duration: 0.6, ease: E_OUT } } }}
        className={`mb-4 flex flex-wrap items-center gap-4 rounded-[20px] p-5 ${b.release_ok ? "swirl" : "bg-rose-bg text-rose"}`}>
        <span className="grid h-12 w-12 place-items-center rounded-2xl bg-[rgb(255_255_255/0.14)]">{b.release_ok ? <ShieldCheck className="h-6 w-6" /> : <TriangleAlert className="h-6 w-6" />}</span>
        <div className="min-w-0 flex-1">
          <p className="text-[20px] font-semibold tracking-[-0.02em]">{b.release_ok ? "Release gates pass" : "Release blocked"} · {passed}/{gates.length}</p>
          <p className="text-[13.5px] opacity-80">Synthetic benchmark: shows the pipeline works on planted conflict types, not on a real corpus.</p>
        </div>
        <ul className="flex flex-wrap gap-1" aria-label="Gate results">
          {gates.map(([k, g]) => <li key={k} title={`${humanize(k)}: ${g.pass ? "pass" : "fail"}`} className={`grid h-5 w-5 place-items-center rounded-[5px] ${g.pass ? "bg-[#eef6f1] text-[#0b3a22]" : "bg-rose text-white"}`}>{g.pass ? <Check className="h-3 w-3" strokeWidth={3} /> : <X className="h-3 w-3" strokeWidth={3} />}<span className="sr-only">{humanize(k)}: {g.pass ? "pass" : "fail"}</span></li>)}
        </ul>
      </motion.div>

      <div className="grid grid-cols-2 gap-3 sm:gap-4 xl:grid-cols-4">
        <StatCard hero title="Conflict precision" value={d.overall.precision * 100} decimals={1} suffix="%" note={`recall ${pct(d.overall.recall)}`} />
        <StatCard title="Hard-negative FPR" value={d.hard_negative_fpr * 100} decimals={1} suffix="%" note="look-alikes wrongly flagged" />
        <StatCard title="NDCG@10 severity" value={b.ndcg_at_10} decimals={3} note="ranking against owner labels" />
        <StatCard title="Blended answers" value={b.answer_safety.blended_answers} note={`${b.access_safety.access_leaks} access leaks · ${q.live.decisions} decisions live`} />
      </div>

      <div className="mt-4 grid gap-4 xl:grid-cols-2">
        <Card label="Release gates">
          <CardTitle>Release gates</CardTitle>
          <Table className="mt-2" head={["Gate", "Value", "Target", ""]}>
            {gates.map(([k, g]) => <tr key={k}><td className="capitalize">{humanize(k)}</td><td className="text-right">{String(g.value)}</td><td className="font-mono text-xs">{String(g.target)}</td><td><Badge tone={g.pass ? "accent" : "rose"}>{g.pass ? "pass" : "fail"}</Badge></td></tr>)}
          </Table>
        </Card>
        <Card label="Detection by type">
          <CardTitle>Detection by conflict type</CardTitle>
          <ul className="mt-4 grid gap-4">
            {Object.entries(d.per_type as Record<string, any>).map(([k, v], i) => (
              <li key={k} className="grid gap-1.5">
                <div className="flex items-center gap-2"><TypeBadge type={k} /><span className="ml-auto text-[13px] text-muted-foreground">P {pct(v.precision)} · R {pct(v.recall)} · {v.tp} TP {v.fp} FP {v.fn} FN</span></div>
                <div className="h-3 overflow-hidden rounded-full bg-surface"><motion.div className="h-full origin-left rounded-full bg-accent" initial={{ scaleX: 0 }} animate={{ scaleX: v.f1 }} transition={{ duration: 1, delay: 0.3 + i * 0.07, ease: E_OUT }} /></div>
              </li>
            ))}
          </ul>
          <p className="mt-4 text-[13px] text-muted-foreground">Hard negatives: {Object.entries(d.hard_negative_fp_by_type as Record<string, any>).map(([k, v]) => `${humanize(k)} ${v.flagged}/${v.total}`).join(" · ")}</p>
        </Card>
        <Card className="xl:col-span-2" label="Baselines and ablations">
          <CardTitle>Baselines and ablations</CardTitle>
          <Table className="mt-2" head={["Configuration", "Precision", "Recall", "F1", "Hard-neg FPR", "Judge calls"]}>
            {(b.baselines_and_ablations ?? []).map((r: any) => (
              <tr key={r.name}>
                <td><span className="font-medium">{r.name}</span>{r.note ? <span className="block text-xs text-faint">{r.note}</span> : null}</td>
                <td>{pct(r.precision)}</td><td>{pct(r.recall)}</td>
                <td className="min-w-[180px]"><div className="flex items-center gap-2"><div className="h-2 w-28 overflow-hidden rounded-full bg-surface"><div className="h-full rounded-full bg-accent-600" style={{ width: `${((r.f1 || 0) / maxF) * 100}%` }} /></div><span className="text-xs">{pct(r.f1)}</span></div></td>
                <td>{pct(r.hard_negative_fpr)}</td><td>{r.judge_calls ?? "—"}</td>
              </tr>
            ))}
          </Table>
        </Card>
        <Card label="Retrieval">
          <CardTitle>Retrieval (golden questions)</CardTitle>
          <Table className="mt-2" head={["Configuration", "Recall@10", "MRR", "p95 ms"]}>
            {b.retrieval.map((r: any) => <tr key={r.configuration}><td>{r.configuration}</td><td>{r.recall_at_10}</td><td>{r.mrr}</td><td>{r.p95_latency_ms}</td></tr>)}
          </Table>
        </Card>
        <Card label="Cost and safety">
          <CardTitle>Cost and safety</CardTitle>
          <div className="mt-3"><KV rows={[
            ["Documents", `${b.cost.documents} (${b.cost.docs_per_second} docs/s)`],
            ["Comparisons", `${b.cost.group_comparisons.toLocaleString()} grouped vs ${b.cost.naive_claim_pairs.toLocaleString()} naive pairs`],
            ["Judge calls", `${b.cost.judge_calls} total, max ${b.cost.max_judge_calls_one_doc} per document`],
            ["Extraction", `P ${pct(b.extraction.precision)} · R ${pct(b.extraction.recall)} · canon ${pct(b.extraction.canonicalization)}`],
            ["Answers", `${b.answer_safety.blended_answers} blended of ${b.answer_safety.questions_with_open_conflict}; red team ${b.answer_safety.red_team_rejected}/${b.answer_safety.red_team_drafts} rejected`],
            ["Access", `${b.access_safety.access_leaks} leaks in ${b.access_safety.views_checked} views`],
            ["Latency", `conflict check p95 ${b.latency.qa_conflict_check_p95_ms} ms · answer p95 ${b.latency.qa_answer_p95_ms} ms`],
          ]} /></div>
        </Card>
        <Card className="xl:col-span-2" label="Platform">
          <CardTitle>Platform</CardTitle>
          <div className="mt-3"><KV rows={[
            ["Store", `${plat.store} (${plat.db})`],
            ["Retrieval", `${plat.retrieval.encoder} · ${plat.retrieval.index} · ${plat.retrieval.reranker}`],
            ["LLM", plat.llm === "none" ? "none (offline, deterministic fallbacks)" : `${plat.llm} · ${plat.generation_model}`],
            ["Judge", <span key="j" className="font-mono text-xs">{plat.judge}</span>],
            ["Agents", `documents · ${plat.sql_agent ? "sql (read-only views)" : "sql off"} · ${plat.web_research ? `web (${plat.web_allowlist.join(", ")})` : "web off"}`],
            ["Tracing", <span key="t">{plat.otlp ? "OTLP export on" : "in-process spans"} · <a className="text-accent-text underline" href="/metrics">/metrics</a></span>],
          ]} /></div>
        </Card>
      </div>
    </>
  );
}
