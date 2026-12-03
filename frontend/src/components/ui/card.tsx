import type { ReactNode } from "react";
import { motion } from "motion/react";
import { cn } from "@/lib/utils";
import { cardV, E_OUT } from "@/lib/motion";

export function Card({ children, className, label, lift, style }: { children: ReactNode; className?: string; label?: string; lift?: boolean; style?: React.CSSProperties }) {
  return (
    <motion.section
      variants={cardV}
      initial="hidden"
      animate="show"
      aria-label={label}
      style={style}
      whileHover={lift ? { y: -4, transition: { duration: 0.45, ease: E_OUT } } : undefined}
      className={cn("relative min-w-0 rounded-[20px] bg-card p-[18px] shadow-soft sm:p-5", className)}
    >
      {children}
    </motion.section>
  );
}

export function CardTitle({ children, className, id, action }: { children: ReactNode; className?: string; id?: string; action?: ReactNode }) {
  return (
    <div className="flex items-center justify-between gap-3">
      <h2 id={id} className={cn("text-[18px] font-medium tracking-[-0.02em]", className)}>{children}</h2>
      {action}
    </div>
  );
}

export function Eyebrow({ children, className }: { children: ReactNode; className?: string }) {
  return <p className={cn("text-[11.5px] font-semibold uppercase tracking-[0.07em] text-faint", className)}>{children}</p>;
}
