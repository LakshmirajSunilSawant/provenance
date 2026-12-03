import { ArrowUpRight } from "lucide-react";
import { motion } from "motion/react";
import { useCountUp } from "@/lib/hooks";
import { cardV, E_OUT } from "@/lib/motion";
import { cn } from "@/lib/utils";

export const fmt = (n: number, decimals = 0) => n.toLocaleString("en-US", { minimumFractionDigits: decimals, maximumFractionDigits: decimals });

/**
 * Big-number card; `hero` gets the accent gradient. With `onOpen` the whole card is one button,
 * and `action` names where it goes ("View inbox").
 */
export function StatCard({ title, value, note, hero, decimals = 0, suffix = "", onOpen, action, className }: {
  title: string; value: number | null; note?: string; hero?: boolean; decimals?: number; suffix?: string;
  onOpen?: () => void; action?: string; className?: string;
}) {
  const v = useCountUp(value ?? 0);
  const body = (
    <>
      <h3 className="text-[15px] font-medium tracking-[-0.015em] sm:text-[16px]">{title}</h3>
      <p className="mb-2 pt-5 text-[38px] font-semibold leading-none tracking-[-0.04em] tabular-nums sm:text-[44px]">
        {value == null ? "—" : `${fmt(v, decimals)}${suffix}`}
      </p>
      {note ? <p className={cn("mb-3 text-[12.5px] leading-snug", hero ? "text-[color-mix(in_srgb,#fff_78%,var(--a))]" : "text-muted-foreground")}>{note}</p> : null}
      {onOpen ? (
        <span className={cn("mt-auto inline-flex translate-y-0 items-center gap-1 self-start rounded-full py-1 pl-3 pr-2 text-[12.5px] font-semibold transition-colors",
          hero ? "bg-[rgb(255_255_255/0.14)] group-hover:bg-[rgb(255_255_255/0.24)]" : "bg-surface group-hover:bg-accent-soft group-hover:text-accent-text")}>
          {action ?? "Open"}<ArrowUpRight className="h-3.5 w-3.5 transition-transform duration-300 group-hover:rotate-45" aria-hidden="true" />
        </span>
      ) : null}
    </>
  );
  const cls = cn("group relative flex min-h-[156px] min-w-0 flex-col rounded-[20px] bg-card p-[18px] text-left shadow-soft sm:p-5", hero && "hero", className);
  if (!onOpen) return <motion.section variants={cardV} initial="hidden" animate="show" className={cls}>{body}</motion.section>;
  return (
    <motion.button type="button" variants={cardV} initial="hidden" animate="show" onClick={onOpen} whileHover={{ y: -4, transition: { duration: 0.45, ease: E_OUT } }}
      className={cn(cls, "focus-ring cursor-pointer")}>{body}</motion.button>
  );
}
