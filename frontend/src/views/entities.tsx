import { useEffect, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { Search } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Alert, Empty, PageHead, Quote } from "@/components/ui/misc";
import { api } from "@/lib/api";
import { useLoad } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import { E_OUT, rowV } from "@/lib/motion";
import { cn } from "@/lib/utils";

interface Ent { id: string; name: string; type: string; claims: number; open_conflicts: number; review_state: string }

export function EntitiesView() {
  const { me } = useSession();
  const [q, setQ] = useState("");
  const [term, setTerm] = useState("");
  const [sel, setSel] = useState<string | null>(null);
  useEffect(() => { const t = setTimeout(() => setTerm(q), 200); return () => clearTimeout(t); }, [q]);
  const { data } = useLoad<Ent[]>(() => api(`/v1/entities?q=${encodeURIComponent(term)}`), [term, me?.id]);
  useEffect(() => { if (data?.length && !sel) setSel(data[0].id); }, [data, sel]);
  return (
    <>
      <PageHead title="Entities" sub="Every claim about a policy, service, product or price, in date order. Red dots are claims in an open conflict." />
      <div className="grid items-start gap-4 lg:grid-cols-[minmax(280px,360px)_minmax(0,1fr)]">
        <div className="grid min-w-0 gap-2.5 lg:sticky lg:top-0">
          <div className="relative">
            <Search className="pointer-events-none absolute left-4 top-1/2 h-4 w-4 -translate-y-1/2 text-faint" aria-hidden="true" />
            <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search, e.g. laptop, payments-api" aria-label="Search entities"
              className="h-12 w-full rounded-full bg-card pl-11 pr-4 shadow-soft outline-none focus-visible:shadow-[0_0_0_2px_var(--accent-600)]" />
          </div>
          <div className="scroll-thin grid gap-2 overflow-x-hidden lg:max-h-[calc(100dvh-196px)] lg:overflow-y-auto lg:pb-1 lg:pr-1">
            {(data ?? []).map((e, i) => (
              <motion.button key={e.id} custom={i} variants={rowV} initial="hidden" animate="show" type="button" onClick={() => setSel(e.id)} aria-pressed={sel === e.id}
                className={cn("focus-ring flex w-full cursor-pointer items-center gap-3 rounded-2xl bg-card p-3.5 text-left shadow-soft", sel === e.id && "shadow-[inset_0_0_0_2px_var(--accent-600),var(--shadow)]")}>
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-semibold">{e.name}</span>
                  <span className="block text-[12.5px] text-muted-foreground">{e.type} · {e.claims} claims{e.review_state !== "approved" ? " · pending review" : ""}</span>
                </span>
                {e.open_conflicts ? <Badge tone="rose">{e.open_conflicts} open</Badge> : null}
              </motion.button>
            ))}
            {data && !data.length ? <Empty>No match.</Empty> : null}
          </div>
        </div>
        <AnimatePresence mode="wait">{sel ? <Timeline key={sel} id={sel} /> : null}</AnimatePresence>
      </div>
    </>
  );
}

function Timeline({ id }: { id: string }) {
  const { data: t, error } = useLoad<Record<string, any>>(() => api(`/v1/entities/${encodeURIComponent(id)}/timeline`), [id]);
  if (error) return <Alert>{error}</Alert>;
  if (!t) return null;
  const srcs = new Set(t.claims.map((c: any) => c.source_id || c.owner_team));
  return (
    <motion.article initial={{ opacity: 0, y: 14 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }} transition={{ duration: 0.45, ease: E_OUT }} className="rounded-[20px] bg-card p-6 shadow-soft">
      <h2 className="text-[26px] font-semibold tracking-[-0.03em]">{t.entity.canonical_name}</h2>
      <p className="mt-1 text-[13.5px] text-muted-foreground">{t.claims.length} claims across {srcs.size} sources · aliases: {t.entity.aliases.join(", ") || "none"}</p>
      <ol className="relative ml-2 mt-6 border-l-2 border-border pl-6">
        {t.claims.map((c: any, i: number) => (
          <motion.li key={i} initial={{ opacity: 0, x: 14 }} animate={{ opacity: 1, x: 0 }} transition={{ delay: 0.1 + Math.min(i, 14) * 0.04, duration: 0.45, ease: E_OUT }}
            className={cn("relative mb-5", !c.active && !c.redacted && "opacity-55")}>
            <span aria-hidden="true" className={cn("absolute -left-[33px] top-1.5 h-3.5 w-3.5 rounded-full border-2",
              c.open_conflicts?.length ? "border-rose bg-rose-bg" : c.redacted ? "hatch border-hatch" : "border-accent-600 bg-card")} />
            {c.redacted ? <p className="text-sm text-muted-foreground"><Badge>restricted</Badge> {c.label}</p> : (
              <>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-mono text-xs text-faint">{c.effective_date}</span>
                  <span className="text-[17px] font-semibold">{c.value}</span>
                  {Object.entries(c.scope as Record<string, string[]>).map(([k, v]) => <Badge key={k} tone="outline" className="text-muted-foreground">{k}: {v.join(", ")}</Badge>)}
                  {c.open_conflicts?.length ? <Badge tone="rose">{c.open_conflicts.length} open conflict{c.open_conflicts.length > 1 ? "s" : ""}</Badge> : null}
                  {!c.active ? <Badge>inactive</Badge> : null}
                </div>
                <p className="mt-0.5 text-[12.5px] text-muted-foreground">{c.source_title} · {c.owner_team} · {c.section}</p>
                <Quote span={c.span} value={c.value} className="text-[14px]" />
              </>
            )}
          </motion.li>
        ))}
      </ol>
    </motion.article>
  );
}
