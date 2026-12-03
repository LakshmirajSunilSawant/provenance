import type { ReactNode } from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

export const badgeVariants = cva("inline-flex items-center gap-1 whitespace-nowrap rounded-full px-2.5 py-[3px] text-[11.5px] font-semibold", {
  variants: {
    tone: {
      neutral: "bg-surface text-muted-foreground shadow-[inset_0_0_0_1px_var(--border)]",
      accent: "bg-accent-soft text-accent-text",
      rose: "bg-rose-bg text-rose",
      amber: "bg-amber-bg text-amber",
      blue: "bg-blue-bg text-blue",
      violet: "bg-violet-bg text-violet",
      pink: "bg-pink-bg text-pink",
      outline: "text-current shadow-[inset_0_0_0_1px_currentColor] bg-transparent",
    },
  },
  defaultVariants: { tone: "neutral" },
});

export function Badge({ children, tone, className, title }: { children: ReactNode; className?: string; title?: string } & VariantProps<typeof badgeVariants>) {
  return <span title={title} className={cn(badgeVariants({ tone }), className)}>{children}</span>;
}

export const TYPE_TONE = { value: "blue", temporal: "amber", reference: "rose", scope_overlap: "violet", code_vs_doc: "pink" } as const;
export const TYPE_LABEL: Record<string, string> = { value: "Value", temporal: "Temporal", reference: "Reference", scope_overlap: "Scope overlap", code_vs_doc: "Code vs docs" };

export function TypeBadge({ type, suffix = "" }: { type: string; suffix?: string }) {
  return <Badge tone={TYPE_TONE[type as keyof typeof TYPE_TONE] ?? "neutral"}>{(TYPE_LABEL[type] ?? type) + suffix}</Badge>;
}

export function Severity({ value, className }: { value: number; className?: string }) {
  const band = value >= 70 ? "bg-rose-bg text-rose" : value >= 45 ? "bg-amber-bg text-amber" : "bg-surface text-muted-foreground";
  return (
    <span title="Severity (0-100)" className={cn("grid h-7 min-w-10 place-items-center rounded-[9px] px-2 text-[13px] font-bold", band, className)}>
      {Math.round(value)}
    </span>
  );
}
