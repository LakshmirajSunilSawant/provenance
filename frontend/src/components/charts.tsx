import { motion } from "motion/react";
import { E_INOUT, E_P4 } from "@/lib/motion";
import { cn } from "@/lib/utils";

/**
 * One sequential ramp for ordered data: light for low, the accent in the middle, deepest for high.
 * The high end mixes towards the foreground, so it has the most contrast in both themes.
 */
export function ramp(t: number) {
  const x = Math.min(1, Math.max(0, t));
  return x <= 0.5
    ? `color-mix(in srgb, var(--a) ${Math.round(28 + 144 * x)}%, var(--card))`
    : `color-mix(in srgb, var(--a) ${Math.round(100 - 90 * (x - 0.5))}%, var(--foreground))`;
}

/** Ordered columns with the count printed above each bar; no hover needed. */
export function Bars({ data, label }: { data: { key: string; label: string; full: string; value: number }[]; label: string }) {
  const max = Math.max(1, ...data.map((d) => d.value));
  const cols = { gridTemplateColumns: `repeat(${data.length}, minmax(0,1fr))` };
  return (
    <div className="mt-5 flex min-h-[210px] flex-1 flex-col">
      <ol aria-label={label} className="grid min-h-0 flex-1 gap-1.5 border-b border-border sm:gap-2.5" style={cols}>
        {data.map((b, i) => (
          <li key={b.key} aria-label={`${b.full}: ${b.value}`} className="flex min-w-0 flex-col items-center justify-end">
            <motion.span aria-hidden="true" initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.7 + i * 0.05, duration: 0.4 }}
              className={cn("mb-1.5 text-[12.5px] font-semibold tabular-nums", b.value ? "text-foreground" : "text-faint")}>{b.value}</motion.span>
            <motion.span aria-hidden="true" initial={{ scaleY: 0 }} animate={{ scaleY: 1 }} transition={{ duration: 0.9, ease: E_P4, delay: 0.35 + i * 0.05 }}
              className={cn("block w-full max-w-[46px] origin-bottom", b.value ? "min-h-3.5 rounded-t-[10px]" : "h-[3px] rounded-[2px] bg-border")}
              style={b.value ? { height: `calc((100% - 26px) * ${b.value / max})`, background: ramp(i / Math.max(1, data.length - 1)) } : undefined} />
          </li>
        ))}
      </ol>
      <div aria-hidden="true" className="mt-2 grid gap-1.5 sm:gap-2.5" style={cols}>
        {data.map((b) => <span key={b.key} className="truncate text-center text-[12px] tabular-nums text-muted-foreground">{b.label}</span>)}
      </div>
    </div>
  );
}

/** Low-to-high key for a ramp. */
export function RampKey({ low = "Low", high = "High" }: { low?: string; high?: string }) {
  return (
    <span className="inline-flex items-center gap-2 text-[12px] text-muted-foreground" aria-hidden="true">
      {low}
      <span className="h-2 w-16 rounded-full" style={{ background: `linear-gradient(90deg, ${ramp(0)}, ${ramp(0.5)}, ${ramp(1)})` }} />
      {high}
    </span>
  );
}

/** Half-donut of up to four shares, solid colours only. */
export function Gauge({ parts, center, caption }: { parts: { key: string; value: number; color: string }[]; center: string; caption: string }) {
  const total = parts.reduce((s, p) => s + p.value, 0) || 1;
  let at = 0;
  const segs = parts.map((p) => { const len = (p.value / total) * 100; const s = { ...p, len, off: -at }; at += len; return s; });
  const D = "M32 120a98 98 0 0 1 196 0";
  return (
    <div className="relative mx-auto mt-4 grid w-full max-w-[280px] place-items-end">
      <svg viewBox="0 0 260 136" className="h-auto w-full overflow-visible" aria-hidden="true">
        <path d={D} pathLength={100} fill="none" strokeWidth={36} style={{ stroke: "var(--surface)" }} />
        {segs.map((s, i) => (
          <motion.path key={s.key} d={D} pathLength={100} fill="none" strokeWidth={36}
            style={{ stroke: s.color }}
            initial={{ strokeDasharray: "0 100", strokeDashoffset: s.off }}
            animate={{ strokeDasharray: `${Math.max(0, s.len - (i < segs.length - 1 ? 0.8 : 0))} 100`, strokeDashoffset: s.off }}
            transition={{ duration: 1.2, ease: E_INOUT, delay: 0.4 + i * 0.1 }} />
        ))}
      </svg>
      <p className="absolute inset-x-0 bottom-0 grid justify-items-center">
        <span className="text-[38px] font-semibold leading-none tracking-[-0.05em] tabular-nums">{center}</span>
        <span className="mt-1 text-[12.5px] text-muted-foreground">{caption}</span>
      </p>
    </div>
  );
}

/** Legend that always prints the numbers, so colour is never the only cue. */
export function Legend({ items }: { items: { label: string; value: number; share: number; color: string }[] }) {
  return (
    <ul className="mt-5 grid gap-2 text-[13px]">
      {items.map((it) => (
        <li key={it.label} className="flex items-center gap-2.5">
          <span aria-hidden="true" className="h-3 w-3 flex-none rounded-[4px]" style={{ background: it.color }} />
          <span className="min-w-0 flex-1 truncate">{it.label}</span>
          <span className="font-semibold tabular-nums">{it.value}</span>
          <span className="w-10 text-right tabular-nums text-muted-foreground">{Math.round(it.share * 100)}%</span>
        </li>
      ))}
    </ul>
  );
}
