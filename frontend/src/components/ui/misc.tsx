import type { ReactNode } from "react";
import { motion } from "motion/react";
import { CircleCheck, LoaderCircle, TriangleAlert } from "lucide-react";
import { E_P4, fadeV } from "@/lib/motion";
import { cn } from "@/lib/utils";

/** Page title with a per-letter rise. */
export function PageHead({ title, sub, children }: { title: string; sub?: ReactNode; children?: ReactNode }) {
  let n = 0;
  return (
    <div className="mb-5 flex flex-wrap items-end justify-between gap-x-6 gap-y-4 px-1 sm:mb-6 sm:px-0">
      <div className="min-w-0">
        <h1 aria-label={title} className="text-[30px] font-semibold leading-[1.1] tracking-[-0.035em] sm:text-[34px] xl:text-[38px]">
          {title.split(" ").map((w, wi) => (
            <span key={wi}>
              {wi ? " " : null}
              <span aria-hidden="true" className="-mb-[0.08em] inline-block overflow-hidden pb-[0.08em] align-top">
                {[...w].map((c, ci) => {
                  const i = n++;
                  return (
                    <motion.span key={ci} className="inline-block" initial={{ y: "115%" }} animate={{ y: "0%" }} transition={{ duration: 0.8, ease: E_P4, delay: 0.04 + i * 0.022 }}>
                      {c}
                    </motion.span>
                  );
                })}
              </span>
            </span>
          ))}
        </h1>
        {sub ? <motion.p variants={fadeV} className="mt-1.5 max-w-[62ch] text-muted-foreground [text-wrap:pretty]">{sub}</motion.p> : null}
      </div>
      {children ? <motion.div variants={fadeV} className="flex flex-wrap items-center gap-3">{children}</motion.div> : null}
    </div>
  );
}

export function Empty({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cn("rounded-[20px] bg-card px-6 py-12 text-center text-muted-foreground shadow-soft", className)}>{children}</div>;
}

export function Loading({ label = "Loading" }: { label?: string }) {
  return (
    <div className="grid place-items-center py-24 text-muted-foreground" role="status">
      <LoaderCircle className="h-7 w-7 animate-spin text-accent-600" aria-hidden="true" />
      <span className="mt-3 text-sm">{label}…</span>
    </div>
  );
}

export function Alert({ children, tone = "rose", className }: { children: ReactNode; tone?: "rose" | "accent" | "amber"; className?: string }) {
  const c = { rose: "bg-rose-bg text-rose", accent: "bg-accent-soft text-accent-text", amber: "bg-amber-bg text-amber" }[tone];
  return (
    <div role={tone === "rose" ? "alert" : "note"} className={cn("flex items-start gap-2.5 rounded-2xl px-4 py-3 text-[14px]", c, className)}>
      {tone === "accent" ? <CircleCheck className="mt-0.5 h-4 w-4 flex-none" aria-hidden="true" /> : <TriangleAlert className="mt-0.5 h-4 w-4 flex-none" aria-hidden="true" />}
      <div className="min-w-0">{children}</div>
    </div>
  );
}

/** Highlight `value` inside `span`. */
export function Quote({ span, value, className }: { span: string; value?: string; className?: string }) {
  const i = value ? span.indexOf(value) : -1;
  return (
    <blockquote className={cn("my-3 rounded-r-xl border-l-[3px] border-accent-600 bg-surface px-3.5 py-2.5 text-[15px] leading-[1.6]", className)}>
      {i < 0 || !value ? span : (<>{span.slice(0, i)}<mark>{value}</mark>{span.slice(i + value.length)}</>)}
    </blockquote>
  );
}

export function KV({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-5 gap-y-2 text-[13.5px]">
      {rows.map(([k, v]) => (
        <div key={k} className="contents"><dt className="whitespace-nowrap text-muted-foreground">{k}</dt><dd className="m-0 min-w-0 break-words">{v}</dd></div>
      ))}
    </dl>
  );
}

export function Table({ head, children, className }: { head: ReactNode[]; children: ReactNode; className?: string }) {
  return (
    <div className={cn("scroll-thin overflow-x-auto", className)}>
      <table className="w-full border-separate border-spacing-0 text-[13.5px]">
        <thead><tr>{head.map((h, i) => <th key={i} className="whitespace-nowrap border-b border-border px-3 py-2.5 text-left text-[11px] font-semibold uppercase tracking-[0.06em] text-faint">{h}</th>)}</tr></thead>
        <tbody className="[&_td]:border-b [&_td]:border-border [&_td]:px-3 [&_td]:py-3 [&_td]:align-middle [&_tr:hover_td]:bg-[color-mix(in_srgb,var(--accent-soft)_55%,transparent)] [&_tr:last-child_td]:border-0">{children}</tbody>
      </table>
    </div>
  );
}

/** Horizontal meter; `hatched` for planned/unknown. */
export function Meter({ value, max = 1, className }: { value: number; max?: number; className?: string }) {
  return (
    <div className={cn("h-2 overflow-hidden rounded-full bg-surface", className)} aria-hidden="true">
      <motion.div className="h-full origin-left rounded-full bg-accent-600" initial={{ scaleX: 0 }} animate={{ scaleX: Math.max(0, Math.min(1, value / (max || 1))) }} transition={{ duration: 0.9, ease: [0.22, 1, 0.36, 1], delay: 0.3 }} />
    </div>
  );
}
