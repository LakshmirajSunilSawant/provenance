import { motion } from "motion/react";
import { cn } from "@/lib/utils";

/** Pill toggle group with a sliding highlight. */
export function Segmented<T extends string>({ options, value, onChange, label, id, className }: {
  options: { id: T; label: string; count?: number }[]; value: T; onChange: (v: T) => void; label: string; id: string; className?: string;
}) {
  return (
    <div role="group" aria-label={label} className={cn("no-scrollbar relative inline-flex max-w-full gap-0.5 overflow-x-auto rounded-full bg-card p-[5px] shadow-soft", className)}>
      {options.map((o) => {
        const on = o.id === value;
        return (
          <button key={o.id} type="button" aria-pressed={on} onClick={() => onChange(o.id)}
            className={cn("relative h-9 flex-none cursor-pointer whitespace-nowrap rounded-full px-4 text-sm font-medium transition-colors duration-200 focus-visible:outline-none focus-visible:shadow-[inset_0_0_0_2px_var(--accent-600)]",
              on ? "text-[#f2f8f4]" : "text-muted-foreground hover:text-foreground")}>
            {on ? <motion.span layoutId={`${id}-pill`} className="btn-primary absolute inset-0 rounded-full" transition={{ type: "spring", bounce: 0, duration: 0.45 }} /> : null}
            <span className="relative">{o.label}{o.count !== undefined ? <span className={cn("ml-1.5 text-xs", on ? "opacity-80" : "text-faint")}>{o.count}</span> : null}</span>
          </button>
        );
      })}
    </div>
  );
}
