import { forwardRef, type InputHTMLAttributes, type SelectHTMLAttributes, type TextareaHTMLAttributes } from "react";
import { cn } from "@/lib/utils";

const field =
  "w-full rounded-xl border-[1.5px] border-border bg-surface px-3.5 text-[15px] text-foreground outline-none transition-[border-color,box-shadow] placeholder:text-faint focus-visible:border-accent-600 focus-visible:shadow-[0_0_0_3px_color-mix(in_srgb,var(--accent-600)_20%,transparent)]";

export const Input = forwardRef<HTMLInputElement, InputHTMLAttributes<HTMLInputElement>>(({ className, ...p }, ref) => (
  <input ref={ref} className={cn(field, "h-11", className)} {...p} />
));
Input.displayName = "Input";

export const Textarea = forwardRef<HTMLTextAreaElement, TextareaHTMLAttributes<HTMLTextAreaElement>>(({ className, ...p }, ref) => (
  <textarea ref={ref} className={cn(field, "min-h-[88px] resize-y py-3 leading-[1.5]", className)} {...p} />
));
Textarea.displayName = "Textarea";

export const Select = forwardRef<HTMLSelectElement, SelectHTMLAttributes<HTMLSelectElement>>(({ className, ...p }, ref) => (
  <select ref={ref} className={cn(field, "h-11 cursor-pointer pr-8", className)} {...p} />
));
Select.displayName = "Select";

export function Field({ label, children, hint, className }: { label: string; children: React.ReactNode; hint?: string; className?: string }) {
  return (
    <label className={cn("grid min-w-0 content-start gap-1.5 text-[13.5px] font-medium text-muted-foreground", className)}>
      {label}
      {children}
      {hint ? <span className="text-xs font-normal text-faint">{hint}</span> : null}
    </label>
  );
}
