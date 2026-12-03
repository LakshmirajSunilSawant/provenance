import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { Clock, LoaderCircle, Sparkles } from "lucide-react";
import { CardTitle, Eyebrow } from "@/components/ui/card";
import { Badge, Severity, TypeBadge, TYPE_LABEL } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Field, Input, Select, Textarea } from "@/components/ui/input";
import { Segmented } from "@/components/ui/segmented";
import { AvatarStack } from "@/components/ui/avatar";
import { Alert, Empty, KV, Loading, PageHead, Quote, Table } from "@/components/ui/misc";
import { useToast } from "@/components/ui/toast";
import { RoleGate } from "@/components/shell";
import { api, post, type Conflict, type Decay, type Side } from "@/lib/api";
import { useLoad } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import { E_OUT, rowV } from "@/lib/motion";
import { cn, humanize } from "@/lib/utils";

interface Box { conflicts: Conflict[]; decay: Decay[]; deferred: Conflict[]; title: string }

export function InboxView() {
  return <RoleGate roles={["owner", "admin", "auditor"]} as="Hana Haddad"><Inbox /></RoleGate>;
}

function Inbox() {
  const { me, is, conflict, setConflict, refresh } = useSession();
  const [type, setType] = useState("all");
  const [mode, setMode] = useState<"list" | "board">("list");
  const { data, loading, reload } = useLoad<Box>(async () => {
    if (is("admin", "auditor")) {
      const r = await api<{ items: Conflict[] }>("/v1/conflicts?state=open&limit=400");
      return { conflicts: r.items, decay: [], deferred: [], title: "All open conflicts" };
    }
    const b = await api("/v1/owners/me/inbox");
    return { conflicts: b.conflicts, decay: b.decay, deferred: b.deferred, title: "Your inbox" };
  }, [me?.id]);

  const rows = useMemo(() => (data?.conflicts ?? []).filter((c) => type === "all" || c.type === type), [data, type]);
  const counts = useMemo(() => {
    const m: Record<string, number> = {};
    for (const c of data?.conflicts ?? []) m[c.type] = (m[c.type] ?? 0) + 1;
    return m;
  }, [data]);

  useEffect(() => { if (data && !conflict && rows[0]) setConflict(rows[0].id); }, [data, conflict, rows, setConflict]);

  // j/k to move through the list
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (["INPUT", "TEXTAREA", "SELECT"].includes((document.activeElement as HTMLElement)?.tagName)) return;
      const i = rows.findIndex((c) => c.id === conflict);
      if (e.key === "j" && rows[i + 1]) setConflict(rows[i + 1].id);
      if (e.key === "k" && rows[i - 1]) setConflict(rows[i - 1].id);
    };
    document.addEventListener("keydown", key);
    return () => document.removeEventListener("keydown", key);
  }, [rows, conflict, setConflict]);

  useEffect(() => { document.querySelector(`[data-cf="${conflict}"]`)?.scrollIntoView({ block: "nearest" }); }, [conflict]);

  const decided = () => { setConflict(null); reload(); refresh(); };

  if (loading && !data) return <><PageHead title="Inbox" /><Loading /></>;
  if (!data) return null;
  const typeOpts = [{ id: "all", label: "All", count: data.conflicts.length },
    ...Object.keys(TYPE_LABEL).filter((t) => counts[t]).map((t) => ({ id: t, label: TYPE_LABEL[t], count: counts[t] }))];

  return (
    <>
      <PageHead title={data.title} sub={`${data.conflicts.length} open conflict${data.conflicts.length === 1 ? "" : "s"}, highest severity first. Keys: j / k to move, 1 to 5 to decide.`}>
        <Segmented id="inbox-mode" label="Layout" value={mode} onChange={setMode}
          options={[{ id: "list", label: "List" }, { id: "board", label: "Board" }]} />
      </PageHead>
      <motion.div variants={{ hidden: { opacity: 0 }, show: { opacity: 1 } }} className="mb-4 flex items-center gap-3">
        <Segmented id="inbox-type" label="Filter by conflict type" value={type} onChange={setType} options={typeOpts} />
      </motion.div>

      {!data.conflicts.length ? <Empty>Inbox zero. Nothing needs your decision.</Empty> : mode === "board" ? (
        <Board rows={rows} onOpen={(id) => { setConflict(id); setMode("list"); }} />
      ) : (
        <div className="grid items-start gap-4 lg:grid-cols-[minmax(300px,400px)_minmax(0,1fr)]">
          <div className="scroll-thin grid gap-2.5 lg:sticky lg:top-0 lg:max-h-[calc(100dvh-170px)] lg:overflow-y-auto lg:overflow-x-hidden lg:pb-2 lg:pr-1" role="listbox" aria-label="Conflicts">
            {rows.map((c, i) => <ConflictCard key={c.id} c={c} i={i} on={c.id === conflict} onClick={() => setConflict(c.id)} />)}
            {data.deferred.length ? (<><Eyebrow className="mt-4 px-1">Deferred · {data.deferred.length}</Eyebrow>
              {data.deferred.map((c) => <div key={c.id} className="flex items-center gap-2 rounded-2xl bg-card/60 p-3 text-[14px] shadow-[inset_0_0_0_1px_var(--border)]"><Clock className="h-4 w-4 text-faint" /><span className="truncate">{c.entity}</span><span className="ml-auto text-xs text-faint">until {c.defer_until.slice(0, 10)}</span></div>)}</>) : null}
            {data.decay.length ? (<><Eyebrow className="mt-4 px-1">Stale sources · {data.decay.length}</Eyebrow>
              {data.decay.map((d) => <div key={d.title} className="rounded-2xl bg-amber-bg/60 p-3 text-[14px]"><p className="font-semibold">{d.title}</p><p className="text-[12.5px] text-muted-foreground">{d.reasons.join(" · ")}</p></div>)}</>) : null}
          </div>
          <AnimatePresence mode="wait">
            {conflict ? <Detail key={conflict} id={conflict} onDecided={decided} /> : <Empty>Select a conflict to see both sides.</Empty>}
          </AnimatePresence>
        </div>
      )}
    </>
  );
}

function ConflictCard({ c, i, on, onClick, compact }: { c: Conflict; i: number; on?: boolean; onClick: () => void; compact?: boolean }) {
  const a = c.a.redacted ? "restricted" : c.a.value, b = c.b.redacted ? "restricted" : c.b.value;
  return (
    <motion.button layout="position" custom={i} variants={rowV} type="button" role="option" aria-selected={!!on} data-cf={c.id} onClick={onClick}
      whileHover={{ y: -2 }} transition={{ duration: 0.3, ease: E_OUT }}
      className={cn("focus-ring w-full cursor-pointer rounded-2xl bg-card p-3.5 text-left shadow-soft transition-shadow", on && "shadow-[inset_0_0_0_2px_var(--accent-600),var(--shadow)]")}>
      <div className="flex items-center gap-2">
        <Severity value={c.severity} />
        <TypeBadge type={c.type} />
        {c.state === "reopened" ? <Badge tone="rose">reopened</Badge> : null}
        {!compact ? <span className="ml-auto truncate font-mono text-[11px] text-faint">{c.id}</span> : null}
      </div>
      <p className="mt-2.5 text-[15px] font-semibold leading-[1.3] tracking-[-0.01em]">{c.entity}</p>
      <p className="mt-1 text-[12.5px] text-muted-foreground"><b className="font-semibold text-foreground">{a}</b> vs <b className="font-semibold text-foreground">{b}</b></p>
      {!compact ? <p className="mt-0.5 truncate text-[12px] text-faint">{c.severity_explanation[0]}</p> : null}
      <div className="mt-3 flex items-center gap-2 text-xs text-muted-foreground">
        <span className="truncate">{c.a.owner_team === c.b.owner_team ? c.a.owner_team : `${c.a.owner_team} · ${c.b.owner_team}`}</span>
        <span className="ml-auto"><AvatarStack names={[...new Set([...c.a.owners, ...c.b.owners])]} size={24} /></span>
      </div>
    </motion.button>
  );
}

function Board({ rows, onOpen }: { rows: Conflict[]; onOpen: (id: string) => void }) {
  const cols = [
    { id: "critical", label: "Critical", dot: "var(--rose)", test: (s: number) => s >= 70 },
    { id: "high", label: "High", dot: "var(--amber)", test: (s: number) => s >= 45 && s < 70 },
    { id: "low", label: "Low", dot: "var(--hatch)", test: (s: number) => s < 45 },
  ];
  return (
    <div className="scroll-thin grid snap-x snap-mandatory auto-cols-[86%] grid-flow-col items-start gap-4 overflow-x-auto pb-2 md:grid-flow-row md:grid-cols-3">
      {cols.map((col) => {
        const list = rows.filter((c) => col.test(c.severity));
        return (
          <motion.section key={col.id} variants={{ hidden: { opacity: 0, y: 24 }, show: { opacity: 1, y: 0, transition: { duration: 0.6, ease: E_OUT } } }}
            aria-label={`${col.label}, ${list.length}`} className="flex min-h-[420px] snap-start flex-col rounded-[20px] bg-[color-mix(in_srgb,var(--card)_55%,transparent)] p-3.5 shadow-[inset_0_0_0_1px_var(--border)]">
            <div className="flex items-center gap-2.5 px-1 pb-3 pt-1">
              <span className="h-2.5 w-2.5 rounded-full" style={{ background: col.dot }} />
              <h2 className="text-[15px] font-semibold">{col.label}</h2>
              <span className="ml-auto min-w-7 rounded-full bg-card px-2 py-0.5 text-center text-[12.5px] font-semibold shadow-[inset_0_0_0_1px_var(--border)]">{list.length}</span>
            </div>
            <div className="scroll-thin grid max-h-[calc(100dvh-330px)] content-start gap-3 overflow-y-auto pr-0.5">
              {list.map((c, i) => <ConflictCard key={c.id} c={c} i={i} compact onClick={() => onOpen(c.id)} />)}
              {!list.length ? <p className="rounded-[14px] px-2.5 py-5 text-center text-[13px] text-faint shadow-[inset_0_0_0_1.5px_var(--border)]">Nothing here</p> : null}
            </div>
          </motion.section>
        );
      })}
    </div>
  );
}

function SideCard({ s, label }: { s: Side; label: string }) {
  if (s.redacted) return (
    <div className="hatch relative rounded-2xl p-4 opacity-90" aria-label={`${label}: restricted`}>
      <div className="rounded-xl bg-card p-3.5">
        <div className="flex items-center justify-between"><b>{label}</b><Badge>restricted</Badge></div>
        <p className="mt-2 text-sm text-muted-foreground">{s.label}</p>
        <KV rows={[["Owner", `${s.owners.join(", ")} (${s.owner_team})`], ["Type", s.source_type]]} />
      </div>
    </div>
  );
  return (
    <div className="min-w-0 rounded-2xl bg-surface p-4" aria-label={label}>
      <div className="flex items-center justify-between"><Eyebrow>{label}</Eyebrow><span className="text-xs text-faint">{s.source_type}</span></div>
      <p className="mt-1 font-semibold">{s.source_title}</p>
      <Quote span={s.span} value={s.value} className="bg-card" />
      <KV rows={[
        ["Value", <b key="v" className="text-[15px]">{s.value}</b>],
        ["Scope", Object.keys(s.scope).length ? <span key="s" className="flex flex-wrap gap-1">{Object.entries(s.scope).map(([k, v]) => <Badge key={k} tone="outline" className="text-muted-foreground">{k}: {v.join(", ")}</Badge>)}</span> : "everyone"],
        ["Effective", s.effective_date], ["Section", s.section], ["Owner", `${s.owners.join(", ")} · ${s.owner_team}`],
        ["Version", <span key="ver" className="font-mono text-xs">{s.version_id}</span>],
      ]} />
    </div>
  );
}

const ACTIONS: [string, string, boolean][] = [
  ["retire_one_side", "Retire one side", true], ["update_one_side", "Update one side", true], ["scope_clarify", "Scope clarify", true],
  ["not_a_conflict", "Not a conflict", false], ["defer", "Defer", false],
];

function Detail({ id, onDecided }: { id: string; onDecided: () => void }) {
  const { me } = useSession();
  const toast = useToast();
  const { data: c, error } = useLoad<Conflict>(() => api(`/v1/conflicts/${encodeURIComponent(id)}`), [id]);
  const [act, setAct] = useState<string | null>(null);
  const [side, setSide] = useState<string>("");
  const [scopeDim, setScopeDim] = useState("region");
  const [scopeVal, setScopeVal] = useState("");
  const [days, setDays] = useState(14);
  const [reason, setReason] = useState("");
  const [sug, setSug] = useState<Record<string, any> | null>(null);
  const [sugLoading, setSugLoading] = useState(false);
  const [useSug, setUseSug] = useState<string | null>(null);
  const [impact, setImpact] = useState<string>("");
  const [busy, setBusy] = useState(false);
  const reasonRef = useRef<HTMLTextAreaElement | null>(null);

  const isOwner = !!c && !!me && (c.owners ?? []).includes(me.id);
  const open = !!c && ["open", "reopened", "deferred"].includes(c.state);
  const pick = useCallback((k: string) => { setAct(k); setTimeout(() => reasonRef.current?.focus(), 50); }, []);

  useEffect(() => { if (c) setSide(c.a.claim_id); }, [c]);
  useEffect(() => {
    if (!isOwner || !open) return;
    const key = (e: KeyboardEvent) => {
      if (["INPUT", "TEXTAREA", "SELECT"].includes((document.activeElement as HTMLElement)?.tagName)) return;
      if (/^[1-5]$/.test(e.key)) pick(ACTIONS[+e.key - 1][0]);
    };
    document.addEventListener("keydown", key);
    return () => document.removeEventListener("keydown", key);
  }, [isOwner, open, pick]);

  if (error) return <Alert>{error}</Alert>;
  if (!c) return <div className="grid place-items-center rounded-[20px] bg-card py-24 shadow-soft"><LoaderCircle className="h-6 w-6 animate-spin text-accent-600" /></div>;

  const needsSide = !!act && ["retire_one_side", "update_one_side", "scope_clarify"].includes(act);
  const required = !!act && ACTIONS.find((a) => a[0] === act)![2];

  const draft = async () => {
    setSugLoading(true);
    try { setSug(await api(`/v1/conflicts/${encodeURIComponent(c.id)}/suggestion`)); } catch (e) { toast((e as Error).message); } finally { setSugLoading(false); }
  };
  const applySug = () => {
    if (!sug) return;
    setUseSug(sug.id); pick(sug.proposed_action);
    if (sug.target_claim) setSide(sug.target_claim);
    setReason((sug.draft_text ? `Suggested text: ${sug.draft_text}\n` : "") + sug.rationale.join(" "));
  };
  const rate = async (v: string) => {
    setImpact(v);
    try { await post(`/v1/conflicts/${encodeURIComponent(c.id)}/impact`, { impact: +v }); toast("Impact rating saved"); } catch (e) { toast((e as Error).message); }
  };
  const submit = async () => {
    if (!act) return;
    const body: Record<string, unknown> = { action: act, reason };
    if (useSug) body.suggestion_id = useSug;
    if (needsSide) body.target_claim = side;
    if (act === "scope_clarify") body.scope_note = { [scopeDim]: [scopeVal || "unspecified"] };
    if (act === "defer") body.defer_days = days;
    setBusy(true);
    try { await post(`/v1/conflicts/${encodeURIComponent(c.id)}/decisions`, body); toast("Decision recorded"); onDecided(); }
    catch (e) { toast((e as Error).message); } finally { setBusy(false); }
  };

  return (
    <motion.article initial={{ opacity: 0, y: 14 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -8, transition: { duration: 0.15 } }} transition={{ duration: 0.45, ease: E_OUT }}
      className="min-w-0 rounded-[20px] bg-card p-[18px] shadow-soft sm:p-6" aria-label={`Conflict ${c.entity}`}>
      <div className="flex flex-wrap items-center gap-2">
        <Severity value={c.severity} /><TypeBadge type={c.type} suffix=" conflict" /><Badge>{c.state}</Badge>
        <span className="ml-auto font-mono text-xs text-faint">{c.id}</span>
      </div>
      <h2 className="mt-3 text-[26px] font-semibold leading-tight tracking-[-0.03em]">{c.entity}</h2>
      <p className="mt-1 text-[13.5px] text-muted-foreground">Why this ranks here: {c.severity_explanation.join(" · ")}</p>

      <div className="relative mt-5 grid gap-3 md:grid-cols-2">
        <SideCard s={c.a} label="Side A" />
        <SideCard s={c.b} label="Side B" />
        <span aria-hidden="true" className="absolute left-1/2 top-1/2 hidden h-9 w-9 -translate-x-1/2 -translate-y-1/2 place-items-center rounded-full bg-card text-xs font-bold text-muted-foreground shadow-soft md:grid">vs</span>
      </div>

      <div className="mt-5 rounded-2xl bg-surface p-4">
        <Eyebrow>Reason</Eyebrow>
        <p className="mt-1">{(c.reasons ?? []).join("; ")}</p>
        <p className="mt-1 text-xs text-faint">{c.method} · {c.judge_version} · confidence {c.confidence}</p>
      </div>

      {open ? (
        <div className="mt-4" aria-live="polite">
          {!sug ? (
            <Button size="sm" variant="soft" onClick={draft} disabled={sugLoading}>
              {sugLoading ? <LoaderCircle className="h-4 w-4 animate-spin" /> : <Sparkles className="h-4 w-4" />} Draft a suggested resolution
            </Button>
          ) : (
            <motion.div initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} className="swirl rounded-2xl p-5">
              <p className="flex items-center gap-2 text-sm font-semibold"><Sparkles className="h-4 w-4" /> Suggestion</p>
              <p className="mt-1 text-[13px] text-[color-mix(in_srgb,#fff_72%,var(--a))]">{sug.notice}</p>
              <p className="mt-3 text-[18px] font-semibold capitalize">{humanize(sug.proposed_action)}{sug.target_claim ? ` · side ${sug.target_claim === c.a.claim_id ? "A" : "B"}` : ""}</p>
              <ul className="mt-2 list-disc space-y-1 pl-5 text-[14px]">{sug.rationale.map((r: string) => <li key={r}>{r}</li>)}</ul>
              {sug.draft_text ? <blockquote className="mt-3 rounded-xl bg-[rgb(255_255_255/0.1)] p-3 text-[14px]">{sug.draft_text}</blockquote> : null}
              <div className="mt-3 flex flex-wrap items-center gap-3">
                {isOwner ? <button type="button" onClick={applySug} className="cursor-pointer rounded-full bg-[#eef6f1] px-4 py-2 text-sm font-semibold text-[#071a10] hover:bg-white">Use as starting point</button> : null}
                <span className="text-xs text-[color-mix(in_srgb,#fff_65%,var(--a))]">{sug.generated_by} · confidence {sug.confidence}</span>
              </div>
            </motion.div>
          )}
        </div>
      ) : null}

      {isOwner ? (
        <div className="mt-5 flex flex-wrap items-center gap-3">
          <span className="text-[13.5px] text-muted-foreground">How much does this matter? <span className="text-faint">(tunes ranking)</span></span>
          <Segmented id={`imp-${c.id}`} label="Impact rating" value={impact} onChange={rate}
            options={[{ id: "0", label: "None" }, { id: "1", label: "Low" }, { id: "2", label: "High" }, { id: "3", label: "Critical" }]} />
        </div>
      ) : null}

      {isOwner && open ? (
        <section className="mt-6 border-t border-border pt-5" aria-label="Decide">
          <h3 className="text-[18px] font-medium tracking-[-0.02em]">Decide</h3>
          <div className="mt-3 flex flex-wrap gap-2" role="group" aria-label="Decision actions">
            {ACTIONS.map(([k, l], i) => (
              <button key={k} type="button" aria-pressed={act === k} aria-keyshortcuts={String(i + 1)} onClick={() => pick(k)}
                className={cn("focus-ring inline-flex h-10 cursor-pointer items-center gap-2 rounded-full px-4 text-[14px] font-medium transition-colors",
                  act === k ? "btn-primary" : "btn-ghost")}>
                {l}<kbd className={cn("rounded-[5px] px-1.5 font-mono text-[11px]", act === k ? "bg-[rgb(255_255_255/0.18)]" : "bg-surface text-muted-foreground")}>{i + 1}</kbd>
              </button>
            ))}
          </div>
          <AnimatePresence initial={false}>
            {act ? (
              <motion.div key="form" initial={{ opacity: 0, height: 0 }} animate={{ opacity: 1, height: "auto" }} exit={{ opacity: 0, height: 0 }} transition={{ duration: 0.35, ease: E_OUT }} className="overflow-hidden">
                <div className="grid gap-4 pt-4">
                  {needsSide ? (
                    <div role="radiogroup" aria-label="Which side?" className="grid gap-2 sm:grid-cols-2">
                      {[["A", c.a], ["B", c.b] as const].map(([lab, s]) => {
                        const sd = s as Side, on = side === sd.claim_id;
                        return (
                          <button key={lab as string} type="button" role="radio" aria-checked={on} onClick={() => setSide(sd.claim_id)}
                            className={cn("focus-ring cursor-pointer rounded-2xl p-3.5 text-left transition-shadow", on ? "bg-accent-soft shadow-[inset_0_0_0_2px_var(--accent-600)]" : "bg-surface shadow-[inset_0_0_0_1.5px_var(--border)]")}>
                            <span className="text-xs font-semibold uppercase tracking-[0.06em] text-faint">Side {lab as string}</span>
                            <span className="mt-0.5 block font-semibold">{sd.redacted ? "restricted" : sd.value}</span>
                            <span className="block truncate text-xs text-muted-foreground">{sd.redacted ? sd.owner_team : sd.source_title}</span>
                          </button>
                        );
                      })}
                    </div>
                  ) : null}
                  {act === "scope_clarify" ? (
                    <div className="grid gap-3 sm:grid-cols-2">
                      <Field label="Scope dimension"><Select value={scopeDim} onChange={(e) => setScopeDim(e.target.value)}>{["region", "employment", "tier", "environment"].map((d) => <option key={d}>{d}</option>)}</Select></Field>
                      <Field label="Applies to"><Input value={scopeVal} onChange={(e) => setScopeVal(e.target.value)} placeholder="e.g. APAC" /></Field>
                    </div>
                  ) : null}
                  {act === "defer" ? <Field label="Reappear after (days)" className="max-w-[200px]"><Input type="number" min={1} max={180} value={days} onChange={(e) => setDays(+e.target.value)} /></Field> : null}
                  <Field label={`Reason ${required ? "(required: this changes a source)" : "(optional)"}`}>
                    <Textarea ref={reasonRef} value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Why? Stored in the audit trail." />
                  </Field>
                  <div className="flex flex-wrap items-center gap-3">
                    <Button variant="primary" onClick={submit} disabled={busy || (required && !reason.trim())}>{busy ? <LoaderCircle className="h-4 w-4 animate-spin" /> : null} Record decision</Button>
                    <span className="text-xs text-faint">Logged with your name and time. Append-only.</span>
                  </div>
                </div>
              </motion.div>
            ) : null}
          </AnimatePresence>
        </section>
      ) : (
        <p className="mt-5 text-[13.5px] text-faint">{open ? "Only owners of either side can decide." : `This conflict is ${c.state}.`}</p>
      )}

      {c.decisions?.length ? (
        <div className="mt-6">
          <CardTitle>Decision history</CardTitle>
          <Table className="mt-2" head={["When", "Who", "Action", "Reason"]}>
            {c.decisions.map((d, i) => <tr key={i}><td className="whitespace-nowrap text-xs">{d.created_at.slice(0, 16).replace("T", " ")}</td><td>{d.actor_id}</td><td>{humanize(d.action)}</td><td>{d.reason}</td></tr>)}
          </Table>
        </div>
      ) : null}
    </motion.article>
  );
}

