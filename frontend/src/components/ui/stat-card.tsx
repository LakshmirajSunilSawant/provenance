import { ArrowUpRight } from "lucide-react";
import { Card } from "@/components/ui/card";
import { useCountUp } from "@/lib/hooks";
import { cn } from "@/lib/utils";

/** Big-number card; `hero` gets the accent gradient. `decimals`/`suffix` format the count-up. */
export function StatCard({ title, value, note, hero, decimals = 0, suffix = "", onOpen, className }: {
  title: string; value: number | null; note?: string; hero?: boolean; decimals?: number; suffix?: string; onOpen?: () => void; className?: string;
}) {
  const v = useCountUp(value ?? 0);
  return (
    <Card lift className={cn("flex min-h-[150px] flex-col", hero && "hero", className)}>
      <div className="flex items-start justify-between gap-2.5">
        <h3 className="text-[15px] font-medium tracking-[-0.015em] sm:text-[16px]">{title}</h3>
        {onOpen ? (
          <button type="button" onClick={onOpen} aria-label={`Open ${title}`}
            className={cn("focus-ring grid h-[34px] w-[34px] flex-none cursor-pointer place-items-center rounded-full transition-[transform,background-color,color] duration-300 hover:rotate-45",
              hero ? "bg-[#f1f8f3] text-accent-950 hover:bg-accent-400" : "shadow-[inset_0_0_0_1.5px_currentColor] hover:bg-foreground hover:text-card")}>
            <ArrowUpRight className="h-[18px] w-[18px]" />
          </button>
        ) : null}
      </div>
      <p className="mb-2 mt-auto pt-3 text-[40px] font-semibold leading-none tracking-[-0.04em] sm:text-[46px]">
        {value == null ? "—" : v.toFixed(decimals)}{value == null ? "" : suffix}
      </p>
      {note ? <p className={cn("text-[12.5px]", hero ? "text-[color-mix(in_srgb,#fff_72%,var(--a))]" : "text-muted-foreground")}>{note}</p> : null}
    </Card>
  );
}
