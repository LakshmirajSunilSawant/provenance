import { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { motion } from "motion/react";
import { E_INOUT, E_OUT, E_P4 } from "@/lib/motion";
import { cn } from "@/lib/utils";

/** Rounded bar columns with a floating tooltip; `hatched` bars read as "planned/low". */
export function Bars({ data, label }: { data: { key: string; label: string; full: string; value: number; tone: "hatch" | "mid" | "light" | "strong" }[]; label: string }) {
  const card = useRef<HTMLDivElement | null>(null), tip = useRef<HTMLDivElement | null>(null);
  const bars = useRef<(HTMLButtonElement | null)[]>([]);
  const max = Math.max(1, ...data.map((d) => d.value));
  const [sel, setSel] = useState(() => Math.max(0, data.findIndex((d) => d.value === max)));
  const [pos, setPos] = useState({ x: 0, y: 0 });
  const [ready, setReady] = useState(false);
  useLayoutEffect(() => {
    const place = () => {
      const c = card.current, b = bars.current[sel], t = tip.current;
      if (!c || !b || !t) return;
      const cr = c.getBoundingClientRect(), br = b.getBoundingClientRect();
      const x = br.left + br.width / 2 - cr.left - t.offsetWidth / 2;
      setPos({ x: Math.max(0, Math.min(x, cr.width - t.offsetWidth)), y: Math.max(0, br.top - cr.top - t.offsetHeight - 12) });
    };
    place();
    const ro = new ResizeObserver(place);
    if (card.current) ro.observe(card.current);
    return () => ro.disconnect();
  }, [sel, ready, data]);
  useEffect(() => { const t = window.setTimeout(() => setReady(true), 1100); return () => window.clearTimeout(t); }, []);
  const d = data[sel];
  return (
    <div ref={card} className="relative flex-1">
      <ol aria-label={label} className="mt-6 grid h-full min-h-[180px] gap-2 sm:gap-3" style={{ gridTemplateColumns: `repeat(${data.length}, minmax(0,1fr))` }}>
        {data.map((b, i) => (
          <li key={b.key} className="grid min-w-0 grid-rows-[1fr_auto] gap-2.5">
            <button ref={(el) => { bars.current[i] = el; }} type="button" aria-label={`${b.full}: ${b.value}`} aria-pressed={sel === i}
              onPointerEnter={() => setSel(i)} onFocus={() => setSel(i)} onClick={() => setSel(i)}
              style={{ height: `${Math.max(8, (b.value / max) * 100)}%` }}
              className="focus-ring relative min-h-8 w-full cursor-pointer self-end overflow-hidden rounded-full">
              <motion.span initial={{ y: "101%" }} animate={{ y: "0%" }} transition={{ duration: 1, ease: E_P4, delay: 0.45 + i * 0.06 }}
                className={cn("absolute inset-0 rounded-[inherit] transition-[filter] hover:brightness-110",
                  b.tone === "hatch" || !b.value ? "hatch opacity-60" : b.tone === "mid" ? "bg-accent" : b.tone === "light" ? "bg-accent-400" : "bg-accent-strong")} />
            </button>
            <span aria-hidden="true" className={cn("truncate text-center text-[13px]", sel === i ? "font-semibold text-foreground" : "text-faint")}>{b.label}</span>
          </li>
        ))}
      </ol>
      <motion.div ref={tip} aria-hidden="true" initial={{ opacity: 0, scale: 0.8 }}
        animate={{ x: pos.x, y: pos.y, opacity: ready ? 1 : 0, scale: ready ? 1 : 0.8 }}
        transition={{ x: { duration: 0.45, ease: E_OUT }, y: { duration: 0.45, ease: E_OUT }, opacity: { duration: 0.3 } }}
        className="stem pointer-events-none absolute left-0 top-0 z-[2] whitespace-nowrap rounded-[7px] bg-card px-2 py-[3px] text-[11.5px] font-semibold shadow-[0_0_0_1px_var(--border),0_6px_16px_-8px_rgb(19_26_21/0.35)]">
        {d ? `${d.value} · ${d.full}` : ""}
      </motion.div>
    </div>
  );
}

/** Half-donut gauge of up to three shares. */
export function Gauge({ parts, center, caption }: { parts: { key: string; value: number; stroke: string }[]; center: string; caption: string }) {
  const raw = useId();
  const pid = `hatch-${raw.replace(/[^a-zA-Z0-9_-]/g, "")}`;
  const total = parts.reduce((s, p) => s + p.value, 0) || 1;
  let at = 0;
  const segs = parts.map((p) => { const len = (p.value / total) * 100; const s = { ...p, len, off: -at }; at += len; return s; });
  const D = "M32 120a98 98 0 0 1 196 0";
  return (
    <div className="relative mx-auto mt-3 grid w-full max-w-[290px] flex-1 place-items-end">
      <svg viewBox="0 0 260 142" className="h-auto w-full overflow-visible" aria-hidden="true">
        <defs>
          <pattern id={pid} patternUnits="userSpaceOnUse" width="8" height="8">
            <rect width="8" height="8" style={{ fill: "var(--card)" }} />
            <path d="M-2 2l4-4M0 8l8-8M6 10l4-4" style={{ stroke: "var(--hatch)", strokeWidth: 2 }} />
          </pattern>
        </defs>
        <path d={D} pathLength={100} fill="none" strokeWidth={44} strokeLinecap="round" style={{ stroke: "var(--surface)" }} />
        {[...segs].reverse().map((s, i) => (
          <motion.path key={s.key} d={D} pathLength={100} fill="none" strokeWidth={44} strokeLinecap="round"
            style={{ stroke: s.stroke === "hatch" ? `url(#${pid})` : s.stroke }}
            initial={{ strokeDasharray: "0 100", strokeDashoffset: 0, opacity: 0 }}
            animate={{ strokeDasharray: `${s.len} 100`, strokeDashoffset: s.off, opacity: s.len < 0.5 ? 0 : 1 }}
            transition={{ duration: 1.3, ease: E_INOUT, delay: 0.45 + (segs.length - 1 - i) * 0.08 }} />
        ))}
      </svg>
      <p className="absolute inset-x-0 bottom-0 grid justify-items-center">
        <span className="text-[42px] font-semibold leading-none tracking-[-0.05em]">{center}</span>
        <span className="mt-1 text-[13px] text-muted-foreground">{caption}</span>
      </p>
    </div>
  );
}

export function Legend({ items }: { items: { label: string; swatch: string }[] }) {
  return (
    <ul className="mt-5 flex flex-wrap justify-center gap-x-4 gap-y-2 text-[13px] text-muted-foreground">
      {items.map((it) => (
        <li key={it.label} className="inline-flex items-center gap-2">
          <span aria-hidden="true" className={cn("h-3.5 w-3.5 rounded-full", it.swatch === "hatch" && "hatch")} style={it.swatch === "hatch" ? undefined : { background: it.swatch }} />
          {it.label}
        </li>
      ))}
    </ul>
  );
}
