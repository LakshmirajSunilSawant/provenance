import { useEffect, useRef, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { ArrowUp, Database, FileText, Globe, LoaderCircle, ThumbsDown, ThumbsUp, TriangleAlert } from "lucide-react";
import { Card, Eyebrow } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Field, Textarea } from "@/components/ui/input";
import { Dialog } from "@/components/ui/dialog";
import { Alert, PageHead, Table } from "@/components/ui/misc";
import { useToast } from "@/components/ui/toast";
import { api, post, streamAsk } from "@/lib/api";
import { useSession } from "@/lib/session";
import { E_OUT } from "@/lib/motion";
import { cn } from "@/lib/utils";

const STAGE_LABEL: Record<string, string> = { planner: "Plan", documents: "Documents", sql: "Warehouse", web: "Web", synthesize: "Write", verify: "Verify" };

export function AskView() {
  const { consumeQuestion, go, me } = useSession();
  const toast = useToast();
  const [q, setQ] = useState("");
  const [stream, setStream] = useState(true);
  const [stages, setStages] = useState<string[]>([]);
  const [live, setLive] = useState("");
  const [ans, setAns] = useState<Record<string, any> | null>(null);
  const [asked, setAsked] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [ents, setEnts] = useState<{ name: string; type: string }[]>([]);
  const [report, setReport] = useState(false);
  const [rated, setRated] = useState<boolean | null>(null);
  const input = useRef<HTMLInputElement | null>(null);

  const ask = async (question: string) => {
    if (!question.trim()) return;
    setAsked(question); setBusy(true); setErr(null); setAns(null); setStages([]); setLive(""); setRated(null);
    try {
      if (stream) {
        const done = await streamAsk(question, (ev) => {
          if (ev.type === "stage" && ev.stage) setStages((s) => [...s, ev.stage!]);
          if (ev.type === "sentence") setLive((t) => t + (ev.text ?? ""));
        });
        setAns({ ...done, degraded: done.mode === "degraded" });
      } else {
        const a = await post("/v1/agent/ask", { question });
        setStages(["planner", ...(a.routes ?? [])]); setAns(a);
      }
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  };

  useEffect(() => {
    api("/v1/entities").then((r) => setEnts(r.slice(0, 6))).catch(() => {});
    const pending = consumeQuestion();
    if (pending) { setQ(pending); ask(pending); } else input.current?.focus();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [me?.id]);

  const cites: any[] = ans?.citations ?? [];
  const sqlC = cites.filter((c) => c.kind === "sql"), docC = cites.filter((c) => c.kind === "passage"), urlC = cites.filter((c) => c.kind === "url");
  const thumbs = async (helpful: boolean) => {
    try { await post(`/v1/answers/${encodeURIComponent(ans!.answer_id)}/feedback`, { helpful }); setRated(helpful); toast("Thanks, feedback recorded"); } catch (e) { toast((e as Error).message); }
  };

  return (
    <>
      <PageHead title="Ask" sub="Answers are grounded in sources you can read. When sources disagree, you see both values and their owners, never a blend." />
      <motion.form variants={{ hidden: { opacity: 0, y: 16 }, show: { opacity: 1, y: 0 } }} onSubmit={(e) => { e.preventDefault(); ask(q); }}
        className="relative mx-auto max-w-3xl">
        <label htmlFor="ask-q" className="sr-only">Question</label>
        <input ref={input} id="ask-q" value={q} onChange={(e) => setQ(e.target.value)} autoComplete="off" placeholder="What is the laptop refresh cycle?"
          className="h-16 w-full rounded-full bg-card pl-7 pr-20 text-[17px] shadow-soft outline-none placeholder:text-faint focus-visible:shadow-[0_0_0_3px_var(--surface),0_0_0_5px_var(--accent-600),var(--shadow)]" />
        <button type="submit" disabled={busy || !q.trim()} aria-label="Ask"
          className="btn-primary absolute right-2.5 top-1/2 grid h-11 w-11 -translate-y-1/2 cursor-pointer place-items-center rounded-full disabled:opacity-50">
          {busy ? <LoaderCircle className="h-5 w-5 animate-spin" /> : <ArrowUp className="h-5 w-5" />}
        </button>
      </motion.form>
      <div className="mx-auto mt-5 flex max-w-3xl flex-wrap items-center justify-center gap-2.5">
        {ents.map((e) => {
          const s = e.type === "service" ? `Which team owns ${e.name}?` : `What is the ${e.name}?`;
          return <button key={e.name} type="button" onClick={() => { setQ(s); ask(s); }} className="focus-ring min-h-10 cursor-pointer rounded-full bg-card px-4 py-2 text-[14px] font-medium shadow-[inset_0_0_0_1.5px_var(--line)] transition-colors hover:bg-accent-soft">{e.name}</button>;
        })}
        <label className="ml-1 inline-flex min-h-10 cursor-pointer items-center gap-2 px-2 text-[14px] text-muted-foreground">
          <input type="checkbox" checked={stream} onChange={(e) => setStream(e.target.checked)} className="accent-[var(--a)]" /> Stream
        </label>
      </div>

      <div className="mx-auto mt-8 max-w-3xl">
        {err ? <Alert>{err}</Alert> : null}
        <AnimatePresence mode="wait">
          {busy || ans ? (
            <motion.div key={asked} initial={{ opacity: 0, y: 16 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }} transition={{ duration: 0.45, ease: E_OUT }} className="grid gap-4">
              <p className="px-1 text-[13px] text-muted-foreground">You asked: <b className="text-foreground">{asked}</b></p>
              <ol className="flex flex-wrap items-center gap-1.5" aria-label="Agent steps">
                {stages.map((s, i) => (
                  <motion.li key={s + i} initial={{ opacity: 0, scale: 0.8 }} animate={{ opacity: 1, scale: 1 }} className="flex items-center gap-1.5">
                    {i ? <span className="h-px w-4 bg-hatch" aria-hidden="true" /> : null}
                    <Badge tone="accent">{STAGE_LABEL[s] ?? s}</Badge>
                  </motion.li>
                ))}
                {busy ? <li><LoaderCircle className="h-4 w-4 animate-spin text-accent-600" aria-label="Working" /></li> : null}
              </ol>
              <Card className="p-6 sm:p-7">
                {ans?.conflict ? (
                  <div className="mb-4 flex items-start gap-3 rounded-2xl bg-rose-bg p-4 text-rose" role="alert">
                    <TriangleAlert className="mt-0.5 h-5 w-5 flex-none" />
                    <div><b>Sources disagree.</b> {ans.conflict_ids.length} open conflict{ans.conflict_ids.length > 1 ? "s" : ""}:{" "}
                      {ans.conflict_ids.map((id: string) => <button key={id} type="button" onClick={() => go("inbox", { conflict: id })} className="mr-2 cursor-pointer font-mono text-sm underline underline-offset-2">{id}</button>)}
                    </div>
                  </div>
                ) : null}
                {ans?.degraded ? <Alert tone="amber" className="mb-4">Generation unavailable: showing the grounded retrieval answer.</Alert> : null}
                <div aria-live="polite"><AnswerText text={ans?.answer ?? live} />{busy ? <span className="ml-0.5 inline-block h-5 w-1.5 animate-pulse rounded-full bg-accent align-middle" /> : null}</div>
                {ans ? (
                  <div className="mt-5 flex flex-wrap items-center gap-2 border-t border-border pt-4">
                    <Badge tone={ans.verified ? "accent" : "rose"}>Verifier {ans.verified ? "passed" : "rejected"}</Badge>
                    {ans.mode ? <Badge>{ans.mode}</Badge> : null}
                    {ans.latency_ms ? <Badge>{ans.latency_ms} ms</Badge> : null}
                    {ans.cost ? <Badge>est. ${ans.cost.usd.toFixed(4)} · {ans.cost.llm_calls} LLM calls</Badge> : null}
                    {ans.answer_id ? (
                      <span className="ml-auto flex items-center gap-1" role="group" aria-label="Was this helpful?">
                        <button type="button" aria-pressed={rated === true} aria-label="Helpful" onClick={() => thumbs(true)} className={cn("focus-ring grid h-9 w-9 cursor-pointer place-items-center rounded-full hover:bg-surface", rated === true && "bg-accent-soft text-accent-text")}><ThumbsUp className="h-4 w-4" /></button>
                        <button type="button" aria-pressed={rated === false} aria-label="Not helpful" onClick={() => thumbs(false)} className={cn("focus-ring grid h-9 w-9 cursor-pointer place-items-center rounded-full hover:bg-surface", rated === false && "bg-rose-bg text-rose")}><ThumbsDown className="h-4 w-4" /></button>
                        <Button size="sm" variant="quiet" onClick={() => setReport(true)}>Report wrong answer</Button>
                      </span>
                    ) : null}
                  </div>
                ) : null}
              </Card>
              {docC.length ? (
                <section aria-label="Document citations">
                  <Eyebrow className="mb-2 flex items-center gap-1.5 px-1"><FileText className="h-3.5 w-3.5" /> Document citations</Eyebrow>
                  <div className="grid gap-2.5 sm:grid-cols-2">
                    {docC.slice(0, 8).map((c, i) => (
                      <motion.div key={i} initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.1 + i * 0.05 }} className="rounded-2xl bg-card p-4 shadow-soft">
                        <p className="text-[14px] leading-[1.55]">“{c.span}”</p>
                        <p className="mt-2 text-xs text-faint">{c.source_title} · {c.owner_team}</p>
                      </motion.div>
                    ))}
                  </div>
                </section>
              ) : null}
              {sqlC.map((c, i) => (
                <Card key={i} label="Warehouse query">
                  <Eyebrow className="flex items-center gap-1.5"><Database className="h-3.5 w-3.5" /> Warehouse query</Eyebrow>
                  <pre className="scroll-thin mt-2 overflow-x-auto rounded-xl bg-surface p-3 font-mono text-[12.5px]">{c.sql}{c.params?.length ? `\n-- params: ${JSON.stringify(c.params)}` : ""}</pre>
                  <Table className="mt-2" head={c.columns}>{c.rows.slice(0, 10).map((r: unknown[], j: number) => <tr key={j}>{r.map((v, k) => <td key={k}>{String(v)}</td>)}</tr>)}</Table>
                </Card>
              ))}
              {urlC.length ? (
                <Card label="Web sources">
                  <Eyebrow className="flex items-center gap-1.5"><Globe className="h-3.5 w-3.5" /> Web sources</Eyebrow>
                  {urlC.map((c, i) => <div key={i} className="mt-2"><a href={c.url} target="_blank" rel="noopener noreferrer" className="font-medium text-accent-text underline-offset-2 hover:underline">{c.title}</a><p className="text-[13px] text-muted-foreground">{c.span}</p></div>)}
                </Card>
              ) : null}
              {ans?.notes?.length ? <p className="px-1 text-[13px] text-muted-foreground">{ans.notes.join(" · ")}</p> : null}
              {ans?.trace?.length ? (
                <details className="rounded-2xl bg-card p-4 text-[13px] text-muted-foreground shadow-soft">
                  <summary className="cursor-pointer font-medium">Agent trace{ans.components?.retrieval?.encoder ? ` · ${ans.components.retrieval.encoder} + ${ans.components.retrieval.index} + ${ans.components.retrieval.reranker}` : ""}</summary>
                  <ol className="mt-2 list-decimal space-y-0.5 pl-5 font-mono text-xs">{ans.trace.map((t: string, i: number) => <li key={i}>{t}</li>)}</ol>
                </details>
              ) : null}
            </motion.div>
          ) : (
            <motion.div key="idle" initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="grid gap-3 sm:grid-cols-3">
              {[["Grounded", "Every sentence cites a passage you are allowed to read."], ["Honest about conflicts", "Disagreeing sources show both values and who owns them."], ["Verified", "A verifier rejects drafts that blend or invent values."]].map(([t, d], i) => (
                <motion.div key={t} initial={{ opacity: 0, y: 14 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.2 + i * 0.08, ease: E_OUT, duration: 0.6 }} className="rounded-[20px] bg-card p-5 shadow-soft">
                  <p className="font-semibold">{t}</p><p className="mt-1 text-[13.5px] text-muted-foreground">{d}</p>
                </motion.div>
              ))}
            </motion.div>
          )}
        </AnimatePresence>
      </div>
      <AnimatePresence>{report && ans ? <ReportDialog question={asked} ans={ans} onClose={() => setReport(false)} /> : null}</AnimatePresence>
    </>
  );
}

function ReportDialog({ question, ans, onClose }: { question: string; ans: Record<string, any>; onClose: () => void }) {
  const toast = useToast();
  const [d, setD] = useState("");
  const send = async () => {
    try {
      const f = await post("/v1/failures", { description: d, trace: { kind: "answer", question, answer: ans.answer, conflict_ids: ans.conflict_ids, verifier_notes: ans.notes, trace: ans.trace } });
      toast(`Reported as ${f.root_cause} failure ${f.id}`); onClose();
    } catch (e) { toast((e as Error).message); }
  };
  return (
    <Dialog title="Report a wrong answer" onClose={onClose}>
      <Field label="What was wrong, and what did you expect?"><Textarea value={d} onChange={(e) => setD(e.target.value)} /></Field>
      <div className="flex justify-end gap-2.5"><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={!d.trim()} onClick={send}>Send report</Button></div>
    </Dialog>
  );
}

/** Sentences become paragraphs; a sentence listing several sources ("A says x; B says y; ...") becomes a list. */
function AnswerText({ text }: { text: string }) {
  const sentences = text.split(/(?<=[.?!])\s+(?=[A-Z"“(])/).map((t) => t.trim()).filter(Boolean);
  return (
    <div className="grid gap-3 text-[17px] leading-[1.6] tracking-[-0.01em]">
      {sentences.map((t, i) => {
        const parts = t.replace(/\.$/, "").split(/;\s+/);
        if (parts.length >= 3) return (
          <ul key={i} className="grid gap-1.5 rounded-2xl bg-surface p-4 text-[15px] leading-[1.5]">
            {parts.map((x, j) => <li key={j} className="flex gap-2.5"><span aria-hidden="true" className="mt-[0.6em] h-1.5 w-1.5 flex-none rounded-full bg-accent-600" />{x}</li>)}
          </ul>
        );
        const label = t.match(/^(Open conflicts?|Owners deciding|Not in dispute):\s*(.*)$/);
        if (label) return <p key={i} className="text-[15px] text-muted-foreground"><b className="font-semibold text-foreground">{label[1]}:</b> {label[2]}</p>;
        return <p key={i} className={i === 0 ? "font-medium" : undefined}>{t}</p>;
      })}
    </div>
  );
}
